#!/usr/bin/env python3
"""A bench of change tasks where grep is not enough, scored by compiling.

Each task asks for a signature change whose callers mostly never name the
type (bench_tasks.json). One run per task and setup, in one neo4j checkout
that is reset between runs, so its build output and index are reused:

    python3 bench.py run REPO TASK [SETUP ...]     setups: baseline, hook
    python3 bench.py score REPO TASK               compile errors at HEAD

baseline: built-in tools only. hook: the codegraph MCP server and the
PostToolUse hook that `codegraph install --hook` writes. steer: hook, plus the
line colleagues would add to CLAUDE.md (STEER_TEXT), given with
--append-system-prompt.
RUN=n keeps repeated runs apart (TASK/SETUP/run-n). REPO must be built
(`mvn install -DskipTests`) and indexed (`codegraph index`).

Score: whether `mvn -o test-compile` of the task's modules passes after
the agent's change, and how many of the task's call sites it changed.
Results go to $RESULTS (default ./results/bench/TASK/SETUP). The scoring
build uses failOnError=false and can leave incomplete class files: rebuild
the task's modules before indexing the checkout again.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
CODEGRAPH = os.path.join(HERE, '..', 'codegraph')
MODEL = os.environ.get('MODEL', 'sonnet')
RESULTS = os.environ.get('RESULTS', os.path.join(HERE, 'results', 'bench'))
RUN = os.environ.get('RUN')
STEER_TEXT = ('Prefer using codegraph over grep, awk, etc for code exploration.\n')
TASKS = json.load(open(os.path.join(HERE, 'bench_tasks.json')))


def sh(cmd, cwd=None, check=True, **kw):
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, **kw)
    if check and r.returncode != 0:
        sys.exit(f'{cmd[0]} failed: {r.stderr[-2000:]}')
    return r


def reset(repo):
    sh(['git', 'checkout', '-q', '--', '.'], cwd=repo)
    # untracked files the agent or a setup wrote; leave build output and the index
    sh(['git', 'clean', '-fdq', '-e', 'target', '-e', '.codegraph'], cwd=repo)
    for p in ('.mcp.json', '.claude', 'CLAUDE.md'):
        q = os.path.join(repo, p)
        if os.path.isdir(q):
            shutil.rmtree(q)
        elif os.path.exists(q) and not tracked(repo, p):
            os.remove(q)


def tracked(repo, path):
    return sh(['git', 'ls-files', '--error-unmatch', path], cwd=repo, check=False).returncode == 0


def compile_errors(repo, modules, method):
    t = time.time()
    r = sh(['mvn', '-o', '-B', '-q', '-fae', '-Dmaven.compiler.failOnError=false', 'test-compile',
            '-pl', ','.join(modules)],
           cwd=repo, check=False)
    out = r.stdout + r.stderr
    # first lines of javac / scalac errors; a module that fails hides errors in the
    # modules that depend on it (their classes are missing), so also count the
    # errors that are about the task's method
    first = sorted(set(re.findall(r'^\[(?:ERROR|error)\] .*?(\S+\.(?:java|scala)):?\[?(\d+)[^\n]*?\]? ?(.*)$',
                                  out, re.M)))
    rel = [f for f in first if re.search(r'\b' + method + r'\b|does not override|is not abstract',
                                         f[2])]
    return {'rc': r.returncode, 'errors': len(first), 'relevant': len(rel),
            'where': [f'{f[0].split("/community/")[-1]}:{f[1]} {f[2][:80]}' for f in rel][:50],
            'seconds': round(time.time() - t)}


def run(repo, task, setup):
    tk = TASKS[task]
    out = os.path.join(RESULTS, task, setup, f'run-{RUN}') if RUN else \
        os.path.join(RESULTS, task, setup)
    os.makedirs(out, exist_ok=True)
    reset(repo)
    allowed = ['Read', 'Grep', 'Glob', 'Bash', 'Edit', 'Write']
    blocked = 'Agent,Task,WebSearch,WebFetch,Skill,TodoWrite,NotebookEdit'
    mcp = os.path.join(out, 'mcp.json')
    servers = {}
    if setup in ('hook', 'steer'):
        servers['codegraph'] = {'command': CODEGRAPH, 'args': ['mcp', repo]}
        sh([CODEGRAPH, 'install', '--hook', '--no-instructions', repo], check=False)
        allowed.append('mcp__codegraph')
    with open(mcp, 'w') as f:
        json.dump({'mcpServers': servers}, f)
    cmd = ['claude', '-p', tk['prompt'], '--output-format', 'stream-json', '--verbose',
           '--model', MODEL, '--max-turns', '200', '--mcp-config', mcp, '--strict-mcp-config',
           '--permission-mode', 'acceptEdits', '--allowedTools', ','.join(allowed),
           '--disallowedTools', blocked]
    if setup == 'steer':
        # what colleagues would put in CLAUDE.md; given as a system-prompt addition, because
        # a nested `claude -p` inside a Claude Code session did not load the checkout's
        # CLAUDE.md (checked 2026-12-07)
        cmd += ['--append-system-prompt', STEER_TEXT]
    t0 = time.time()
    with open(os.path.join(out, 'transcript.jsonl'), 'w') as tr:
        try:
            rc = subprocess.run(cmd, cwd=repo, stdout=tr, stderr=subprocess.DEVNULL,
                                timeout=3600).returncode
        except subprocess.TimeoutExpired:
            rc = -9
    wall = round(time.time() - t0)
    # leave setup files out of the patch
    for p in ('.mcp.json', '.claude', 'CLAUDE.md'):
        q = os.path.join(repo, p)
        if os.path.isdir(q):
            shutil.rmtree(q)
        elif os.path.exists(q) and not tracked(repo, p):
            os.remove(q)
    diff = sh(['git', 'diff'], cwd=repo).stdout
    with open(os.path.join(out, 'patch.diff'), 'w') as f:
        f.write(diff)
    changed = sh(['git', 'diff', '--name-only'], cwd=repo).stdout.split()
    tools, cost, turns = {}, None, None
    for line in open(os.path.join(out, 'transcript.jsonl')):
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get('type') == 'assistant':
            for c in e['message'].get('content', []):
                if c.get('type') == 'tool_use':
                    tools[c['name']] = tools.get(c['name'], 0) + 1
        if e.get('type') == 'result':
            cost, turns = e.get('total_cost_usd'), e.get('num_turns')
    hook_answers = sum(1 for line in open(os.path.join(out, 'transcript.jsonl'))
                       if 'codegraph' in line and 'PostToolUse' in line)
    sites = tk.get('files', [])
    res = {'task': task, 'setup': setup, 'model': MODEL, 'rc': rc, 'wall_s': wall,
           'cost_usd': cost, 'turns': turns, 'tools': tools, 'hook_lines': hook_answers,
           'files_changed': len(changed),
           'task_files_changed': sum(1 for f in sites if f in changed),
           'task_files': len(sites),
           'compile': compile_errors(repo, tk['modules'], tk['method'])}
    with open(os.path.join(out, 'result.json'), 'w') as f:
        json.dump(res, f, indent=1)
    reset(repo)
    if res['compile']['errors']:          # a failed build leaves partial class files
        back = compile_errors(repo, tk['modules'], tk['method'])
        if back['errors']:
            sys.exit(f'the checkout does not compile at HEAD after the reset: {back}')
    print(json.dumps({k: res[k] for k in ('setup', 'wall_s', 'cost_usd', 'files_changed',
                                          'task_files_changed', 'task_files')} |
                     {'compiles': res['compile']['errors'] == 0, 'errors': res['compile']['errors'],
                      'relevant': res['compile']['relevant'], 'tools': tools}))


def main():
    if len(sys.argv) < 4:
        sys.exit(__doc__)
    cmd, repo, task = sys.argv[1], os.path.abspath(sys.argv[2]), sys.argv[3]
    if cmd == 'score':
        print(json.dumps(compile_errors(repo, TASKS[task]['modules'], TASKS[task]['method']), indent=1))
    elif cmd == 'run':
        for setup in sys.argv[4:] or ['baseline', 'hook']:
            run(repo, task, setup)
    else:
        sys.exit(__doc__)


if __name__ == '__main__':
    main()
