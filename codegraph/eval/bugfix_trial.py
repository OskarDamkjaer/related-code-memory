#!/usr/bin/env python3
"""Bug fixes that need exploring, on a built and indexed neo4j, with `codegraph` in the shell.

Each task is a real neo4j fix, reverted in the checkout, given to the agent as an issue
(symptoms, not the place). One headless agent per run, with `codegraph` on PATH and an
instruction as --append-system-prompt: `cli` the section `install --cli` wrote until
2026-12-08, `usage` the one line it writes since; `usage-task` that line at the end of the
task text instead. Scored by the fix's own
tests (HIDDEN/TASK.patch), applied after the run. What we read is the transcript: where the
agent greps, and which sequences of graph calls one query could have answered.

    bugfix_trial.py run REPO OUT TASK [TASK ...]     [--model sonnet] [--arm cli|usage|usage-task|baseline] [--runs N]
    bugfix_trial.py log OUT/TASK/ARM                 the tool calls of one run, in order

REPO must be built (`mvn install -DskipTests`) and indexed; it is reset between runs, so
the tasks run one after another. HIDDEN (default: REPO/../hidden) holds the test patches.

The checkout used on 2026-12-08 (neo4j clone at 2994b43b):

    git revert --no-edit a7ebbd1fc9e 544aa42dc62 809cbca12ef
    # one commit on the history before July, so that git log does not hold the fixes
    P=$(git rev-list -1 --first-parent --before=2026-07-01 2994b43b)
    git checkout -B trial $(git commit-tree HEAD^{tree} -p $P -m "Sync (squashed)")
    # then delete the other branches, tags and the remote, and expire the reflog
    MAVEN_OPTS=-Xss64m mvn -B -q install -DskipTests -T4 && codegraph index .

HIDDEN/T1.patch and T3.patch are `git show FIX -- '*/test/*'`; T2.patch is in
results/bugfix/patches/T2.patch (the fix's test passes at the base without the added
assertion). Running the tests leaves class files behind: rebuild those modules, and check
that the graph has no class without source, before indexing again.
"""
import argparse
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

MVN = ('You can compile and run tests offline, one module at a time, e.g. '
       '`mvn -o -q -pl community/bolt test -Dtest=SomeTest` (from the repository root; '
       'the rest of the build is installed).')
TASKS = {
    # a7ebbd1fc9e, community/bolt
    'T1': {
        'prompt': 'Bolt server logs show an occasional NullPointerException while an '
                  'incoming message is decoded:\n\n'
                  '    java.lang.NullPointerException: Cannot invoke "org.neo4j.bolt.protocol.'
                  'common.BoltProtocol.supportsPackstreamType(org.neo4j.packstream.struct.'
                  'Type)" because "protocol" is null\n'
                  '        at org.neo4j.bolt.protocol.io.reader.ConnectionPackstreamValueReader'
                  '.readPrimitiveValue(ConnectionPackstreamValueReader.java:47)\n\n'
                  'It shows up when a message arrives while the connection is being closed. '
                  'Find the cause and fix it. Expected behaviour afterwards: a closed '
                  'connection still reports the protocol it negotiated, and asking a '
                  'connection for its protocol before one was selected throws '
                  'IllegalStateException("Connection has yet to select a protocol version") '
                  'instead of returning null. Make sure nothing depends on the old null. '
                  + MVN,
        'module': 'community/bolt',
        'tests': ['AtomicSchedulingConnectionTest'],
    },
    # 544aa42dc62, community/values and community/cypher/runtime-util
    'T2': {
        'prompt': 'Memory tracking under-counts paths. A path value created by the Cypher '
                  'runtime (through PathValueBuilder, or VirtualValues.pathReference) '
                  'reports only its shallow size from estimatedHeapUsage(), without the '
                  'nodes and relationships it holds, so queries that collect many paths are '
                  'not held back by the transaction memory limit. Make the heap estimate of '
                  'these path values include their elements. A path built through '
                  'PathValueBuilder must estimate the same as '
                  'VirtualValues.pathReference(...) of the same nodes and relationships. '
                  'Building paths is a hot path in the runtime; keep it cheap. ' + MVN,
        'module': 'community/cypher/runtime-util-tests',
        'tests': ['PathValueBuilderTest'],
    },
    # 809cbca12ef, community/kernel-api, storage-engine-util, record-storage-engine
    'T3': {
        'prompt': 'Transaction log checksums are not deterministic: two servers that apply '
                  'the same logical transaction can write log entries that differ in bytes, '
                  'and so in checksum. We think maps are written into commands in hash '
                  'order. Find the maps whose iteration order ends up in the transaction '
                  'log and make that order deterministic. Fix it in the data structures '
                  'themselves (their iteration order must not depend on insertion order or '
                  'on what was added and removed before), since other code iterates them '
                  'too. ' + MVN,
        'module': None,
        'tests': ['PropertyShardLeasesTest', 'SchemaStoreMapificationTest'],
        'modules': {'PropertyShardLeasesTest': 'community/kernel-api',
                    'SchemaStoreMapificationTest': 'community/record-storage-engine'},
    },
}
# the same bugs as T1 and T2, reported as a user would: symptoms, no class names
TASKS['T1b'] = dict(TASKS['T1'], prompt=(
    'Users report that Bolt connections that are being shut down (an idle timeout on the '
    'server, or the client closing while a request is still in flight) sometimes leave an '
    'internal error in the server log: a NullPointerException thrown while the server is '
    'still decoding the last message from that client. Find the cause and fix it. '
    'Afterwards a closed connection should keep reporting the protocol version it '
    'negotiated, and a connection that has not negotiated one yet should throw '
    'IllegalStateException("Connection has yet to select a protocol version") when asked '
    'for it, rather than return null. Make sure nothing relies on the old null. ' + MVN))
TASKS['T2b'] = dict(TASKS['T2'], prompt=(
    'With a transaction memory limit set (db.memory.transaction.max), the query '
    '`MATCH p = (:Person)-[:KNOWS*1..6]->(:Person) RETURN collect(p)` runs to the end and '
    'uses far more heap than the limit, while '
    '`MATCH (a:Person)-[r:KNOWS*1..6]->(b:Person) RETURN collect([a, r, b])` on the same '
    'data fails early with a memory limit error. Find why paths are under-counted and fix '
    'it, so that a path is estimated with its nodes and relationships however the runtime '
    'builds it. Building paths is a hot path; keep it cheap. ' + MVN))
# arm -> instruction given with --append-system-prompt (None: no graph on PATH)
ARMS = {'cli': cli.STEER_CLI_SECTION,     # the section `install --cli` wrote until 2026-12-08
        'usage': cli.STEER_CLI,           # one line that points to `codegraph --usage`
        'usage-task': cli.STEER_CLI,      # the same line, as the last paragraph of the task
        'baseline': None}
STEER_LINE = cli.STEER_CLI.split('\n', 2)[2].strip()     # the line without its heading


def sh(cmd, cwd, env=None, **kw):
    return subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True,
                          shell=isinstance(cmd, str), **kw)


def reset(repo):
    sh('git reset -q --hard HEAD && git clean -fdq -e target -e .codegraph', repo)
    for p in ('.mcp.json', '.claude', 'CLAUDE.md'):
        q = os.path.join(repo, p)
        if os.path.isdir(q):
            shutil.rmtree(q)


def tracked(repo, path):
    return sh(['git', 'ls-files', '--error-unmatch', path], repo).returncode == 0


def changed_modules(repo):
    changed = set()
    for p in sh('git diff --name-only', repo).stdout.split():
        m = os.path.dirname(p)
        while m and not os.path.exists(os.path.join(repo, m, 'pom.xml')):
            m = os.path.dirname(m)
        if m:
            changed.add(m)
    return changed


def hidden_tests(repo, task, hidden, changed):
    """Apply the fix's tests and run them; returns {test: passed}."""
    tk = TASKS[task]
    patch = os.path.join(hidden, task.rstrip('b') + '.patch')
    # the fix's tests over the agent's main code: a test file the agent edited too is
    # taken as it was, so that the two do not conflict
    files = re.findall(r'^\+\+\+ b/(\S+)', open(patch).read(), re.M)
    sh(['git', 'checkout', 'HEAD', '--'] + [f for f in files if tracked(repo, f)], repo)
    r = sh(['git', 'apply', patch], repo)
    if r.returncode:
        return {'apply_failed': r.stderr[-500:]}
    out = {}
    if changed:
        # install the modules the agent changed, so that the test module sees them
        r = sh('mvn -o -q -B install -DskipTests -Dspotless.check.skip=true -pl ' + ','.join(sorted(changed)), repo)
        if r.returncode:
            return {'build_failed': (r.stdout + r.stderr)[-1500:]}
    for t in tk['tests']:
        mod = tk['module'] or tk['modules'][t]
        r = sh(f'mvn -o -q -B test -Dspotless.check.skip=true -pl {mod} -Dtest={t} -Dsurefire.failIfNoSpecifiedTests=false',
               repo)
        out[t] = r.returncode == 0 or (r.stdout + r.stderr)[-1500:]
    return out


def steps(transcript):
    """The tool calls of one run, in order, with the shell command or the arguments."""
    rows, cost, turns = [], None, None
    op = gzip.open if transcript.endswith('.gz') else open
    for line in op(transcript, 'rt'):
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get('type') == 'assistant':
            for c in e['message'].get('content', []):
                if c.get('type') != 'tool_use':
                    continue
                name, inp = c['name'], c.get('input') or {}
                if name == 'Bash':
                    cmd = inp.get('command', '')
                    kind = []
                    if re.search(r'(?:^|[;&|(]\s*)codegraph\s', cmd):
                        kind.append('graph')
                    if re.search(r'(?:^|[;&|(\s])(?:grep|rg|ag|find)\s', cmd):
                        kind.append('grep')
                    if re.search(r'(?:^|[;&|(\s])mvn\s', cmd):
                        kind.append('mvn')
                    rows.append((','.join(kind) or 'bash', cmd))
                elif name in ('Grep', 'Glob'):
                    rows.append(('grep', f"{name} {inp.get('pattern')} {inp.get('path', '')}"))
                elif name == 'Read':
                    rows.append(('read', f"{inp.get('file_path')} {inp.get('offset', '')}"))
                elif name in ('Edit', 'Write', 'MultiEdit'):
                    rows.append(('edit', inp.get('file_path')))
                else:
                    rows.append((name, json.dumps(inp)[:200]))
        elif e.get('type') == 'result':
            cost, turns = e.get('total_cost_usd'), e.get('num_turns')
    return rows, cost, turns


def run(repo, out, task, arm, model, hidden, n=None):
    reset(repo)
    d = os.path.join(out, task, arm, f'run-{n}') if n else os.path.join(out, task, arm)
    os.makedirs(d, exist_ok=True)
    cfg = os.path.join(d, 'mcp.json')
    with open(cfg, 'w') as f:
        json.dump({'mcpServers': {}}, f)
    prompt = TASKS[task]['prompt']
    if arm == 'usage-task':
        prompt += '\n\n' + STEER_LINE
    cmd = ['claude', '-p', prompt, '--output-format', 'stream-json', '--verbose',
           '--model', model, '--max-turns', '200', '--mcp-config', cfg, '--strict-mcp-config',
           '--permission-mode', 'acceptEdits',
           '--allowedTools', 'Read,Grep,Glob,Bash,Edit,Write',
           '--disallowedTools', 'Agent,Task,WebSearch,WebFetch,Skill,TodoWrite,NotebookEdit']
    if ARMS[arm] and arm != 'usage-task':
        cmd += ['--append-system-prompt', ARMS[arm]]
    env = dict(os.environ)
    env.pop('CLAUDE_PROJECT_DIR', None)
    path = [x for x in env.get('PATH', '').split(os.pathsep) if os.path.realpath(x) != BIN]
    env['PATH'] = os.pathsep.join(([BIN] if ARMS[arm] else []) + path)
    tr = os.path.join(d, 'transcript.jsonl')
    t0 = time.time()
    with open(tr, 'w') as f:
        try:
            subprocess.run(cmd, cwd=repo, env=env, stdout=f, stderr=subprocess.DEVNULL,
                           timeout=3600)
        except subprocess.TimeoutExpired:
            pass
    wall = round(time.time() - t0)
    diff = sh('git diff', repo).stdout
    with open(os.path.join(d, 'patch.diff'), 'w') as f:
        f.write(diff)
    changed = changed_modules(repo)
    tests = hidden_tests(repo, task, hidden, changed)
    rows, cost, turns = steps(tr)
    kinds = [k for k, _ in rows]
    res = {'task': task, 'arm': arm, 'model': model, 'wall_s': wall, 'cost': cost,
           'turns': turns, 'hidden_tests': tests,
           'files': len(re.findall(r'^diff --git', diff, re.M)),
           'graph': sum('graph' in k for k in kinds), 'grep': sum('grep' in k for k in kinds),
           'read': kinds.count('read'), 'mvn': sum('mvn' in k for k in kinds)}
    with open(os.path.join(d, 'result.json'), 'w') as f:
        json.dump(res, f, indent=1)
    with open(os.path.join(d, 'steps.txt'), 'w') as f:
        for i, (k, c) in enumerate(rows, 1):
            f.write(f'{i:3} [{k}] {c}\n')
    with open(tr, 'rb') as a, gzip.open(tr + '.gz', 'wb') as b:
        shutil.copyfileobj(a, b)
    os.remove(tr)
    reset(repo)
    if changed:     # put the unchanged build of those modules back, for the next task
        sh('mvn -o -q -B install -DskipTests -Dspotless.check.skip=true -pl ' + ','.join(sorted(changed)), repo)
    print(json.dumps(res))
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('cmd', choices=['run', 'log'])
    ap.add_argument('args', nargs='+')
    ap.add_argument('--model', default='sonnet')
    ap.add_argument('--arm', default='cli', choices=list(ARMS))
    ap.add_argument('--runs', type=int, default=1)
    a = ap.parse_args()
    if a.cmd == 'log':
        d = a.args[0]
        rows, cost, turns = steps(os.path.join(d, 'transcript.jsonl.gz'))
        for i, (k, c) in enumerate(rows, 1):
            print(f'{i:3} [{k}] {c}')
        print(f'cost {cost} turns {turns}')
        return
    repo, out, tasks = os.path.abspath(a.args[0]), os.path.abspath(a.args[1]), a.args[2:]
    hidden = os.environ.get('HIDDEN', os.path.join(os.path.dirname(repo), 'hidden'))
    for t in tasks:
        for n in range(1, a.runs + 1):
            run(repo, out, t, a.arm, a.model, hidden, n if a.runs > 1 else None)


if __name__ == '__main__':
    main()
