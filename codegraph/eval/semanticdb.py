#!/usr/bin/env python3
"""Compare SemanticDB references of one Scala module with the graph's edges.

  semanticdb.py REPO MODULE_SRC_PREFIX SEMANTICDB_DIR

SemanticDB files come from scalac (`-Xsemanticdb` in Scala 3). Each reference is put
on the innermost graph method (or type) whose lines contain it, its symbol is turned
into an fqn, and the resulting (caller, callee) pairs are compared with the graph's
INVOKES and READS edges out of the module that the class files gave or confirmed.
Uses `codegraph query`; set CODEGRAPH_HOME to pick the store.
"""
import collections
import csv
import glob
import os
import re
import subprocess
import sys

CG = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'codegraph')


def query(repo, q):
    out = subprocess.run([CG, 'query', repo, q, '--raw'], capture_output=True, text=True).stdout
    rows, on = [], False
    for line in out.split('\n'):
        if line.startswith('rows['):
            on = True
        elif on and line.startswith('  '):
            rows.append(next(csv.reader([line[2:]])))
        elif on:
            break
    return rows


def varint(b, i):
    r = s = 0
    while True:
        c = b[i]
        i += 1
        r |= (c & 0x7f) << s
        s += 7
        if c < 0x80:
            return r, i


def fields(b):
    i = 0
    while i < len(b):
        k, i = varint(b, i)
        f, w = k >> 3, k & 7
        if w == 0:
            v, i = varint(b, i)
        elif w == 2:
            n, i = varint(b, i)
            v = b[i:i + n]
            i += n
        else:
            n = 8 if w == 1 else 4
            v = b[i:i + n]
            i += n
        yield f, v


DESC = re.compile(r'(`[^`]+`|[^/#.()\[\]`]+)(/|#|\.|\([^)]*\)\.)|\[[^\]]*\]|\([^)]*\)')


def symbol_fqn(sym):
    """('method' | 'term' | 'type' | None, fqn) of a global SemanticDB symbol."""
    if sym.startswith('local') or ' ' in sym:
        return None, None
    names, kind, pos = [], None, 0
    for m in DESC.finditer(sym):
        if m.start() != pos:
            return None, None
        pos = m.end()
        if m.group(1) is None:
            return None, None            # a parameter or type parameter
        name, d = m.group(1).strip('`'), m.group(2)
        if name == 'package' and d == '.':
            continue                     # members of a package object
        names.append(name)
        kind = 'pkg' if d == '/' else 'type' if d == '#' else 'term' if d == '.' else 'method'
    if pos != len(sym) or kind in (None, 'pkg'):
        return None, None
    return kind, '.'.join(names)


def norm(fqn):
    return fqn.replace('$.', '.').rstrip('$')


def main():
    repo, prefix, sdb = sys.argv[1:4]
    nodes = query(repo, "MATCH (m) WHERE (m:Method OR m:Type) AND m.path STARTS WITH '%s' "
                        "RETURN labels(m)[0], m.fqn, m.path, m.startLine, m.endLine" % prefix)
    by_file = collections.defaultdict(list)
    for lab, fqn, path, a, b in nodes:
        if a.isdigit() and b.isdigit():
            by_file[path].append((int(a), int(b), lab, fqn))

    def enclosing(path, line):
        best = None
        for a, b, lab, fqn in by_file.get(path, ()):
            if a <= line <= b and (best is None or (b - a, lab != 'Method') <
                                   (best[1] - best[0], best[2] != 'Method')):
                best = (a, b, lab, fqn)
        return best[3] if best else None

    known = {}
    for lab in ('Method', 'Field'):
        for row in query(repo, "MATCH (m:%s) WHERE NOT m:External AND m.fqn IS NOT NULL "
                               "RETURN DISTINCT m.fqn" % lab):
            known.setdefault(norm(','.join(row)), lab)
    graph = collections.defaultdict(dict)
    for typ in ('INVOKES', 'READS'):
        for a, b, o in query(repo, "MATCH (a)-[r:%s]->(b) WHERE a.path STARTS WITH '%s' AND "
                                   "NOT b:External RETURN a.fqn, b.fqn, r.origin" % (typ, prefix)):
            graph[typ][(norm(a), norm(b))] = o

    sdb_edges = collections.defaultdict(set)
    st = collections.Counter()
    for p in glob.glob(os.path.join(sdb, '**', '*.semanticdb'), recursive=True):
        for f, doc in fields(open(p, 'rb').read()):
            if f != 1:
                continue
            uri, occ = '', []
            for g, v in fields(doc):
                if g == 2:
                    uri = v.decode()
                elif g == 6:
                    occ.append(dict(fields(v)))
            # overloads share one graph node that has the lines of one of them: for a
            # reference the graph puts on a type, take the last method defined above it
            # in that type (SemanticDB has the position of each definition's name)
            defs = []
            for d in occ:
                if d.get(3) == 2:
                    kind, fqn = symbol_fqn(d.get(2, b'').decode())
                    if kind == 'method' and not fqn.endswith('.<init>'):
                        defs.append((dict(fields(d[1])).get(1, 0) + 1, norm(fqn)))
            defs.sort()
            for d in occ:
                if d.get(3) != 1:        # references only
                    continue
                kind, fqn = symbol_fqn(d.get(2, b'').decode())
                if kind not in ('method', 'term'):
                    continue
                fqn = norm(re.sub(r'\.<init>$', '', fqn))
                lab = known.get(fqn)
                if lab is None:
                    st['reference to a symbol without a graph node'] += 1
                    continue
                line = dict(fields(d[1])).get(1, 0) + 1
                caller = enclosing(uri, line)
                if caller is None:
                    st['reference outside any graph node'] += 1
                    continue
                if known.get(norm(caller)) != 'Method':
                    above = [q for ln, q in defs if ln <= line
                             and q.rsplit('.', 1)[0] == norm(caller)]
                    if above and known.get(above[-1]) == 'Method':
                        caller = above[-1]
                        st['put on the method defined above (overloads)'] += 1
                typ = 'INVOKES' if lab == 'Method' else 'READS'
                if norm(caller) != fqn:
                    sdb_edges[typ].add((norm(caller), fqn))
    for k, v in st.items():
        print(f'{v:6d} {k}')
    for typ in ('INVOKES', 'READS'):
        comp = {e for e, o in graph[typ].items() if o in ('bytecode', 'both')}
        src = {e for e, o in graph[typ].items() if o in ('source', 'both')}
        s = sdb_edges[typ]
        print(f'\n{typ}: compiler (class files) {len(comp)}, SemanticDB {len(s)}, '
              f'both {len(comp & s)}; source graph today {len(src)}, of them compiler {len(src & comp)}')
        if comp:
            print(f'  SemanticDB finds {len(comp & s) / len(comp):.1%} of the compiler edges; '
                  f'{len(comp & s) / max(len(s), 1):.1%} of its edges are compiler edges')
        for title, diff in (('only SemanticDB', s - comp), ('only class files', comp - s)):
            print(f'  {title}: {len(diff)}')
            for e in sorted(diff)[:int(os.environ.get("SAMPLES", "8"))]:
                print('    ', e[0], '->', e[1])


if __name__ == '__main__':
    main()
