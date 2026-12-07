"""Would grep find it? For every REFLECTS and WIRED_TO edge of an indexed repository:
whether the file of the using side contains the simple name of the target, and in how
many source files that name occurs.

    python3 codegraph/eval/wiring_vs_grep.py <repo>
"""
import json, os, re, subprocess, sys, statistics
from collections import defaultdict
repo = sys.argv[1]
CG = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'codegraph')
p = subprocess.Popen(['python3', CG, 'mcp', repo], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
def call(i, method, params):
    p.stdin.write(json.dumps({'jsonrpc': '2.0', 'id': i, 'method': method, 'params': params}) + '\n'); p.stdin.flush()
    return json.loads(p.stdout.readline())
call(1, 'initialize', {'protocolVersion': '2024-11-05', 'capabilities': {}, 'clientInfo': {'name': 't', 'version': '0'}})
r = call(2, 'tools/call', {'name': 'cypher', 'arguments': {'max_rows': 100000, 'query': '''MATCH (c)-[r:REFLECTS|WIRED_TO]->(x) WHERE c.path IS NOT NULL AND NOT c:File
RETURN type(r) AS rel, CASE WHEN type(r) = 'WIRED_TO' THEN '' ELSE CASE WHEN r.kind IN ['annotation','class and name','class name','some member','members','handed to reflective code'] THEN r.kind ELSE 'jdk' END END AS kind,
 coalesce(r.certainty, CASE WHEN type(r)='REFLECTS' THEN 'named' WHEN r.candidates = 1 THEN 'wired' ELSE 'candidate' END) AS cert, c.path AS path, x.name AS name, coalesce(x.path,'') AS tpath'''}})
rows = [l.split(' | ') for l in r['result']['content'][0]['text'].split('\n')[1:] if l.count(' | ') == 5]
p.stdin.close()
print(len(rows), 'edges')
files = defaultdict(set); text = {}
for d, _, fs in os.walk(repo):
    if '/target' in d or '/.git' in d or '/.codegraph' in d: continue
    for f in fs:
        if f.endswith(('.java', '.scala', '.kt')):
            path = os.path.relpath(os.path.join(d, f), repo)
            try: t = open(os.path.join(d, f), encoding='utf-8', errors='replace').read()
            except OSError: continue
            for w in set(re.findall(r'[A-Za-z_$][\w$]*', t)): files[w].add(path)
T = defaultdict(lambda: [0, 0, [], 0])
for rel, kind, cert, path, name, tpath in rows:
    name = name.split('(')[0].split('.')[-1]
    k = (rel, kind, cert); t = T[k]; t[0] += 1
    hit = files.get(name, ())
    if path == tpath: t[3] += 1
    if path in hit: t[1] += 1
    t[2].append(len(hit))
print('rel | kind | certainty | edges | same file | name is in the using file | files with the name: median, p90')
for k, (n, found, hs, same) in sorted(T.items()):
    hs.sort()
    print(' | '.join(k), '|', n, '|', same, '|', f'{found} ({100*found//n}%)', '|', hs[len(hs)//2], hs[int(len(hs)*.9)])
