#!/usr/bin/env python3
"""Ground truth for the second question batch (H1..H5), from bytecode and git only.

usage: truth2.py JAVAP_JSON REPO_AT_BASE [--explore] > truth/truth2.json
JAVAP_JSON is the class dump bytecode.py writes next to the jars directory.
"""
import collections
import json
import os
import re
import subprocess
import sys

SCOPE = {'neo4j-kernel': 'community/kernel', 'neo4j-kernel-api': 'community/kernel-api',
         'neo4j-record-storage-engine': 'community/record-storage-engine',
         'neo4j-lucene-index': 'community/lucene-index', 'neo4j-index': 'community/index',
         'neo4j-io': 'community/io', 'neo4j-wal': 'community/wal',
         'neo4j-id-generator': 'community/id-generator'}
RE_ANON = re.compile(r'\$\d')

C = json.load(open(sys.argv[1]))
REPO = sys.argv[2]


def module(c):
    return SCOPE.get(re.sub(r'-\d{4}\.\d+.*$', '', c['jar']))


IN = {n: c for n, c in C.items() if module(c) and c['src'].endswith('.java')}
supers = {n: [s for s in c['supers'] if s in C] for n, c in C.items()}
subs = collections.defaultdict(set)
for n, ss in supers.items():
    for s in ss:
        subs[s].add(n)


def closure(n, rel):
    seen, todo = set(), [n]
    while todo:
        for y in rel.get(todo.pop(), ()):
            if y not in seen:
                seen.add(y)
                todo.append(y)
    return seen


def fqn(n):
    return n.replace('$', '.')


def path(n):
    c = C[n]
    return f"{module(c)}/src/main/java/{n.rsplit('.', 1)[0].replace('.', '/')}/{c['src']}"


def ref(r, this):
    head, _, desc = r.partition(':')
    head = head.replace('"', '')
    if '.' in head:
        cls, _, name = head.rpartition('.')
        return cls.replace('/', '.'), name, desc
    return this, head, desc


def related(a, b):
    return a == b or a in closure(b, supers) or b in closure(a, supers)


truth = {'scope_modules': sorted(SCOPE.values())}

# H1: subtypes of Cursor that declare setTracer themselves
ROOT1, M1 = 'org.neo4j.internal.kernel.api.Cursor', 'setTracer'
truth['H1'] = sorted(fqn(n) for n in closure(ROOT1, subs)
                     if n in IN and not RE_ANON.search(n) and M1 in C[n]['methods'])

# H2: impact of changing MinimalIndexAccessor.drop(): overriding declarations + call sites
ROOT2, M2 = 'org.neo4j.kernel.api.index.MinimalIndexAccessor', 'drop'
D2 = C[ROOT2]['methods'][M2][0]['desc']
fam = closure(ROOT2, subs) | {ROOT2}
decl, call = set(), set()
for n, c in IN.items():
    if n in fam and any(m['desc'] == D2 for m in c['methods'].get(M2, ())):
        decl.add(path(n))
    refs = list(c['pool']) + [r for ms in c['methods'].values() for m in ms for r in m['calls']]
    for r in refs:
        rc, rn, rd = ref(r, n)
        if rn == M2 and rd == D2 and rc in C and (rc in fam or rc in closure(ROOT2, supers)):
            if rc in fam:
                call.add(path(n))
truth['H2'] = sorted(decl | call)
truth['H2_detail'] = {'declarations': sorted(decl), 'call_sites': sorted(call)}

# H3: files most often changed together with files declaring IndexAccessor implementors
ROOT3 = 'org.neo4j.kernel.api.index.IndexAccessor'
F = {path(n) for n in closure(ROOT3, subs) | {ROOT3} if n in IN}
log = subprocess.run(['git', '-C', REPO, 'log', '--no-merges', '--name-only', '--format=%x1e%H'],
                     capture_output=True, text=True).stdout
co = collections.Counter()
for rec in log.split('\x1e')[1:]:
    files = set(rec.split('\n')[1:]) - {''}
    if files & F:
        for f in files - F:
            if '/src/test/' not in f and f.endswith('.java'):
                co[f] += 1
top = co.most_common(12)
truth['H3'] = {'files_F': sorted(F), 'top': [{'file': f, 'commits': n} for f, n in top]}
# Second reading of the question, added after the first runs: all three setups read "touches
# the file at its current path" as `git log -- <paths>` (git's history simplification drops
# some side-branch commits) and only counted files that still exist. Both readings are scored.
sel = set(subprocess.run(['git', '-C', REPO, 'log', '--no-merges', '--format=%H', '--'] + sorted(F),
                         capture_output=True, text=True).stdout.split())
co2 = collections.Counter()
for rec in log.split('\x1e')[1:]:
    lines = rec.split('\n')
    if lines[0] in sel:
        for f in set(lines[1:]) - {''} - F:
            if '/src/test/' not in f and f.endswith('.java') and os.path.exists(os.path.join(REPO, f)):
                co2[f] += 1
truth['H3']['top_path_limited_existing_files'] = [{'file': f, 'commits': n}
                                                  for f, n in co2.most_common(12)]

# H4: a call chain; checked hop by hop, so only the endpoints and the checker data live here
A4 = ('org.neo4j.kernel.recovery.Recovery', 'performRecovery')
B4 = ('org.neo4j.internal.id.indexed.IndexedIdGenerator', 'checkpoint')
hops = collections.defaultdict(set)      # (outer class, method) -> {(receiver class, name)}
for n, c in C.items():
    if not c['src'].endswith('.java'):
        continue
    parts = n.split('$')
    outer = parts[0]
    for p in parts[1:]:
        if p[:1].isdigit():
            break
        outer += '$' + p
    for name, ms in c['methods'].items():
        key = name.split('$')[1] if name.startswith('lambda$') else name
        for m in ms:
            for r in m['calls']:
                rc, rn, _ = ref(r, n)
                if rc in C:
                    hops[(outer, key)].add((rc, rn))
                    if outer != n:           # code in an anonymous class: any method of the outer
                        hops[(outer, '*')].add((rc, rn))


def hop_ok(x, y):
    """x, y: (class, method). Valid if x's body invokes a method named y.method on a type
    related to y.class, or y overrides/implements x (dynamic dispatch hop)."""
    (xc, xm), (yc, ym) = x, y
    if xm == ym and xc != yc and related(xc, yc):
        return True
    for rc, rn in hops.get((xc, xm), set()) | hops.get((xc, '*'), set()):
        if rn == ym and related(rc, yc):
            return True
    return False


def bfs(a, b, limit=9):
    from collections import deque
    prev, dq = {a: None}, deque([(a, 0)])
    while dq:
        x, d = dq.popleft()
        if x[1] == b[1] and related(x[0], b[0]):
            out = []
            while x:
                out.append(x)
                x = prev[x]
            return out[::-1]
        if d >= limit:
            continue
        nxt = set(hops.get(x, ()))
        for rc, rn in list(nxt):                      # dispatch to implementations
            for s in closure(rc, subs):
                if rn in C[s]['methods'] and not RE_ANON.search(s):
                    nxt.add((s, rn))
        for y in nxt:
            if y not in prev:
                prev[y] = x
                dq.append((y, d + 1))
    return None


def to_pair(f):
    """'a.b.Outer.Inner.method' -> (bytecode class name, method)"""
    cls, _, m = f.rpartition('.')
    parts = cls.split('.')
    for k in range(len(parts), 0, -1):
        cand = '.'.join(parts[:k]) + ''.join('$' + p for p in parts[k:])
        if cand in C:
            if m == parts[-1]:
                m = '<init>'
            return cand, m
    return None


if '--check-chain' in sys.argv:
    got = json.loads(sys.argv[sys.argv.index('--check-chain') + 1])
    pairs = [to_pair(x) if isinstance(x, str) else None for x in got]
    res = {'valid': False, 'hops': max(0, len(pairs) - 1)}
    if len(pairs) < 2 or None in pairs:
        res['problem'] = 'unknown method: ' + str(got[pairs.index(None)] if None in pairs else got)
    elif not (pairs[0][1] == A4[1] and related(pairs[0][0], A4[0])):
        res['problem'] = 'does not start at ' + A4[1]
    elif not (pairs[-1][1] == B4[1] and related(pairs[-1][0], B4[0])):
        res['problem'] = 'does not end at ' + B4[1]
    else:
        bad = [(got[i], got[i + 1]) for i in range(len(pairs) - 1)
               if not hop_ok(pairs[i], pairs[i + 1])]
        res['valid'] = not bad
        if bad:
            res['problem'] = 'no such call: ' + ' -> '.join(bad[0])
            res['bad_hops'] = len(bad)
    print(json.dumps(res))
    sys.exit(0)

chain = bfs(A4, B4)
truth['H4'] = {'from': fqn(A4[0]) + '.' + A4[1], 'to': fqn(B4[0]) + '.' + B4[1],
               'a_shortest_chain': [fqn(c) + '.' + m for c, m in chain] if chain else None}

# H5: methods of a class that nothing in scope refers to (and that implement no supertype method)
K5 = 'org.neo4j.kernel.impl.api.index.IndexingService'
referenced = set()
for n, c in IN.items():
    refs = list(c['pool']) + [r for ms in c['methods'].values() for m in ms for r in m['calls']]
    for r in refs:
        rc, rn, rd = ref(r, n)
        if rc in C:
            referenced.add((rc, rn, rd))


def unused(k):
    out = []
    anc = closure(k, supers)
    ext_anc = [s for a in [k] + sorted(anc) for s in C[a]['supers'] if s not in C]
    fam5 = closure(k, subs) | {k}
    for name, ms in C[k]['methods'].items():
        if name.startswith(('<', 'lambda$', 'access$')):
            continue
        for m in ms:
            if 'ACC_SYNTHETIC' in m['flags'] or 'ACC_PRIVATE' in m['flags']:
                continue
            if any(m['desc'] == x['desc'] for a in anc for x in C[a]['methods'].get(name, ())):
                continue                      # implements/overrides something in the repo
            if name in ('toString', 'equals', 'hashCode', 'close', 'run', 'call', 'get', 'accept',
                        'apply', 'compare', 'iterator') and ext_anc:
                continue                      # may implement a JDK interface method
            if not any((f, name, m['desc']) in referenced for f in fam5):
                out.append(name)
    return sorted(set(out))


truth['H5'] = {'class': fqn(K5), 'unused': unused(K5)}
if '--explore' in sys.argv:
    print('H1', len(truth['H1']), 'H2', len(decl), len(call), len(truth['H2']), 'H3', len(F), top[:6],
          file=sys.stderr)
    print('H4', truth['H4'], file=sys.stderr)
    cands = []
    for n, c in IN.items():
        if '$' in n or c['kind'] != 'class' or len(c['methods']) < 20:
            continue
        u = unused(n)
        if 3 <= len(u) <= 8:
            cands.append((n, len(c['methods']), u))
    for x in sorted(cands, key=lambda x: -x[1])[:15]:
        print('H5cand', x, file=sys.stderr)
    for a in [('org.neo4j.kernel.impl.api.KernelTransactionImplementation', 'commit'),
              ('org.neo4j.kernel.impl.api.index.IndexingService', 'start'),
              ('org.neo4j.kernel.recovery.Recovery', 'performRecovery'),
              ('org.neo4j.kernel.impl.transaction.log.checkpoint.CheckPointerImpl', 'forceCheckPoint')]:
        for b in [('org.neo4j.io.pagecache.PageCache', 'flushAndForce'),
                  ('org.neo4j.io.pagecache.PageCursor', 'putLong'),
                  ('org.neo4j.internal.id.IdGenerator', 'checkpoint'),
                  ('org.neo4j.index.internal.gbptree.GBPTree', 'checkpoint')]:
            ch = bfs(a, b)
            print('H4cand', a[1], b[1], len(ch) if ch else None,
                  [c.rsplit('.', 1)[-1] + '.' + m for c, m in ch] if ch else '', file=sys.stderr)
json.dump(truth, sys.stdout, indent=1)
