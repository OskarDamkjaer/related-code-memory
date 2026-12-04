#!/usr/bin/env python3
"""What the agents actually did with the graph tools: calls per tool, errors, and the
Cypher they wrote. usage: usage.py [--queries]"""
import collections
import glob
import json
import os
import sys

import run as R

per = collections.defaultdict(collections.Counter)
errs = collections.defaultdict(collections.Counter)
queries = []
for tp in sorted(glob.glob(os.path.join(R.RESULTS, '*', '*', 'transcript.jsonl'))):
    task, setup = tp.split(os.sep)[-3:-1]
    if setup not in R.ALL_SETUPS:
        continue
    ids = {}
    for line in open(tp):
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        for c in (ev.get('message') or {}).get('content') or []:
            if not isinstance(c, dict):
                continue
            if c.get('type') == 'tool_use':
                name = c['name'].split('__')[-1] if c['name'].startswith('mcp__') else c['name']
                kind = 'graph' if c['name'].startswith('mcp__') else 'builtin'
                per[setup][(kind, name)] += 1
                ids[c['id']] = (kind, name)
                if kind == 'graph' and 'query' in c.get('input', {}):
                    queries.append((task, setup, name, c['input']['query']))
            elif c.get('type') == 'tool_result' and c.get('tool_use_id') in ids:
                txt = c.get('content')
                txt = txt if isinstance(txt, str) else json.dumps(txt)
                if c.get('is_error') or txt.lstrip('[{"tex: ').startswith('Error'):
                    errs[setup][ids[c['tool_use_id']]] += 1
for setup in R.ALL_SETUPS:
    print(f'## {setup}')
    for (kind, name), n in sorted(per[setup].items(), key=lambda kv: (kv[0][0], -kv[1])):
        e = errs[setup].get((kind, name), 0)
        print(f'  {kind:8} {name:28} {n:4}' + (f'  ({e} errors)' if e else ''))
if '--queries' in sys.argv:
    for task, setup, name, q in queries:
        print(f'--- {task}/{setup}/{name}\n{q}')
