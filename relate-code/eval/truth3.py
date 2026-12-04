#!/usr/bin/env python3
"""Ground truth for the third question batch (B1..B5): questions where the receiver type,
the overload or the JDK decides the answer. From bytecode only (javap), never from a graph.

usage: truth3.py JAVAP_JSON > truth/truth3.json
       truth3.py JAVAP_JSON --check-chain '["a.B.m", ...]'      (B5)
Answers to B1..B4 are top-level types: the class, interface, object or trait a source
file declares at top level, so that lambdas, anonymous and nested classes need no rule.
"""
import collections
import json
import sys

C = json.load(open(sys.argv[1]))
supers = {n: [s for s in c['supers'] if s in C] for n, c in C.items()}
subs = collections.defaultdict(set)
for n, ss in supers.items():
    for s in ss:
        subs[s].add(n)


def family(n):
    out, todo = {n}, [n]
    while todo:
        for s in subs[todo.pop()]:
            if s not in out:
                out.add(s)
                todo.append(s)
    return out


def top(n):
    return n.split('$')[0]


def ref(r, this):
    head, _, desc = r.partition(':')
    head = head.replace('"', '')
    if '.' in head:
        oc, _, rn = head.rpartition('.')
        return oc.replace('/', '.'), rn, desc
    return this, head, desc


def callers(owner_ok, name, desc_ok=lambda d: True, src_ok=lambda c: True):
    out = set()
    for n, c in C.items():
        if not src_ok(c):
            continue
        for ms in c['methods'].values():
            for m in ms:
                for r in m['calls']:
                    oc, rn, d = ref(r, n)
                    if rn == name and owner_ok(oc) and desc_ok(d):
                        out.add(top(n))
    return sorted(out)


def java(c):
    return c['src'].endswith('.java')


def scala(c):
    return c['src'].endswith('.scala')


A5 = ('org.neo4j.kernel.impl.transaction.log.checkpoint.CheckPointerImpl', 'forceCheckPoint')
B5 = ('java.nio.channels.FileChannel', 'force')


def to_pair(s):
    s = s.strip().split('(')[0]
    cls, _, m = s.rpartition('.')
    parts = cls.split('.')
    for k in range(len(parts), 0, -1):              # Outer.Inner -> Outer$Inner
        name = '.'.join(parts[:k]) + ''.join('$' + p for p in parts[k:])
        if name in C:
            return name, m
    if cls.startswith(('java.', 'javax.', 'jdk.')):  # a JDK method as a step or the end
        return cls, m
    return None


def all_supers(n):
    """Supertypes of a repository class, library and JDK ones included (by name)."""
    out, todo = set(), [n]
    while todo:
        x = todo.pop()
        for sp in (C[x]['supers'] if x in C else ()):
            if sp not in out:
                out.add(sp)
                todo.append(sp)
    return out


def body_calls(cls, meth):
    """(owner, name) of every call in the method, its lambdas and its anonymous classes."""
    out = set()
    simple = cls.rsplit('.', 1)[-1].split('$')[-1]
    names = {meth, '<init>'} if meth == simple else {meth}
    for n, c in C.items():
        if n != cls and not (n.startswith(cls + '$') and n[len(cls) + 1:][:1].isdigit()):
            continue
        for name, ms in c['methods'].items():
            mine = name in names or (name.startswith('lambda$') and name.split('$')[1] in names)
            if n != cls or mine:
                for m in ms:
                    for r in m['calls']:
                        oc, rn, _ = ref(r, n)
                        out.add((oc, rn))
    return out


def related(a, b):
    return a == b or a in family(b) or b in family(a)


def hop_ok(p, q):
    if p[0] not in C:
        # from a JDK interface method into a repository method that implements it
        return q[0] in C and p[1] == q[1] and p[0] in all_supers(q[0])
    calls = body_calls(*p)
    if any(rn == q[1] and (oc == q[0] or (oc in C and q[0] in C and related(oc, q[0])))
           for oc, rn in calls):
        return True
    # continuing in an override of the called method: p declares/inherits q's name upward
    return p[1] == q[1] and p[0] in C and q[0] in C and related(p[0], q[0])


if '--check-chain' in sys.argv:
    got = json.loads(sys.argv[sys.argv.index('--check-chain') + 1])
    pairs = [to_pair(x) if isinstance(x, str) else None for x in got]
    res = {'valid': False, 'hops': max(0, len(pairs) - 1)}
    if len(pairs) < 2 or None in pairs:
        res['problem'] = 'unknown method: ' + str(got[pairs.index(None)] if None in pairs else got)
    elif pairs[0] != A5:
        res['problem'] = 'does not start at ' + '.'.join(A5)
    elif pairs[-1] != B5:
        res['problem'] = 'does not end at ' + '.'.join(B5)
    else:
        bad = [(got[i], got[i + 1]) for i in range(len(pairs) - 1)
               if not hop_ok(pairs[i], pairs[i + 1])]
        res['valid'] = not bad
        if bad:
            res['problem'] = 'no such call: ' + ' -> '.join(bad[0])
            res['bad_hops'] = len(bad)
    print(json.dumps(res))
    sys.exit(0)

truth = {}
PC = family('org.neo4j.io.pagecache.PageCursor')
truth['B1'] = callers(lambda oc: oc in PC, 'next', lambda d: d == '()Z', java)
VN = family('org.neo4j.values.virtual.VirtualNodeValue')
truth['B2'] = callers(lambda oc: oc in VN, 'id', lambda d: d.startswith('()'), scala)
MV = family('org.neo4j.values.virtual.MapValue')
truth['B3'] = callers(lambda oc: oc in MV, 'get',
                      lambda d: d.startswith('(Ljava/lang/String;)'), scala)
PCA = family('org.neo4j.io.pagecache.PageCache')
truth['B4'] = callers(lambda oc: oc in PCA, 'map', lambda d: d.startswith(
    '(Ljava/nio/file/Path;Ljava/lang/String;Lorg/eclipse/collections/api/set/ImmutableSet;)'))
truth['B5'] = {'from': '.'.join(A5), 'to': '.'.join(B5)}


def source_file(n):
    return n.rsplit('.', 1)[0].replace('.', '/') + '/' + C[n]['src']


# a source file can declare several top-level types; answers are compared per file
truth['files'] = {top(n): source_file(n) for n, c in C.items() if c.get('src')}
json.dump(truth, sys.stdout, indent=1)
