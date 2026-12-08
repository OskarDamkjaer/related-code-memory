"""Java, from javap: classes that declare METHOD under ROOT, and methods that call it on a receiver whose static type is ROOT or a subtype (mode sub) or exactly ROOT (mode exact).
usage: java_sites.py JAR ROOT_CLASS METHOD sub|exact"""
import sys, re, collections
import os; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bytecode as B
classes = B.javap_jar(sys.argv[1])
supers = {n: [s for s in c['supers']] for n, c in classes.items()}
def anc(c):
    seen, todo = {c}, [c]
    while todo:
        for s in supers.get(todo.pop(), ()):
            if s not in seen: seen.add(s); todo.append(s)
    return seen
root, name, mode = sys.argv[2], sys.argv[3], sys.argv[4]   # mode: sub (owner is root or subtype) | exact
impls = sorted(c for c in classes if root in anc(c) and name in classes[c]['methods'])
print('IMPLS', len(impls)); [print('  ', i) for i in impls]
out = set()
for cn, c in classes.items():
    for mn, ms in c['methods'].items():
        for m in ms:
            for ref in m['calls']:
                ref = ref.split(':')[0]
                if '.' in ref: o, n = ref.rsplit('.', 1); o = o.replace('/', '.').strip('"')
                else: o, n = cn, ref
                if n.strip('"') != name: continue
                ok = (o == root) if mode == 'exact' else (root in anc(o))
                if ok:
                    mm = re.match(r'lambda\$(.+)\$\d+$', mn)
                    out.add((cn + '.' + (mm.group(1) if mm else mn), o))
print('CALLERS', len({x[0] for x in out}))
for x in sorted(out): print('  ', x[0], ' on ', x[1].rsplit('.',1)[-1])
