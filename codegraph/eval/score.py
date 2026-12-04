#!/usr/bin/env python3
"""Score evaluation runs and write the report table.

usage: score.py [--tests] [--judge] [--tasks C1,..]
  --tests  for change tasks: put the real commit's test files on top of the agent's
           tree and run them with Maven (slow; run only when no agent is running)
  --judge  for the rubric question: grade with a headless model call
"""
import argparse
import json
import os
import re
import subprocess
import sys

import run as R

HERE = os.path.dirname(os.path.realpath(__file__))
JAVAP = os.environ.get('JAVAP') or os.path.join(R.WORK, 'bytecode', 'C5', 'javap.json')
JAVAP_REPO = os.environ.get('JAVAP_REPO') or os.path.join(R.WORK, 'bytecode', 'C5', 'neo4j')


def parse_answer_json(answer):
    if 'ANSWER_JSON' not in answer:
        return None
    tail = answer.split('ANSWER_JSON')[-1]
    m = re.search(r'\[.*\]', tail, re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except ValueError:
        return None


def prf(got, truth):
    got, truth = set(got), set(truth)
    tp = len(got & truth)
    p = tp / len(got) if got else 0.0
    r = tp / len(truth) if truth else 0.0
    f = 2 * p * r / (p + r) if p + r else 0.0
    return round(p, 3), round(r, 3), round(f, 3)


def norm_path(p):
    return p.strip().lstrip('./')


def score_question(task, res, truth, judge):
    out = {}
    ans = res.get('answer') or ''
    kind = task['answer']
    if kind in ('file_list', 'fqn_list', 'name_list'):
        got = parse_answer_json(ans)
        if got is None:
            return {'score': 0.0, 'note': 'no ANSWER_JSON'}
        got = [norm_path(x) if kind == 'file_list' else x.strip() for x in got
               if isinstance(x, str)]
        want = truth[task['id']]
        if task.get('batch') == 3:
            # several top-level types can share a file: compare the files they are in
            files = truth['files']
            want = sorted({files[x] for x in want})
            got = sorted({files.get(x.rstrip('$'), x) for x in got})
        p, r, f = prf(got, want)
        out = {'precision': p, 'recall': r, 'score': f, 'answered': len(got),
               'truth': len(want)}
    elif kind == 'authors':
        got = parse_answer_json(ans) or []
        best = 0.0
        exact = False
        for variant in ('by_name', 'by_email'):
            top = truth[task['id']][variant][:3]
            names = [t['author'].lower() for t in top]
            gn = [str(g.get('author', '')).lower() for g in got[:3] if isinstance(g, dict)]
            hit = sum(1 for n in names if any(n in x or x in n for x in gn if x))
            ex = hit == 3 and all(
                any(abs(int(g.get('commits', -99)) - t['commits']) <= max(1, t['commits'] // 20)
                    for g in got[:3] if isinstance(g, dict)) for t in top)
            if hit / 3 > best or (ex and not exact):
                best, exact = max(best, hit / 3), exact or ex
        out = {'score': round(0.5 * best + (0.5 if exact else 0.0), 3),
               'names_right': round(best, 2), 'counts_right': exact}
    elif kind == 'top_files':
        got = [norm_path(x) for x in (parse_answer_json(ans) or []) if isinstance(x, str)][:5]
        hit, reading = 0, ''
        for variant in ('top', 'top_path_limited_existing_files'):   # two defensible readings
            top = truth[task['id']][variant]
            cut = top[4]['commits']                  # ties with rank 5 are acceptable
            ok = {t['file'] for t in top if t['commits'] >= cut}
            if len(set(got) & ok) > hit:
                hit, reading = len(set(got) & ok), variant
        out = {'score': round(min(hit, 5) / 5, 3), 'right': hit, 'answered': len(got),
               'reading': reading}
    elif kind == 'chain3':
        got = parse_answer_json(ans)
        if not got:
            return {'score': 0.0, 'note': 'no ANSWER_JSON'}
        r = subprocess.run([sys.executable, os.path.join(HERE, 'truth3.py'), JAVAP,
                            '--check-chain', json.dumps(got)], capture_output=True, text=True)
        try:
            chk = json.loads(r.stdout)
        except ValueError:
            chk = {'valid': False, 'problem': 'checker failed'}
        out = {'score': 1.0 if chk['valid'] else 0.0, 'hops': chk.get('hops'),
               'note': chk.get('problem', '')}
    elif kind == 'chain':
        got = parse_answer_json(ans)
        if not got:
            return {'score': 0.0, 'note': 'no ANSWER_JSON'}
        r = subprocess.run([sys.executable, os.path.join(HERE, 'truth2.py'), JAVAP, JAVAP_REPO,
                            '--check-chain', json.dumps(got)], capture_output=True, text=True)
        try:
            chk = json.loads(r.stdout)
        except ValueError:
            chk = {'valid': False, 'problem': 'checker failed'}
        out = {'score': 1.0 if chk['valid'] else 0.0, 'hops': chk.get('hops'),
               'note': chk.get('problem', '')}
    elif kind == 'rubric':
        out = {'score': None}
        cache = os.path.join(R.RESULTS, task['id'], res['setup'], 'judge.json')
        if os.path.exists(cache):
            out = json.load(open(cache))
        elif judge:
            rubric = open(os.path.join(HERE, 'truth', 'Q5_rubric.md')).read()
            prompt = ('Grade this answer against the reference. Apply the scoring keypoints '
                      'literally (1 point each, deduct 1 per clearly wrong claim, minimum 0).\n\n'
                      f'REFERENCE AND KEYPOINTS:\n{rubric}\n\nANSWER TO GRADE:\n{ans}\n\n'
                      'Reply with only a JSON object: {"points": <int>, "max": 12, '
                      '"missing": [...], "wrong": [...]}')
            r = subprocess.run(['claude', '-p', prompt, '--output-format', 'json', '--model',
                                os.environ.get('JUDGE_MODEL', 'sonnet'), '--max-turns', '1'], capture_output=True, text=True,
                               cwd='/tmp')
            try:
                txt = json.loads(r.stdout)['result']
                j = json.loads(re.search(r'\{.*\}', txt, re.S).group(0))
                out = {'score': round(j['points'] / 12, 3), 'points': j['points'],
                       'missing': j.get('missing'), 'wrong': j.get('wrong')}
                json.dump(out, open(cache, 'w'))
            except Exception as e:  # noqa: BLE001
                out = {'score': None, 'note': f'judge failed: {e}'}
    return out


def hidden_tests(task, setup, changed, log_path):
    """Put the real commit's test files on top of the tree and run them with Maven."""
    d = R.dirs(task, setup)
    wt = d['wt']
    real = task['commit_files']
    tests = task['commit_test_files']
    if tests:
        R.sh(['git', '-C', wt, 'checkout', task['commit'], '--'] + tests, check=False)
    classes = ','.join(os.path.basename(t)[:-5] for t in tests)
    mods = sorted({x.split('/src/')[0] for x in real + changed if '/src/' in x})
    cmd = ['mvn', '-B', 'verify', '-pl', ','.join(mods), f'-Dtest={classes}',
           '-Dsurefire.failIfNoSpecifiedTests=false', '-DfailIfNoTests=false',
           # integration tests too, but only the hidden ones: unrelated ITs of these modules
           # would run against stale jars of modules outside the build
           f'-Dit.test={classes}', '-Dfailsafe.failIfNoSpecifiedTests=false'] + R.MVN_SKIP
    r = subprocess.run(cmd, cwd=wt, capture_output=True, text=True, timeout=5400,
                       env=R.mvn_env(task, setup))
    log = r.stdout + r.stderr
    open(log_path, 'w').write(log[-60000:])
    # per-module summary lines only (per-class lines continue with ", Time elapsed")
    m = re.findall(r'Tests run: (\d+), Failures: \d+, Errors: \d+, Skipped: \d+\s*$', log, re.M)
    ran = sum(int(x) for x in m)
    return {'compiles': 'COMPILATION ERROR' not in log,
            'tests_pass': r.returncode == 0 and ran > 0, 'mvn_rc': r.returncode,
            'tests_run': ran, 'test_classes': classes}


def score_change(task, res, run_tests):
    d = R.dirs(task, res['setup'])
    changed = [f for f in res.get('files_changed', []) if '/target/' not in f]
    real = task['commit_files']
    real_main = [f for f in real if '/src/test/' not in f]
    got_main = [f for f in changed if '/src/test/' not in f]
    p, r, f = prf(got_main, real_main)
    out = {'files_precision': p, 'files_recall': r, 'files_f1': f,
           'files_changed': len(changed), 'real_files': len(real)}
    cache = os.path.join(d['out'], 'tests.json')
    if os.path.exists(cache):
        out.update(json.load(open(cache)))
    elif run_tests:
        t = hidden_tests(task, res['setup'], changed, os.path.join(d['out'], 'tests.log'))
        json.dump(t, open(cache, 'w'))
        out.update(t)
        tests = task['commit_test_files']
        if tests:   # restore the agent's own versions for later inspection
            R.sh(['git', '-C', d['wt'], 'checkout', '--'] + tests, check=False)
            R.sh(['git', '-C', d['wt'], 'apply', '--allow-empty',
                  os.path.join(d['out'], 'patch.diff')], check=False)
    ok = out.get('tests_pass')
    out['score'] = None if ok is None else (1.0 if ok else 0.0)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--tests', action='store_true')
    ap.add_argument('--judge', action='store_true')
    ap.add_argument('--tasks', default='')
    a = ap.parse_args()
    tasks = json.load(open(os.path.join(HERE, 'tasks.json')))['tasks']
    truth = json.load(open(os.path.join(HERE, 'truth', 'truth.json')))
    t2 = json.load(open(os.path.join(HERE, 'truth', 'truth2.json')))
    truth.update({k: v for k, v in t2.items() if k.startswith('H')})
    truth['H5'] = t2['H5']['unused']
    truth.update(json.load(open(os.path.join(HERE, 'truth', 'truth3.json'))))
    rows = []
    for task in tasks:
        if a.tasks and task['id'] not in a.tasks.split(','):
            continue
        for setup in R.ALL_SETUPS:
            rp = os.path.join(R.RESULTS, task['id'], setup, 'result.json')
            if not os.path.exists(rp):
                continue
            res = json.load(open(rp))
            sc = score_question(task, res, truth, a.judge) if task['type'] == 'question' \
                else score_change(task, res, a.tests)
            row = {k: res.get(k) for k in ('task', 'setup', 'turns', 'tool_calls_total',
                                           'tool_calls', 'wall_s', 'cost_usd', 'input_tokens',
                                           'output_tokens', 'cache_read_tokens',
                                           'cache_creation_tokens', 'terminal')}
            row['kind'] = task['kind']
            row['type'] = task['type']
            row.update(sc)
            rows.append(row)
    json.dump(rows, open(os.path.join(R.RESULTS, 'scores.json'), 'w'), indent=1)
    hdr = ['task', 'setup', 'score', 'detail', 'turns', 'tools', 'graph calls', 'tokens(k)',
           'cost $', 'wall s']
    print('| ' + ' | '.join(hdr) + ' |')
    print('|' + '---|' * len(hdr))
    for r in rows:
        tc = r.get('tool_calls') or {}
        graph = sum(v for k, v in tc.items() if k.startswith('mcp__'))
        tok = sum(r.get(k) or 0 for k in ('input_tokens', 'output_tokens', 'cache_read_tokens',
                                          'cache_creation_tokens')) / 1000
        if r['type'] == 'change':
            det = (f"files P/R {r['files_precision']}/{r['files_recall']}"
                   + (f", compiles={r.get('compiles')}, hidden tests "
                      f"{'pass' if r.get('tests_pass') else 'FAIL'} ({r.get('tests_run')} run)"
                      if 'tests_pass' in r else ''))
        elif 'precision' in r:
            det = f"P {r['precision']} R {r['recall']} ({r['answered']}/{r['truth']})"
        elif 'names_right' in r:
            det = f"names {r['names_right']}, counts {'ok' if r['counts_right'] else 'off'}"
        elif 'right' in r:
            det = f"{r['right']}/5 of the top 5"
        elif 'hops' in r:
            det = f"{r['hops']} hops, " + ('valid' if r['score'] else f"invalid: {r.get('note')}")
        else:
            det = f"{r.get('points', '?')}/12" if r.get('score') is not None else (r.get('note') or '')
        print(f"| {r['task']} | {r['setup']} | {r.get('score')} | {det} | {r['turns']} | "
              f"{r['tool_calls_total']} | {graph} | {tok:.0f} | "
              f"{(r['cost_usd'] or 0):.2f} | {r['wall_s']:.0f} |")


if __name__ == '__main__':
    main()
