"""Claude Code PostToolUse hook: after an edit that changes a method's declaration, tell the
agent which other files call it (and which methods override it or it overrides).

Agents rarely ask the graph on their own (FINDINGS, "Harder tasks, light"). This puts the
answer in front of them at the moment it matters: right after a signature changed, before
they decide the change is done. Silent when nothing relevant changed or the graph has no
callers outside the edited file. Never fails the tool call: any error means no output.
"""
import json
import os
import re
import subprocess

EXT = ('.java', '.scala', '.kt')
NOT_DECL = {'if', 'for', 'while', 'switch', 'catch', 'return', 'new', 'throw', 'else', 'do',
            'try', 'synchronized', 'super', 'this', 'assert', 'case', 'yield'}
# Java/Kotlin: `<mods/type> name(params)` then `{`, `;`, `throws`, `:` (Kotlin return type)
# or `=` (Kotlin expression body). Scala: `def name[...](params)` or `def name:`.
JAVA_DECL = re.compile(r'(?m)^[ \t]*(?:@[\w.]+(?:\([^)]*\))?\s+)*([\w<>\[\],.?@ \t]*?)\b(\w+)'
                       r'\s*\(([^()]*(?:\([^()]*\)[^()]*)*)\)\s*(?:throws\b[^{;]*)?[{;:=]')
SCALA_DECL = re.compile(r'\bdef\s+(\w+)\s*(\[[^\]]*\])?\s*((?:\([^()]*(?:\([^()]*\)[^()]*)*\)\s*)*)'
                        r'(:\s*[^=\n{]+)?')
MAX_ROWS = 25


def norm(s):
    return re.sub(r'\s+', ' ', s or '').strip()


def decls(text, path):
    """name -> set of normalized declaration texts found in `text`."""
    out = {}
    if path.endswith('.scala'):
        for m in SCALA_DECL.finditer(text or ''):
            out.setdefault(m.group(1), set()).add(norm(m.group(0)))
        return out
    for m in JAVA_DECL.finditer(text or ''):
        before, name, params = m.group(1), m.group(2), m.group(3)
        words = before.split()
        if name in NOT_DECL or any(w in NOT_DECL for w in words) or '=' in before \
                or before.rstrip().endswith('.'):
            continue
        if not words and not name[:1].isupper() and not path.endswith('.kt'):
            continue                      # a bare call statement `foo(x);`, not a declaration
        if path.endswith('.kt') and 'fun' not in words:
            continue
        out.setdefault(name, set()).add(norm(f'{before} {name}({params})'))
    return out


def changed_names(old, new, path):
    """Methods whose declaration in `old` is gone or different in `new`."""
    o, n = decls(old, path), decls(new, path)
    return sorted(name for name, texts in o.items() if texts != n.get(name, set()))


def edits_of(ev, repo, commit):
    """[(old_text, new_text)] for the tool call."""
    tool, ti = ev.get('tool_name'), ev.get('tool_input') or {}
    if tool == 'Edit':
        return [(ti.get('old_string', ''), ti.get('new_string', ''))]
    if tool == 'MultiEdit':
        return [(e.get('old_string', ''), e.get('new_string', '')) for e in ti.get('edits') or []]
    if tool == 'Write':
        rel = os.path.relpath(os.path.abspath(ti.get('file_path', '')), repo)
        r = subprocess.run(['git', 'show', f'{commit or "HEAD"}:{rel}'], cwd=repo,
                           capture_output=True, text=True)
        return [(r.stdout, ti.get('content', ''))] if r.returncode == 0 else []
    return []


def report(tools, rel, names):
    q = tools.db.query
    out = []
    for name in names:
        _, ms, _ = q('MATCH (m:Method {name:$n}) WHERE m.path = $p '
                     'RETURN m.fqn, coalesce(m.signature, "") ORDER BY m.fqn LIMIT 5',
                     {'n': name, 'p': rel})
        for fqn, sig in ms:
            _, callers, _ = q('''
                MATCH (c)-[r:INVOKES]->(m:Method {fqn:$f}) WHERE c.path <> $p
                WITH c.path AS path, collect(DISTINCT coalesce(r.line, 0)) AS ls,
                     max(r.confidence) AS conf, coalesce(max(c.isTest), false) AS test
                RETURN path, ls, conf, test OR path CONTAINS '/test/' AS test ORDER BY path
                LIMIT 500''', {'f': fqn, 'p': rel})
            _, rel_m, _ = q('''
                MATCH (m:Method {fqn:$f})-[x:OVERRIDES]-(o:Method)
                RETURN CASE WHEN startNode(x) = m THEN 'overrides' ELSE 'overridden by' END,
                       o.fqn, o.path + ':' + toString(o.startLine) ORDER BY o.fqn LIMIT $lim''',
                            {'f': fqn, 'lim': MAX_ROWS})
            if not callers and not rel_m:
                continue
            main = [c for c in callers if not c[3]]
            tests = [c for c in callers if c[3]]
            out.append(f'{fqn}{norm(sig).replace("( ", "(")}:')
            for kind, ofqn, at in rel_m:
                out.append(f'  {kind} {ofqn}  {at}')
            for path, ls, conf, _ in main[:MAX_ROWS]:
                lines = ','.join(str(x) for x in sorted(ls) if x)
                guess = '  (name match, may be wrong)' if (conf or 0) < 0.8 else ''
                out.append(f'  called from {path}:{lines}{guess}')
            if len(main) > MAX_ROWS:
                out.append(f'  ... {len(main) - MAX_ROWS} more main-code callers; ask the '
                           f'`usages` tool for {fqn}')
            if tests:
                shown = ', '.join(os.path.basename(c[0]) for c in tests[:8])
                out.append(f'  and {len(tests)} test file{"s" if len(tests) > 1 else ""}: '
                           f'{shown}{", ..." if len(tests) > 8 else ""}')
    if not out:
        return ''
    return ('codegraph: this edit changed the declaration of methods that code elsewhere '
            'depends on (graph of the indexed commit; lines may have moved). If the '
            'signature or meaning changed, check these:\n' + '\n'.join(out))


def run(repo, p, relate_bin, ev):
    ti = ev.get('tool_input') or {}
    path = os.path.abspath(ti.get('file_path') or '')
    if not path.endswith(EXT) or not os.path.isdir(p['graph']):
        return ''
    rel = os.path.relpath(path, os.path.realpath(repo) if not path.startswith(repo) else repo)
    if rel.startswith('..'):
        return ''
    try:
        with open(p['meta']) as f:
            commit = json.load(f).get('commit')
    except (OSError, ValueError):
        commit = None
    names = set()
    for old, new in edits_of(ev, repo, commit):
        names.update(changed_names(old, new, rel))
    if not names:
        return ''
    import cg_mcp
    db = (cg_mcp.Relate if os.environ.get('CODEGRAPH_SHARED') == '0'
          else cg_mcp.SharedRelate)(relate_bin, p)
    return report(cg_mcp.Tools(repo, p, db), rel, sorted(names))
