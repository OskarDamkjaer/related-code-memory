#!/usr/bin/env python3
"""Ground truth for the question tasks, computed from source text and git only.

Deliberately independent of the indexer and of the graph: a small Java declaration
scanner (comments/strings stripped, brace depth tracked) plus grep-style matching.
usage: truth.py NEO4J_HEAD_WORKTREE NEO4J_CLONE > truth/truth.json
"""
import json
import os
import re
import subprocess
import sys
from collections import defaultdict, Counter

RE_STRIP = re.compile(r'//[^\n]*|/\*.*?\*/|"""(?:\\.|.)*?"""|"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'',
                      re.S)
RE_DECL = re.compile(r'\b(class|interface|enum|record)\s+([A-Za-z_]\w*)')
RE_IMPORT = re.compile(r'^\s*import\s+(static\s+)?([\w.]+?)(\.\*)?\s*;', re.M)
RE_PKG = re.compile(r'^\s*package\s+([\w.]+)\s*;', re.M)


def java_files(root):
    for d, dirs, files in os.walk(root):
        dirs[:] = [x for x in dirs if x not in ('.git', 'target', '.codegraph')]
        for f in files:
            if f.endswith('.java'):
                yield os.path.join(d, f)


def strip_generics(s):
    out, depth = [], 0
    for ch in s:
        if ch == '<':
            depth += 1
        elif ch == '>':
            depth -= 1
        elif depth == 0:
            out.append(ch)
    return ''.join(out)


def scan(path, rel):
    """Yield (fqn, kind, [supertype names], package, imports, enclosing fqn | None)."""
    text = open(path, encoding='utf-8', errors='replace').read()
    m = RE_PKG.search(text)
    pkg = m.group(1) if m else ''
    imports = {}
    wild = []
    for im in RE_IMPORT.finditer(text):
        if im.group(1):
            continue
        if im.group(3):
            wild.append(im.group(2))
        else:
            imports[im.group(2).rsplit('.', 1)[-1]] = im.group(2)
    code = RE_STRIP.sub(lambda mm: ' ' * 0 if '\n' not in mm.group(0) else '\n' * mm.group(0).count('\n'), text)
    out = []
    stack = []   # (name, depth at which its body opened)
    depth = 0
    i = 0
    n = len(code)
    pending = None
    while i < n:
        ch = code[i]
        if ch == '{':
            depth += 1
            if pending is not None:
                stack.append((pending, depth))
                pending = None
            i += 1
            continue
        if ch == '}':
            if stack and stack[-1][1] == depth:
                stack.pop()
            depth -= 1
            i += 1
            continue
        if ch in 'cier' and (i == 0 or not (code[i - 1].isalnum() or code[i - 1] in '_.$')):
            m = RE_DECL.match(code, i)
            if m:
                kind, name = m.group(1), m.group(2)
                # header runs to the opening brace
                j = code.find('{', m.end())
                semi = code.find(';', m.end())
                if j == -1 or (semi != -1 and semi < j and kind != 'record'):
                    i = m.end()
                    continue
                header = code[m.end():j]
                if kind == 'record' and '(' not in header:
                    i = m.end()
                    continue
                # method-local or anonymous contexts still count as named types
                h = strip_generics(header)
                if kind == 'record':
                    # drop the component list
                    d2, k = 0, 0
                    for k, c2 in enumerate(h):
                        if c2 == '(':
                            d2 += 1
                        elif c2 == ')':
                            d2 -= 1
                            if d2 == 0:
                                break
                    h = h[k + 1:]
                sups = []
                for kw in ('extends', 'implements', 'permits'):
                    mm = re.search(r'\b' + kw + r'\b(.*?)(?=\bextends\b|\bimplements\b|\bpermits\b|$)', h, re.S)
                    if mm and kw != 'permits':
                        sups += [x.strip() for x in mm.group(1).split(',') if x.strip()]
                outer = '.'.join(x[0] for x in stack)
                local = (outer + '.' + name) if outer else name
                fqn = (pkg + '.' + local) if pkg else local
                out.append((fqn, kind, sups, outer))
                pending = name
                i = j
                continue
        i += 1
    return pkg, imports, wild, out


def build(root):
    types = {}            # fqn -> (rel path, kind, sups, pkg, imports, wild, outer local)
    by_pkg = defaultdict(dict)
    for p in java_files(root):
        rel = os.path.relpath(p, root)
        try:
            pkg, imports, wild, decls = scan(p, rel)
        except Exception as e:  # noqa: BLE001
            print('scan failed', rel, e, file=sys.stderr)
            continue
        for fqn, kind, sups, outer in decls:
            types.setdefault(fqn, (rel, kind, sups, pkg, imports, wild, outer))
            if not outer:
                by_pkg[pkg].setdefault(fqn.rsplit('.', 1)[-1], fqn)
    return types, by_pkg


def resolve(name, fqn, types, by_pkg):
    rel, kind, sups, pkg, imports, wild, outer = types[fqn]
    name = re.sub(r'@\w+(\([^)]*\))?\s*', '', name).strip()
    if name in types:
        return name
    head, _, tail = name.partition('.')
    cands = []
    # enclosing scopes (nested siblings), including members inherited is skipped
    scope = fqn
    while scope and scope != pkg:
        cands.append(scope + '.' + head)
        if scope.rsplit('.', 1)[-1] == head:
            cands.append(scope)
        scope = scope.rsplit('.', 1)[0] if '.' in scope else ''
    if head in imports:
        cands.append(imports[head])
    cands.append((pkg + '.' + head) if pkg else head)
    for w in wild:
        cands.append(w + '.' + head)
    for c in cands:
        full = c + ('.' + tail if tail else '')
        if full in types:
            return full
    return None


def subtypes(target, types, by_pkg):
    children = defaultdict(set)
    for fqn in types:
        for s in types[fqn][2]:
            r = resolve(s, fqn, types, by_pkg)
            if r:
                children[r].add(fqn)
    # nested types can also name supertypes inherited into scope; second pass through supertypes
    seen, todo = set(), [target]
    while todo:
        t = todo.pop()
        for c in children.get(t, ()):
            if c not in seen:
                seen.add(c)
                todo.append(c)
    return seen, children


def git(repo, *args):
    return subprocess.run(['git', '-C', repo, *args], capture_output=True, text=True,
                          check=True).stdout


def grep_files(root, pattern, exts=('.java', '.scala')):
    rx = re.compile(pattern)
    hits = []
    for d, dirs, files in os.walk(root):
        dirs[:] = [x for x in dirs if x not in ('.git', 'target', '.codegraph')]
        for f in files:
            if f.endswith(exts):
                p = os.path.join(d, f)
                if rx.search(open(p, encoding='utf-8', errors='replace').read()):
                    hits.append(os.path.relpath(p, root))
    return sorted(hits)


def main():
    head, clone = sys.argv[1], sys.argv[2]
    tasks = {t['id']: t for t in json.load(open(os.path.join(os.path.dirname(__file__),
                                                              'tasks.json')))['tasks']}
    truth = {}
    types, by_pkg = build(head)
    print(f'{len(types)} java types scanned', file=sys.stderr)

    # Q1: the files the real commit modified (moved/added files excluded)
    c = tasks['Q1']['commit']
    st = git(clone, 'show', '-M', '--format=', '--name-status', c).splitlines()
    truth['Q1'] = sorted(l.split('\t')[1] for l in st
                         if l.startswith('M') and l.endswith(('.java', '.scala')))

    # Q2: unique method name -> textual call sites are exact
    q2 = grep_files(head, r'\bdatabasesDirectory\s*\(')
    decl = 'community/layout/src/main/java/org/neo4j/io/layout/Neo4jLayout.java'
    src = open(os.path.join(head, decl)).read()
    if len(re.findall(r'\bdatabasesDirectory\s*\(', src)) <= 1 and decl in q2:
        q2.remove(decl)
    truth['Q2'] = q2

    # Q3
    subs, children = subtypes('org.neo4j.kernel.impl.index.schema.ConsistencyCheckable', types,
                              by_pkg)
    truth['Q3'] = sorted(subs)

    # Q4
    pop, _ = subtypes('org.neo4j.kernel.api.index.IndexPopulator', types, by_pkg)
    files = sorted({types[t][0] for t in pop if '/src/main/' in types[t][0]})
    by_name, by_email = defaultdict(set), defaultdict(set)
    names = {}
    for f in files:
        for line in git(head, 'log', '--no-merges', '--format=%H|%aN|%aE', '--', f).splitlines():
            h, an, ae = line.split('|', 2)
            by_name[an].add(h)
            by_email[ae].add(h)
            names.setdefault(ae, an)
    truth['Q4'] = {
        'files': files,
        'by_name': [{'author': a, 'commits': len(c)} for a, c in
                    sorted(by_name.items(), key=lambda kv: -len(kv[1]))[:6]],
        'by_email': [{'author': names[a], 'email': a, 'commits': len(c)} for a, c in
                     sorted(by_email.items(), key=lambda kv: -len(kv[1]))[:6]]}

    # Q6
    base = 'community/kernel-api/src/main/java'
    off = {}
    for p in java_files(os.path.join(head, base)):
        text = open(p, encoding='utf-8', errors='replace').read()
        bad = []
        for im in RE_IMPORT.finditer(text):
            name = im.group(2)
            if not name.startswith('org.neo4j.kernel.impl.') or im.group(3):
                continue
            # walk up to the top-level type's file
            parts = name.split('.')
            inside = False
            for k in range(len(parts), 3, -1):
                if os.path.exists(os.path.join(head, base, *parts[:k]) + '.java'):
                    inside = True
                    break
            if not inside:
                bad.append(name)
        if bad:
            off[os.path.relpath(p, head)] = sorted(set(bad))
    truth['Q6'] = sorted(off)
    truth['Q6_detail'] = off
    json.dump(truth, sys.stdout, indent=1)
    print({k: (len(v) if isinstance(v, list) else '') for k, v in truth.items()}, file=sys.stderr)


if __name__ == '__main__':
    main()
