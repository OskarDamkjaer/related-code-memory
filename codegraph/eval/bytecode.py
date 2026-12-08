#!/usr/bin/env python3
"""Compare the code graph with what the compiler resolved (bytecode, via javap).

usage: bytecode.py JARS_DIR GRAPH_DIR [--out report.json] [--samples N]

JARS_DIR   main jars built at the same commit the graph was indexed at
GRAPH_DIR  the Relate store (…/.codegraph/graph)

Java only: classes compiled from .java whose type is a :Java node. Names are compared
without parameter types because the graph has one node per overloaded name.
What bytecode cannot tell us is kept out of the strict numbers and reported:
  - code in anonymous/local classes (Outer$1): no method-level caller in the graph's terms
  - lambdas: attributed to the method they are written in (lambda$foo$0 -> foo)
  - method references (Foo::bar) only show up in the constant pool, so precision also
    has a lenient variant: "the caller's class references that method somewhere"
"""
import argparse
import collections
import json
import os
import re
import subprocess
import sys
import zipfile
from concurrent.futures import ThreadPoolExecutor

RE_HDR = re.compile(r'^(?:[a-z\- ]+ )?(class|interface|enum|@interface) (\S+?)(?:<.*?>)?(?= extends | implements |$)(.*)$')
RE_INVOKE = re.compile(r'invoke(?:virtual|special|static|interface)\s+#\d+(?:,\s*\d+)?\s+// (?:Interface)?Method (\S+)')
RE_FIELD = re.compile(r'(get|put)(?:field|static)\s+#\d+\s+// Field (\S+)')
RE_POOL = re.compile(r'= (?:Interface)?Methodref\s+\S+\s+// (\S+)')
RE_ANON = re.compile(r'\$\d')


def strip_generics(s):
    out, depth = [], 0
    for ch in s:
        if ch == '<':
            depth += 1
        elif ch == '>':
            depth -= 1
        elif depth == 0:
            out.append(ch)
    return ''.join(out)


def split_ref(ref, this):
    """'a/b/C.name:desc' | 'name:desc' | 'a/b/C."<init>":()V' -> (class, name, desc)"""
    head, _, desc = ref.partition(':')
    head = head.replace('"', '')
    if '.' in head:
        cls, _, name = head.rpartition('.')
        cls = cls.replace('/', '.')
    else:
        cls, name = this, head
    return cls, name, desc


def javap_jar(jar):
    with zipfile.ZipFile(jar) as z:
        names = [n[:-6].replace('/', '.') for n in z.namelist()
                 if n.endswith('.class') and not n.endswith(('module-info.class',
                                                               'package-info.class'))]
    classes = {}
    env = {k: v for k, v in os.environ.items() if k not in ('JAVA_TOOL_OPTIONS', '_JAVA_OPTIONS')}
    for i in range(0, len(names), 400):
        p = subprocess.Popen(['javap', '-v', '-p', '-cp', jar] + names[i:i + 400],
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                             env=env, errors='replace')
        cur = meth = None
        last_decl = ''
        src = ''
        for line in p.stdout:
            line = line.rstrip('\n')
            if line.startswith('  Compiled from "'):
                src = line.split('"')[1]
                continue
            if line and line[0] not in ' {}' and not line.startswith(('Classfile', 'Constant')):
                m = RE_HDR.match(strip_generics(line))
                if m:
                    rest = m.group(3)
                    sups = []
                    for part in re.split(r' extends | implements ', rest):
                        sups += [x.strip() for x in part.split(',') if x.strip()]
                    cur = {'name': m.group(2), 'kind': m.group(1), 'src': src, 'supers': sups,
                           'methods': {}, 'fields': [], 'pool': [], 'jar': os.path.basename(jar)}
                    classes[cur['name']] = cur
                    meth = None
                    src = ''
                continue
            if cur is None:
                continue
            if line.startswith('  ') and not line.startswith('   '):
                if line.endswith(';'):
                    last_decl = line.strip()
                m = RE_POOL.search(line) if '= ' in line else None
                if m:
                    cur['pool'].append(m.group(1))
                continue
            if line.startswith('    descriptor: '):
                desc = line[16:]
                if desc.startswith('('):
                    d = last_decl
                    if d.startswith('static {}'):
                        name = '<clinit>'
                    elif '(' not in d:
                        meth = None
                        continue
                    else:
                        name = strip_generics(d[:d.index('(')]).split()[-1]
                        if name == cur['name']:
                            name = '<init>'
                    meth = {'name': name, 'desc': desc, 'flags': '', 'calls': [], 'fields': []}
                    cur['methods'].setdefault(name, []).append(meth)
                else:
                    meth = None
                    cur['fields'].append(last_decl.rstrip(';').split()[-1])
                continue
            if meth is not None:
                if line.startswith('    flags: '):
                    if not meth['flags']:
                        meth['flags'] = line[11:]
                    continue
                m = RE_INVOKE.search(line)
                if m:
                    meth['calls'].append(m.group(1))
                    continue
                m = RE_FIELD.search(line)
                if m:
                    meth['fields'].append((m.group(1), m.group(2)))
            elif '= ' in line:
                m = RE_POOL.search(line)
                if m:
                    cur['pool'].append(m.group(1))
        p.wait()
    return classes


def extract(jars_dir, cache):
    if os.path.exists(cache):
        return json.load(open(cache))
    jars = sorted(os.path.join(jars_dir, j) for j in os.listdir(jars_dir) if j.endswith('.jar'))
    classes = {}
    with ThreadPoolExecutor(2) as ex:
        for res in ex.map(javap_jar, jars):
            classes.update(res)
    json.dump(classes, open(cache, 'w'))
    return classes


def cypher(graph, q):
    r = subprocess.run(['relate', '-d', graph, '--read-only', '--json', '--max-rows', '0', q],
                       capture_output=True, text=True, env=dict(os.environ, RELATE_TELEMETRY='0'))
    return json.loads(r.stdout)['data']


def g(name):
    """bytecode class name -> graph fqn"""
    return name.replace('$', '.')


def pr(truth, got):
    tp = len(truth & got)
    return {'truth': len(truth), 'graph': len(got), 'both': tp,
            'recall': round(tp / len(truth), 4) if truth else None,
            'precision': round(tp / len(got), 4) if got else None}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('jars')
    ap.add_argument('graph')
    ap.add_argument('--out', default='')
    ap.add_argument('--samples', type=int, default=15)
    ap.add_argument('--dump', default='', help='write the bytecode truth sets here (debugging)')
    ap.add_argument('--repo', default='', help='source tree: classes without a .java file '
                    'there (shaded libraries, generated code) are left out')
    a = ap.parse_args()
    classes = extract(a.jars, os.path.join(a.jars, '..', 'javap.json'))
    print(f'{len(classes)} classes in bytecode', file=sys.stderr)
    # javap prints nested supertypes of generic classes as a.Outer.Inner: map back to a.Outer$Inner
    for c in classes.values():
        fixed = []
        for sname in c['supers']:
            parts = sname.split('.')
            for k in range(len(parts) - 1, 0, -1):
                if sname in classes:
                    break
                cand = '.'.join(parts[:k]) + '$' + '$'.join(parts[k:])
                if cand in classes:
                    sname = cand
            fixed.append(sname)
        c['supers'] = fixed
        c['enum'] = any(x.startswith('java.lang.Enum') for x in fixed)
        c['record'] = 'java.lang.Record' in fixed
    no_source = 0
    if a.repo:
        have = collections.defaultdict(set)
        for d, ds, fs in os.walk(a.repo):
            ds[:] = [x for x in ds if x not in ('.git', 'target', '.codegraph')]
            for f in fs:
                if f.endswith('.java'):
                    have[f].add(d)
        for n in list(classes):
            c = classes[n]
            pkg = n.rsplit('.', 1)[0].replace('.', os.sep)
            if c['src'].endswith('.java') and not any(d.endswith(pkg) for d in have.get(c['src'], ())):
                c['src'] = ''          # keeps it resolvable as a supertype, out of scope otherwise
                no_source += 1

    types = {r['f']: r for r in cypher(a.graph,
             'MATCH (t:Type) RETURN t.fqn AS f, t.language AS l, t.isTest AS test, t.path AS p')}
    methods = collections.defaultdict(set)
    for r in cypher(a.graph, 'MATCH (t:Type)-[:DECLARES]->(m:Method) RETURN t.fqn AS t, m.name AS n'):
        methods[r['t']].add(r['n'])
    fields = collections.defaultdict(set)
    for r in cypher(a.graph, 'MATCH (t:Type)-[:DECLARES]->(m:Field) RETURN t.fqn AS t, m.name AS n'):
        fields[r['t']].add(r['n'])

    # ---- scope: named classes compiled from Java that the graph knows as Java types
    java = {n: c for n, c in classes.items() if c['src'].endswith('.java')}
    named = {n: c for n, c in java.items() if not RE_ANON.search(n)}
    in_graph = {n for n in named if types.get(g(n), {}).get('l') == 'Java'}
    report = {'classes_bytecode_java': len(java), 'classes_named': len(named),
              'anonymous_or_local': len(java) - len(named),
              'classes_without_source_in_repo': no_source,
              'types': {'bytecode_named': len(named), 'found_in_graph': len(in_graph),
                        'recall': round(len(in_graph) / len(named), 4)}}
    missing_types = sorted(set(named) - in_graph)
    report['types']['missing_sample'] = missing_types[:a.samples]
    report['types']['missing_nested'] = sum(1 for n in missing_types if '$' in n)
    scope_fqn = {g(n) for n in in_graph}

    # graph types of the same source files that bytecode does not have (extra nodes)
    paths = {types[g(n)]['p'] for n in in_graph}
    extra = [f for f, t in types.items() if t['l'] == 'Java' and t['p'] in paths and f not in scope_fqn]
    report['types']['graph_only_in_same_files'] = len(extra)
    report['types']['graph_only_sample'] = sorted(extra)[:a.samples]

    # ---- members
    bm = bf = gm_hit = gf_hit = 0
    miss_m = collections.Counter()
    miss_f = collections.Counter()
    for n in in_graph:
        c, f = classes[n], g(n)
        simple = n.rsplit('.', 1)[-1].rsplit('$', 1)[-1]
        for name, ms in c['methods'].items():
            if name == '<clinit>' or all('ACC_SYNTHETIC' in m['flags'] for m in ms):
                continue
            if name.startswith(('lambda$', 'access$')) or (c['enum'] and name in ('values', 'valueOf', '$values')):
                continue
            if c['record'] and name not in methods[f] and (
                    name in ('hashCode', 'equals', 'toString') or name in c['fields']):
                continue          # implicit record members
            if name == '<init>':
                continue          # implicit constructors have no source node; judged via calls
            bm += 1
            if name in methods[f]:
                gm_hit += 1
            else:
                miss_m[name] += 1
        for fl in c['fields']:
            if fl.startswith(('$', 'this$', 'val$')) or '$' in fl:
                continue
            bf += 1
            gf_hit += fl in fields[f]
            if fl not in fields[f]:
                miss_f['enum' if c['enum'] else 'record' if c['record'] else c['kind']] += 1
    report['methods'] = {'bytecode': bm, 'found_in_graph': gm_hit, 'recall': round(gm_hit / bm, 4),
                         'most_missed_names': miss_m.most_common(12)}
    report['fields'] = {'bytecode': bf, 'found_in_graph': gf_hit, 'recall': round(gf_hit / bf, 4),
                        'missed_by_kind': dict(miss_f)}

    # ---- inheritance
    truth_h = set()
    for n in in_graph:
        for s in classes[n]['supers']:
            if s in in_graph:
                truth_h.add((g(n), g(s)))
    got_h = {(r['a'], r['b']) for r in cypher(
        a.graph, 'MATCH (a:Type)-[:EXTENDS|IMPLEMENTS]->(b:Type) RETURN a.fqn AS a, b.fqn AS b')
        if r['a'] in scope_fqn and r['b'] in scope_fqn}
    report['inheritance'] = pr(truth_h, got_h)
    report['inheritance']['missing_sample'] = sorted(truth_h - got_h)[:a.samples]
    report['inheritance']['wrong_sample'] = sorted(got_h - truth_h)[:a.samples]

    # ---- calls
    supers = {n: [s for s in c['supers'] if s in classes] for n, c in classes.items()}

    def declaring(cls, name, desc):
        """Walk up the hierarchy to the class that declares name+desc (javac records the
        static receiver type, the graph points at the declaration)."""
        seen, todo = set(), [cls]
        while todo:
            c = todo.pop(0)
            if c in seen or c not in classes:
                continue
            seen.add(c)
            if any(m['desc'] == desc for m in classes[c]['methods'].get(name, ())):
                return c
            todo += supers[c]
        return None

    def ancestors(cls):
        seen, todo = set(), [cls]
        while todo:
            c = todo.pop()
            for s in supers.get(c, ()):
                if s not in seen:
                    seen.add(s)
                    todo.append(s)
        return seen

    def outer_named(n):
        parts = n.split('$')
        keep = [parts[0]]
        for p in parts[1:]:
            if p[:1].isdigit():
                break
            keep.append(p)
        return '$'.join(keep)

    def simple(n):
        return n.rsplit('.', 1)[-1].rsplit('$', 1)[-1]

    def gname(cls, name):
        return g(cls) + '.' + (simple(cls) if name == '<init>' else name)

    truth_c = set()             # (caller method fqn, callee method fqn)
    truth_new = set()           # (caller method fqn, created type fqn)
    truth_rw = {'get': set(), 'put': set()}
    class_refs = collections.defaultdict(set)   # outer named class fqn -> callee method fqns
    dropped = collections.Counter()
    self_calls = set()
    for n, c in java.items():
        owner = outer_named(n)
        if owner not in in_graph:
            continue
        anon = n != owner
        for ref in c['pool']:
            rc, rn, rd = split_ref(ref, n)
            d = declaring(rc, rn, rd) if rc in classes else None
            if d:
                class_refs[g(owner)].add(gname(d, rn))
                class_refs[g(owner)].add(gname(rc, rn))
        if anon:
            dropped['callers_in_anonymous_or_local_classes'] += sum(
                len(m['calls']) for ms in c['methods'].values() for m in ms)
            continue
        for name, ms in c['methods'].items():
            cname = name
            if name.startswith('lambda$'):
                cname = name.split('$')[1]
                cname = {'new': '<init>', 'static': '<clinit>'}.get(cname, cname)
            if cname == '<clinit>' or cname.startswith('access$'):
                continue
            for m in ms:
                if 'ACC_BRIDGE' in m['flags']:
                    continue
                caller = gname(n, cname)
                for ref in m['calls']:
                    rc, rn, rd = split_ref(ref, n)
                    if rc not in classes:
                        continue
                    if rn == '<init>':
                        if cname == '<init>' and (rc == n or rc in c['supers']):
                            continue        # this(...) / super(...)
                        if outer_named(rc) == rc and rc in in_graph:
                            truth_new.add((caller, g(rc)))
                        continue
                    d = declaring(rc, rn, rd)
                    if d is None or d not in in_graph:
                        dropped['callee_not_a_named_java_type_in_graph'] += 1
                        continue
                    if rn.startswith(('lambda$', 'access$')) or (
                            classes[d]['enum'] and rn in ('values', 'valueOf', '$values')):
                        continue
                    if caller == gname(d, rn):
                        self_calls.add(caller)   # recursion or delegation to another overload
                        continue
                    truth_c.add((caller, gname(d, rn)))
                for op, ref in m['fields']:
                    rc, rn, _ = split_ref(ref, n)
                    # fields resolve like methods: walk up to the declaring class
                    todo, seen, d = [rc], set(), None
                    while todo:
                        x = todo.pop(0)
                        if x in seen or x not in classes:
                            continue
                        seen.add(x)
                        if rn in classes[x]['fields']:
                            d = x
                            break
                        todo += supers[x]
                    if d and d in in_graph and '$' not in rn:
                        truth_rw[op].add((caller, g(d) + '.' + rn))

    all_methods = {t + '.' + m for t in scope_fqn for m in methods[t]}
    callers = {t + '.' + m for t in scope_fqn for m in methods[t]}
    rows = cypher(a.graph, 'MATCH (a:Method)-[r:INVOKES]->(b:Method) RETURN a.fqn AS a, b.fqn AS b, '
                           'r.strategy AS s, r.confidence AS c, b:Constructor AS ctor')
    got_c, strat, got_ctor, got_self = set(), {}, set(), set()
    for r in rows:
        if r['a'] not in callers:
            continue
        bt = r['b'].rsplit('.', 1)[0]
        if bt not in scope_fqn:
            continue
        if r['ctor']:
            got_ctor.add((r['a'], bt))
            continue
        if r['a'] == r['b']:
            got_self.add(r['a'])
            continue
        got_c.add((r['a'], r['b']))
        strat[(r['a'], r['b'])] = r['s'] or '?'
    # truth restricted to endpoints the graph has as nodes (node recall is reported above)
    t_all = truth_c
    truth_c = {(x, y) for x, y in t_all if x in all_methods and y in all_methods}
    calls = pr(truth_c, got_c)
    calls['truth_before_node_filter'] = len(t_all)
    calls['recall_incl_missing_nodes'] = round(len(t_all & got_c) / len(t_all), 4)

    # near misses: right name, a super/subtype's declaration instead of the resolved one
    by_caller_name = collections.defaultdict(set)
    for x, y in truth_c:
        by_caller_name[(x, y.rsplit('.', 1)[1])].add(y.rsplit('.', 1)[0])
    rev = {g(n): n for n in in_graph}

    def related(t1, t2):
        a1, a2 = rev.get(t1), rev.get(t2)
        return a1 and a2 and (a1 in ancestors(a2) or a2 in ancestors(a1))
    wrong = got_c - truth_c
    cat = collections.Counter()
    wrong_strict = []
    for x, y in wrong:
        yt, yn = y.rsplit('.', 1)
        if any(related(yt, t) for t in by_caller_name.get((x, yn), ())):
            cat['same_call_other_declaration_in_hierarchy'] += 1
        elif y in class_refs.get(x.rsplit('.', 1)[0], ()) or y in class_refs.get(
                g(outer_named(rev.get(x.rsplit('.', 1)[0], x.rsplit('.', 1)[0]))), ()):
            cat['referenced_elsewhere_in_class (lambda/anonymous/method ref/other overload)'] += 1
        else:
            cat['not_in_bytecode_of_that_class'] += 1
            wrong_strict.append((x, y, strat[(x, y)]))
    calls['graph_only_breakdown'] = dict(cat)
    calls['precision_lenient'] = round(1 - cat['not_in_bytecode_of_that_class'] / len(got_c), 4)
    per = collections.defaultdict(lambda: [0, 0, 0])
    for e in got_c:
        per[strat[e]][0] += 1
        per[strat[e]][1] += e in truth_c
    for x, y, s in wrong_strict:
        per[s][2] += 1
    calls['by_strategy'] = {s: {'edges': v[0], 'precision_strict': round(v[1] / v[0], 3),
                                'precision_lenient': round(1 - v[2] / v[0], 3)}
                            for s, v in sorted(per.items(), key=lambda kv: -kv[1][0])}
    missing = truth_c - got_c
    mcat = collections.Counter()
    got_by_caller_name = collections.defaultdict(set)
    for x, y in got_c:
        got_by_caller_name[(x, y.rsplit('.', 1)[1])].add(y.rsplit('.', 1)[0])
    for x, y in missing:
        yt, yn = y.rsplit('.', 1)
        if any(related(yt, t) for t in got_by_caller_name.get((x, yn), ())):
            mcat['graph_points_at_other_declaration_in_hierarchy'] += 1
        elif got_by_caller_name.get((x, yn)):
            mcat['graph_points_at_unrelated_type_with_same_name'] += 1
        else:
            mcat['no_edge_for_that_name'] += 1
    calls['bytecode_only_breakdown'] = dict(mcat)
    calls['recall_modulo_hierarchy'] = round(
        (calls['both'] + mcat['graph_points_at_other_declaration_in_hierarchy']) / len(truth_c), 4)
    import random
    random.seed(1)
    unexplained = sorted(
        e for e in missing if not got_by_caller_name.get((e[0], e[1].rsplit('.', 1)[1])))
    calls['missing_sample'] = random.sample(unexplained, min(a.samples, len(unexplained)))
    calls['wrong_sample'] = random.sample(sorted(wrong_strict), min(a.samples, len(wrong_strict)))
    if os.environ.get('MISSING_DUMP'):       # every missed call, to group by cause
        with open(os.environ['MISSING_DUMP'], 'w') as f:
            for x, y in sorted(missing):
                f.write(f'{x}\t{y}\t{int(bool(got_by_caller_name.get((x, y.rsplit(".", 1)[1]))))}\n')
    calls['excluded'] = dict(dropped)
    calls['self_calls (recursion/overload delegation, not in the numbers above)'] = pr(
        self_calls & all_methods, got_self)
    report['calls'] = calls

    # ---- object creation
    got_new = {(r['a'], r['b']) for r in cypher(
        a.graph, 'MATCH (a:Method)-[:CREATES]->(b:Type) RETURN a.fqn AS a, b.fqn AS b')
        if r['a'] in callers and r['b'] in scope_fqn}
    truth_new = {(x, y) for x, y in truth_new if x in all_methods}
    report['creates'] = pr(truth_new, got_new)
    report['constructor_invokes'] = pr(truth_new, got_ctor)
    report['creates_or_constructor_invokes'] = pr(truth_new, got_new | got_ctor)

    # ---- field access
    for op, rel in (('get', 'READS'), ('put', 'WRITES')):
        got = {(r['a'], r['b']) for r in cypher(
            a.graph, f'MATCH (a:Method)-[:{rel}]->(b:Field) RETURN a.fqn AS a, b.fqn AS b')
            if r['a'] in callers and r['b'].rsplit('.', 1)[0] in scope_fqn}
        t = {(x, y) for x, y in truth_rw[op] if x in all_methods
             and y.rsplit('.', 1)[1] in fields[y.rsplit('.', 1)[0]]}
        report[rel.lower()] = pr(t, got)
        if os.environ.get('MISSING_DUMP'):
            with open(os.environ['MISSING_DUMP'] + '.' + rel.lower(), 'w') as f:
                for x, y in sorted(t - got):
                    f.write(f'{x}\t{y}\n')
            with open(os.environ['MISSING_DUMP'] + '.' + rel.lower() + '.wrong', 'w') as f:
                for x, y in sorted(got - t):
                    f.write(f'{x}\t{y}\n')

    if a.dump:
        json.dump({'calls': sorted(truth_c), 'reads': sorted(truth_rw['get']),
                   'writes': sorted(truth_rw['put']), 'scope': sorted(scope_fqn),
                   'methods': sorted(all_methods)}, open(a.dump, 'w'))
    out = json.dumps(report, indent=1)
    if a.out:
        open(a.out, 'w').write(out)
    print(out)


if __name__ == '__main__':
    main()
