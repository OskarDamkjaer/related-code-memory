"""Rust: functions of a crate that reach a function through direct calls, from the LLVM IR and from the graph.
usage: rust_closure.py CRATE.ll CRATE REPO [TARGET_FQN [OUT]]
Without a target it lists functions whose two closures have 20 to 60 members, the most alike first."""
import sys, re, subprocess, collections, json
import os; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rust_ir as R
ll, crate, repo = sys.argv[1:4]
define = re.compile(r'^define .*?@(_R\w+)\('); callre = re.compile(r'\b(?:call|invoke) .*?@(_R\w+)\(')
calls = collections.defaultdict(set); cur = None
for line in open(ll, errors='replace'):
    if line.startswith('define'):
        m = define.match(line); cur = m.group(1) if m else None
    elif cur and ('call ' in line or 'invoke ' in line):
        m = callre.search(line)
        if m: calls[cur].add(m.group(1))
syms = sorted(set(calls) | {c for v in calls.values() for c in v})
dem = subprocess.run(['c++filt'], input='\n'.join(syms), capture_output=True, text=True).stdout.split('\n')
name = {s: R.to_fqn(x)[0] for s, x in zip(syms, dem)}
rev = collections.defaultdict(set)
for k, v in calls.items():
    for t in v: rev[t].add(k)
def ir_closure(fq):
    seen = set(); todo = [s for s in syms if name[s] == fq]
    while todo:
        for c in rev.get(todo.pop(), ()):
            if c not in seen: seen.add(c); todo.append(c)
    return {name[s] for s in seen if name[s] and name[s].startswith(crate + '.')} - {fq}
rows = R.query(repo, "MATCH (c:Method:Rust)-[:INVOKES]->(m:Method:Rust) WHERE c.fqn STARTS WITH '%s.' RETURN c.fqn AS c, m.fqn AS m, c.path AS p" % crate)
grev = collections.defaultdict(set); test = set()
for r in rows: grev[r['m']].add(r['c'])
def g_closure(fq):
    seen = set(); todo = [fq]
    while todo:
        for c in grev.get(todo.pop(), ()):
            if c not in seen: seen.add(c); todo.append(c)
    return seen - {fq}
defined = {name[s] for s in calls if name[s] and name[s].startswith(crate + '.')}
if len(sys.argv) > 4:
    fq = sys.argv[4]; a, b = ir_closure(fq), g_closure(fq) & defined
    print('IR', len(a), 'graph', len(b)); print('IR only', sorted(a - b)); print('graph only', sorted(b - a))
    open(sys.argv[5], 'w').write('\n'.join(sorted(a)) + '\n') if len(sys.argv) > 5 else None
    sys.exit()
out = []
LO, HI = int(os.environ.get("LO", 20)), int(os.environ.get("HI", 60))
for fq in sorted(defined):
    a = ir_closure(fq)
    if LO <= len(a) <= HI:
        b = g_closure(fq) & defined
        out.append((len(a ^ b), len(a), len(b), fq))
for x in sorted(out)[:40]: print(*x)
