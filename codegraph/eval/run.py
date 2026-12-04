#!/usr/bin/env python3
"""Evaluation harness: the same headless agent on the same tasks in three setups.

  baseline   built-in search / file tools only
  cbm        + upstream codebase-memory-mcp (SQLite store, its own tools)
  codegraph  + the Relate-backed graph (this prototype)

usage: run.py prepare|run|all [--tasks C1,Q2] [--setups baseline,cbm,codegraph]
Environment: NEO4J (clone with full history), WORK (scratch dir), MODEL.
"""
import argparse
import json
import os
import shutil
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.realpath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
# Every path defaults to a place under WORK; set the variable to put it elsewhere.
WORK = os.environ.get('WORK') or os.path.expanduser('~/codegraph-eval')
NEO4J = os.environ.get('NEO4J') or os.path.join(WORK, 'neo4j')
MODEL = os.environ.get('MODEL', 'sonnet')
# NOSHELL=1: the agent has no Bash in any setup (search and read tools only), to see what
# the graph is worth to an agent that cannot script grep/awk/git itself
NOSHELL = os.environ.get('NOSHELL') == '1'
# STEER=1: the codegraph setups also get the project instructions `codegraph install` writes
STEER = os.environ.get('STEER') == '1'
RESULTS = os.environ.get('RESULTS', os.path.join(
    WORK, 'results' + ('' if MODEL == 'sonnet' else '-' + MODEL) + ('-noshell' if NOSHELL else '')
    + ('-steer' if STEER else '')))
CODEGRAPH = os.path.join(ROOT, 'codegraph', 'codegraph')
CBM = os.environ.get('CBM') or os.path.join(ROOT, 'build', 'c', 'codebase-memory-mcp')
SETUPS = ['baseline', 'cbm', 'codegraph']
# codegraph-bc: the same tool with bytecode merged in (jars built at the task's base commit)
ALL_SETUPS = SETUPS + ['codegraph-bc']
BYTECODE_JARS = os.environ.get('BYTECODE_JARS') or os.path.join(WORK, 'bytecode', 'C5', 'jars')
MVN_SKIP = ['-Dspotless.check.skip=true', '-Dlicense.skip=true', '-Dlicensing.skip=true',
            '-Dmaven.javadoc.skip=true', '-Dmaven.source.skip=true', '-Dcheckstyle.skip=true']
M2 = os.path.expanduser('~/.m2/repository')


def mvn_env(task, setup, base=None):
    return dict(base or os.environ, MAVEN_ARGS='-Dmaven.repo.local=' + dirs(task, setup)['m2'])


GRAPH_HINT = ('\n\nA code-graph MCP server for this repository is connected (its tools are '
              'prefixed `mcp__{name}__`). Prefer it over grep and file reads for locating code '
              'and for working out what a change affects.')


def sh(cmd, cwd=None, env=None, check=True, timeout=None):
    r = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout)
    if check and r.returncode != 0:
        raise RuntimeError(f'{" ".join(cmd[:6])}... failed:\n{(r.stdout + r.stderr)[-3000:]}')
    return r


def log(msg):
    print(time.strftime('%H:%M:%S'), msg, flush=True)


def group(task):
    """Tasks sharing a base commit and not modifying the tree share worktrees."""
    return task['id'] if task['type'] == 'change' else 'base-' + task['base'][:10]


def dirs(task, setup):
    g = os.path.join(WORK, group(task))
    return {'group': g, 'wt': os.path.join(g, setup, 'neo4j'),
            'cg_home': os.path.join(g, 'codegraph-home'), 'cbm_cache': os.path.join(g, 'cbm-cache'),
            'cbm_rt': os.path.join(os.path.dirname(WORK), 'rt' + ('' if os.path.basename(
                WORK) == 'eval' else '-' + os.path.basename(WORK)), group(task)),
            'mcp': os.path.join(g, f'mcp-{setup}.json'), 'm2': os.path.join(g, setup, 'm2'),
            'out': os.path.join(RESULTS, task['id'], setup)}


def prepare(task, setups):
    for setup in setups:
        d = dirs(task, setup)
        if not os.path.isdir(d['wt']):
            os.makedirs(os.path.dirname(d['wt']), exist_ok=True)
            sh(['git', '-C', NEO4J, 'worktree', 'add', '--detach', d['wt'], task['base']])
        else:
            sh(['git', '-C', d['wt'], 'checkout', '-q', '--', '.'])
            sh(['git', '-C', d['wt'], 'clean', '-fdq', '-e', 'target'])
        cfg = {'mcpServers': {}}
        t0 = time.time()
        if setup in ('codegraph', 'codegraph-bc'):
            home = d['cg_home'] if setup == 'codegraph' else d['cg_home'] + '-bc'
            env = dict(os.environ, CODEGRAPH_HOME=home)
            if not os.path.exists(os.path.join(home, 'meta.json')):
                # no bytecode in the plain setup, even where a prebuilt worktree has classes
                extra = ['--bytecode', BYTECODE_JARS] if setup == 'codegraph-bc' \
                    else ['--no-bytecode']
                sh([CODEGRAPH, 'index', d['wt']] + extra, env=env, timeout=3600)
                log(f'{task["id"]}: {setup} index {time.time()-t0:.0f}s')
            # no rebuilds while an agent works: every setup sees the graph it was given
            cfg['mcpServers']['codegraph'] = {'command': CODEGRAPH, 'args': ['mcp', d['wt']],
                                              'env': {'CODEGRAPH_HOME': home,
                                                      'CODEGRAPH_AUTO_REFRESH': 'off'}}
        elif setup == 'cbm':
            os.makedirs(d['cbm_rt'], mode=0o700, exist_ok=True)
            env = dict(os.environ, CBM_CACHE_DIR=d['cbm_cache'], CBM_RUNTIME_DIR=d['cbm_rt'])
            marker = os.path.join(d['cbm_cache'], '.indexed')
            if not os.path.exists(marker):
                os.makedirs(d['cbm_cache'], exist_ok=True)
                sh([CBM, 'cli', '--quiet', 'index_repository', '--repo-path', d['wt']], env=env,
                   timeout=3600)
                open(marker, 'w').close()
                log(f'{task["id"]}: cbm index {time.time()-t0:.0f}s')
            cfg['mcpServers']['cbm'] = {'command': CBM, 'args': [],
                                        'env': {'CBM_CACHE_DIR': d['cbm_cache'],
                                                'CBM_RUNTIME_DIR': d['cbm_rt']}}
        with open(d['mcp'], 'w') as f:
            json.dump(cfg, f)
    if task['type'] == 'change':
        d = dirs(task, setups[0])
        marker = os.path.join(d['group'], '.built')
        if not os.path.exists(marker):
            t0 = time.time()
            # neo4j jars of other base commits must not leak into this task's repository
            shutil.rmtree(os.path.join(M2, 'org', 'neo4j'), ignore_errors=True)
            r = sh(['mvn', '-B', '-q', 'install', '-DskipTests', '-pl', ','.join(task['modules']),
                    '-am'] + MVN_SKIP, cwd=d['wt'], check=False, timeout=7200)
            with open(os.path.join(d['group'], 'prebuild.log'), 'w') as f:
                f.write(r.stdout[-20000:] + r.stderr[-5000:])
            if r.returncode == 0:
                # every setup gets its own local repository (third-party jars hard-linked,
                # neo4j's own copied) and starts without target/ dirs, so parallel agents
                # cannot see each other's builds and none has a warm-build advantage
                for s in SETUPS:
                    m2 = dirs(task, s)['m2']
                    shutil.rmtree(m2, ignore_errors=True)
                    sh(['cp', '-al', M2, m2])
                    shutil.rmtree(os.path.join(m2, 'org', 'neo4j'))
                    sh(['cp', '-a', os.path.join(M2, 'org', 'neo4j'),
                        os.path.join(m2, 'org', 'neo4j')])
                sh(['git', '-C', d['wt'], 'clean', '-fdxq'])
                open(marker, 'w').close()
            log(f'{task["id"]}: maven prebuild rc={r.returncode} {time.time()-t0:.0f}s')


def collect_patch(d):
    """Write the agent's change (staged or not, e.g. after `git rm`) as patch.diff."""
    sh(['git', '-C', d['wt'], 'add', '-A', '-N', '.'], check=False)
    diff = sh(['git', '-C', d['wt'], 'diff', 'HEAD', '--', '.', ':(exclude)**/target/**'],
              check=False).stdout
    with open(os.path.join(d['out'], 'patch.diff'), 'w') as f:
        f.write(diff)
    return sh(['git', '-C', d['wt'], 'diff', 'HEAD', '--name-only'], check=False).stdout.split()


def run_one(task, setup, max_turns, force=False):
    d = dirs(task, setup)
    os.makedirs(d['out'], exist_ok=True)
    res_path = os.path.join(d['out'], 'result.json')
    if os.path.exists(res_path) and not force:
        return
    if task['type'] == 'change':
        sh(['git', '-C', d['wt'], 'checkout', '-q', '--', '.'])
        sh(['git', '-C', d['wt'], 'clean', '-fdxq'])
    prompt = task['prompt']
    allowed = ['Read', 'Grep', 'Glob', 'Bash', 'Edit', 'Write']
    blocked = 'Agent,Task,WebSearch,WebFetch,Skill,TodoWrite,NotebookEdit'
    if NOSHELL:
        allowed.remove('Bash')
        blocked += ',Bash'
    steer = None
    if setup != 'baseline':
        server = 'codegraph' if setup.startswith('codegraph') else setup
        prompt += GRAPH_HINT.format(name=server)
        if STEER and server == 'codegraph':
            # what `codegraph install` writes into CLAUDE.md, given as project instructions
            steer = sh([CODEGRAPH, 'install', '--print-instructions']).stdout
        allowed.append(f'mcp__{server}')
    cmd = ['claude', '-p', prompt, '--output-format', 'stream-json', '--verbose',
           '--model', MODEL, '--max-turns', str(max_turns),
           '--mcp-config', d['mcp'], '--strict-mcp-config',
           '--permission-mode', 'acceptEdits',
           '--allowedTools', ','.join(allowed),
           '--disallowedTools', blocked]
    if steer:
        cmd += ['--append-system-prompt', steer]
    t0 = time.time()
    log(f'{task["id"]}/{setup}: start')
    with open(os.path.join(d['out'], 'transcript.jsonl'), 'w') as out, \
            open(os.path.join(d['out'], 'stderr.log'), 'w') as err:
        try:
            p = subprocess.run(cmd, cwd=d['wt'], stdout=out, stderr=err, timeout=3600,
                               env=mvn_env(task, setup, dict(
                                   os.environ, CBM_CACHE_DIR=d['cbm_cache'],
                                   CBM_RUNTIME_DIR=d['cbm_rt'])))
            rc = p.returncode
        except subprocess.TimeoutExpired:
            rc = -9
    wall = time.time() - t0
    result, tools, answer = {}, {}, ''
    with open(os.path.join(d['out'], 'transcript.jsonl')) as f:
        for line in f:
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if ev.get('type') == 'assistant':
                for c in ev.get('message', {}).get('content', []):
                    if c.get('type') == 'tool_use':
                        tools[c['name']] = tools.get(c['name'], 0) + 1
            elif ev.get('type') == 'result':
                result = ev
                answer = ev.get('result') or ''
    usage = result.get('usage') or {}
    summary = {
        'task': task['id'], 'setup': setup, 'rc': rc, 'wall_s': round(wall, 1),
        'turns': result.get('num_turns'), 'cost_usd': result.get('total_cost_usd'),
        'input_tokens': usage.get('input_tokens'), 'output_tokens': usage.get('output_tokens'),
        'cache_read_tokens': usage.get('cache_read_input_tokens'),
        'cache_creation_tokens': usage.get('cache_creation_input_tokens'),
        'tool_calls': tools, 'tool_calls_total': sum(tools.values()),
        'terminal': result.get('subtype') or result.get('terminal_reason'),
        'is_error': result.get('is_error'), 'answer': answer}
    if task['type'] == 'change':
        summary['files_changed'] = collect_patch(d)
    with open(res_path, 'w') as f:
        json.dump(summary, f, indent=1)
    log(f'{task["id"]}/{setup}: done rc={rc} turns={summary["turns"]} '
        f'tools={summary["tool_calls_total"]} cost={summary["cost_usd"]} wall={wall:.0f}s')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('cmd', choices=['prepare', 'run', 'all', 'repatch'])
    ap.add_argument('--tasks', default='')
    ap.add_argument('--setups', default=','.join(SETUPS))
    ap.add_argument('--max-turns', type=int, default=120)
    ap.add_argument('--force', action='store_true')
    a = ap.parse_args()
    with open(os.path.join(HERE, 'tasks.json')) as f:
        tasks = json.load(f)['tasks']
    if a.tasks:
        want = a.tasks.split(',')
        tasks = [t for t in tasks if t['id'] in want]
    setups = a.setups.split(',')
    for task in tasks:
        try:
            if a.cmd == 'repatch':   # recompute patch.diff / files_changed from the worktrees
                for s in setups:
                    d = dirs(task, s)
                    rp = os.path.join(d['out'], 'result.json')
                    if task['type'] == 'change' and os.path.exists(rp):
                        res = json.load(open(rp))
                        res['files_changed'] = collect_patch(d)
                        json.dump(res, open(rp, 'w'), indent=1)
            if a.cmd in ('prepare', 'all'):
                prepare(task, setups)
            if a.cmd in ('run', 'all'):
                with ThreadPoolExecutor(len(setups)) as ex:
                    list(ex.map(lambda s: run_one(task, s, a.max_turns, a.force), setups))
        except Exception as e:  # noqa: BLE001 - keep going, report at the end
            log(f'{task["id"]}: FAILED {e}')


if __name__ == '__main__':
    main()
