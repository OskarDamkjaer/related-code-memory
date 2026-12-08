#!/usr/bin/env python3
"""Light agent check on a real multi-file commit: one run with and one without the graph.

For each commit: two worktrees at its parent, one plain and one with a source-only graph
and `codegraph install`. The agent gets the commit message as the task, changes main code,
does not build. Recorded: cost, turns, wall time, tool calls (graph ones apart) and the
main files it changed against the ones the real commit changed. One run per cell: an
indication, not a measurement.

usage: light.py NEO4J_CLONE WORK_DIR SHA [SHA ...]   (MODEL env, default sonnet;
       SETUPS env, default baseline,graph; `hook` = graph plus `install --hook`;
       TESTS_OK=1: the agent may and should update tests;
       COMPILE_WT=path: a worktree at SHA^ whose modules were installed into ~/.m2
       (`mvn install -DskipTests -pl <touched> -am`); the agent's diff is applied there and
       the touched modules are test-compiled on their own, errors counted;
       EXTRA_MODULES=a,b: compile these modules too, e.g. every module that implements
       or calls the changed method, so a missed caller in an untouched module counts;
       TASK_MSG=text: the task instead of the commit message;
       TAG=x: suffix for worktree and result names (several tasks on one SHA);
       SYNTH=1: TASK_MSG is a synthetic task on SHA itself (worktrees at SHA, no real
       commit to compare files with; score by COMPILE_WT at SHA))
"""
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
CODEGRAPH = os.path.join(HERE, '..', 'codegraph')
MODEL = os.environ.get('MODEL', 'sonnet')
ALLOWED = ['Read', 'Edit', 'Write', 'Grep', 'Glob', 'Bash(git:*)', 'Bash(grep:*)', 'Bash(find:*)',
           'Bash(ls:*)', 'Bash(cat:*)', 'Bash(sed:*)', 'Bash(head:*)', 'Bash(rg:*)']
BLOCKED = ['Bash(mvn:*)', 'Bash(./mvnw:*)', 'WebFetch', 'WebSearch']


def sh(*args, cwd=None, check=True):
    return subprocess.run(args, cwd=cwd, capture_output=True, text=True, check=check)


def main_files(repo, rev_range):
    out = sh('git', 'diff', '--name-only', *rev_range, cwd=repo).stdout.split()
    return sorted(f for f in out if f.endswith(('.java', '.scala')) and '/test/' not in f)


MVN = ['mvn', '-o', '-B', '-T', '4', '-Dlicense.skip=true', '-Dcheckstyle.skip=true',
       '-Dspotless.check.skip=true', '-Dspotless.apply.skip=true', '-Dmaven.javadoc.skip=true',
       '-Denforcer.skip=true', '-DskipTests',
       '-Doverwrite']   # neo4j's public API check: a renamed graphdb-api method is the task


def modules(paths):
    return sorted({p.split('/src/')[0] for p in paths if '/src/' in p})


def compile_errors(repo, sha, diff, out):
    """Apply the agent's diff to COMPILE_WT (a worktree at sha^ already built with
    test-compile for the modules the real commit touched) and count compile errors over
    those modules and the ones the agent touched. Reverted afterwards."""
    cw = os.environ['COMPILE_WT']
    real = [] if SYNTH else sh('git', 'diff', '--name-only', sha + '^', sha,
                               cwd=repo).stdout.split()
    touched = [l[6:] for l in diff.splitlines() if l.startswith('+++ b/')]
    mods = sorted(set(modules(real + touched)) |
                  {m for m in os.environ.get('EXTRA_MODULES', '').split(',') if m})
    with open(os.path.join(out, 'agent.diff')) as f:
        ok = subprocess.run(['git', 'apply', '--whitespace=nowarn'], cwd=cw, stdin=f,
                            capture_output=True, text=True)
    if ok.returncode != 0:
        return f'diff did not apply: {ok.stderr[:200]}'
    try:
        r = subprocess.run(MVN + ['-pl', ','.join(mods), 'test-compile'], cwd=cw,
                           capture_output=True, text=True, timeout=3600)
        with open(os.path.join(out, 'compile.log'), 'w') as f:
            f.write(r.stdout[-200000:])
        errs = sorted({l for l in r.stdout.splitlines()
                       if l.startswith('[ERROR]') and '.java:[' in l})
        return len(errs) if errs or r.returncode == 0 else f'build failed, exit {r.returncode}'
    finally:
        sh('git', 'checkout', '-q', '--', '.', cwd=cw)
        sh('git', 'clean', '-fdq', cwd=cw)


# SYNTH=1: a synthetic task (TASK_MSG) on SHA itself, with no real commit to compare with
SYNTH = bool(os.environ.get('SYNTH'))


def base(sha):
    return sha if SYNTH else sha + '^'


def run(repo, work, sha, setup):
    name = sha[:10] + (('-' + os.environ['TAG']) if os.environ.get('TAG') else '')
    wt = os.path.join(work, f'{name}-{setup}')
    out = os.path.join(work, 'results', f'{name}-{setup}')
    os.makedirs(out, exist_ok=True)
    if not os.path.isdir(wt):
        sh('git', 'worktree', 'add', '-q', '--detach', wt, base(sha), cwd=repo)
    mcp = os.path.join(out, 'mcp.json')
    if setup in ('graph', 'hook'):
        if not os.path.isdir(os.path.join(wt, '.codegraph', 'graph')):
            sh(CODEGRAPH, 'index', '--no-bytecode', wt)
            sh(CODEGRAPH, 'install', '--mcp', wt, *(['--hook'] if setup == 'hook' else []))
        with open(os.path.join(wt, '.mcp.json')) as f:
            cfg = json.load(f)
        cfg['mcpServers']['codegraph']['args'] = ['mcp', wt]
    else:
        cfg = {'mcpServers': {}}
    with open(mcp, 'w') as f:
        json.dump(cfg, f)
    msg = sh('git', 'show', '-s', '--format=%s%n%n%b', sha, cwd=repo).stdout.strip()
    if os.environ.get('TASK_MSG'):  # when the commit message does not say what to do
        msg = os.environ['TASK_MSG']
    if os.environ.get('TESTS_OK'):
        prompt = (f'Task for this repository (neo4j):\n\n{msg}\n\nMake the change, and update '
                  'every caller, tests included, so that the code compiles. Do not build and do '
                  'not run tests. When done, reply with a short summary of the files you changed '
                  'and why.')
    else:
        prompt = (f'Task for this repository (neo4j):\n\n{msg}\n\nMake the change in the main '
                  '(non-test) sources. Do not build and do not run tests. When done, reply with a '
                  'short summary of the files you changed and why.')
    allowed = ALLOWED + (['mcp__codegraph'] if setup != 'baseline' else [])
    cmd = ['claude', '-p', prompt, '--output-format', 'stream-json', '--verbose',
           '--model', MODEL, '--max-turns', '120', '--mcp-config', mcp, '--strict-mcp-config',
           '--permission-mode', 'acceptEdits', '--allowedTools', ','.join(allowed),
           '--disallowedTools', ','.join(BLOCKED)]
    t0 = time.time()
    with open(os.path.join(out, 'transcript.jsonl'), 'w') as tr:
        subprocess.run(cmd, cwd=wt, stdout=tr, stderr=subprocess.DEVNULL, timeout=3600)
    wall = time.time() - t0
    tools, result, hook_msgs = {}, {}, 0
    for line in open(os.path.join(out, 'transcript.jsonl')):
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if 'codegraph: this edit changed' in line:
            hook_msgs += 1
        if ev.get('type') == 'assistant':
            for c in ev.get('message', {}).get('content', []):
                if c.get('type') == 'tool_use':
                    tools[c['name']] = tools.get(c['name'], 0) + 1
        elif ev.get('type') == 'result':
            result = ev
    real = [] if SYNTH else main_files(repo, [sha + '^', sha])
    sh('git', 'add', '-A', cwd=wt)
    got = main_files(wt, ['--cached', base(sha)])
    diff = sh('git', 'diff', '--cached', '--binary', base(sha), '--', '.',
              ':(exclude).codegraph', ':(exclude).claude', ':(exclude).mcp.json',
              ':(exclude)CLAUDE.md', cwd=wt).stdout
    sh('git', 'reset', '-q', cwd=wt)
    with open(os.path.join(out, 'agent.diff'), 'w') as f:
        f.write(diff)
    errors = compile_errors(repo, sha, diff, out) if os.environ.get('COMPILE_WT') else None
    row = {'sha': name, 'setup': setup, 'cost': round(result.get('total_cost_usd') or 0, 2),
           'turns': result.get('num_turns'), 'wall_s': round(wall),
           'tool_calls': sum(tools.values()),
           'graph_calls': sum(v for k, v in tools.items() if k.startswith('mcp__codegraph')),
           'graph_tools': {k.split('__')[-1]: v for k, v in tools.items()
                           if k.startswith('mcp__codegraph')},
           'hook_msgs': hook_msgs, 'compile_errors': errors, 'real_files': len(real), 'found': len(set(real) & set(got)),
           'extra': len(set(got) - set(real)), 'missed': sorted(set(real) - set(got)),
           'answer': (result.get('result') or '')[:1500]}
    with open(os.path.join(out, 'row.json'), 'w') as f:
        json.dump(row, f, indent=1)
    return row


if __name__ == '__main__':
    repo, work, shas = sys.argv[1], sys.argv[2], sys.argv[3:]
    setups = os.environ.get('SETUPS', 'baseline,graph').split(',')
    for sha in shas:
        sha = sh('git', 'rev-parse', sha, cwd=repo).stdout.strip()
        for setup in setups:
            row = run(repo, work, sha, setup)
            print(json.dumps({k: v for k, v in row.items() if k != 'answer'}), flush=True)
