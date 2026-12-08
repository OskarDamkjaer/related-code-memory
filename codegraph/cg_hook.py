"""Claude Code PostToolUse hook: after an edit that changes a method's declaration, tell the
agent which other files call it (and which methods override it or it overrides).

Agents rarely ask the graph on their own (FINDINGS, "Harder tasks, light"). This puts the
answer in front of them at the moment it matters: right after a signature changed, before
they decide the change is done. Silent when nothing relevant changed or the graph has no
callers outside the edited file. Never fails the tool call: any error means no output.
"""
import json
from collections import Counter
import os
import re
import subprocess
import time

EXT = ('.java', '.scala', '.kt', '.rs')
NOT_DECL = {'if', 'for', 'while', 'switch', 'catch', 'return', 'new', 'throw', 'else', 'do',
            'try', 'synchronized', 'super', 'this', 'assert', 'case', 'yield'}
# Java/Kotlin: `<mods/type> name(params)` then `{`, `;`, `throws`, `:` (Kotlin return type)
# or `=` (Kotlin expression body). Scala: `def name[...](params)` or `def name:`.
JAVA_DECL = re.compile(r'(?m)^[ \t]*(?:@[\w.]+(?:\([^)]*\))?\s+)*([\w<>\[\],.?@ \t]*?)\b(\w+)'
                       r'\s*\(([^()]*(?:\([^()]*\)[^()]*)*)\)\s*(?:throws\b[^{;]*)?[{;:=]')
SCALA_DECL = re.compile(r'\bdef\s+(\w+)\s*(\[[^\]]*\])?\s*((?:\([^()]*(?:\([^()]*\)[^()]*)*\)\s*)*)'
                        r'(:\s*[^=\n{]+)?')
# Rust: `fn name<..>(params) -> Ret` up to the body, `;` or `where`
RUST_DECL = re.compile(r'\bfn\s+(\w+)\s*(?:<[^(){};]*>)?\s*\(([^()]*(?:\([^()]*\)[^()]*)*)\)'
                       r'\s*(->\s*[^{;]+?)?\s*(?=\bwhere\b|[{;])')
MAX_ROWS = 25


def norm(s):
    return re.sub(r'\s+', ' ', s or '').strip()


def decls(text, path):
    """name -> set of normalized declaration texts found in `text`."""
    out = {}
    if path.endswith('.rs'):
        for m in RUST_DECL.finditer(text or ''):
            out.setdefault(m.group(1), set()).add(norm(m.group(0)))
        return out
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


def param_count(decl):
    """Parameter count of a normalized declaration text `... name(params)`."""
    if decl.startswith('fn '):                       # Rust: without self, as (:Method).arity
        import cg_rust
        return len(cg_rust.sig_params(decl)[0] or ())
    inner = decl[decl.find('(') + 1:decl.rfind(')')] if '(' in decl else ''
    if not inner.strip():
        return 0
    depth, n = 0, 1
    for c in inner:
        if c in '<([':
            depth += 1
        elif c in '>)]':
            depth -= 1
        elif c == ',' and depth == 0:
            n += 1
    return n


def changed_arities(old, new, path):
    """name -> parameter counts of its declarations in `old` that are gone or different in
    `new` (which overload changed, when a name has several)."""
    o, n = decls(old, path), decls(new, path)
    out = {}
    for name, texts in o.items():
        gone = texts - n.get(name, set())
        if gone:
            out[name] = {param_count(t) for t in gone}
    return out


def changed_params(old, new, path):
    """name -> parameter types, as (:Method).params writes them, of its declarations in
    `old` that are gone or different in `new`. Java only."""
    if path.endswith('.rs'):
        import cg_rust
        o, n = decls(old, path), decls(new, path)
        out = {}
        for name, texts in o.items():
            gone = texts - n.get(name, set())
            if gone:
                out[name] = {'(' + ', '.join(cg_rust.sig_params(t)[0] or ()) + ')' for t in gone}
        return out
    if not path.endswith('.java'):
        return {}
    import cg_mcp
    o, n = decls(old, path), decls(new, path)
    out = {}
    for name, texts in o.items():
        gone = texts - n.get(name, set())
        if gone:
            out[name] = {cg_mcp.symbol_params(t[t.find('('):]) for t in gone}
    return out


def edits_of(ev, repo, commit):
    """[(file_before, file_after)] for the tool call. A PostToolUse hook runs after the
    edit, so `after` is the file on disk and `before` is it with the edit undone.
    Comparing whole files matters: agents edit small fragments (one parameter line),
    so the declaration they change is rarely inside old_string."""
    tool, ti = ev.get('tool_name'), ev.get('tool_input') or {}
    path = os.path.abspath(ti.get('file_path', ''))
    try:
        with open(path, encoding='utf-8', errors='replace') as f:
            after = f.read()
    except OSError:
        return []
    if tool in ('Edit', 'MultiEdit'):
        edits = ([ti] if tool == 'Edit' else list(ti.get('edits') or []))
        before = after
        for e in reversed(edits):
            o, n = e.get('old_string', ''), e.get('new_string', '')
            if not n or n not in before:
                return [(o, n)]                  # cannot undo: compare the fragments
            before = (before.replace(n, o) if e.get('replace_all')
                      else before.replace(n, o, 1))
        return [(before, after)]
    if tool == 'Write':
        rel = os.path.relpath(path, repo)
        r = subprocess.run(['git', 'show', f'{commit or "HEAD"}:{rel}'], cwd=repo,
                           capture_output=True, text=True)
        return [(r.stdout, after)] if r.returncode == 0 else []
    return []


def keep_arity(rows, want):
    """rows of (path, lines, argcs, conf, test) -> (path, lines, conf, test), keeping only
    the call lines whose argument count is in `want` (unknown counts are kept)."""
    out = {}
    for path, ls, ac, conf, test in rows:
        ls, ac = ls or [], ac or []
        keep = [x for i, x in enumerate(ls)
                if not want or i >= len(ac) or ac[i] is None or ac[i] < 0 or ac[i] in want]
        if keep:
            o = out.setdefault(path, [path, [], conf, test])
            o[1] += keep
            o[2] = max(o[2] or 0, conf or 0)
    return [tuple(v) for _, v in sorted(out.items())]


HEADER = ('codegraph: this edit changed the declaration of methods that code elsewhere '
          'depends on (graph of the indexed commit; lines may have moved). If the '
          'signature or meaning changed, check these:\n')


def report(tools, rel, names, seen=None, arities=None, header=True, params=None):
    q = tools.db.query
    out = []
    seen = set() if seen is None else seen
    arities = arities or {}
    params = params or {}
    for name in names:
        _, ms, _ = q('MATCH (m:Method {name:$n}) WHERE m.path = $p '
                     'RETURN m.fqn, coalesce(m.signature, ""), coalesce(m.overloadCount, 0), '
                     'm.sig, m.arity, m.params ORDER BY m.fqn, m.startLine LIMIT 40',
                     {'n': name, 'p': rel})
        shared = Counter(m[0] for m in ms)    # an fqn several nodes have: one per overload
        for fqn, sig, nover, msig, arity, mparams in ms:
            want = arities.get(name) if nover > 1 else None
            if shared[fqn] > 1:
                # one node per overload: only the ones whose declaration changed
                if params.get(name) and mparams is not None:
                    if mparams not in params[name]:
                        continue
                elif want and arity is not None and arity not in want:
                    continue
                want = None
            key = (msig or fqn) + ('/' + ','.join(map(str, sorted(want))) if want else '')
            if key in seen:                   # already shown in this session
                continue
            _, rows, _ = q('''
                MATCH (m:Method {fqn:$f})<-[:OVERRIDES]-*(t:Method)<-[r:INVOKES]-(c)
                WHERE coalesce(m.sig, m.fqn) = $s AND (t = m OR r.confidence >= 0.8)
                RETURN c.path AS path, coalesce(r.lines, [r.line]) AS ls, r.argcs AS ac,
                       r.confidence AS conf,
                       coalesce(c.isTest, false) OR c.path CONTAINS '/test/' AS test
                LIMIT 2000''', {'f': fqn, 'p': rel, 's': msig or fqn})
            callers = keep_arity(rows, want)
            here = [c for c in callers if c[0] == rel]
            callers = [c for c in callers if c[0] != rel]
            _, rel_m, _ = q('''
                MATCH (m:Method {fqn:$f})-[x:OVERRIDES]-(o:Method)
                WHERE coalesce(m.sig, m.fqn) = $s
                RETURN CASE WHEN startNode(x) = m THEN 'overrides' ELSE 'overridden by' END,
                       o.fqn, o.path + ':' + toString(o.startLine) ORDER BY o.fqn LIMIT $lim''',
                            {'f': fqn, 'lim': MAX_ROWS, 's': msig or fqn})
            anon = tools.anonymous_subclasses(fqn, MAX_ROWS)
            if not callers and not rel_m and not anon and not here:
                continue
            seen.add(key)
            main = [c for c in callers if not c[3]]
            tests = [c for c in callers if c[3]]
            if want:
                n = sorted(want)
                out.append(f'{fqn} ({nover} overloads; listing the calls with '
                           f'{" or ".join(map(str, n))} argument{"s" if n != [1] else ""}, '
                           'the one that changed):')
            else:
                out.append(f'{fqn}{norm(sig).replace("( ", "(")}:')
            for kind, ofqn, at in rel_m:
                out.append(f'  {kind} {ofqn}  {at}')
            for _, apath, aline, atype in anon:
                out.append(f'  overridden in an anonymous {atype.rsplit(".", 1)[-1]} at '
                           f'{apath}:{aline}')
            for _, ls, _, _ in here:
                lines = ','.join(str(x) for x in sorted(set(x for x in ls if x)))
                out.append(f'  called in this file at lines {lines}')
            for path, ls, conf, _ in main[:MAX_ROWS]:
                lines = ','.join(str(x) for x in sorted(set(x for x in ls if x)))
                guess = '  (name match, may be wrong)' if (conf or 0) < 0.8 else ''
                out.append(f'  called from {path}:{lines}{guess}')
            if len(main) > MAX_ROWS:
                out.append(f'  ... {len(main) - MAX_ROWS} more main-code callers; ask the '
                           f'`usages` tool for {fqn}')
            if tests:
                def at(c):
                    lines = ','.join(str(x) for x in sorted(set(x for x in c[1] if x)))
                    return f'{os.path.basename(c[0])}:{lines}' if lines else os.path.basename(c[0])
                shown = ', '.join(at(c) for c in tests[:8])
                out.append(f'  and {len(tests)} test file{"s" if len(tests) > 1 else ""}: '
                           f'{shown}{", ..." if len(tests) > 8 else ""}')
    if not out:
        return ''
    return (HEADER if header else '') + '\n'.join(out)


# A shell command that may have written files: `sed -i`, `perl -pi`, a redirect, a script.
# Agents do edit this way (sed over twenty files at once), and then no Edit event comes.
SHELL_WRITE = re.compile(r'\bsed\b[^|;&]*\s-[a-zA-Z]*i|\bperl\b[^|;&]*\s-[a-zA-Z]*i|[^2&]>|\btee\b|'
                         r'\bpatch\b|\bgit\s+(apply|checkout|restore|stash)|\bpython3?\b|\bmv\b|\bcp\b|'
                         r'\bawk\b[^|;&]*-i\s*inplace')


def shell_edits(repo, commit, cmd):
    """{rel: (text at the indexed commit, text on disk)} for source files that differ from
    the indexed commit, after a Bash command that may have written files. Compared with
    the commit rather than the state before the command (which the hook does not have);
    the session's seen set keeps a method from being reported twice."""
    if not commit or not SHELL_WRITE.search(cmd or ''):
        return {}
    r = subprocess.run(['git', 'diff', '--name-only', '--diff-filter=M', commit, '--',
                        *[f'*{e}' for e in EXT]], cwd=repo, capture_output=True, text=True)
    out = {}
    for rel in r.stdout.split()[:200]:
        old = subprocess.run(['git', 'show', f'{commit}:{rel}'], cwd=repo,
                             capture_output=True, text=True)
        try:
            with open(os.path.join(repo, rel), encoding='utf-8', errors='replace') as f:
                out[rel] = (old.stdout, f.read())
        except OSError:
            continue
    return out


def run(repo, p, relate_bin, ev):
    ti = ev.get('tool_input') or {}
    if not os.path.isdir(p['graph']):
        return ''
    try:
        with open(p['meta']) as f:
            commit = json.load(f).get('commit')
    except (OSError, ValueError):
        commit = None
    if ev.get('tool_name') == 'Bash':
        files = shell_edits(repo, commit, ti.get('command'))
    else:
        path = os.path.abspath(ti.get('file_path') or '')
        if not path.endswith(EXT):
            return ''
        rel = os.path.relpath(path, os.path.realpath(repo) if not path.startswith(repo) else repo)
        if rel.startswith('..'):
            return ''
        files = {rel: None}
    changed = {}                              # rel -> (names, arities, parameter types)
    for rel, pair in files.items():
        names, arities, ptypes = set(), {}, {}
        for old, new in ([pair] if pair else edits_of(ev, repo, commit)):
            names.update(changed_names(old, new, rel))
            for k, v in changed_arities(old, new, rel).items():
                arities.setdefault(k, set()).update(v)
            for k, v in changed_params(old, new, rel).items():
                ptypes.setdefault(k, set()).update(v)
        if names:
            changed[rel] = (names, arities, ptypes)
    if not changed:
        return ''
    import cg_mcp
    # Not a client of the shared server: it stays up for the next edit and is stopped
    # by the last MCP session to exit, or by the idle watcher when no session uses it.
    db = (cg_mcp.Relate(relate_bin, p) if os.environ.get('CODEGRAPH_SHARED') == '0'
          else cg_mcp.SharedRelate(relate_bin, p, client=False))
    sid = re.sub(r'[^\w-]', '', str(ev.get('session_id') or ''))[:80]
    seen_file = os.path.join(p['base'], 'hook-seen', sid) if sid else None
    seen = set()
    if seen_file and os.path.exists(seen_file):
        with open(seen_file) as f:
            seen = set(f.read().split())
    tools = cg_mcp.Tools(repo, p, db)
    # stay well inside Claude Code's hook timeout (30 s): past the budget, name the files
    # not checked instead of being killed with nothing said
    budget = float(os.environ.get('CODEGRAPH_HOOK_BUDGET_S', '10'))
    t0, parts, skipped = time.time(), [], []
    for rel, (names, arities, ptypes) in sorted(changed.items()):
        if time.time() - t0 > budget:
            skipped.append(rel)
            continue
        parts.append(report(tools, rel, sorted(names), seen, arities, header=False,
                            params=ptypes))
    if skipped:
        parts.append(f'(not checked, out of time: {len(skipped)} more changed file(s), '
                     + ', '.join(skipped[:10]) + (', ...' if len(skipped) > 10 else '')
                     + '. Ask `usages` for the methods changed there.)')
    text = '\n'.join(x for x in parts if x)
    if text:
        text = HEADER + text
    if seen_file and text:
        os.makedirs(os.path.dirname(seen_file), exist_ok=True)
        with open(seen_file, 'w') as f:
            f.write('\n'.join(sorted(seen)))
    return text
