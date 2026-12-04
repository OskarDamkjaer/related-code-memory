#!/usr/bin/env python3
"""Check that the hidden tests discriminate: run them on the untouched base tree and on
the real commit. A task is a valid pass/fail probe only if the real commit passes.

usage: validate.py [--tasks C1,..]   (after `run.py prepare`, before or after agent runs,
never while agents are running: it uses the baseline worktree)
"""
import argparse
import json
import os

import run as R
import score as S

HERE = os.path.dirname(os.path.realpath(__file__))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--tasks', default='')
    a = ap.parse_args()
    tasks = json.load(open(os.path.join(HERE, 'tasks.json')))['tasks']
    out_path = os.path.join(R.RESULTS, 'validation.json')
    out = json.load(open(out_path)) if os.path.exists(out_path) else {}
    for task in tasks:
        if task['type'] != 'change' or (a.tasks and task['id'] not in a.tasks.split(',')):
            continue
        if task['id'] in out:
            continue
        d = R.dirs(task, 'baseline')
        logs = os.path.join(R.RESULTS, task['id'], 'validation')
        os.makedirs(logs, exist_ok=True)

        def reset():
            R.sh(['git', '-C', d['wt'], 'reset', '-q', '--hard', task['base']])
            R.sh(['git', '-C', d['wt'], 'clean', '-fdxq'])
        reset()
        base = S.hidden_tests(task, 'baseline', [], os.path.join(logs, 'base.log'))
        reset()
        diff = R.sh(['git', '-C', d['wt'], 'diff', '--binary', task['base'], task['commit']]).stdout
        patch = os.path.join(logs, 'real.diff')
        open(patch, 'w').write(diff)
        R.sh(['git', '-C', d['wt'], 'apply', patch])
        real = S.hidden_tests(task, 'baseline', [], os.path.join(logs, 'real.log'))
        reset()
        out[task['id']] = {'base': base, 'real_commit': real}
        R.log(f'{task["id"]}: base pass={base["tests_pass"]} compiles={base["compiles"]} | '
              f'real pass={real["tests_pass"]} ({real["tests_run"]} tests)')
        json.dump(out, open(out_path, 'w'), indent=1)


if __name__ == '__main__':
    main()
