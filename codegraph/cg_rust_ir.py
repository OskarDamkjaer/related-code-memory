"""Rust: the direct calls in the LLVM IR of a build, as the compiler's view of who calls whom.

    cargo rustc -p CRATE --lib -- --emit=llvm-ir -C symbol-mangling-version=v0

writes target/debug/deps/CRATE-*.ll. Each function there names every function it calls
directly. Symbols are demangled with c++filt and mapped to the graph's names: a closure
counts as the function it is written in, an instance of a generic as the generic.
"""
import re
import subprocess
from collections import defaultdict

RE_DEFINE = re.compile(r'^define .*?@(_R\w+)\(')
RE_CALL = re.compile(r'\b(?:call|invoke) .*?@(_R\w+)\(')


def split_top(s, sep):
    out, depth, i, last = [], 0, 0, 0
    n, k = len(s), len(sep)
    while i < n:
        c = s[i]
        if c in '<([{':
            depth += 1
        elif c in '>)]}':
            if not (c == '>' and i and s[i - 1] == '-'):
                depth -= 1
        elif depth == 0 and s.startswith(sep, i):
            out.append(s[last:i])
            i += k
            last = i
            continue
        i += 1
    out.append(s[last:])
    return out


def plain_path(t):
    """'a::b::C<X>' -> 'a.b.C'; None for a reference, tuple, slice, dyn or fn type."""
    t = t.strip()
    if not t or not re.match(r'[A-Za-z_]', t) or t.startswith(('dyn ', 'fn(', 'unsafe ', 'extern ')):
        return None
    segs = [x for x in split_top(t, '::') if not x.startswith('<')]
    segs = [re.sub(r'<.*$', '', x) for x in segs]
    return '.'.join(segs)


def to_fqn(dem):
    """A demangled v0 symbol -> (fqn of the function it belongs to, trait text or '')."""
    s = re.sub(r'\[[0-9a-f]{6,}\]', '', dem)
    trait = ''
    if s.startswith('<'):
        depth = 0
        for i, c in enumerate(s):
            if c == '<':
                depth += 1
            elif c == '>' and s[i - 1] != '-':
                depth -= 1
                if depth == 0:
                    break
        inner, rest = s[1:i], s[i + 1:]
        parts = split_top(inner, ' as ')
        base = plain_path(parts[0])
        if base is None:
            return None, ''
        trait = parts[1] if len(parts) > 1 else ''
        segs = [x for x in split_top(rest, '::') if x]
    else:
        segs = split_top(s, '::')
        base = None
    out = []
    for x in segs:
        if x.startswith('{'):
            trait = trait or '{closure}'
            break                       # a closure: the function it is written in
        if x.startswith('<'):
            continue                    # the type arguments of an instance
        out.append(re.sub(r'<.*$', '', x))
    if not out:
        return None, ''
    fq = ((base + '.') if base else '') + '.'.join(out)
    m = re.search(r'convert::From<(.*)>$', trait)
    if m and fq.endswith('.from'):
        fq += '(' + head(m.group(1)) + ')'      # one type has several From impls
    return fq, trait


def head(t):
    """The bare name of a type: '&mut a::b::C<X>' -> 'C'."""
    t = re.sub(r"^(?:&\s*(?:'\w+\s+)?(?:mut\s+)?|dyn\s+|impl\s+)+", '', t.strip())
    segs = [x for x in split_top(t, '::') if x and not x.startswith('<')]
    return re.sub(r'<.*$', '', segs[-1]).strip() if segs else t


def read_ll(paths):
    """-> (calls: symbol -> set of symbols, name: symbol -> (fqn, trait text))."""
    calls = defaultdict(set)
    for p in paths:
        cur = None
        with open(p, errors='replace') as f:
            for line in f:
                if line.startswith('define'):
                    m = RE_DEFINE.match(line)
                    cur = m.group(1) if m else None
                    if cur:
                        calls[cur]
                elif cur and ('call ' in line or 'invoke ' in line):
                    m = RE_CALL.search(line)
                    if m:
                        calls[cur].add(m.group(1))
    syms = sorted(set(calls) | {c for v in calls.values() for c in v})
    dem = subprocess.run(['c++filt'], input='\n'.join(syms), capture_output=True,
                         text=True).stdout.split('\n')
    return calls, {s: to_fqn(d) for s, d in zip(syms, dem)}
