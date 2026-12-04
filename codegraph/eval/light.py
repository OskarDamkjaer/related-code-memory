#!/usr/bin/env python3
"""Light agent check on a real multi-file commit: one run with and one without the graph.

For each commit: two worktrees at its parent, one plain and one with a source-only graph
and `codegraph install`. The agent gets the commit message as the task, changes main code,
does not build. Recorded: cost, turns, wall time, tool calls (graph ones apart) and the
main files it changed against the ones the real commit changed. One run per cell: an
indication, not a measurement.

usage: light.py NEO4J_CLONE WORK_DIR SHA [SHA ...]   (MODEL env, default sonnet)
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


def run(repo, work, sha, setup):
    wt = os.path.join(work, f'{sha[:10]}-{setup}')
    out = os.path.join(work, 'results', f'{sha[:10]}-{setup}')
    os.makedirs(out, exist_ok=True)
    if not os.path.isdir(wt):
        sh('git', 'worktree', 'add', '-q', '--detach', wt, sha + '^', cwd=repo)
    mcp = os.path.join(out, 'mcp.json')
    if setup == 'graph':
        if not os.path.isdir(os.path.join(wt, '.codegraph', 'graph')):
            sh(CODEGRAPH, 'index', '--no-bytecode', wt)
            sh(CODEGRAPH, 'install', wt)
        with open(os.path.join(wt, '.mcp.json')) as f:
            cfg = json.load(f)
        cfg['mcpServers']['codegraph']['args'] = ['mcp', wt]
    else:
        cfg = {'mcpServers': {}}
    with open(mcp, 'w') as f:
        json.dump(cfg, f)
    msg = sh('git', 'show', '-s', '--format=%s%n%n%b', sha, cwd=repo).stdout.strip()
    prompt = (f'Task for this repository (neo4j):\n\n{msg}\n\nMake the change in the main '
              '(non-test) sources. Do not build and do not run tests. When done, reply with a '
              'short summary of the files you changed and why.')
    allowed = ALLOWED + (['mcp__codegraph'] if setup == 'graph' else [])
    cmd = ['claude', '-p', prompt, '--output-format', 'stream-json', '--verbose',
           '--model', MODEL, '--max-turns', '120', '--mcp-config', mcp, '--strict-mcp-config',
           '--permission-mode', 'acceptEdits', '--allowedTools', ','.join(allowed),
           '--disallowedTools', ','.join(BLOCKED)]
    t0 = time.time()
    with open(os.path.join(out, 'transcript.jsonl'), 'w') as tr:
        subprocess.run(cmd, cwd=wt, stdout=tr, stderr=subprocess.DEVNULL, timeout=3600)
    wall = time.time() - t0
    tools, result = {}, {}
    for line in open(os.path.join(out, 'transcript.jsonl')):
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
    real = main_files(repo, [sha + '^', sha])
    sh('git', 'add', '-A', cwd=wt)
    got = main_files(wt, ['--cached', sha + '^'])
    sh('git', 'reset', '-q', cwd=wt)
    row = {'sha': sha[:10], 'setup': setup, 'cost': round(result.get('total_cost_usd') or 0, 2),
           'turns': result.get('num_turns'), 'wall_s': round(wall),
           'tool_calls': sum(tools.values()),
           'graph_calls': sum(v for k, v in tools.items() if k.startswith('mcp__codegraph')),
           'graph_tools': {k.split('__')[-1]: v for k, v in tools.items()
                           if k.startswith('mcp__codegraph')},
           'real_files': len(real), 'found': len(set(real) & set(got)),
           'extra': len(set(got) - set(real)), 'missed': sorted(set(real) - set(got)),
           'answer': (result.get('result') or '')[:1500]}
    with open(os.path.join(out, 'row.json'), 'w') as f:
        json.dump(row, f, indent=1)
    return row


if __name__ == '__main__':
    repo, work, shas = sys.argv[1], sys.argv[2], sys.argv[3:]
    for sha in shas:
        sha = sh('git', 'rev-parse', sha, cwd=repo).stdout.strip()
        for setup in ('baseline', 'graph'):
            row = run(repo, work, sha, setup)
            print(json.dumps({k: v for k, v in row.items() if k != 'answer'}), flush=True)
