#!/usr/bin/env python3
"""Unit checks for the pure helpers (run: python3 test_units.py)."""
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cg_bytecode as bc
import cg_stale

import importlib.machinery
import importlib.util
import shutil

_loader = importlib.machinery.SourceFileLoader(
    'codegraph_cli', os.path.join(os.path.dirname(os.path.abspath(__file__)), 'codegraph'))
cli = importlib.util.module_from_spec(importlib.util.spec_from_loader(_loader.name, _loader))
_loader.exec_module(cli)


def test_bytecode_names():
    assert bc.canon('a.Outer$Inner') == bc.canon('a.Outer.Inner') == bc.canon('a.Outer$.Inner')
    assert bc.canon('a.Foo$') == 'a.Foo'
    assert 'foo' in bc.source_names('foo$default')            # Kotlin default arguments
    assert 'foo' in bc.source_names('foo$default$2')          # Scala default arguments
    assert 'foo' in bc.source_names('foo$extension')          # Scala value class
    assert 'foo' in bc.source_names('foo$')                   # Scala trait forwarder
    assert 'tryTerminate' in bc.source_names('tryTerminate$ktor_io')   # Kotlin internal
    assert 'getMemory' in bc.source_names('getMemory-SK3TCg8')         # Kotlin value class
    assert '+=' in bc.source_names('$plus$eq')                # Scala operator
    assert bc.accessor_of('getUrl') == (['url', 'Url'], 'READS')
    assert bc.accessor_of('setBody') == (['body', 'Body'], 'WRITES')
    assert bc.accessor_of('count_$eq') == (['count'], 'WRITES')
    assert bc.accessor_of('protocol') == (['protocol'], 'READS')
    assert bc.readable('(ILjava/lang/String;[J)V', 'f') == 'f(int, String, long[])'
    assert bc.split_ref('a/b/C.name:(I)V', 'x.Y') == ('a.b.C', 'name', '(I)V')
    assert bc.split_ref('name:(I)V', 'x.Y') == ('x.Y', 'name', '(I)V')
    assert bc.RE_ANONFUN.match('$anonfun$bar$1').group(1) == 'bar'
    assert bc.SYNTHETIC.match('copy$default$3') and not bc.SYNTHETIC.match('copyTo')


def test_java_noise_unclosed_text_block():
    import cg_export
    # an unmatched """ followed by many lines once took exponential time
    text = 'String s = """\n' + 'x\n' * 40 + '"' * 2
    assert cg_export.RE_JAVA_NOISE.search(text).group(0) == '""'
    assert cg_export.RE_JAVA_NOISE.match('"""\na\n"""').end() == 9


def test_scala_package_object_names():
    # a.b.package$ and a.b.package are the package object of a.b: its type has the
    # package's own fqn, its members sit directly under it
    assert bc.canon('a.b.package$') == 'a.b'
    assert bc.canon('a.b.package') == 'a.b'
    assert bc.canon('a.b.package$Inner$') == 'a.b.Inner'
    # Scala 3 inline proxies are compiler-made, like default-argument getters
    assert bc.SYNTHETIC.match('testFun$proxy12$1')
    assert bc.SYNTHETIC.match('x$proxy3')
    assert not bc.SYNTHETIC.match('proxy1')


SCALA_TYPED = """package p

trait Base {
  def position: Int = 1
}

class Repo {
  def find(id: Int): Item = new Item(id)
}

class Item(val id: Int) {
  def render(prefix: String): String = prefix
  def size: Int = 1
}

class Other {
  def render(prefix: String): String = prefix
  def size: Int = 2
}

class Service(repo: Repo) extends Base {
  // other.render is only a comment
  def run(item: Item, other: Other): String = {
    val a = item.render("x")
    val b = repo.find(1).size
    a + b + position
  }
  def pattern(v: Int): Int = v match {
    case position => position
  }
}
"""


def test_scala_typed_calls():
    """Scala calls from source: declared receiver, call chain, bare parameterless member;
    nothing from a comment or a pattern binding (needs the indexer and relate)."""
    me = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'codegraph')
    try:
        cli.find_cbm(), cli.find_relate()
    except SystemExit:
        print('skip test_scala_typed_calls: no indexer or relate')
        return
    with tempfile.TemporaryDirectory() as d:
        os.makedirs(os.path.join(d, 'src', 'p'))
        with open(os.path.join(d, 'src', 'p', 'A.scala'), 'w') as f:
            f.write(SCALA_TYPED)
        env = dict(os.environ, CODEGRAPH_HOME=os.path.join(d, '.home'))
        run = lambda *c: subprocess.run(c, cwd=d, capture_output=True, text=True, env=env)
        run('git', 'init', '-q')
        run('git', '-c', 'user.email=t@t', '-c', 'user.name=t', 'commit', '-qm', 'a',
            '--allow-empty')
        run(me, 'index', d, '--no-bytecode')
        out = run(me, 'query', d, "MATCH (a:Method)-[r:INVOKES]->(b:Method) "
                  "RETURN a.fqn, b.fqn, r.strategy", '--raw').stdout
        edges = {tuple(l.strip().split(',')[:2]): l.strip().split(',')[2]
                 for l in out.splitlines() if l.startswith('  p.')}
        # the indexer's own name guess may already have this one
        assert ('p.Service.run', 'p.Item.render') in edges, out
        assert edges.get(('p.Service.run', 'p.Item.size')) == 'scala_call_chain', out
        assert edges.get(('p.Service.run', 'p.Base.position')) == 'scala_bare_member', out
        assert ('p.Service.run', 'p.Other.render') not in edges, out
        assert ('p.Service.run', 'p.Other.size') not in edges, out
        assert not [e for e in edges if e[0] == 'p.Service.pattern'], out


def test_staleness():
    with tempfile.TemporaryDirectory() as d:
        def git(*a):
            subprocess.run(['git', '-C', d, '-c', 'user.email=t@example.com', '-c', 'user.name=t']
                           + list(a), check=True, capture_output=True)
        git('init', '-q')
        for name in ('A.java', 'B.java', 'notes.txt'):
            with open(os.path.join(d, name), 'w') as f:
                f.write('class X {}\n')
        git('add', '-A')
        git('commit', '-qm', 'one')
        with open(os.path.join(d, 'B.java'), 'a') as f:       # dirty at index time
            f.write('// wip\n')
        meta = cg_stale.snapshot(d)
        assert list(meta['dirty']) == ['B.java']
        assert not cg_stale.state(d, meta)['stale']
        with open(os.path.join(d, 'A.java'), 'a') as f:       # edited after indexing
            f.write('// edit\n')
        with open(os.path.join(d, 'notes.txt'), 'a') as f:    # not source: ignored
            f.write('x\n')
        st = cg_stale.state(d, meta)
        assert st['stale'] and st['files'] == ['A.java'], st
        git('checkout', '-q', 'B.java')                       # indexed state was the dirty one
        assert cg_stale.state(d, meta)['files'] == ['A.java', 'B.java']
        git('commit', '-qam', 'two')
        st = cg_stale.state(d, meta)
        assert st['behind'] == 1 and st['files'] == ['A.java', 'B.java']
        text = cg_stale.describe(st, ['A.java'], 'hint')
        assert 'THIS ANSWER uses A.java' in text and '1 commit(s) newer' in text
        with open(os.path.join(d, 'C.java'), 'w') as f:       # new untracked source file
            f.write('class C {}\n')
        assert 'C.java' in cg_stale.state(d, meta)['files']
        # lines in the numbering of the indexed commit; an insertion counts as the line before
        assert cg_stale.changed_lines(d, meta['commit']) == {'A.java': [(1, 1)], 'notes.txt': [(1, 1)]}, \
            cg_stale.changed_lines(d, meta['commit'])


def test_instructions_block():
    """codegraph install: insert the block, replace an older one, keep the user's text."""
    with tempfile.TemporaryDirectory() as d:
        f = os.path.join(d, 'CLAUDE.md')
        assert cli.steer_file(f)                                  # new file
        assert open(f).read().count(cli.STEER_BEGIN) == 1
        assert not cli.steer_file(f)                              # second run: no change
        with open(f, 'w') as fh:
            fh.write('# Mine\n\nkeep me\n\n' + cli.STEER_BEGIN + '\nold text\n'
                     + cli.STEER_END + '\n\nalso mine\n')
        assert cli.steer_file(f)                                  # older block replaced
        text = open(f).read()
        assert text.startswith('# Mine\n\nkeep me\n') and text.rstrip().endswith('also mine')
        assert 'old text' not in text and text.count(cli.STEER_BEGIN) == 1
        assert '## Code graph' in text


def test_bytecode_paths():
    """Bytecode inputs: jar directories expand to their jars, and a refresh gets the
    paths the index run was given, as absolute paths."""
    with tempfile.TemporaryDirectory() as d:
        jars, classes = os.path.join(d, 'jars'), os.path.join(d, 'm', 'target', 'classes')
        os.makedirs(jars)
        os.makedirs(classes)
        for n in ('a.jar', 'a-sources.jar', 'b.jar'):
            open(os.path.join(jars, n), 'w').close()
        assert bc.expand([jars, classes]) == [os.path.join(jars, 'a.jar'),
                                              os.path.join(jars, 'b.jar'), classes]
        assert bc.discover(d) == [classes]
        argv = cli.refresh_argv(d, {'options': {'bytecode': [jars]}})
        assert argv[argv.index('--bytecode') + 1:] == [jars]
        argv = cli.refresh_argv(d, {'options': {'bytecode': []}})   # indexed with --no-bytecode
        assert argv[-1] == '--no-bytecode' and '--bytecode' not in argv
        argv = cli.refresh_argv(d, {'options': {'bytecode': None}})
        assert '--bytecode' not in argv and '--no-bytecode' not in argv


def test_relate_version():
    """Relate older than RELATE_MIN stops codegraph; newer or unreadable does not."""
    with tempfile.TemporaryDirectory() as d:
        fake = os.path.join(d, 'relate')
        for out, ok in (('Relate v1.4.9', False), ('Relate v1.5.0', True),
                        ('Relate v2.0.1', True), ('no version here', True)):
            with open(fake, 'w') as f:
                f.write(f'#!/bin/sh\necho "{out}"\n')
            os.chmod(fake, 0o755)
            try:
                cli.check_relate_version(fake)
                passed = True
            except SystemExit:
                passed = False
            assert passed == ok, out


def test_path_tool():
    """The `path` MCP tool on a three-method graph (needs `relate`; skipped without it)."""
    relate = shutil.which('relate') or os.path.expanduser('~/.local/bin/relate')
    if not os.path.exists(relate):
        print('skip test_path_tool: relate not found')
        return
    import cg_mcp
    with tempfile.TemporaryDirectory() as d:
        p = cli.paths(d)
        os.makedirs(p['base'])
        subprocess.run([relate, '-d', p['graph'],
                        "CREATE (t:Type:Class {name:'A', fqn:'p.A', path:'A.java', startLine:1, endLine:7})"
                        "-[:DECLARES]->(a:Method {name:'run', fqn:'p.A.run', sig:'p.A.run', path:'A.java', startLine:3, endLine:6}),"
                        "(b:Method {name:'step', fqn:'p.B.step', sig:'p.B.step', path:'B.java', startLine:5}),"
                        "(c:Method {name:'done', fqn:'p.C.done', sig:'p.C.done', path:'C.java', startLine:7}),"
                        "(a)-[:INVOKES {line:4}]->(b), (b)-[:INVOKES {line:6}]->(c)"],
                       check=True, capture_output=True, env=cli.ENV)
        with open(p['meta'], 'w') as f:
            f.write('{}')
        tools = cg_mcp.Tools(d, p, cg_mcp.Relate(relate, p))
        out = tools.path({'from': 'p.A.run', 'to': 'p.C.done'})
        chain = out[out.index('Shortest chain: 2 call(s)'):]
        assert chain.index('p.A.run  A.java:3') < chain.index('calls p.B.step  at A.java:4') \
            < chain.index('calls p.C.done  at B.java:6'), out
        out = tools.path({'from': 'p.C.done', 'to': 'p.A.run'})
        assert 'No chain of calls' in out, out


def test_cli_arguments():
    """The graph tools as commands: positionals, flags, and what is refused."""
    pa = cli.parse_tool_args
    assert pa('usages', ['A.b', 'block', '--no-tests', '--limit', '5', '--path=core/src']) == \
        (None, {'symbol': 'A.b', 'context': 'block', 'include_tests': False, 'limit': 5,
                'path': 'core/src'})
    assert pa('usages', ['-C', '/r', 'A.b', '3', '--suspected']) == \
        ('/r', {'symbol': 'A.b', 'context': '3', 'suspected': True})
    assert pa('path', ['A.run', 'C.done', '--max-depth', '4', '--include-tests']) == \
        (None, {'from': 'A.run', 'to': 'C.done', 'max_depth': 4, 'include_tests': True})
    assert pa('impact', ['--files', 'a/A.java,b/B.java'])[1] == {'files': ['a/A.java', 'b/B.java']}
    assert pa('query', ['RETURN $n', '--params', '{"n": 1}'])[1] == \
        {'query': 'RETURN $n', 'params': {'n': 1}}
    assert pa('query', [])[1] == {}
    for cmd, bad in (('usages', ['A.b', 'blok']), ('usages', ['A.b', '--nope']),
                     ('usages', ['A.b', '--limit', 'x']), ('find', ['a', 'b']),
                     ('usages', ['A.b', '--limit'])):
        try:
            pa(cmd, bad)
            assert False, (cmd, bad)
        except ValueError:
            pass
    for cmd in cli.CLI_TOOLS:
        assert cli.tool_usage(cmd) in cli.tool_help(cmd)


def test_cli_commands():
    """usages/path/query from the shell against a small graph: the cold-start note on the
    first call only, the schema for an empty `query`, the no-index answer, stop, and the
    idle watcher (needs `relate`; skipped without it)."""
    import time
    relate = shutil.which('relate') or os.path.expanduser('~/.local/bin/relate')
    if not os.path.exists(relate):
        print('skip test_cli_commands: relate not found')
        return
    me = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'codegraph')

    def run(d, *args, idle='15'):
        env = dict(os.environ, CODEGRAPH_IDLE_MIN=idle, CODEGRAPH_COLD_NOTE='1')
        env.pop('CODEGRAPH_HOME', None)
        env.pop('CODEGRAPH_SHARED', None)
        r = subprocess.run([sys.executable, me] + list(args), cwd=d, capture_output=True,
                           text=True, env=env)
        return r.returncode, r.stdout, r.stderr

    with tempfile.TemporaryDirectory() as d:
        rc, out, _ = run(d, 'usages', 'p.B.step')
        assert rc == 3 and out.startswith('[no index]') and 'codegraph index' in out, out
        rc, out, _ = run(d, 'start')
        assert rc == 3 and out.startswith('[no index]'), out
        p = cli.paths(os.path.realpath(d))
        os.makedirs(p['base'])
        subprocess.run([relate, '-d', p['graph'],
                        "CREATE (t:Type:Class {name:'A', fqn:'p.A', path:'A.java', startLine:1, endLine:7})"
                        "-[:DECLARES]->(a:Method {name:'run', fqn:'p.A.run', sig:'p.A.run', path:'A.java', startLine:3, endLine:6}),"
                        "(b:Method {name:'step', fqn:'p.B.step', sig:'p.B.step', path:'B.java', startLine:5}),"
                        "(c:Method {name:'done', fqn:'p.C.done', sig:'p.C.done', path:'C.java', startLine:7}),"
                        "(a)-[:INVOKES {line:4}]->(b), (b)-[:INVOKES {line:6}]->(c)"],
                       check=True, capture_output=True, env=cli.ENV)
        with open(p['meta'], 'w') as f:
            f.write('{}')
        with open(os.path.join(d, 'A.java'), 'w') as f:
            f.write('public class A {\n    // runs\n    @Override\n    public void run() {\n'
                    '        new B().step();\n    }\n}\n')
        try:
            rc, out, _ = run(d)                       # codegraph alone: the short usage
            assert rc == 0 and out.startswith('codegraph answers') and '--help' in out, out
            rc, out2, _ = run(d, '--usage')
            assert out2 == out, out2
            rc, out, _ = run(d, '--help')
            assert 'Manage:' in out, out
            rc, out, err = run(d, 'find', 'p.A.run', 'line')
            assert rc == 0 and '    4 |     public void run() {' in out and '@Override' not in out, out + err
            assert '[cold start]' in out, out          # the first call starts the server
            rc, out, err = run(d, 'find', 'p.A.run', 'block', '--output', 'grep')
            assert 'A.java-3-    @Override' in out and 'A.java:4:    public void run() {' in out \
                and 'A.java-6-    }' in out, out + err
            rc, out, err = run(d, 'find', 'A')        # a type: declaration and members
            assert '     1 | public class A {' in out and 'Members (1):' in out \
                and '    4 |     public void run() {' in out, out + err
            rc, out, err = run(d, 'find', 'A', 'none')
            assert 'Members' not in out and 'p.A' in out, out + err
            rc, out, err = run(d, 'path', 'p.A.run', 'p.C.done')
            assert rc == 0 and 'Shortest chain: 2 call(s)' in out, out + err
            rc, out, err = run(d, 'path', 'p.A.run', 'p.C.done')
            assert rc == 0 and 'Shortest chain' in out and '[cold start]' not in out, out + err
            rc, out, err = run(d, 'query', 'MATCH (m:Method) RETURN count(m) AS n')
            assert rc == 0 and out.split('\n')[:2] == ['n', '3'], out + err
            rc, out, err = run(d, 'query')
            assert rc == 0 and 'INVOKES' in out and 'MATCH' in out, out + err
            rc, out, err = run(d, 'usages', 'p.Nope.nothing')
            assert rc == 1 and out.startswith('No symbol matches'), out + err    # as grep does
            rc, out, err = run(d, 'usages', 'p.C.done', 'none')
            assert rc == 0 and 'p.B.step' in out and '[cold start]' not in out, out + err
            rc, out, _ = run(d, 'start')
            assert rc == 0 and 'already running' in out, out
            rc, out, _ = run(d, 'stop')
            assert rc == 0 and out.startswith('stopped'), out
            rc, out, _ = run(d, 'stop')
            assert 'no graph server is running' in out, out
            # nothing else stops a server the CLI started: the watcher does, when idle
            rc, out, _ = run(d, 'start', idle='0.02')
            assert rc == 0 and 'started in' in out, out
            import json as _json
            pid = _json.load(open(os.path.join(p['base'], 'server.json')))['pid']
            for _ in range(100):
                try:
                    os.kill(pid, 0)
                except OSError:
                    break
                time.sleep(0.1)
            else:
                assert False, 'the idle graph server was not stopped'
        finally:
            run(d, 'stop')


def test_usages_ambiguous():
    """`usages` of a name that fits a few declarations: one section for each, the source
    budget shared; the list of candidates when there are many (needs `relate`; skipped
    without it)."""
    relate = shutil.which('relate') or os.path.expanduser('~/.local/bin/relate')
    if not os.path.exists(relate):
        print('skip test_usages_ambiguous: relate not found')
        return
    import cg_mcp
    with tempfile.TemporaryDirectory() as d:
        for n in 'AB':
            with open(os.path.join(d, n + '.java'), 'w') as f:
                f.write('class %s {\n    void run() {\n        Util.isEmpty("%s");\n    }\n}\n'
                        % (n, 'x' * 80))
        p = cli.paths(d)
        os.makedirs(p['base'])
        subprocess.run([relate, '-d', p['graph'],
                        "CREATE (:Type:Class {name:'Util', fqn:'p.Util', path:'p/Util.java', startLine:1}),"
                        "(:Type:Class {name:'Util', fqn:'q.Util', path:'q/Util.java', startLine:1}),"
                        "(:Method:Constructor {name:'Util', fqn:'p.Util.Util', params:'()', path:'p/Util.java', startLine:2}),"
                        "(s:Method {name:'isEmpty', fqn:'p.Util.isEmpty', params:'(String)', arity:1, path:'p/Util.java', startLine:3}),"
                        "(o:Method {name:'isEmpty', fqn:'p.Util.isEmpty', params:'(Object[], int)', arity:2, path:'p/Util.java', startLine:5}),"
                        "(c:Method {name:'isEmpty', fqn:'q.Util.isEmpty', params:'(CharSequence)', arity:1, path:'q/Util.java', startLine:7}),"
                        "(a:Method {name:'run', fqn:'p.A.run', path:'A.java', startLine:2}),"
                        "(b:Method {name:'run', fqn:'q.B.run', path:'B.java', startLine:2}),"
                        "(t:Method {name:'run', fqn:'t.T.run', path:'src/test/T.java', startLine:2}),"
                        "(:Type:Class {name:'Solo', fqn:'p.Solo', path:'p/Solo.java', startLine:1}),"
                        "(:Method:Constructor {name:'Solo', fqn:'p.Solo.Solo', params:'()', path:'p/Solo.java', startLine:2}),"
                        "(:Method:Constructor {name:'Solo', fqn:'p.Solo.Solo', params:'(int)', path:'p/Solo.java', startLine:3}),"
                        "(a)-[:INVOKES {line:3, origin:'both', confidence:1.0}]->(s),"
                        "(b)-[:INVOKES {line:3, origin:'both', confidence:1.0}]->(c),"
                        "(t)-[:INVOKES {line:9, origin:'both', confidence:1.0}]->(c)"],
                       check=True, capture_output=True, env=cli.ENV)
        subprocess.run([relate, '-d', p['graph'],
                        "UNWIND range(1, 5) AS i CREATE (:Method {name:'get', "
                        "fqn:'p.G' + toString(i) + '.get', params:'()', path:'G.java', startLine:i})"],
                       check=True, capture_output=True, env=cli.ENV)
        with open(p['meta'], 'w') as f:
            f.write('{}')
        tools = cg_mcp.Tools(d, p, cg_mcp.Relate(relate, p))
        # one type and its constructors is the type, not a choice (the most common ask)
        out = tools.usages({'symbol': 'Solo', 'context': 'none'})
        assert out.startswith('class p.Solo  p/Solo.java:1') and '=== 1 of' not in out \
            and 'ask for `p.Solo.Solo()`' in out, out
        out = tools.usages({'symbol': 'Util.isEmpty', 'context': 'none'})
        first, _, rest = out.partition('\n')
        assert first.startswith("'Util.isEmpty' matches 3 different methods.") \
            and 'not one result' in first and '`p.Util.isEmpty(String)`' in first, out
        h = [rest.index(f'=== {i} of 3: method {m}  {at} ===') for i, m, at in (
            (1, 'p.Util.isEmpty(String)', 'p/Util.java:3'),
            (2, 'p.Util.isEmpty(Object[], int)', 'p/Util.java:5'),
            (3, 'q.Util.isEmpty(CharSequence)', 'q/Util.java:7'))]
        assert h == sorted(h) and "=== end of the 3 sections for 'Util.isEmpty' ===" in rest, out
        one, two, three = rest[h[0]:h[1]], rest[h[1]:h[2]], rest[h[2]:]
        # each caller under the declaration it calls, and nowhere else
        assert 'p.A.run | A.java:3' in one and 'q.B.run' not in one, out
        assert 'No callers found' in two and '.run' not in two, out
        assert 'q.B.run | B.java:3' in three and 't.T.run' in three and 'p.A.run' not in three, out
        # the options hold for every section
        out = tools.usages({'symbol': 'Util.isEmpty', 'context': 'none', 'include_tests': False})
        assert 'q.B.run' in out and 'p.A.run' in out and 't.T.run' not in out, out
        out = tools.usages({'symbol': 'Util.isEmpty', 'context': 'none', 'path': 'B.java'})
        assert 'q.B.run' in out and 'p.A.run' not in out and 't.T.run' not in out, out
        # `args`: the overloads with that many parameters
        out = tools.usages({'symbol': 'Util.isEmpty', 'context': 'none', 'args': 1})
        assert 'matches 2 different methods with 1 parameter(s) (1 more' in out \
            and '=== 2 of 2: method q.Util.isEmpty(CharSequence)' in out \
            and '(Object[], int)' not in out, out
        out = tools.usages({'symbol': 'Util.isEmpty', 'context': 'none', 'args': 2})
        assert '=== 1 of 1: method p.Util.isEmpty(Object[], int)' in out and 'q.Util' not in out, out
        # one source budget for the whole answer, not one for each section
        keep = cg_mcp.CONTEXT_CHARS
        try:
            cg_mcp.CONTEXT_CHARS = 400
            out = tools.usages({'symbol': 'Util.isEmpty', 'context': 'line'})
            assert out.count('Util.isEmpty("xxx') == 2 and 'source not shown' not in out, out
            cg_mcp.CONTEXT_CHARS = 150          # one call line is about 110 characters
            out = tools.usages({'symbol': 'Util.isEmpty', 'context': 'line'})
            assert out.count('Util.isEmpty("xxx') < 2 and 'source not shown' in out, out
        finally:
            cg_mcp.CONTEXT_CHARS = keep
        # what was one answer stays one: a fqn with its overloads, one overload
        out = tools.usages({'symbol': 'p.Util.isEmpty', 'context': 'none'})
        assert out.startswith('method p.Util.isEmpty: 2 overloads') and '===' not in out, out
        out = tools.usages({'symbol': 'Util.isEmpty(CharSequence)', 'context': 'none'})
        assert out.startswith('method q.Util.isEmpty') and '===' not in out, out
        # two types of one name: their constructors are not sections
        out = tools.usages({'symbol': 'Util', 'context': 'none'})
        assert out.startswith("'Util' matches 2 different types.") \
            and '=== 1 of 2: class p.Util  p/Util.java:1 ===' in out \
            and '=== 2 of 2: class q.Util  q/Util.java:1 ===' in out \
            and 'The 1 constructor(s)' in out and '`p.Util.Util()`' in out, out
        # many candidates: the list, as before; the other tools get the list for a few too
        out = tools.usages({'symbol': 'get'})
        assert out.startswith("'get' is ambiguous (5 matches). Call again with one of these "
                              "fqns:\nmethod p.G1.get()  G.java:1"), out
        out = tools.path({'from': 'Util.isEmpty', 'to': 'p.A.run'})
        assert 'is ambiguous (3 matches)' in out and '===' not in out, out


def test_stale_class_files():
    """Class files older than their source are left out of the merge (needs the indexer,
    relate and a JDK; skipped without them)."""
    me = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'codegraph')
    try:
        cli.find_cbm(), cli.find_relate()
    except SystemExit:
        print('skip test_stale_class_files: no indexer or relate')
        return
    if not shutil.which('javac'):
        print('skip test_stale_class_files: no javac')
        return
    with tempfile.TemporaryDirectory() as d:
        src = os.path.join(d, 'src', 'p')
        os.makedirs(src)
        a = os.path.join(src, 'A.java')
        with open(a, 'w') as f:
            f.write('package p;\npublic class A { void f(java.nio.channels.FileChannel c) '
                    'throws Exception { c.force(true); } }\n')
        run = lambda *c: subprocess.run(c, cwd=d, capture_output=True, text=True)
        run('git', 'init', '-q')
        run('git', '-c', 'user.email=t@t', '-c', 'user.name=t', 'commit', '-qm', 'a',
            '--allow-empty')
        with open(os.path.join(d, 'pom.xml'), 'w') as f:       # XML is parsed by the indexer too
            f.write('<?xml version="1.0"?>\n<project>\n  <groupId>g</groupId>\n'
                    '  <artifactId>a</artifactId>\n</project>\n')
        run('javac', '-d', 'target/classes', 'src/p/A.java')
        q = "MATCH (:Method {name:'f'})-[:INVOKES]->(c) RETURN c.name"
        run(me, 'index', d)
        assert 'force' in run(me, 'query', d, q, '--raw').stdout
        # only JVM source declares types: no node for a pom.xml element
        types = run(me, 'query', d, 'MATCH (t:Type) WHERE NOT t:External RETURN t.fqn', '--raw').stdout
        assert 'p.A' in types and 'groupId' not in types and 'project' not in types, types
        os.utime(a, (os.path.getmtime(a) + 100,) * 2)          # edited after the build
        run(me, 'refresh', d)
        assert 'force' not in run(me, 'query', d, q, '--raw').stdout
        meta = cli.read_meta(d)
        assert meta['bytecode_stale_files'] == ['src/p/A.java'], meta.get('bytecode_stale_files')
        assert cg_stale.source_only_note(meta, ['src/p/A.java']).startswith('[source only]')
        assert cg_stale.source_only_note(meta, []) == ''


def test_module_without_class_files():
    """Compiled code calling into a module that was not built points at the source type,
    not at an external twin of it. A supertype the class file does not have is dropped.
    (Needs the indexer, relate and a JDK; skipped without them.)"""
    me = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'codegraph')
    try:
        cli.find_cbm(), cli.find_relate()
    except SystemExit:
        print('skip test_module_without_class_files: no indexer or relate')
        return
    if not shutil.which('javac'):
        print('skip test_module_without_class_files: no javac')
        return
    with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as elsewhere:
        files = {
            'lib/src/main/java/q/Lib.java':
                'package q;\npublic class Lib extends Base { public int size; '
                'public Lib(int n) {} public void work() {} }\n',
            'lib/src/main/java/q/Base.java':
                'package q;\npublic class Base { public void inherited() {} }\n',
            'app/src/main/java/p/App.java':
                'package p;\nimport q.Lib;\npublic class App { void run() { Lib l = new Lib(1); '
                'l.work(); l.inherited(); l.size = 2; } }\n'}
        for rel, text in files.items():
            os.makedirs(os.path.dirname(os.path.join(d, rel)), exist_ok=True)
            with open(os.path.join(d, rel), 'w') as f:
                f.write(text)
        run = lambda *c: subprocess.run(c, cwd=d, capture_output=True, text=True)
        run('git', 'init', '-q')
        run('git', '-c', 'user.email=t@t', '-c', 'user.name=t', 'commit', '-qm', 'a',
            '--allow-empty')
        env = {k: v for k, v in os.environ.items() if k not in ('JAVA_TOOL_OPTIONS', '_JAVA_OPTIONS')}
        subprocess.run(['javac', '-d', elsewhere, 'lib/src/main/java/q/Lib.java',
                        'lib/src/main/java/q/Base.java'], cwd=d, check=True, env=env)
        subprocess.run(['javac', '-cp', elsewhere, '-d', 'app/target/classes',
                        'app/src/main/java/p/App.java'], cwd=d, check=True, env=env)
        r = run(me, 'index', d)
        q = lambda c: run(me, 'query', d, c, '--raw').stdout
        got = q("MATCH (:Method {name:'run'})-[r]->(x) WHERE NOT x:External "
                "RETURN type(r) + ' ' + x.fqn")
        for want in ('INVOKES q.Lib.work', 'INVOKES q.Base.inherited', 'INVOKES q.Lib.Lib',
                     'CREATES q.Lib', 'WRITES q.Lib.size'):
            assert want in got, (want, got, r.stderr[-800:])
        assert 'q.' not in q("MATCH (x:External) WHERE x.fqn STARTS WITH 'q.' RETURN x.fqn")


def test_contradicted_source_call():
    """A source call edge guessed from the assignment's declared type is dropped when the
    class file calls a same-named method of an unrelated type at that line.
    (Needs the indexer, relate and a JDK; skipped without them.)"""
    me = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'codegraph')
    try:
        cli.find_cbm(), cli.find_relate()
    except SystemExit:
        print('skip test_contradicted_source_call: no indexer or relate')
        return
    if not shutil.which('javac'):
        print('skip test_contradicted_source_call: no javac')
        return
    src = (
        'package p;\nimport java.util.Map;\n'
        'interface Command { void serialize(int channel); }\n'
        'class NodeCommand implements Command { public void serialize(int channel) {} }\n'
        'class MutableNode { NodeCommand serialize(long id, int ctx) { return new NodeCommand(); } }\n'
        'class Mutation { MutableNode node = new MutableNode(); }\n'
        'public class G {\n'
        '    void extract(Map<Long, Mutation> updates) {\n'
        '        for (var keyValue : updates.entrySet()) {\n'
        '            var mutation = keyValue.getValue();\n'
        '            NodeCommand node = mutation.node.serialize(keyValue.getKey(), 2);\n'
        '            Command c = node;\n'
        '            c.serialize(1);\n'
        '        }\n'
        '    }\n'
        '}\n')
    with tempfile.TemporaryDirectory() as d:
        d = os.path.realpath(d)
        os.makedirs(os.path.join(d, 'src/main/java/p'))
        with open(os.path.join(d, 'src/main/java/p/G.java'), 'w') as f:
            f.write(src)
        run = lambda *c: subprocess.run(c, cwd=d, capture_output=True, text=True)
        run('git', 'init', '-q')
        run('git', '-c', 'user.email=t@t', '-c', 'user.name=t', 'commit', '-qm', 'a',
            '--allow-empty')
        env = {k: v for k, v in os.environ.items() if k not in ('JAVA_TOOL_OPTIONS', '_JAVA_OPTIONS')}
        subprocess.run(['javac', '-d', 'target/classes', 'src/main/java/p/G.java'], cwd=d,
                       check=True, env=env)
        r = run(me, 'index', d)
        got = run(me, 'query', d, "MATCH (:Method {name:'extract'})-[:INVOKES]->(m) "
                  "WHERE m.name = 'serialize' RETURN m.fqn", '--raw').stdout
        assert 'p.MutableNode.serialize' in got, (got, r.stderr[-800:])
        assert 'p.Command.serialize' in got, (got, r.stderr[-800:])      # an override: kept
        assert 'p.NodeCommand.serialize' not in got, got
        # index compacted the indexer database away: --reuse-index warns and indexes
        r = run(me, 'index', d, '--reuse-index')
        assert r.returncode == 0 and 'no indexer database to reuse' in r.stderr, r.stderr[-800:]


def test_source_accuracy():
    both, bc_, src = {'origin': 'both'}, {'origin': 'bytecode'}, {'origin': 'source'}
    idx = {t: {} for t in ('INVOKES', 'READS', 'WRITES', 'EXTENDS', 'IMPLEMENTS')}
    idx['INVOKES'] = {(1, 2): both, (1, 3): both, (1, 4): bc_, (1, 'xm:java.X.y'): bc_,
                      (5, 2): src, (5, 6): {}}            # {}: not out of compiled code
    idx['READS'] = {(1, 7): both, (1, 9): {'origin': 'inlined'}}  # a constant: not counted
    lang = {1: 'java', 5: 'java'}.get
    acc = bc.source_accuracy(idx, {(1, 8)}, lang)['java']
    assert acc['calls']['found'] == round(2 / 3, 4)           # JDK targets do not count
    assert acc['calls']['confirmed'] == 0.5                   # one dropped, one 'source'
    assert acc['reads'] == {'found': 1.0, 'confirmed': 1.0, 'compiler': 1}
    assert 'writes' not in acc

def test_git_log_cache():
    """The cached git log plus the new commits equals a full log, also after a rewrite."""
    import cg_export
    from collections import Counter
    with tempfile.TemporaryDirectory() as d:
        run = lambda *c: subprocess.run(c, cwd=d, capture_output=True, text=True, check=True)
        run('git', 'init', '-q')
        def commit(name):
            with open(os.path.join(d, name), 'w') as f:
                f.write(name)
            run('git', 'add', name)
            run('git', '-c', 'user.email=t@t', '-c', 'user.name=t', 'commit', '-qm', name)
        commit('a')
        commit('b')
        ex = cg_export.Exporter.__new__(cg_export.Exporter)
        ex.repo, ex.max_commits, ex.stats = d, 0, Counter()
        ex.git_cache = os.path.join(d, '.cache')
        full = lambda: cg_export.git(d, *cg_export.GIT_LOG_ARGS)
        assert ex.git_log() == full()
        commit('c')
        assert ex.git_log() == full() and ex.stats['git_log_new_only'] == 1
        assert ex.git_log() == full() and ex.stats['git_log_cached'] == 1
        run('git', 'reset', '-q', '--hard', 'HEAD~2')        # history rewritten
        commit('d')
        assert ex.git_log() == full()


def test_git_renames():
    """Older commits count for the file's current path; a re-created path is a new file."""
    import cg_export
    from collections import Counter
    ex = cg_export.Exporter.__new__(cg_export.Exporter)
    ex.stats = Counter()
    alias = {}
    log = [                                  # newest first
        'M\tsrc/b/C.java',
        'A\tsrc/a/C.java',                  # a new file where C used to be
        'R100\tsrc/a/C.java\tsrc/b/C.java',
        'M\tsrc/a/C.java\nM\tother.txt',
        'R090\tsrc/old/C.java\tsrc/a/C.java',
        'M\tsrc/old/C.java',
    ]
    got = [ex.current_paths(b, alias) for b in log]
    assert got == [['src/b/C.java'], ['src/a/C.java'], ['src/b/C.java'],
                   ['src/b/C.java', 'other.txt'], ['src/b/C.java'], ['src/b/C.java']], got


def test_scala_bases():
    import cg_export
    f = cg_export.scala_bases
    assert f('extends IntermediateRepresentation') == ['IntermediateRepresentation']
    assert f('extends NodeLogicalLeafPlan(idGen)\n    with IndexedPropertyProvidingPlan') == \
        ['NodeLogicalLeafPlan', 'IndexedPropertyProvidingPlan']
    assert f('extends LogicalPlans.Mapper[Seq[LogicalPlan]]') == ['LogicalPlans.Mapper']
    assert f('extends A(x, f(y)) with B[C with D] with E { self: F => }') == ['A', 'B', 'E']
    assert f('extends _root_.routes.Product') == ['routes.Product']


def test_service_providers():
    import cg_export
    from collections import Counter, defaultdict
    with tempfile.TemporaryDirectory() as d:
        svc = os.path.join(d, 'classes', 'META-INF', 'services')
        os.makedirs(svc)
        with open(os.path.join(svc, 'p.Ext'), 'w') as f:
            f.write('# comment\np.impl.A\np.impl.B # trailing\nx.Unknown\n')
        ex = cg_export.Exporter.__new__(cg_export.Exporter)
        ex.repo, ex.files, ex.bytecode_paths = d, {}, [os.path.join(d, 'classes')]
        ex.type_by_fqn = {'p.Ext': 1, 'p.impl.A': 2, 'p.impl.B': 3}
        ex.rel_rows, ex.stats = defaultdict(list), Counter()
        ex.service_providers()
        assert sorted((s, t) for s, t, _ in ex.rel_rows['PROVIDED_BY']) == [(1, 2), (1, 3)]
        assert ex.stats['service_provider_lines'] == 3


def test_java_overload_parsing():
    import cg_export as e
    src = ['    long write(long id, long[] buf, int[] len, int n, int total)', '  throws IOException;',
           '  x = s.write(0, new long[] {a, b}, new int[] {4, 8}, f(a, b), 3); y.write(Map.<A, B>of(), "a,b")',
           '  @Override public void foo(final Map<String, List<Integer>> m, @Nullable String... rest) {',
           '  write(', '      1,', '      (a, b) -> a + b);', '  write()']
    sig, types, va = e.java_decl_params(src, 1, 'write')
    assert types == ('long', 'long[]', 'int[]', 'int', 'int') and not va, types
    assert e.java_call_argcs(src, 3, 'write') == {2, 5}
    assert e.java_decl_params(src, 4, 'foo')[2] is True
    assert e.java_call_argcs(src, 5, 'write') == {2}
    assert e.java_call_argcs(src, 8, 'write') == {0}
    assert e.java_call_argcs(['c.m(p ->', '  p.add(A.B, "x", t));'], 1, 'm') == {1}
    assert e.java_call_argcs(['f(a < b, c > d, x -> x)'], 1, 'f') == {3}


def test_java_declarations():
    import cg_export as e
    assert e.norm_type('final java.util.Map<K, List<V>>') == 'finaljava.util.Map'.rsplit('.', 1)[-1]
    assert e.norm_type('Map.Entry<K, V>[]') == 'Entry[]' and e.norm_type('String...') == 'String[]'
    src = ['  /** remove() it */', '  @Ann("x") // remove() always', '  public static <T> T[] remove(',
           '      final T[] array, int index) {']
    assert e.java_decl_params(src, 1, 'remove')[1] == ('T[]', 'int')
    assert e.java_decl_return(src, 1, 'remove') == 'T[]'
    assert e.java_decl_return(['  public Fmt(int w) {'], 1, 'Fmt') == ''
    doc = ['  /**', '   * Pads it.', '   * @param v what', '   */', '  @Override', '  void f(int v) {}',
           '  /* not doc */', '  void g() {}']
    assert e.doc_comment_above(doc, 6) == 'Pads it. @param v what' and e.doc_comment_above(doc, 5) \
        == 'Pads it. @param v what' and e.doc_comment_above(doc, 8) == ''
    assert e.java_decl_return(['  Map<String, List<X>> get() {'], 1, 'get') == 'Map<String, List<X>>'
    assert e.norm_type('a.Index.Create[]', True) == 'a.Index.Create[]'
    sc = ['  def field[T](name: String)(implicit typ: Manifest[T]): Field = Field(typeRef(typ), name)(None)',
          '  def field(typ: Ref, name: String): Field = Field(typ, name)(None)',
          '  def size: Int = 3',
          '  def size(x: Int) = x',
          '  fun <T> List<T>.pick(n: Int = 3, vararg xs: String): (Int) -> String where T : Any {',
          '  def f(g: Int => String): Map[String, Int] = {']
    assert e.colon_decl_params(sc, 1, 'field', 1)[:2] == (
        '(name: String)(implicit typ: Manifest[T])', ('String', 'Manifest[T]'))
    assert e.colon_decl_params(sc, 2, 'field', 2)[1] == ('Ref', 'String')
    assert e.colon_decl_params(sc, 3, 'size', 3)[1] == ()
    assert e.colon_decl_params(sc, 3, 'field', 3) is None     # not in these lines
    assert e.colon_decl_params(sc, 5, 'pick', 5)[1:] == (('Int', 'String...'), True)
    assert [e.colon_decl_return(sc, i, n, i) for i, n in
            ((1, 'field'), (3, 'size'), (4, 'size'), (5, 'pick'), (6, 'f'))] == [
        'Field', 'Int', '', '(Int) -> String', 'Map[String, Int]']


def test_split_overloads():
    """One node per declaration: edges out by line, calls in by the compiler's descriptor
    or by the number of arguments written, OVERRIDES by parameter types."""
    import cg_export
    from collections import Counter, defaultdict
    with tempfile.TemporaryDirectory() as d:
        with open(os.path.join(d, 'A.java'), 'w') as f:
            f.write('class A {\n'                       # 1
                    '  String f(int v) {\n'             # 2
                    '    return f(v, true);\n'          # 3
                    '  }\n'                             # 4
                    '  String f(int v, boolean p) {\n'  # 5
                    '    return U.pad(v);\n'            # 6
                    '  }\n'                             # 7
                    '  String f(String s) {\n'          # 8
                    '    return s;\n'                   # 9
                    '  }\n'                             # 10
                    '  void use(String s) {\n'          # 11
                    '    f(1); f(s);\n'                 # 12
                    '  }\n'                             # 13
                    '}\n')
        for bytecode in (False, True):
            ex = cg_export.Exporter.__new__(cg_export.Exporter)
            ex.repo, ex.stats, ex.rel_rows = d, Counter(), defaultdict(list)
            var = [{'start_line': a, 'end_line': b} for a, b in ((2, 4), (5, 7), (8, 10))]
            ex.nodes = {1: ['Class', 'A', 'A', 'A.java', 1, 14, {}],
                        2: ['Method', 'f', 'A.f', 'A.java', 8, 10,
                            {'variants': var, 'signature': '(String s)', 'docstring': 'doc'}],
                        3: ['Method', 'use', 'A.use', 'A.java', 11, 13, {'signature': '(String s)'}],
                        4: ['Method', 'pad', 'U.pad', 'U.java', 1, 1, {}],
                        5: ['Method', 'f', 'B.f', 'A.java', 20, 22, {'signature': '(String x)'}]}
            ex.kind = {1: 'type', 2: 'method', 3: 'method', 4: 'method', 5: 'method'}
            ex.parent, ex.fqn = {2: 1, 3: 1}, {1: 'A', 2: 'A.f', 3: 'A.use', 4: 'U.pad', 5: 'B.f'}
            ex.bytecode = None
            ex.read_declarations()
            assert len(ex.decls[2]) == 3
            ex.add_rel('DECLARES', 1, 2)
            ex.add_rel('OVERRIDES', 5, 2)
            if bytecode:
                ex.bytecode = {'decl_lines': {2: {'(int)': {3}, '(int, boolean)': {6},
                                                  '(String)': {9}}}, 'overloads': {}}
                ex.add_rel('INVOKES', 2, 2, line=3, lines=[3], _at={3},
                           _site_descs={3: {'f(int, boolean)'}})
                ex.add_rel('INVOKES', 2, 4, line=6, lines=[6], _at={6})
                ex.add_rel('INVOKES', 3, 2, line=12, lines=[12],
                           _site_descs={12: {'f(int)', 'f(String)'}})
            else:
                ex.add_rel('INVOKES', 2, 2, line=3, lines=[3])
                ex.add_rel('INVOKES', 2, 4, line=6)
                ex.add_rel('INVOKES', 3, 2, line=12)
            ex.split_overloads()
            by = {ex.nodes[i][4]: i for i in ex.split_of[2]}       # start line -> node
            assert 2 not in ex.kind and sorted(by) == [2, 5, 8]
            assert ex.param_types(by[5]) == ('int', 'boolean')
            assert ex.nodes[by[8]][6].get('docstring') == 'doc'
            assert ex.nodes[by[2]][6]['docstring'] == ''
            assert ex.nodes[by[2]][6]['return_type'] == 'String'
            calls = sorted((s, t) for s, t, _ in ex.rel_rows['INVOKES'])
            assert calls == sorted([(by[2], by[5]), (by[5], 4), (3, by[2]), (3, by[8])]), calls
            assert not any(k.startswith('_') for _, _, p in ex.rel_rows['INVOKES'] for k in p)
            # `f(1); f(s);` by argument count alone: either one-parameter declaration
            assert {p.get('candidates') for s_, _, p in ex.rel_rows['INVOKES'] if s_ == 3} == \
                ({None} if bytecode else {2})
            assert sorted(t for _, t, _ in ex.rel_rows['DECLARES']) == sorted(by.values())
            assert [(s, t) for s, t, _ in ex.rel_rows['OVERRIDES']] == [(5, by[8])]


def test_symbol_params():
    import cg_mcp as m
    import cg_hook as h
    assert m.symbol_params('p.Fmt.fmt') is None and m.symbol_params('fmt()') == '()'
    assert m.symbol_params('Fmt.fmt(int v, final boolean pad)') == '(int, boolean)'
    assert m.symbol_params('x(java.util.Map<K, V> m, String... a)') == '(Map, String[])'
    old = 'class A {\n  long w(long a) {}\n  long w(String a) {}\n}'
    new = 'class A {\n  long w(long a) {}\n  long w(String a, int n) {}\n}'
    assert h.changed_params(old, new, 'A.java') == {'w': {'(String)'}}


def test_hook_arities():
    import cg_hook as h
    old = 'class A {\n  long write(long a, long b) {}\n  long write(long a, long[] b, int c) {}\n}'
    new = 'class A {\n  long write(long a, long b) {}\n  long write(long a, long[] b) {}\n}'
    assert h.changed_arities(old, new, 'A.java') == {'write': {3}}
    assert h.param_count('long f(Map<A, B> m, int x)') == 2 and h.param_count('void f()') == 0
    rows = [('a/X.java', [10, 20], [2, 3], 0.95, False), ('a/X.java', [30], None, 0.9, False),
            ('a/Y.java', [5], [2], 0.95, True)]
    assert h.keep_arity(rows, {3}) == [('a/X.java', [20, 30], 0.95, False)]
    assert len(h.keep_arity(rows, None)) == 2


def test_hook_changed_names():
    import cg_hook as h
    ch = h.changed_names
    assert ch('  public static Foo create(String a) {', '  public static Foo create(String a, int b) {',
              'X.java') == ['create']
    assert ch('  abstract Foo make(\n  long a,\n  long b);', '  abstract Foo make(\n  long a);',
              'X.java') == ['make']
    assert ch('  foo(a);\n  int x = bar(b);', '  foo(b);', 'X.java') == []      # calls only
    assert ch('  void run() {\n x();', '  void run() {\n y();', 'X.java') == []  # body only
    assert ch('  Foo(int a) {', '  Foo(int a, int b) {', 'X.java') == ['Foo']   # constructor
    assert ch('  return make(a);', '  return make(a, b);', 'X.java') == []
    assert ch('  def foo(a: Int): Int = 1', '  def foo(a: Int, b: Int): Int = 1', 'X.scala') == ['foo']
    assert ch('  fun foo(a: Int): Int {', '  fun foo(a: Long): Int {', 'X.kt') == ['foo']
    assert ch('  void old() {', '  void renamed() {', 'X.java') == ['old']


def test_this_read():
    from cg_export import RE_THIS_READ
    got = lambda t: RE_THIS_READ.findall(t)
    assert got('return this.status;') == ['status']
    assert got('this.f = 1;') == []          # a write only
    assert got('this.n += 1;') == ['n']      # compound: read and write
    assert got('this.go();') == []           # a call
    assert got('x == this.a') == ['a']
    from cg_export import RE_VAR_FIELD
    vf = lambda t: RE_VAR_FIELD.findall(t)
    assert vf('int n = left.arrayLength;') == [('left', 'arrayLength')]
    assert vf('x.f = 1;') == []              # a write only
    assert vf('x.go();') == []


def test_java_declares():
    from cg_export import _java_declares as d, RE_BARE_NAME
    b = ('{ int x = 1; foo(mark, y); return mark; for (Foo f : fs) {} list.forEach(e -> g(e)); '
         'm((a, b) -> a); if (o instanceof Bar bar && q) {} }')
    for n in ('x', 'f', 'e', 'b', 'bar'):
        assert d(b, n), n
    for n in ('mark', 'y', 'fs', 'q'):
        assert not d(b, n), n
    reads = [m.group(1) for m in RE_BARE_NAME.finditer('a = b + c.d; e++; f(g); h == i; this::j; case K: L')]
    assert reads == ['b', 'c', 'g', 'h', 'i', 'case', 'L'], reads  # keywords are no field names


def test_hook_shell_write():
    import cg_hook as h
    for cmd in ["sed -i 's/a/b/' x.java", "sed -E -i.bak 's/a/b/' x", "perl -pi -e 's/a/b/' x",
                "cat > A.java <<EOF", "git apply p.diff", "python3 fix.py"]:
        assert h.SHELL_WRITE.search(cmd), cmd
    for cmd in ["grep -rn foo src", "sed -n 1,20p x.java", "git diff", "find . -name '*.java'",
                "ls 2>/dev/null", "rg x | head"]:
        assert not h.SHELL_WRITE.search(cmd), cmd


def test_map_line():
    # 10 lines when indexed; since: 2 lines inserted after 3, lines 6-7 replaced by one, 9 deleted
    h = [(3, 0, 4, 2), (6, 2, 8, 1), (9, 1, 9, 0)]
    got = [cg_stale.map_line(h, n) for n in range(1, 11)]
    assert [g[:2] for g in got] == [(1, True), (2, True), (3, True), (6, True), (7, True),
                                    (8, False), (8, False), (9, True), (9, False),
                                    (10, True)], got
    assert got[5][2] == 1 and got[8][2] == 0, got     # lines of the replacement


def test_parse_context():
    import cg_mcp
    pc = cg_mcp.parse_context
    assert [pc(None), pc(''), pc('Method'), pc('none'), pc(3), pc('2'), pc(0), pc(999)] == \
        ['statement', 'statement', 'method', 'none', 3, 2, 'line', 50]
    try:
        pc('paragraph')
        assert False
    except ValueError:
        pass


EXTENTS_JAVA = """package p;

class A {
    private final String s = Util.isEmpty("x") ? "a" : "b";

    A() {
        this(1);
    }

    A(int x) {
        if (Util.isEmpty("a") && Util.isEmpty("b")) {
            System.out.println("both");
        } else if (x > 2) {
            run(() -> {
                boolean e = Util
                        .isEmpty(
                            "c");
            });
        }
        do {
            x++;
        } while (Util.isEmpty("d"));
        for (int i = 0; Util.isEmpty("e"); i++)
            Util.isEmpty("f");
    }
}
"""
EXTENTS_KOTLIN = """package p

class K(val r: Repo) : Base(Util.isEmpty("z")) {
    fun run(x: Int): Boolean {
        if (Util.isEmpty("b")) {
            println("x")
        }
        return x.let {
            r.save(
                Util.isEmpty("f"))
        }
    }

    fun short() = Util.isEmpty("h")
}
"""
EXTENTS_SCALA = """package p

class S(r: Repo) {
  def run(x: Int): Boolean = {
    if (Util.isEmpty("b")) {
      println("x")
    }
    x match {
      case _ =>
        r.save(
          Util.isEmpty("e"))
    }
    r.items.isEmpty
  }
}
"""


def test_extents():
    """The indexer's `extents` command (skipped when the indexer is not built)."""
    import cg_mcp
    indexer = cg_mcp.find_indexer()
    if not indexer:
        print('skip test_extents: indexer not built')
        return
    with tempfile.TemporaryDirectory() as d:
        def ask(name, text, reqs):
            path = os.path.join(d, name)
            with open(path, 'w') as f:
                f.write(text)
            got = cg_mcp.source_extents(indexer, [(path,) + r for r in reqs])
            assert got is not None, name
            return [(e['status'], e['line'], e['statement'], e['block'], e['method'], e['calls'])
                    for e in got]
        j = ask('A.java', EXTENTS_JAVA, [
            (4, 'isEmpty', 0, False),      # field initializer: no block, no method
            (7, 'A', 0, True),             # this(...)
            (11, 'isEmpty', 0, False),     # if header only, two calls in it
            (16, 'isEmpty', 0, False),     # statement over three lines, inside a lambda block
            (22, 'isEmpty', 0, False),     # do ... while (call)
            (23, 'isEmpty', 0, False),     # for header
            (24, 'isEmpty', 0, False),     # for body without braces
            (20, 'isEmpty', 5, False),     # the line is off: nearest call within 5 lines
            (20, 'isEmpty', 0, False),     # no window: what is on the line
            (99, 'isEmpty', 0, False)])
        assert j == [('call', 4, (4, 4), None, None, 1),
                     ('call', 7, (7, 7), (6, 8), (6, 8), 1),
                     ('call', 11, (11, 11), (10, 25), (10, 25), 2),
                     ('call', 16, (15, 17), (14, 18), (10, 25), 1),
                     ('call', 22, (22, 22), (10, 25), (10, 25), 1),
                     ('call', 23, (23, 23), (10, 25), (10, 25), 1),
                     ('call', 24, (24, 24), (10, 25), (10, 25), 1),
                     ('moved', 22, (22, 22), (10, 25), (10, 25), 1),
                     ('line', 20, (20, 20), (10, 25), (10, 25), 0),
                     ('none', 99, None, None, None, 0)], j
        k = ask('K.kt', EXTENTS_KOTLIN, [(3, 'isEmpty', 0, False), (5, 'isEmpty', 0, False),
                                         (10, 'isEmpty', 0, False), (14, 'isEmpty', 0, False)])
        assert k == [('call', 3, (3, 3), None, None, 1),
                     ('call', 5, (5, 5), (4, 12), (4, 12), 1),
                     ('call', 10, (9, 10), (8, 11), (4, 12), 1),
                     ('call', 14, (14, 14), None, (14, 14), 1)], k
        s = ask('S.scala', EXTENTS_SCALA, [(5, 'isEmpty', 0, False), (11, 'isEmpty', 0, False),
                                           (13, 'isEmpty', 0, False)])
        assert s == [('call', 5, (5, 5), (4, 14), (4, 14), 1),
                     ('call', 11, (10, 11), (9, 11), (4, 14), 1),
                     ('call', 13, (13, 13), (4, 14), (4, 14), 1)], s
        assert ask('x.py', 'f()\n', [(1, 'f', 0, False)])[0][0] == 'none'


def test_declaration_source():
    """`usages` shows a method's declaration: comment, annotations, signature to its end."""
    import time
    import cg_mcp
    src = ('class A {\n'
           '    int x;\n'
           '\n'
           '    /**\n'
           '     * Finds it.\n'
           '     * @param name the name\n'
           '     */\n'
           '    @Deprecated\n'
           '    public String find(final String name,\n'
           '                       final int depth) {\n'
           '        return name;\n'
           '    }\n'
           '\n'
           '    void plain() {\n'
           '    }\n'
           '}\n')
    with tempfile.TemporaryDirectory() as d:
        with open(os.path.join(d, 'A.java'), 'w') as f:
            f.write(src)
        tools = cg_mcp.Tools(d, cli.paths(d), None)
        tools._st = (time.time() + 60, {'files': []})
        budget = [1000]
        out = tools.declaration_source('A.java', 8, budget).split('\n')
        assert out[0] == '     4 |     /**' and out[-1] == '>   10 |                        final int depth) {', out
        assert out[4] == '>    8 |     @Deprecated' and len(out) == 7 and budget[0] < 1000, out
        assert tools.declaration_source('A.java', 14, [1000]) == '    14 |     void plain() {'
        assert tools.declaration_source('A.java', 8, [10]) == ''          # no budget left
        assert tools.declaration_source('B.java', 8, [1000]) == ''
        assert tools.declaration_source(None, 8, [1000]) == ''


def test_find_ranked_and_missing_member():
    """`find` of a name several types share: all of them listed first, main code and the
    most used first. `find Type.member` for a member the type lacks: an inherited one, or
    the members with a similar name, not a full-text search (needs `relate`)."""
    relate = shutil.which('relate') or os.path.expanduser('~/.local/bin/relate')
    if not os.path.exists(relate):
        print('skip test_find_ranked_and_missing_member: relate not found')
        return
    import cg_mcp
    with tempfile.TemporaryDirectory() as d:
        os.makedirs(os.path.join(d, 'main'))
        with open(os.path.join(d, 'main', 'Connection.java'), 'w') as f:
            f.write('interface Connection extends Base {\n    // the protocol\n'
                    '    Protocol protocol();\n    void selectProtocol(Protocol p);\n'
                    '    void close();\n}\n')
        p = cli.paths(d)
        os.makedirs(p['base'])
        subprocess.run([relate, '-d', p['graph'],
                        # a small helper in a testing module, named first by the old order
                        "CREATE (:Type:Interface {name:'Connection', fqn:'q.Connection', path:'cypher-testing/q/Connection.java', startLine:1}),"
                        "(c:Type:Interface {name:'Connection', fqn:'p.conn.Connection', path:'main/Connection.java', startLine:1}),"
                        "(r:Type:Class {name:'Connection', fqn:'r.Connection', path:'r/Connection.java', startLine:1}),"
                        "(b:Type:Interface {name:'Base', fqn:'p.Base', path:'p/Base.java', startLine:1}),"
                        "(b)-[:DECLARES]->(:Method {name:'id', fqn:'p.Base.id', params:'()', path:'p/Base.java', startLine:2}),"
                        "(c)-[:EXTENDS]->(b),"
                        "(c)-[:DECLARES]->(:Method {name:'protocol', fqn:'p.conn.Connection.protocol', params:'()', path:'main/Connection.java', startLine:2}),"
                        "(c)-[:DECLARES]->(:Method {name:'selectProtocol', fqn:'p.conn.Connection.selectProtocol', params:'(Protocol)', path:'main/Connection.java', startLine:4}),"
                        "(c)-[:DECLARES]->(:Method {name:'close', fqn:'p.conn.Connection.close', params:'()', path:'main/Connection.java', startLine:5}),"
                        "(u1:Method {name:'a', fqn:'p.U.a', path:'U.java', startLine:1}),"
                        "(u2:Method {name:'b', fqn:'p.U.b', path:'U.java', startLine:2}),"
                        "(u1)-[:USES]->(c), (u2)-[:USES]->(c), (u1)-[:USES]->(r)"],
                       check=True, capture_output=True, env=cli.ENV)
        with open(p['meta'], 'w') as f:
            f.write('{}')
        tools = cg_mcp.Tools(d, p, cg_mcp.Relate(relate, p))
        out = tools.find({'name': 'Connection'})
        lines = out.split('\n')
        assert lines[0].startswith('3 matches (exact;'), out
        assert [x.split()[1] for x in lines[1:4]] == ['p.conn.Connection', 'r.Connection',
                                                       'q.Connection'], out
        # then the source, of the likeliest first
        assert lines[4] == '' and lines[5].startswith('interface p.conn.Connection'), out
        assert '     1 | interface Connection extends Base {' in out, out
        # a member it does not have: said plainly, with the members of a similar name
        out = tools.find({'name': 'Connection.selectedProtocolVersion'})
        assert out.startswith('Connection (p.conn.Connection) has no member '
                              'selectedProtocolVersion'), out
        assert '[also] 2 other type(s) named Connection: q.Connection, r.Connection' in out, out
        assert 'p.conn.Connection.protocol()  main/Connection.java:2' in out \
            and '    3 | Protocol protocol();' in out and 'selectProtocol' in out, out
        assert 'close' not in out and 'full-text' not in out, out
        out = tools.find({'name': 'Connection.protocl'})                  # misspelled
        assert 'has no member protocl' in out and 'protocol()' in out, out
        out = tools.find({'name': 'p.conn.Connection.zzz'})
        assert 'has no member zzz' in out and 'No member has a similar name' in out \
            and '[also]' not in out, out
        # inherited: the supertype's declaration
        out = tools.find({'name': 'Connection.id', 'context': 'none'})
        assert out.startswith('Connection (p.conn.Connection) does not declare id; it inherits '
                              'it from p.Base:') and 'method p.Base.id()  p/Base.java:2' in out, out
        # the type does not resolve: the name search as before
        out = tools.find({'name': 'Nope.protocol', 'context': 'none'})
        assert out.startswith('2 matches (name contains):') and 'p.conn.Connection.protocol' in out, out
        assert cg_mcp.Tools.test_like('community/cypher/cypher-testing/src/main/q/C.java')
        assert cg_mcp.Tools.test_like('a/src/test/java/C.java')
        assert not cg_mcp.Tools.test_like('community/bolt/src/main/java/Latest.java')


def test_usages_context():
    """`usages` with source context, also after the file was edited (needs relate, git and
    the indexer; skipped without them)."""
    relate = shutil.which('relate') or os.path.expanduser('~/.local/bin/relate')
    import cg_mcp
    if not os.path.exists(relate) or not cg_mcp.find_indexer():
        print('skip test_usages_context: relate or the indexer not found')
        return
    with tempfile.TemporaryDirectory() as d:
        with open(os.path.join(d, 'A.java'), 'w') as f:
            f.write(EXTENTS_JAVA)
        g = ['git', '-C', d, '-c', 'user.name=t', '-c', 'user.email=t@example.org']
        subprocess.run(g + ['init', '-q'], check=True)
        subprocess.run(g + ['add', 'A.java'], check=True)
        subprocess.run(g + ['commit', '-q', '-m', 'one'], check=True)
        p = cli.paths(d)
        os.makedirs(p['base'])
        subprocess.run([relate, '-d', p['graph'],
                        "CREATE (u:Method {name:'isEmpty', fqn:'p.Util.isEmpty', path:'Util.java', startLine:1}),"
                        "(a:Method {name:'A', fqn:'p.A.A', path:'A.java', startLine:10}),"
                        "(a)-[:INVOKES {line:11, lines:[11,16,22], origin:'both', confidence:1.0}]->(u)"],
                       check=True, capture_output=True, env=cli.ENV)
        import json
        with open(p['meta'], 'w') as f:
            json.dump(cg_stale.snapshot(d), f)
        tools = cg_mcp.Tools(d, p, cg_mcp.Relate(relate, p))
        out = tools.usages({'symbol': 'p.Util.isEmpty'})            # statement is the default
        for want in ('p.A.A  [compiled]  A.java',
                     '    11 |         if (Util.isEmpty("a") && Util.isEmpty("b")) {',
                     '2 calls of isEmpty in the statement at line 11',
                     '    15 |                 boolean e = Util',
                     '>   16 |                         .isEmpty(',
                     '    17 |                             "c");',
                     '    22 |         } while (Util.isEmpty("d"));'):
            assert want in out, (want, out)
        assert 'System.out' not in out, out                          # the if body is not shown
        out = tools.usages({'symbol': 'p.Util.isEmpty', 'context': 'none'})
        assert 'p.A.A | A.java:11,16,22 |' in out and 'Util.isEmpty(' not in out, out
        # lines: grep prints each line as `grep -n -C` would, and only for that call
        out = tools.usages({'symbol': 'p.Util.isEmpty', 'lines': 'grep'})
        for want in ('p.A.A  [compiled]\n',
                     'A.java:11:        if (Util.isEmpty("a") && Util.isEmpty("b")) {',
                     'A.java-15-                boolean e = Util',
                     'A.java:16:                        .isEmpty('):
            assert want in out, (want, out)
        assert ' | ' not in out.split('Callers')[1].split('\n', 1)[1], out
        assert '    11 |' in tools.usages({'symbol': 'p.Util.isEmpty'})
        assert 'not one of table, grep' in tools.usages({'symbol': 'p.Util.isEmpty', 'lines': 'x'})
        assert 'not one of table, grep' in tools.usages({'symbol': 'p.Util.isEmpty', 'output': 'x'})
        out = tools.usages({'symbol': 'p.Util.isEmpty', 'context': 'line'})
        assert '    16 |                         .isEmpty(' in out and 'boolean e' not in out, out
        out = tools.usages({'symbol': 'p.Util.isEmpty', 'context': 1})
        assert '    10 |     A(int x) {' in out and '>   11 |' in out and '    12 |' in out, out
        out = tools.usages({'symbol': 'p.Util.isEmpty', 'context': 'block'})
        assert '    14 |             run(() -> {' in out and '    18 |             });' in out, out
        out = tools.usages({'symbol': 'p.Util.isEmpty', 'context': 'method'})
        assert '    10 |     A(int x) {' in out and '    25 |     }' in out and \
            '     6 |     A() {' not in out, out
        assert 'not one of' in tools.usages({'symbol': 'p.Util.isEmpty', 'context': 'page'})
        # edited since indexing: two lines added above, the call on line 16 rewritten on
        # the lines around it, the call on line 22 removed
        text = EXTENTS_JAVA.replace('class A {', 'class A {\n    // one\n    // two') \
                           .replace('.isEmpty(\n', '.isEmpty( // why\n') \
                           .replace('while (Util.isEmpty("d"))', 'while (x < 3)')
        with open(os.path.join(d, 'A.java'), 'w') as f:
            f.write(text)
        tools._st = (0, None)
        out = tools.usages({'symbol': 'p.Util.isEmpty'})
        assert '    13 |         if (Util.isEmpty("a") && Util.isEmpty("b")) {' in out, out
        assert 'line 11 when indexed is line 13 now' in out, out
        assert 'line 16 when indexed was edited since; the call is on line 18 now' in out, out
        assert '>   18 |                         .isEmpty( // why' in out, out
        assert 'line 22 of the indexed version: edited since' in out, out
        # a small budget: the source is left out and the answer says so
        old, cg_mcp.CONTEXT_CHARS = cg_mcp.CONTEXT_CHARS, 10
        try:
            out = tools.usages({'symbol': 'p.Util.isEmpty', 'context': 'method'})
        finally:
            cg_mcp.CONTEXT_CHARS = old
        assert '[source not shown]' in out and 'listed without source' in out, out


WIRING_FIXTURE = {
    'org/springframework/stereotype/Component.java':
        'package org.springframework.stereotype; import java.lang.annotation.*;\n'
        '@Retention(RetentionPolicy.RUNTIME) public @interface Component { String value() default ""; }',
    'jakarta/inject/Inject.java':
        'package jakarta.inject; import java.lang.annotation.*;\n'
        '@Retention(RetentionPolicy.RUNTIME) public @interface Inject {}',
    'w/Bean.java':
        'package w; import java.lang.annotation.*;\n'
        '@Retention(RetentionPolicy.RUNTIME) public @interface Bean {}',
    'w/MethodSource.java':
        'package w; import java.lang.annotation.*;\n'
        '@Retention(RetentionPolicy.RUNTIME) public @interface MethodSource { String value(); }',
    'w/ExtendWith.java':
        'package w; import java.lang.annotation.*;\n'
        '@Retention(RetentionPolicy.RUNTIME) public @interface ExtendWith { Class<?> value(); }',
    'w/Binder.java':
        'package w; public class Binder { public Binder bind(Class<?> c) { return this; }\n'
        '  public static Binder newSetBinder(Binder b, Class<?> c) { return b; }\n'
        '  public Binder addBinding() { return this; }\n'
        '  public Binder to(Class<?> c) { return this; } public Binder toInstance(Object o) { return this; } }',
    'w/Registry.java':
        'package w; public class Registry { public void satisfyDependency(Object o) {}\n'
        '  public <T> T resolveDependency(Class<T> c) { return null; }\n'
        '  public Object getBean(String name) { return null; } }',
    'w/App.java': """package w;
import org.springframework.stereotype.Component; import jakarta.inject.Inject;
import java.util.List; import java.util.Optional;
public class App {
  public interface Repo {}  public interface Clock {}  public interface Codec {}  public interface Store {}
  @Component public static class JdbcRepo implements Repo {}
  @Component @interface Service {}
  @Service public static class Engine { Engine(Repo repo, Optional<Clock> clock) {} }
  public static class Config { @Bean Clock clock() { return null; } }
  public static class Json implements Codec {}  public static class Xml implements Codec {}
  public static class DiskStore implements Store { int size; void flush(int n) {} }
  public static class Module { void configure(Binder b) { b.bind(Codec.class).to(Json.class);
    Binder set = Binder.newSetBinder(b, Plugin.class);
    set.addBinding().to(PluginA.class); set.addBinding().to(PluginB.class); } }
  public interface Plugin {}  public static class PluginA implements Plugin {}
  public static class PluginB implements Plugin {}
  @interface Binds {}
  public interface Mailer {}  public static class Smtp implements Mailer {}
  public static abstract class DaggerModule { @Binds abstract Mailer mailer(Smtp impl); }
  public static class Hub { @Inject java.util.Set<Plugin> plugins; @Inject Mailer mailer;
    Object named(Registry r) { return r.getBean("jdbcRepo"); } }
  public static class Client {
    @Inject Repo repo;  @Inject List<Codec> codecs;  @Inject String name;
    @Inject Client(Codec codec) {}
    void boot(Registry r, Store given) {
      r.satisfyDependency(new DiskStore()); r.satisfyDependency(given);
      Store s = r.resolveDependency(Store.class);
    }
    void reflect(String dyn) throws Exception {
      Class.forName("w.App$Xml"); Class.forName(dyn);
      DiskStore.class.getDeclaredMethod("flush", int.class);
      DiskStore.class.getDeclaredField("size");
      helper(DiskStore.class, "flush"); helper(DiskStore.class, "nothing here");
    }
    static void helper(Class<?> c, String member) {}
    @MethodSource("helper") @ExtendWith(Xml.class) void parameterized() {}
  }
}""",
    'w/Far.java': 'package w; public class Far { void pong() {} }',
    'w/Lone.java': 'package w; public class Lone { void zap() {} }',
    'w/Guess.java': """package w; import jakarta.inject.Inject;
public class Guess {
  public interface Queue {}  public static class RingQueue implements Queue {}
  public interface Shape {}  public static class Circle implements Shape {}
  public static class Square implements Shape {}
  public static class Target { int weight; void ping() {} }
  public static class Other { void ping() {} }
  public static class User { @Inject Queue queue; @Inject Shape shape;
    void run(Object o, String dyn, Target t) throws Exception {
      t.ping();
      o.getClass().getDeclaredMethod("ping");
      o.getClass().getDeclaredMethod("pong");
      o.getClass().getDeclaredMethod("zap");
      Target.class.getDeclaredField(dyn);
      Target.class.getDeclaredFields();
      Util.inspect(Far.class);
    } }
  public static class Util { static void inspect(Class<?> c) { c.getDeclaredMethods(); } }
}""",
}


def test_wiring():
    """Annotations and constant arguments out of class files, and what cg_wiring makes of them."""
    import cg_wiring as wr
    if not shutil.which('javac'):
        print('   (no javac: skipped)')
        return
    with tempfile.TemporaryDirectory() as d:
        srcs = []
        for rel, text in WIRING_FIXTURE.items():
            path = os.path.join(d, 'src', rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'w') as f:
                f.write(text)
            srcs.append(path)
        out = os.path.join(d, 'classes')
        env = {k: v for k, v in os.environ.items() if k not in ('JAVA_TOOL_OPTIONS', '_JAVA_OPTIONS')}
        subprocess.run(['javac', '-g', '-d', out] + srcs, check=True, env=env,
                       stderr=subprocess.DEVNULL)
        classes = bc.read([out])
        c = classes['w.App$Client']
        assert c['fannos']['repo'][2] == [['jakarta.inject.Inject', '']], c.get('fannos')
        assert c['fannos']['codecs'][1] == 'Ljava/util/List<Lw/App$Codec;>;'
        assert c['methods']['<init>'][0]['annos'] == [['jakarta.inject.Inject', '']]
        assert classes['w.App$JdbcRepo']['annos'][0][0] == 'org.springframework.stereotype.Component'
        consts = {(m['calls'][ci][0].split(':')[0].split('.')[-1], pos, kind, str(v))
                  for m in c['methods']['reflect'] for ci, pos, kind, v in m['consts']}
        assert ('forName', 0, 's', 'w.App$Xml') in consts
        assert ('getDeclaredMethod', -1, 'c', 'w.App$DiskStore') in consts
        assert ('getDeclaredMethod', 1, 'a', "['int']") in consts
        assert not any(v == 'nothing here' for _, _, _, v in consts)      # not a name
        F = wr.resolve_reflection(classes, wr.analyse(classes))
        inj = {(i['cls'].split('$')[-1], i['member'], i['type'].split('$')[-1], i['via'], i['how']):
               sorted((p['target'][1] or '').split('$')[-1] + ('.' + p['target'][2] if p['target'][2] else '')
                      for p in i['providers']) for i in F.injects}
        assert inj[('Client', 'repo', 'Repo', '@Inject', '')] == ['JdbcRepo']
        assert inj[('Client', 'codecs', 'Codec', '@Inject', 'all')] == ['Json']      # the binding
        assert inj[('Client', '<init>', 'Codec', '@Inject', '')] == ['Json']
        assert inj[('Engine', '<init>', 'Repo', 'constructor', '')] == ['JdbcRepo']  # @Service is a @Component
        assert inj[('Engine', '<init>', 'Clock', 'constructor', 'one')] == ['Config.clock']
        assert inj[('Client', 'boot', 'Store', 'resolveDependency', '')] == ['DiskStore', 'Store'], inj
        assert not any(k[1] == 'name' for k in inj)                      # a String is configuration
        assert inj[('Hub', 'plugins', 'Plugin', '@Inject', 'all')] == ['PluginA', 'PluginB']
        assert inj[('Hub', 'mailer', 'Mailer', '@Inject', '')] == ['Smtp']           # @Binds
        assert inj[('Hub', 'named', 'JdbcRepo', 'getBean', '')] == ['JdbcRepo']      # by bean name
        refl = {(r['kind'], r['tcls'].split('$')[-1], r['member'], r['target']) for r in F.reflects
                if r['cls'].startswith('w.App')}
        assert refl == {('forName', 'Xml', None, 'project'),
                        ('getDeclaredMethod', 'DiskStore', 'flush', 'project'),
                        ('getDeclaredField', 'DiskStore', 'size', 'project'),
                        ('class and name', 'DiskStore', 'flush', 'project'),
                        ('annotation', 'Client', 'helper', 'project'),
                        ('annotation', 'Xml', None, 'project')}, refl
        assert F.reflection_sites['Class.forName'] == 2
        assert F.reflection_sites['Class.forName constant'] == 1
        # guesses: what the code half-says, kept apart from what it names
        g = {i['member']: (i['providers'], [x.split('$')[-1] for x in i.get('guesses') or ()])
             for i in F.injects if i['cls'] == 'w.Guess$User'}
        assert g['queue'] == ([], ['RingQueue']) and g['shape'] == ([], ['Circle', 'Square']), g
        guess = {(r['kind'], r['tcls'].split('$')[-1], r['member'], r.get('certainty'),
                  r.get('fanout')) for r in F.reflects if r['cls'] == 'w.Guess$User'}
        assert guess == {('getDeclaredMethod', 'Target', 'ping', 'likely', 1),     # Target is used here
                         ('getDeclaredMethod', 'w.Far', 'pong', 'likely', 1),      # Far.class is here
                         ('getDeclaredMethod', 'w.Lone', 'zap', 'likely', 1),      # the only zap there is
                         ('some member', 'Target', None, 'suspected', None),
                         ('members', 'Target', None, None, None),
                         ('handed to reflective code', 'w.Far', None, 'suspected', None)}, guess


def test_rust_helpers():
    import cg_rust as r
    import cg_mcp as m
    import cg_hook as h
    d = r.descriptors
    assert d('sink/Sink#matched().') == [('sink', '/'), ('Sink', '#'), ('matched', '(')]
    assert d("sink/impl#[`&'a mut S`][Sink]matched().") == \
        [('sink', '/'), ('impl', '#'), ("&'a mut S", '['), ('Sink', '['), ('matched', '(')]
    assert d('macros/rgtest!') == [('macros', '/'), ('rgtest', '!')]
    assert d('value/Value#Int#') == [('value', '/'), ('Value', '#'), ('Int', '#')]
    s = r.Sym('rust-analyzer cargo grep-searcher 0.1.14 sink/sinks/impl#[`UTF8<F>`][Sink]matched().')
    assert (s.crate, s.modpath, s.impl, s.chain, s.kind) == \
        ('grep_searcher', ['sink', 'sinks'], ('UTF8<F>', 'Sink'), ['matched'], '(')
    assert r.ext_fqn(r.Sym('rust-analyzer cargo core https://x/core option/impl#[`Option<T>`]map().')) \
        == 'core.option.Option.map'
    assert r.type_head("&'a mut Foo<T>") == 'Foo' and r.type_head('io::Error') == 'Error' \
        and r.type_head('(A, B)') == ''
    code = r.blank_code('let a = "impl X for Y {"; // impl Z\nlet c = \'{\'; let l: &\'a str;')
    assert 'impl' not in code and "'a str" in code and len(code.split('\n')) == 2
    src = ("impl<T: Shape> Shape for Box<T> where T: Clone {\n fn area(&self) {}\n}\n"
           "impl Square {\n}\nunsafe impl<F> Send for W<F> where F: for<'a> Fn(&'a u8) {}\n")
    blocks = r.impl_blocks(src)
    cut = [(src[b[3][0]:b[3][1]].strip() if b[3] else '', src[b[4][0]:b[4][1]].strip())
           for b in blocks]
    assert cut == [('Shape', 'Box<T>'), ('', 'Square'), ('Send', 'W<F>')], cut
    assert r.sig_params("pub fn f<'a, T: X>(&'a mut self, a: &str, b: Vec<(u8, T)>) -> Result<T, E> where T: Y") \
        == (['&str', 'Vec<(u8, T)>'], 'Result<T, E>')
    assert r.sig_params('fn g()') == ([], '') and r.sig_params('pub struct S')[0] is None
    # symbols as an agent writes them
    assert m.dots('Type::member(io::Error)') == 'Type.member(io::Error)'
    assert m.symbol_params('Foo::new(&str, cap: usize)') == '(&str, usize)'
    assert m.symbol_params('Fmt.fmt(int v, final boolean pad)') == '(int, boolean)'
    # the edit hook
    old = 'impl A {\n    pub fn open(&self, path: &str) -> Result<()> {\n        go(path)\n    }\n}'
    new = old.replace('path: &str)', 'path: &str, mode: u8)')
    assert h.changed_names(old, new, 'a.rs') == ['open']
    assert h.changed_names(old, old.replace('go(path)', 'went(path)'), 'a.rs') == []
    assert h.changed_arities(old, new, 'a.rs') == {'open': {1}}
    assert h.changed_params(old, new, 'a.rs') == {'open': {'(&str)'}}


def test_rust_graph():
    """A small cargo crate through `codegraph index` and the tools: trait impls (blanket
    and derived too), overrides, calls, struct literals, field writes, an integration
    test, and a file behind a feature that is off (needs relate, the indexer and
    rust-analyzer; skipped without them)."""
    relate = shutil.which('relate') or os.path.expanduser('~/.local/bin/relate')
    indexer = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'build', 'c',
                           'codebase-memory-mcp')
    if not (os.path.exists(relate) and os.path.exists(indexer) and shutil.which('rust-analyzer')
            and shutil.which('cargo')):
        print('skip test_rust_graph: needs relate, the indexer, cargo and rust-analyzer')
        return
    me = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'codegraph')
    files = {
        'Cargo.toml': '[package]\nname = "shapes"\nversion = "0.1.0"\nedition = "2021"\n\n'
                      '[features]\noff = []\n',
        'src/lib.rs': """pub mod geo;
#[cfg(feature = "off")]
mod gated;

/// Something with an area.
pub trait Shape {
    fn area(&self) -> f64;
    fn name(&self) -> String {
        "shape".to_string()
    }
}

#[derive(Clone, Debug)]
pub struct Circle {
    pub r: f64,
}

impl Shape for Circle {
    fn area(&self) -> f64 {
        geo::square(self.r) * 3.14
    }
}

pub struct Square {
    pub side: f64,
}

impl Square {
    pub fn new(side: f64) -> Self {
        Self { side }
    }

    pub fn grow(&mut self) {
        self.side += 1.0;
    }
}

impl Shape for Square {
    fn area(&self) -> f64 {
        geo::square(self.side)
    }
}

impl<T: Shape> Shape for Box<T> {
    fn area(&self) -> f64 {
        (**self).area()
    }
}

pub fn total(shapes: &[&dyn Shape]) -> f64 {
    shapes.iter().map(|s| s.area()).sum()
}

pub fn demo() -> f64 {
    let c = Circle { r: 1.0 };
    let c2 = c.clone();
    let mut s = Square::new(2.0);
    s.grow();
    total(&[&c2, &s])
}

pub struct ParseError;
pub struct AppError;

impl From<ParseError> for AppError {
    fn from(_: ParseError) -> Self {
        AppError
    }
}

impl From<std::num::ParseIntError> for AppError {
    fn from(_: std::num::ParseIntError) -> Self {
        AppError
    }
}

pub struct Guard;

impl Drop for Guard {
    fn drop(&mut self) {}
}

fn parse(s: &str) -> Result<u32, ParseError> {
    if s.is_empty() {
        Err(ParseError)
    } else {
        Ok(1)
    }
}

pub fn load(s: &str) -> Result<u32, AppError> {
    let _g = Guard;
    let n = parse(s)?;
    let m: u32 = s.parse()?;
    Ok(n + m)
}

pub fn convert() -> AppError {
    let p = ParseError;
    let e: AppError = p.into();
    e
}

pub fn label(c: &Circle) -> String {
    c.name()
}

pub fn label_square(s: &Square) -> String {
    s.name()
}
""",
        'src/geo.rs': 'pub fn square(x: f64) -> f64 {\n    x * x\n}\n',
        'src/gated.rs': 'pub fn hidden() -> f64 {\n    crate::geo::square(2.0)\n}\n',
        'tests/it.rs': '#[test]\nfn demo_runs() {\n    assert!(shapes::demo() > 0.0);\n}\n',
    }
    with tempfile.TemporaryDirectory() as d:
        d = os.path.realpath(d)
        for rel, text in files.items():
            os.makedirs(os.path.dirname(os.path.join(d, rel)) or d, exist_ok=True)
            with open(os.path.join(d, rel), 'w') as f:
                f.write(text)
        git = lambda *a: subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@t',
                                         '-c', 'commit.gpgsign=false'] + list(a), cwd=d,
                                        check=True, capture_output=True)
        git('init', '-q')
        git('add', '-A')
        git('commit', '-qm', 'init')
        env = dict(os.environ, CODEGRAPH_COLD_NOTE='0', CARGO_NET_OFFLINE='true')
        env.pop('CODEGRAPH_HOME', None)

        def run(*args):
            r = subprocess.run([sys.executable, me] + list(args), cwd=d, capture_output=True,
                               text=True, env=env)
            return r.returncode, r.stdout, r.stderr

        try:
            rc, out, err = run('index', '--no-git')
            assert rc == 0, err[-2000:]
            assert '1 .rs files are not in what rust-analyzer read' in err, err
            import json
            with open(os.path.join(d, '.codegraph', 'meta.json')) as f:
                meta = json.load(f)
            assert meta['rust_uncovered_files'] == ['src/gated.rs'], meta['rust_uncovered_files']
            rc, out, err = run('hierarchy', 'Shape')
            assert rc == 0 and 'trait shapes.Shape' in out, out + err
            for sub in ('shapes.Circle', 'shapes.Square', 'shapes.<Box<T> as Shape>'):
                assert sub in out, out
            assert 'Anonymous' not in out, out
            rc, out, err = run('usages', 'Shape::area', 'none')
            assert 'shapes.total' in out and 'shapes.<Box<T> as Shape>.area' in out, out + err
            assert 'Overridden by (3)' in out and 'shapes.Circle.area | src/lib.rs:19' in out \
                and 'compiled' in out, out
            rc, out, err = run('usages', 'Circle::clone', 'none')       # from #[derive(Clone)]
            assert 'shapes.demo' in out and 'src/lib.rs:56' in out, out + err
            rc, out, err = run('usages', 'Square', 'none')
            assert 'Instantiated in' in out and 'shapes.Square.new' in out, out + err
            rc, out, err = run('usages', 'Circle', 'none')
            assert 'Instantiated in' in out and 'shapes.demo' in out, out + err
            rc, out, err = run('usages', 'Square.side', 'none')
            written = out.split('Written by')[1]
            assert 'shapes.Square.grow' in written and 'shapes.Square.new' in written, out + err
            assert 'shapes.Square.area' in out.split('Written by')[0], out
            rc, out, err = run('path', 'shapes::demo', 'shapes::geo::square')
            assert rc == 0 and 'shapes.total' in out and 'shapes.geo.square' in out, out + err
            rc, out, err = run('usages', 'geo::square', 'none')
            assert 'shapes.gated.hidden' in out and '[source only] src/gated.rs' in out, out + err
            assert 'shapes.Circle.area' in out and 'shapes.Square.area' in out, out
            rc, out, err = run('find', 'demo_runs', 'none')
            assert 'shapes.tests.it.demo_runs' in out, out + err
            rc, out, err = run('usages', 'shapes::demo', 'line')
            assert 'shapes.tests.it.demo_runs' in out and 'assert!(shapes::demo() > 0.0);' in out, \
                out + err
            # calls nobody writes: the From behind `?` and `.into()`, the drop of a local
            rc, out, err = run('usages', 'AppError::from(ParseError)', 'none')
            assert 'shapes.load' in out and 'shapes.convert' in out and 'inferred' in out, \
                out + err
            rc, out, err = run('usages', 'Guard::drop', 'none')
            assert 'shapes.load' in out and 'inferred' in out, out + err
            # a trait's default method asked for on one implementor: the receiver type
            rc, out, err = run('usages', 'Circle::name', 'none')
            assert 'shapes.label' in out and 'shapes.label_square' not in out, out + err
            # an edit: the stale note, and the hook names the callers of the changed fn
            with open(os.path.join(d, 'src/geo.rs'), 'w') as f:
                f.write('pub fn square(x: f64, _y: u8) -> f64 {\n    x * x\n}\n')
            rc, out, err = run('usages', 'geo::square', 'none')
            assert '[stale graph]' in out and 'src/geo.rs' in out, out + err
            ev = json.dumps({'tool_name': 'Bash', 'tool_input': {'command': 'sed -i s/a/b/ x'},
                             'cwd': d, 'session_id': 's'})
            r = subprocess.run([sys.executable, me, 'hook'], cwd=d, input=ev,
                               capture_output=True, text=True, env=env)
            assert 'shapes.geo.square' in r.stdout and 'called from src/lib.rs' in r.stdout, \
                r.stdout + r.stderr
            # a refresh does not run rust-analyzer again: the edited file comes from source
            # parsing, and what the other files call in it is kept
            rc, out, err = run('refresh')
            assert rc == 0 and 'edited since rust-analyzer last ran' in err, err[-1500:]
            rc, out, err = run('usages', 'geo::square', 'none')
            assert '[stale graph]' not in out and 'src/geo.rs was edited after' in out, out + err
            assert 'shapes.Circle.area' in out and 'shapes.Square.area' in out, out
            rc, out, err = run('index', '--no-git')         # and index runs it again
            assert rc == 0 and 'rust-analyzer scip' in err, err[-1500:]
            rc, out, err = run('usages', 'geo::square', 'none')
            assert '[source only] src/geo.rs' not in out and 'shapes.Circle.area' in out, out
            rc, out, err = run('impact', 'geo::square', '--all', '--no-overrides')
            assert 'Every non-test function that reaches the change' in out \
                and 'shapes.Circle.area' in out, out + err
            # the compiler's own calls: the LLVM IR of a build confirms and completes them
            geo = os.path.join(d, 'src', 'geo.rs')      # the edit above does not compile
            with open(geo) as f:
                text = f.read()
            with open(geo, 'w') as f:
                f.write(text.replace(', _y: u8', ''))
            b = subprocess.run(['cargo', 'rustc', '--offline', '--lib', '--', '--emit=llvm-ir',
                                '-C', 'symbol-mangling-version=v0'], cwd=d,
                               capture_output=True, text=True)
            if b.returncode == 0 and shutil.which('c++filt'):
                rc, out, err = run('index', '--no-git')
                assert rc == 0 and "the compiler's calls (LLVM IR, 1 files)" in err, err[-1500:]
                rc, out, err = run('query', '--raw', '--jsonl',
                                   "MATCH (c:Method)-[r:INVOKES]->(m:Method) WHERE r.confirmed "
                                   "AND m.fqn = 'shapes.geo.square' RETURN c.fqn AS c")
                assert 'shapes.Circle.area' in out, out + err
                with open(os.path.join(d, '.codegraph', 'meta.json')) as f:
                    es = json.load(f)['export_stats']
                assert es['rust_ir_confirmed_INVOKES'] > 5, es
                rc, out, err = run('index', '--no-git', '--no-rust-ir')
                assert rc == 0 and 'LLVM IR' not in err, err[-1500:]
                # index can run the build itself, into .codegraph/rust-ir
                shutil.rmtree(os.path.join(d, 'target'))
                rc, out, err = run('index', '--no-git')
                assert rc == 0 and 'run `codegraph index --rust-build`' in err, err[-1500:]
                rc, out, err = run('index', '--no-git', '--rust-build')
                assert rc == 0 and "the compiler's calls (LLVM IR, 1 files)" in err, err[-1500:]
                assert os.path.isdir(os.path.join(d, '.codegraph', 'rust-ir', '0'))
                rc, out, err = run('index', '--no-git')         # and it is used again
                assert rc == 0 and "the compiler's calls (LLVM IR, 1 files)" in err, err[-1500:]
            else:
                print('  (no LLVM IR step: cargo rustc failed or c++filt is missing)', b.stderr[-1500:])
        finally:
            run('stop')


if __name__ == '__main__':
    for name, fn in sorted(globals().items()):
        if name.startswith('test_'):
            fn()
            print('ok', name)
