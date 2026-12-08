#!/usr/bin/env python3
"""Does an agent ask the graph more readily from the shell than through MCP?

Signature changes on apache/commons-cli (built, indexed), one headless agent per run.
Arms:

  baseline    built-in tools, no graph
  mcp-line    codegraph MCP server, and one line: "Prefer using codegraph over grep ..."
  cli-line    `codegraph` on PATH, no MCP server, and the same line naming the command
  mcp-block   MCP server, and the "Code graph" section `codegraph install` writes
  cli-block   `codegraph` on PATH, and the section `codegraph install --cli` writes
  mcp-when    MCP server, and one sentence: before changing a signature, call `usages`
  cli-when    `codegraph` on PATH, and that sentence with `codegraph usages Type.member`
  cli-grep    cli-when with the answer's source lines shaped like `grep -n` output

The instruction goes in with --append-system-prompt (a nested `claude -p` does not load
the checkout's CLAUDE.md, FINDINGS "Trial: prefer codegraph").

  cli_trial.py REPO OUT [--runs N] [--arms a,b] [--tasks t,u] [--model sonnet]

REPO is a built checkout; each arm works in its own copy under OUT/work, so arms run
in parallel. Scored by `mvn -o -q -DskipTests test-compile` after the run.
"""
import argparse
import concurrent.futures
import gzip
import importlib.machinery
import importlib.util
import json
import os
import re
import shutil
import subprocess
import time

HERE = os.path.dirname(os.path.abspath(__file__))
BIN = os.path.dirname(HERE)
CODEGRAPH = os.path.join(BIN, 'codegraph')
_l = importlib.machinery.SourceFileLoader('codegraph_cli', CODEGRAPH)
cli = importlib.util.module_from_spec(importlib.util.spec_from_loader(_l.name, _l))
_l.exec_module(cli)

COMPILE = 'mvn -o -q -DskipTests test-compile'
TASKS = {
    'isEmpty': 'Add a second parameter `boolean trim` to '
               '`org.apache.commons.cli.help.Util.isEmpty(CharSequence)` (the body may ignore '
               'it) and pass `false` in every caller, tests included. Check with '
               f'`{COMPILE}`.',
    'build': 'Add a parameter `boolean strict` to '
             '`org.apache.commons.cli.help.OptionFormatter.Builder.build(Option)` (the body '
             'may ignore it) and pass `false` in every caller, tests included. Check with '
             f'`{COMPILE}`.',
    # a name many types declare, called through variables that do not name the type
    'get': 'Add a parameter `boolean create` to '
           '`org.apache.commons.cli.Options.getOption(String)` (the body may ignore it) and '
           'pass `false` in every caller, tests included. Check with '
           f'`{COMPILE}`.',
}
LINE_MCP = 'Prefer using codegraph over grep, awk, etc for code exploration.'
LINE_CLI = ('Prefer using the `codegraph` shell command over grep, awk, etc for code '
            'exploration (`codegraph help`).')
# one sentence that names the moment and the command
WHEN_MCP = ('Before changing a signature, or when you need the callers of something, call the '
            'codegraph `usages` tool instead of grep. It returns every call site with file, '
            'line and source.')
WHEN_CLI = ('Before changing a signature, or when you need the callers of something, run '
            '`codegraph usages Type.member` in the shell instead of grep. It returns every '
            'call site with file, line and source.')
ARMS = {
    'baseline': (False, False, None),
    'mcp-line': (True, False, LINE_MCP),
    'cli-line': (False, True, LINE_CLI),
    'mcp-block': (True, False, cli.STEER),
    'cli-block': (False, True, cli.STEER_CLI_SECTION),
    'mcp-when': (True, False, WHEN_MCP),
    'cli-when': (False, True, WHEN_CLI),
    # source lines as `grep -n` prints them (CODEGRAPH_LINES=grep), and the sentence says so
    'cli-grep': (False, True, WHEN_CLI + ' Its source lines are `path:line:text`, as from '
                 '`grep -n`.', {'CODEGRAPH_LINES': 'grep'}),
}


def sh(cmd, cwd, env=None, **kw):
    return subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True,
                          shell=isinstance(cmd, str), **kw)


def prepare(src, work):
    if not os.path.isdir(work):
        shutil.copytree(src, work, symlinks=True,
                        ignore=shutil.ignore_patterns('.codegraph'))
    sh('git checkout -q . && git clean -fdq', work)
    r = sh(COMPILE, work)
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]
    sh([CODEGRAPH, 'stop', work], work)
    r = sh([CODEGRAPH, 'index', work], work)
    assert r.returncode == 0, r.stderr[-2000:]


def calls(transcript):
    """Tool use of one run: graph calls (MCP tools, or `codegraph ...` in the shell),
    searches (Grep, or grep/rg in the shell), file reads, in order."""
    seq, cost, turns = [], None, None
    for line in open(transcript):
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get('type') == 'assistant':
            for c in e['message'].get('content', []):
                if c.get('type') != 'tool_use':
                    continue
                name, inp = c['name'], c.get('input') or {}
                if name.startswith('mcp__codegraph__'):
                    seq.append('graph:' + name.split('__')[-1])
                elif name == 'Bash':
                    cmd = inp.get('command', '')
                    g = re.findall(r'(?:^|[;&|(]\s*)codegraph\s+(\w+)', cmd)
                    seq += ['graph:' + x for x in g]
                    if re.search(r'(?:^|[;&|(\s])(?:grep|rg|ag)\s', cmd):
                        seq.append('grep')
                    if not g and not re.search(r'(?:^|[;&|(\s])(?:grep|rg|ag)\s', cmd):
                        seq.append('bash')
                elif name == 'Grep':
                    seq.append('grep')
                else:
                    seq.append(name)
        elif e.get('type') == 'result':
            cost, turns = e.get('total_cost_usd'), e.get('num_turns')
    return seq, cost, turns


def run(src, out, task, arm, n, model):
    mcp, on_path, steer = ARMS[arm][:3]
    arm_env = ARMS[arm][3] if len(ARMS[arm]) > 3 else {}
    work = os.path.join(out, 'work', arm)
    prepare(src, work)
    d = os.path.join(out, task, arm, f'run-{n}')
    os.makedirs(d, exist_ok=True)
    cfg = os.path.join(d, 'mcp.json')
    with open(cfg, 'w') as f:
        json.dump({'mcpServers': {'codegraph': {'command': CODEGRAPH, 'args': ['mcp', work]}}
                   if mcp else {}}, f)
    allowed = ['Read', 'Grep', 'Glob', 'Bash', 'Edit', 'Write'] + (['mcp__codegraph'] if mcp else [])
    cmd = ['claude', '-p', TASKS[task], '--output-format', 'stream-json', '--verbose',
           '--model', model, '--max-turns', '100', '--mcp-config', cfg, '--strict-mcp-config',
           '--permission-mode', 'acceptEdits', '--allowedTools', ','.join(allowed),
           '--disallowedTools', 'Agent,Task,WebSearch,WebFetch,Skill,TodoWrite,NotebookEdit']
    if steer:
        cmd += ['--append-system-prompt', steer]
    env = dict(os.environ, **arm_env)
    env.pop('CLAUDE_PROJECT_DIR', None)
    path = [x for x in env.get('PATH', '').split(os.pathsep) if os.path.realpath(x) != BIN]
    env['PATH'] = os.pathsep.join(([BIN] if on_path else []) + path)
    tr = os.path.join(d, 'transcript.jsonl')
    t0 = time.time()
    with open(tr, 'w') as f:
        try:
            subprocess.run(cmd, cwd=work, env=env, stdout=f, stderr=subprocess.DEVNULL,
                           timeout=1800)
        except subprocess.TimeoutExpired:
            pass
    wall = round(time.time() - t0)
    diff = sh('git diff', work).stdout
    with open(os.path.join(d, 'patch.diff'), 'w') as f:
        f.write(diff)
    ok = sh(COMPILE, work).returncode == 0
    seq, cost, turns = calls(tr)
    res = {'task': task, 'arm': arm, 'run': n, 'wall_s': wall, 'cost': cost, 'turns': turns,
           'compiles': ok, 'call_lines': len(re.findall(r'^\+(?!\+)', diff, re.M)),
           'files': len(re.findall(r'^diff --git', diff, re.M)),
           'graph_calls': [x[6:] for x in seq if x.startswith('graph:')],
           'grep': seq.count('grep'), 'read': seq.count('Read'),
           'first': next((x for x in seq if x.startswith('graph:') or x == 'grep'), None),
           'sequence': seq}
    with open(os.path.join(d, 'result.json'), 'w') as f:
        json.dump(res, f, indent=1)
    with open(tr, 'rb') as a, gzip.open(tr + '.gz', 'wb') as b:
        shutil.copyfileobj(a, b)
    os.remove(tr)
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('repo')
    ap.add_argument('out')
    ap.add_argument('--runs', type=int, default=2)
    ap.add_argument('--arms', default=','.join(list(ARMS)[:5]))
    ap.add_argument('--tasks', default=','.join(TASKS))
    ap.add_argument('--model', default='sonnet')
    a = ap.parse_args()
    arms, tasks = a.arms.split(','), a.tasks.split(',')

    def arm_runs(arm):       # one arm's runs in sequence: they share its working copy
        return [run(os.path.abspath(a.repo), os.path.abspath(a.out), t, arm, n, a.model)
                for t in tasks for n in range(1, a.runs + 1)]

    with concurrent.futures.ThreadPoolExecutor(len(arms)) as ex:
        rows = [r for rs in ex.map(arm_runs, arms) for r in rs]
    rows.sort(key=lambda r: (tasks.index(r['task']), arms.index(r['arm']), r['run']))
    print('| task | arm | run | graph calls | grep | reads | first | turns | cost | time | compiles |')
    print('|---|---|---|---|---|---|---|---|---|---|---|')
    for r in rows:
        print(f"| {r['task']} | {r['arm']} | {r['run']} | {' '.join(r['graph_calls']) or '0'} | "
              f"{r['grep']} | {r['read']} | {r['first'] or '-'} | {r['turns']} | "
              f"${r['cost'] or 0:.2f} | {r['wall_s']} s | {'yes' if r['compiles'] else 'no'} |")


if __name__ == '__main__':
    main()
