#!/usr/bin/env python3
"""Reproduce the Relate open time on a synthetic graph. Needs only `relate` on PATH.

  python3 relate_open_repro.py [--nodes 360000] [--rels 3000000] [--dir DIR] [--phases]

Writes CSV, runs `relate import`, creates range and full-text indexes, then times
`relate -d STORE --read-only 'RETURN 1'` with and without the indexes and with
RELATE_LOAD_THREADS 1 and 8. --phases samples the stacks of one open with gdb and
prints where the main thread is (needs gdb and ptrace permission).

The default size is that of the code graph of neo4j/neo4j (docs/FINDINGS.md,
"Where the open time goes").
"""
import argparse, csv, os, random, shutil, subprocess, sys, tempfile, time

ENV = dict(os.environ, RELATE_TELEMETRY='0')
INDEXES = ['CREATE INDEX n_name FOR (n:Item) ON (n.name)',
           'CREATE INDEX n_fqn FOR (n:Item) ON (n.fqn)',
           'CREATE INDEX n_path FOR (n:Item) ON (n.path)',
           'CREATE INDEX n_sig FOR (n:Item) ON (n.sig)',
           'CREATE FULLTEXT INDEX n_text FOR (n:Item) ON EACH [n.name, n.fqn, n.doc]']
PHASES = [('load_nodes', '1 load nodes'), ('load_rels', '2 load relationships'),
          ('structure_bytes', '3b memory accounting (structure_bytes)'),
          ('rebuild_adj', '3a rebuild adjacency'), ('finish_restore', '3c finish_restore, other'),
          ('rebuild_indexes', '4 rebuild indexes')]


def generate(d, n_nodes, n_rels):
    rnd = random.Random(1)
    words = ['%s%d' % (w, i) for i in range(400)
             for w in ('store', 'page', 'cursor', 'index', 'kernel', 'tx', 'log', 'record')]
    with open(os.path.join(d, 'nodes.csv'), 'w', newline='') as f:
        w = csv.writer(f)
        w.writerow([':ID', 'name', 'fqn', 'path', 'sig', 'doc', 'startLine:int', 'endLine:int',
                    'isTest:boolean'])
        for i in range(n_nodes):
            a, b, c = rnd.choice(words), rnd.choice(words), rnd.choice(words)
            line = rnd.randrange(1, 3000)
            w.writerow(['n%d' % i, c, 'org.example.%s.%s.%s' % (a, b, c),
                        'module/src/main/java/org/example/%s/%s.java' % (a, b),
                        '%s(%s, int)' % (c, b), 'Returns the %s of the %s.' % (a, b) if i % 4 == 0 else '',
                        line, line + rnd.randrange(1, 80), 'true' if i % 5 == 0 else 'false'])
    half = n_rels // 2
    with open(os.path.join(d, 'calls.csv'), 'w', newline='') as f:
        w = csv.writer(f)
        w.writerow([':START_ID', ':END_ID', 'line:int', 'strategy'])
        for _ in range(half):
            w.writerow(['n%d' % rnd.randrange(n_nodes), 'n%d' % rnd.randrange(n_nodes),
                        rnd.randrange(1, 3000), 'type_dispatch'])
    with open(os.path.join(d, 'touched.csv'), 'w', newline='') as f:
        w = csv.writer(f)
        w.writerow([':START_ID', ':END_ID'])
        for _ in range(n_rels - half):
            w.writerow(['n%d' % rnd.randrange(n_nodes), 'n%d' % rnd.randrange(n_nodes)])


def run(args, env=ENV):
    r = subprocess.run(args, env=env, capture_output=True, text=True)
    if r.returncode:
        sys.exit('failed: %s\n%s' % (' '.join(args[:4]), (r.stdout + r.stderr)[-2000:]))
    return r.stdout


def open_s(store, env=ENV, times=3):
    best = None
    for _ in range(times):
        t = time.time()
        run(['relate', '-d', store, '--read-only', 'RETURN 1'], env)
        best = min(best or 1e9, time.time() - t)
    return best


def phases(store):
    """Sample one open with gdb: which load phase the main thread is in."""
    p = subprocess.Popen(['relate', '-d', store, '--read-only', 'RETURN 1'], env=ENV,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    count, n = {}, 0
    while p.poll() is None:
        out = subprocess.run(['gdb', '-p', str(p.pid), '-batch', '-ex', 'thread 1', '-ex', 'bt 40'],
                             capture_output=True, text=True).stdout
        frames = [l for l in out.splitlines() if l.startswith('#')]
        if not frames:
            continue
        text, n = '\n'.join(frames), n + 1
        label = next((lab for key, lab in PHASES if key in text), 'other')
        count[label] = count.get(label, 0) + 1
        time.sleep(0.05)
    p.wait()
    for label in sorted(count):
        print('  %-42s %3d%% of %d samples' % (label, round(100 * count[label] / n), n))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--nodes', type=int, default=360000)
    ap.add_argument('--rels', type=int, default=3000000)
    ap.add_argument('--dir', default=None, help='working directory (default: a temporary one)')
    ap.add_argument('--phases', action='store_true', help='sample one open with gdb')
    a = ap.parse_args()
    d = a.dir or tempfile.mkdtemp(prefix='relate-open-')
    os.makedirs(d, exist_ok=True)
    store, bare = os.path.join(d, 'store'), os.path.join(d, 'store-noindex')
    for s in (store, bare):
        shutil.rmtree(s, ignore_errors=True)
    print(run(['relate', '--version']).splitlines()[0], '| cores:', os.cpu_count())
    t = time.time()
    generate(d, a.nodes, a.rels)
    print('generated %d nodes, %d relationships in %.0f s' % (a.nodes, a.rels, time.time() - t))
    t = time.time()
    run(['relate', 'import', '--database', bare, '--json', '--nodes', 'Item=' + os.path.join(d, 'nodes.csv'),
         '--relationships', 'CALLS=' + os.path.join(d, 'calls.csv'),
         '--relationships', 'TOUCHED=' + os.path.join(d, 'touched.csv')])
    print('relate import: %.1f s' % (time.time() - t))
    shutil.copytree(bare, store)
    t = time.time()
    run(['relate', '-d', store, '; '.join(INDEXES)])
    print('create %d indexes (includes one writable open): %.1f s' % (len(INDEXES), time.time() - t))
    size = sum(os.path.getsize(os.path.join(r, f)) for r, _, fs in os.walk(store) for f in fs)
    print('store on disk: %d MB' % (size >> 20))
    print('open, read-only, RETURN 1 (best of 3):')
    print('  with indexes                 %.2f s' % open_s(store))
    print('  without indexes              %.2f s' % open_s(bare))
    for n in (1, 8):
        print('  with indexes, LOAD_THREADS=%d %.2f s' % (n, open_s(store, dict(ENV, RELATE_LOAD_THREADS=str(n)), 2)))
    if a.phases:
        print('main thread by phase, one open with indexes:')
        phases(store)
    if not a.dir:
        shutil.rmtree(d, ignore_errors=True)


if __name__ == '__main__':
    main()
