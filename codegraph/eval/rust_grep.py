#!/usr/bin/env python3
"""Rust: the graph's call sites compared with grep, for names grep can be trusted on.

    python3 rust_grep.py REPO [--sample N] [--seed S] [--show K]

For Rust the graph is built from rust-analyzer's output, so there is no second compiler
view to compare with, as bytecode is for JVM code. This check takes the functions and
methods whose name is declared once in the repository and is long enough not to occur
by accident, and compares, per name:

    grep   lines with `name(`, `name::<` or `name!(`, outside comments and strings,
           the declaration itself left out
    graph  the lines of the INVOKES and REFERENCES edges into that one declaration

A grep line the graph lacks is a missed call (or code rust-analyzer did not read: a
cfg that is off, a macro body). A graph line grep lacks is a call written another way
(a method reference, a macro that pastes the name). Reads the graph through
`codegraph query --raw`.
"""
import argparse
import json
import os
import random
import re
import subprocess
import sys
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import cg_rust  # noqa: E402

CG = os.path.join(os.path.dirname(HERE), 'codegraph')


def query(repo, stmt):
    r = subprocess.run([sys.executable, CG, 'query', '--raw', '--jsonl', stmt], cwd=repo,
                       capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit('query failed: ' + (r.stderr or r.stdout)[-500:])
    return [json.loads(l) for l in r.stdout.splitlines() if l.strip().startswith('{')]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('repo')
    ap.add_argument('--sample', type=int, default=400)
    ap.add_argument('--seed', type=int, default=1)
    ap.add_argument('--show', type=int, default=15)
    a = ap.parse_args()
    repo = os.path.abspath(a.repo)
    with open(os.path.join(repo, '.codegraph', 'meta.json')) as f:
        uncovered = set(json.load(f).get('rust_uncovered_files') or [])
    rows = query(repo, "MATCH (m:Method:Rust) WHERE m.path IS NOT NULL AND NOT m:Derived "
                       "RETURN m.name AS name, m.fqn AS fqn, m.path AS path, m.startLine AS line, "
                       "'Macro' IN labels(m) AS macro")
    by_name = defaultdict(list)
    for r in rows:
        by_name[r['name']].append(r)
    names = sorted(n for n, v in by_name.items()
                   if len(v) == 1 and len(n) >= 12 and '_' in n and v[0]['path'] not in uncovered)
    random.Random(a.seed).shuffle(names)
    names = names[:a.sample]
    want = set(names)
    # every .rs file once: lines where one of the names is called
    files = subprocess.run(['git', 'ls-files', '*.rs'], cwd=repo, capture_output=True,
                           text=True).stdout.split()
    pat = re.compile(r'(?<![\w])(' + '|'.join(map(re.escape, names)) + r')\s*(?:::\s*<|!?\s*\()')
    grep = defaultdict(set)
    for f in files:
        if f in uncovered:
            continue
        try:
            with open(os.path.join(repo, f), encoding='utf-8', errors='replace') as fh:
                code = cg_rust.blank_code(fh.read())
        except OSError:
            continue
        for i, line in enumerate(code.split('\n'), 1):
            for m in pat.finditer(line):
                n = m.group(1)
                d = by_name[n][0]
                if re.search(r'\b(?:fn|macro_rules!)\s+$', line[:m.start()]):
                    continue            # the declaration (or one in another cfg branch)
                grep[n].add((f, i))
    edges = query(repo, "MATCH (c)-[r:INVOKES|REFERENCES]->(m:Method:Rust) WHERE m.name IN "
                        + json.dumps(names) + " RETURN m.name AS name, c.path AS path, "
                        "coalesce(r.lines, [r.line]) AS lines")
    graph = defaultdict(set)
    for e in edges:
        if e['name'] in want:
            for ln in e['lines'] or []:
                graph[e['name']].add((e['path'], ln))
    both = only_grep = only_graph = 0
    miss, extra = [], []
    for n in names:
        g, s = graph.get(n, set()), grep.get(n, set())
        both += len(g & s)
        only_grep += len(s - g)
        only_graph += len(g - s)
        miss += [(n,) + x for x in sorted(s - g)]
        extra += [(n,) + x for x in sorted(g - s)]
    print(json.dumps({'names': len(names), 'call_lines_in_both': both,
                      'grep_only': only_grep, 'graph_only': only_graph,
                      'graph_has_of_grep': round(both / max(1, both + only_grep), 4),
                      'grep_has_of_graph': round(both / max(1, both + only_graph), 4)}, indent=1))
    for title, lst in (('grep only (the graph misses these lines)', miss),
                       ('graph only (grep misses these lines)', extra)):
        print('\n' + title + ':')
        for n, f, i in lst[:a.show]:
            try:
                with open(os.path.join(repo, f), errors='replace') as fh:
                    text = fh.read().split('\n')[i - 1].strip()[:110]
            except (OSError, IndexError):
                text = ''
            print(f'  {n}  {f}:{i}  {text}')


if __name__ == '__main__':
    main()
