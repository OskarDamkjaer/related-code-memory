#!/usr/bin/env python3
"""Rust: the graph's calls compared with what the compiler emitted, for one crate.

    cargo rustc -p CRATE --lib -- --emit=llvm-ir -C symbol-mangling-version=v0
    python3 rust_ir.py REPO target/debug/deps/CRATE-*.ll --crate CRATE [--show K]

The LLVM IR of a debug build names, per function, every function it calls directly.
That is the nearest thing Rust has to the class files the JVM graph is checked against.
Symbols are demangled with c++filt and mapped to the graph's names: a closure counts as
the function it is written in, an instance of a generic as the generic. Compared are
caller and callee pairs where the caller is a function of the crate that the IR
defines and the callee is a function or method the graph has. A callee that is an
instance of a library generic is looked through, so the `From::from` behind a `?` or
an `.into()` and the `Drop::drop` behind a scope end count as calls of the function.

Not comparable, and counted apart: a call through `dyn Trait` is indirect in the IR
(the graph has it, to the trait method); a call on `T: Trait` is to the impl in the IR
and to the trait method in the graph (counted as agreeing when the impl overrides it);
`#[inline(always)]` callees can vanish from the IR. A call written in the body of a
macro_rules! macro is in the graph as caller -> macro -> callee and counted as that.
"""
import argparse
import json
import os
import re
import subprocess
import sys
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
CG = os.path.join(os.path.dirname(HERE), 'codegraph')


def query(repo, stmt):
    r = subprocess.run([sys.executable, CG, 'query', '--raw', '--jsonl', stmt], cwd=repo,
                       capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit('query failed: ' + (r.stderr or r.stdout)[-500:])
    return [json.loads(l) for l in r.stdout.splitlines() if l.strip().startswith('{')]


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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('repo')
    ap.add_argument('ll')
    ap.add_argument('--crate', required=True, help='crate name as in the graph, e.g. relate_storage')
    ap.add_argument('--show', type=int, default=12)
    ap.add_argument('--ir-name', default='',
                    help='the crate as the compiler names it, when it differs (a binary: rg for ripgrep)')
    ap.add_argument('--depth', type=int, default=3,
                    help='how many library generics deep a call is looked through')
    a = ap.parse_args()
    repo = os.path.abspath(a.repo)
    define = re.compile(r'^define .*?@(_R\w+)\(')
    callre = re.compile(r'\b(?:call|invoke) .*?@(_R\w+)\(')
    calls = defaultdict(set)
    cur = None
    with open(a.ll, errors='replace') as f:
        for line in f:
            if line.startswith('define'):
                m = define.match(line)
                cur = m.group(1) if m else None
            elif cur and ('call ' in line or 'invoke ' in line):
                m = callre.search(line)
                if m:
                    calls[cur].add(m.group(1))
    syms = sorted(set(calls) | {c for v in calls.values() for c in v})
    dem = subprocess.run(['c++filt'], input='\n'.join(syms), capture_output=True,
                         text=True).stdout.split('\n')
    name = {s: to_fqn(d) for s, d in zip(syms, dem)}
    if a.ir_name:
        ren = lambda f: a.crate + f[len(a.ir_name):] if f and (f + '.').startswith(a.ir_name + '.') else f
        name = {s: (ren(f), tr) for s, (f, tr) in name.items()}

    FQ = ("CASE WHEN {v}.name = 'from' AND {v}.params IS NOT NULL THEN {v}.fqn + {v}.params "
          "ELSE {v}.fqn END")
    methods = query(repo, "MATCH (m:Method:Rust) WHERE NOT m:Macro RETURN " + FQ.format(v='m')
                    + " AS f, m.path AS p, 'Derived' IN labels(m) AS d, m.startLine AS l")
    known = defaultdict(list)

    def norm(f):
        if f.endswith(')') and '.from(' in f:
            a, b = f.rsplit('(', 1)
            return a + '(' + head(b[:-1].split(',')[0]) + ')'
        return f
    for m in methods:
        known[norm(m['f'])].append(m)
    over = defaultdict(set)
    for r in query(repo, "MATCH (m:Method:Rust)-[:OVERRIDES]->(t:Method) "
                         "RETURN DISTINCT " + FQ.format(v='m') + " AS m, t.fqn AS t"):
        over[norm(r['m'])].add(r['t'])
    pre = a.crate + '.'
    graph = defaultdict(set)
    how = {}
    passed = defaultdict(set)
    for r in query(repo, "MATCH (c:Method:Rust)-[:REFERENCES]->(m:Method:Rust) WHERE c.fqn "
                         "STARTS WITH " + json.dumps(pre) + " RETURN c.fqn AS c, m.fqn AS m"):
        passed[r['c']].add(r['m'])
    for r in query(repo, "MATCH (c:Method:Rust)-[r:INVOKES]->(m:Method) WHERE c.fqn STARTS WITH "
                         + json.dumps(pre) + " AND NOT m:Macro RETURN c.fqn AS c, " + FQ.format(v='m') + " AS m, "
                         "'External' IN labels(m) AS x, r.strategy AS s"):
        if not r['x'] and norm(r['m']) != r['c']:
            graph[r['c']].add(norm(r['m']))
            how[(r['c'], norm(r['m']))] = r['s'] or 'written'
    # a call written in the body of a macro_rules! macro: caller -> macro -> callee
    for r in query(repo, "MATCH (c:Method:Rust)-[:INVOKES]->(:Macro)-[:INVOKES*1..2]->(m:Method:Rust) "
                         "WHERE c.fqn STARTS WITH " + json.dumps(pre) + " AND NOT m:Macro "
                         "RETURN DISTINCT c.fqn AS c, " + FQ.format(v='m') + " AS m"):
        k = (r['c'], norm(r['m']))
        if norm(r['m']) != r['c'] and k not in how:
            graph[r['c']].add(norm(r['m']))
            how[k] = 'through a macro body'
    has_over = {t for ts in over.values() for t in ts}

    ir = defaultdict(set)
    ir_trait = {}
    via = {}
    for c, callees in calls.items():
        cf = name[c][0]
        if not cf or not cf.startswith(pre) or cf not in known:
            continue
        ir.setdefault(cf, set())
        # an instance of a library generic (`from_residual` behind `?`, `Into::into`,
        # `drop_in_place`, `Option::map`) is looked through, --depth levels deep
        seen, todo = set(), [(t, 0) for t in callees]
        while todo:
            t, depth = todo.pop()
            if t in seen:
                continue
            seen.add(t)
            tf, tr = name[t]
            if tr == '{closure}':
                continue                # calling a closure is not calling where it is written
            if tf and tf in known:
                if tf != cf:
                    ir[cf].add(tf)
                    ir_trait[(cf, tf)] = tr
                    via[(cf, tf)] = depth
            elif depth < a.depth and t in calls:
                todo += [(x, depth + 1) for x in calls[t]]
    both = ir_only = g_only = as_value = 0
    miss, extra = [], []
    by_how = defaultdict(lambda: [0, 0])
    g_kinds = Counter()
    for cf, tset in ir.items():
        gset = graph.get(cf, set())
        # the graph points at the trait method where the IR has the impl
        g_eq = set(gset)
        for t in tset:
            if t not in gset and over.get(t, set()) & gset:
                g_eq.add(t)
        for t in tset:
            if t in g_eq:
                both += 1
            elif t in passed.get(cf, ()):
                as_value += 1           # handed on as a value: REFERENCES in the graph
            else:
                ir_only += 1
                miss.append((cf, t, ir_trait.get((cf, t), '')))
        ir_as_trait = set(tset)
        for t in tset:
            ir_as_trait |= over.get(t, set())
        for t in gset:
            h = how.get((cf, t), 'written')
            by_how[h][0] += 1
            if t in ir_as_trait:
                by_how[h][1] += 1
        for t in gset - ir_as_trait:
            g_only += 1
            k = ('a trait method (dispatch through dyn is not a direct call in the IR)'
                 if t in has_over else 'inferred: ' + how[(cf, t)]
                 if how.get((cf, t), 'written') != 'written' else 'other')
            g_kinds[k] += 1
            extra.append((cf, t, k))
    def bucket(c, t, tr):
        n = t.rsplit('.', 1)[-1]
        trn = tr
        if 'convert::From' in trn or 'convert::Into' in trn or 'TryFrom' in trn:
            return 'conversion (From, Into, TryFrom)'
        if trn.endswith('ops::drop::Drop'):
            return 'Drop'
        if any(m['d'] for m in known[t]):
            return 'derived method'
        if via.get((c, t)):
            return 'through a library generic (a callback, an iterator)'
        if re.search(r'ops::|cmp::|fmt::|iter::|default::Default|clone::Clone|hash::Hash|'
                     r'borrow::|AsRef|deref', trn):
            return 'operator or std trait (' + trn.rsplit('::', 1)[-1].split('<')[0] + ')'
        return 'other'
    kinds = Counter(bucket(*m) for m in miss)
    print(json.dumps({
        'crate': a.crate, 'callers_compared': len(ir),
        'pairs_in_both': both, 'ir_only': ir_only, 'graph_only': g_only,
        'ir_pairs_the_graph_has_as_a_function_passed_on': as_value,
        'graph_has_of_ir': round(both / max(1, both + ir_only), 4),
        'ir_has_of_graph': round(both / max(1, both + g_only), 4),
        'ir_only_by_kind': dict(kinds.most_common()),
        'graph_only_by_kind': dict(g_kinds.most_common()),
        'graph_pairs_by_how_found': {k: {'pairs': v[0], 'in_ir': v[1]}
                                     for k, v in sorted(by_how.items())}}, indent=1))
    by = defaultdict(list)
    for m in miss:
        by[bucket(*m)].append(m)
    for k, lst in by.items():
        print(f'\nIR only, {k}:')
        for c, t, tr in sorted(lst)[:a.show]:
            print(f'  {c} -> {t}' + (f'   [{tr}]' if tr else ''))
    gby = defaultdict(list)
    for c, t, k in extra:
        gby[k].append((c, t))
    for k, lst in gby.items():
        print(f'\ngraph only, {k}:')
        for c, t in sorted(lst)[:a.show]:
            print(f'  {c} -> {t}')


if __name__ == '__main__':
    main()
