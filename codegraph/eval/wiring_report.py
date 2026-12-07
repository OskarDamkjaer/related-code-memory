"""What the class files of a built checkout say about dependency injection and
reflection: counts and samples, without building a graph.

    python3 codegraph/eval/wiring_report.py <repo> [--cache DIR] [--samples N]
"""
import argparse
import os
import sys
import time
from collections import Counter

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import cg_bytecode as bc
import cg_wiring as wr


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('repo')
    ap.add_argument('--cache')
    ap.add_argument('--samples', type=int, default=5)
    a = ap.parse_args()
    paths = bc.discover(a.repo)
    t = time.time()
    classes = bc.read(paths, a.cache)
    print(f'{len(classes)} classes from {len(paths)} class directories, read in {time.time()-t:.0f}s')
    is_test = lambda n: (classes[n].get('dir') or '').endswith('test-classes') or \
        os.sep + 'test' in (classes[n].get('dir') or '')
    t = time.time()
    F = wr.resolve_reflection(classes, wr.analyse(classes, wr.services_in(paths)))
    print(f'analysed in {time.time()-t:.1f}s')

    print('\n== reflection: JDK API call sites, and how many pass constants')
    apis = sorted({k.replace(' constant', '') for k in F.reflection_sites})
    for api in apis:
        print(f'  {api:45} {F.reflection_sites[api]:6} sites, {F.reflection_sites[api + " constant"]:6} constant')
    for kind in ('jdk', 'class and name', 'class name', 'annotation'):
        rs = [r for r in F.reflects if (r['kind'] == kind) or (kind == 'jdk' and r['kind'] not in ('class and name', 'class name', 'annotation'))]
        c = Counter((r['target'], 'test' if is_test(r['cls']) else 'main') for r in rs)
        print(f'  {kind}: {len(rs)} facts', dict(c))
        seen = 0
        for r in rs:
            if r['target'] == 'project' and seen < a.samples:
                seen += 1
                print(f"      {r['cls']}.{r['method'] or r['holder'][-1]}:{r['line']} {r.get('through') or r['kind']} -> {r['tcls']}"
                      + (f".{r['member']}" if r['member'] else ''))

    print('\n== injection points, by how they ask and how many providers fit')
    def bucket(i):
        n = len(i['providers'])
        return 'one' if n == 1 else 'several' if n > 1 else 'none'
    rows = Counter()
    for i in F.injects:
        rows[(i['via'], i['kind'], 'all' if i['how'] == 'all' else 'single',
              'test' if is_test(i['cls']) else 'main', i['where'], bucket(i))] += 1
    agg = Counter()
    for (via, kind, how, tm, where, b), n in rows.items():
        agg[(via, kind, how, tm)] += n
    for key in sorted(agg, key=lambda k: -agg[k]):
        parts = {(w, b): rows[key + (w, b)] for w in ('project', 'library') for b in ('one', 'several', 'none')}
        print(f'  {" ".join(key):55} {agg[key]:5}  project type: one {parts[("project","one")]}, '
              f'several {parts[("project","several")]}, none {parts[("project","none")]}; '
              f'library type: one {parts[("library","one")]}, several {parts[("library","several")]}, '
              f'none {parts[("library","none")]}')
    print('\n== providers by kind', dict(F.stats))
    for via, n in Counter(p['via'] for p in F.providers).most_common():
        print(f'  {via:25} {n}')
    for via, n in Counter(p['via'] for ps in F.bindings.values() for p in ps).most_common():
        print(f'  binding {via:17} {n}')
    for b in ('one', 'several', 'none'):
        print(f'\n-- samples: {b}')
        seen = Counter()
        for i in F.injects:
            if bucket(i) == b and seen[i['via']] < a.samples:
                seen[i['via']] += 1
                ps = ', '.join(f"{p['target'][1]}{'.' + p['target'][2] if p['target'][2] else ''} ({p['via']})"
                               for p in i['providers'][:4])
                print(f"   {i['cls']}.{i['member']} {i['via']} {i['type']} [{i['where']}] -> {ps}")
    print('\n-- requested types without a provider, most asked for')
    for t, n in Counter((i['type'] or f'"{i["qual"]}"', i['via']) for i in F.injects if not i['providers']).most_common(a.samples * 4):
        print(f'   {n:5} {t[1]:22} {t[0]}')


if __name__ == '__main__':
    main()
