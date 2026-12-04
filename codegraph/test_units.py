#!/usr/bin/env python3
"""Unit checks for the pure helpers (run: python3 test_units.py)."""
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cg_bytecode as bc
import cg_stale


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


if __name__ == '__main__':
    for name, fn in sorted(globals().items()):
        if name.startswith('test_'):
            fn()
            print('ok', name)
