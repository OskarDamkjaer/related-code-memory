"""Static call closure from javap: methods that directly or transitively call TARGET.
usage: java_closure.py JAR Owner.name [--list-targets]
Calls are followed to the declaring class of the named method (no dispatch to overrides).
Lambda bodies count as the method they are written in; anonymous-class methods as their own."""
import sys, re, collections
import os; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bytecode as B
classes = B.javap_jar(sys.argv[1])
supers = {n: [s for s in c['supers'] if s in classes] for n, c in classes.items()}
def declaring(cls, name):
    seen, todo = set(), [cls]
    while todo:
        c = todo.pop(0)
        if c in seen or c not in classes: continue
        seen.add(c)
        if name in classes[c]['methods']: return c
        todo += supers[c]
    return cls
def norm(name):
    m = re.match(r'lambda\$(.+)\$\d+$', name)
    return m.group(1) if m else name
rev = collections.defaultdict(set)
for cn, c in classes.items():
    for name, ms in c['methods'].items():
        for m in ms:
            for ref in m['calls']:
                ref = ref.split(':')[0]
                if '.' in ref: o, n = ref.rsplit('.', 1); o = o.replace('/', '.').strip('"')
                else: o, n = cn, ref
                n = n.strip('"')
                o = declaring(o, n)
                rev[(o, n)].add((cn, norm(name)))
if '--count' in sys.argv:
    for k, v in sorted(rev.items(), key=lambda x: -len(x[1])):
        if not k[0].startswith('org.apache'): print(len(v), k)
    sys.exit()
o, n = sys.argv[2].rsplit('.', 1)
seen, todo = set(), [(o, n)]
while todo:
    x = todo.pop()
    for c in rev.get(x, ()):
        if c not in seen: seen.add(c); todo.append(c)
for c in sorted(seen): print(c[0] + '.' + c[1])
