"""Bytecode for the code graph: what the compiler resolved, merged into the source graph.

read(paths)           javap over jars / class directories -> {class name: info}
discover(repo)        class directories of a built Maven/Gradle/sbt checkout
merge(exporter, cls)  mark source edges the compiler confirms, add the ones the indexer
                      missed, add library/JDK types and methods the code touches

Edges get `origin`: 'both' (indexer and compiler agree), 'bytecode' (compiler only),
'source' (indexer only, in a class that was compiled: treat with suspicion). Edges of code
that was not compiled have no origin.
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import zipfile
from collections import defaultdict, Counter
from concurrent.futures import ThreadPoolExecutor

RE_HDR = re.compile(r'^(?:[a-z\- ]+ )?(class|interface|enum|@interface) (\S+?)'
                    r'(?= extends | implements |$)(.*)$')
RE_INVOKE = re.compile(r'^\s+(\d+): invoke(?:virtual|special|static|interface)\s+#\d+(?:,\s*\d+)?'
                       r'\s+// (?:Interface)?Method (\S+)')
RE_FIELD = re.compile(r'^\s+(\d+): (get|put)(?:field|static)\s+#\d+\s+// Field (\S+)')
RE_POOL = re.compile(r'= (?:Interface)?Methodref\s+\S+\s+// (\S+)')
RE_LINE = re.compile(r'^\s+line (\d+): (\d+)$')
RE_ENCL = re.compile(r'^EnclosingMethod: \S+\s+// (\S+)$')
RE_ANON = re.compile(r'\$\d')
PARSER_VERSION = 3


def log(msg):
    print(f'[bytecode] {msg}', file=sys.stderr, flush=True)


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
        if cls.startswith('['):
            cls = 'java.lang.Object'          # array clone() and friends
        return cls.replace('/', '.'), name, desc
    return this, head, desc


def readable(desc, name):
    """(ILjava/lang/String;[J)V -> name(int, String, long[])"""
    prim = {'I': 'int', 'J': 'long', 'Z': 'boolean', 'B': 'byte', 'C': 'char', 'S': 'short',
            'F': 'float', 'D': 'double', 'V': 'void'}
    out, i, dims = [], 1, 0
    while i < len(desc) and desc[i] != ')':
        c = desc[i]
        if c == '[':
            dims += 1
            i += 1
            continue
        if c == 'L':
            j = desc.index(';', i)
            t = desc[i + 1:j].rsplit('/', 1)[-1].replace('$', '.')
            i = j + 1
        else:
            t = prim.get(c, c)
            i += 1
        out.append(t + '[]' * dims)
        dims = 0
    return f'{name}({", ".join(out)})'


def _finish(meth):
    """pc -> source line for the calls of one method."""
    table = sorted(meth.pop('_lines', []))
    def line(pc):
        best = 0
        for p, ln in table:
            if p > pc:
                break
            best = ln
        return best
    meth['calls'] = [[r, line(pc)] for pc, r in meth['calls']]
    meth['fields'] = [[op, r, line(pc)] for pc, op, r in meth['fields']]
    meth['line'] = table[0][1] if table else 0


def javap(classpath, names):
    classes = {}
    env = {k: v for k, v in os.environ.items() if k not in ('JAVA_TOOL_OPTIONS', '_JAVA_OPTIONS')}
    for i in range(0, len(names), 300):
        p = subprocess.Popen(['javap', '-v', '-p', '-cp', classpath] + names[i:i + 300],
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                             env=env, errors='replace')
        cur = meth = None
        last_decl = src = ''
        want_flags = False
        for line in p.stdout:
            line = line.rstrip('\n')
            if line.startswith('  Compiled from "'):
                src = line.split('"')[1]
                continue
            if line and line[0] not in ' {}':
                if line.startswith(('Classfile', 'Constant pool', 'SourceFile', 'InnerClasses',
                                    'BootstrapMethods', 'NestMembers', 'NestHost', 'Record',
                                    'RuntimeVisible', 'RuntimeInvisible', 'Signature',
                                    'PermittedSubclasses', 'Deprecated', 'Module', 'Synthetic')):
                    continue
                m = RE_ENCL.match(line)
                if m and cur is not None:
                    cur['enclosing'] = m.group(1)
                    continue
                m = RE_HDR.match(strip_generics(line))
                if m:
                    if meth is not None:
                        _finish(meth)
                    sups = []
                    for part in re.split(r' extends | implements ', m.group(3)):
                        sups += [x.strip() for x in part.split(',') if x.strip()]
                    cur = {'name': m.group(2), 'kind': m.group(1), 'src': src, 'supers': sups,
                           'methods': {}, 'fields': [], 'pool': [], 'flags': ''}
                    classes[cur['name']] = cur
                    meth, src, want_flags = None, '', True
                continue
            if cur is None:
                continue
            if line.startswith('  ') and not line.startswith('   '):
                if want_flags and line.startswith('  flags: '):
                    cur['flags'] = line[9:]
                    want_flags = False
                elif line.endswith(';'):
                    last_decl = line.strip()
                elif '= ' in line:
                    m = RE_POOL.search(line)
                    if m:
                        cur['pool'].append(m.group(1))
                continue
            if line.startswith('    descriptor: '):
                desc = line[16:]
                if meth is not None:
                    _finish(meth)
                    meth = None
                d = last_decl
                if desc.startswith('('):
                    if d.startswith('static {}'):
                        name = '<clinit>'
                    elif '(' not in d:
                        continue
                    else:
                        name = strip_generics(d[:d.index('(')]).split()[-1]
                        if name == cur['name']:
                            name = '<init>'
                    meth = {'name': name, 'desc': desc, 'flags': '', 'calls': [], 'fields': [],
                            '_lines': []}
                    cur['methods'].setdefault(name, []).append(meth)
                else:
                    cur['fields'].append(d.rstrip(';').split('=')[0].split()[-1])
                continue
            if meth is not None:
                if line.startswith('    flags: '):
                    if not meth['flags']:
                        meth['flags'] = line[11:]
                    continue
                m = RE_INVOKE.match(line)
                if m:
                    meth['calls'].append((int(m.group(1)), m.group(2)))
                    continue
                m = RE_FIELD.match(line)
                if m:
                    meth['fields'].append((int(m.group(1)), m.group(2), m.group(3)))
                    continue
                m = RE_LINE.match(line)
                if m:
                    meth['_lines'].append((int(m.group(2)), int(m.group(1))))
            elif '= ' in line:
                m = RE_POOL.search(line)
                if m:
                    cur['pool'].append(m.group(1))
        if meth is not None:
            _finish(meth)
            meth = None
        p.wait()
    return classes


def _class_names(path):
    if os.path.isdir(path):
        out = []
        for d, _, fs in os.walk(path):
            for f in fs:
                if f.endswith('.class'):
                    out.append(os.path.relpath(os.path.join(d, f), path)[:-6].replace(os.sep, '.'))
    else:
        with zipfile.ZipFile(path) as z:
            out = [n[:-6].replace('/', '.') for n in z.namelist() if n.endswith('.class')]
    return [n for n in out if not n.endswith(('module-info', 'package-info'))
            and not n.startswith('META-INF')]


def _stamp(path):
    if os.path.isdir(path):
        n, newest = 0, 0
        for d, _, fs in os.walk(path):
            for f in fs:
                if f.endswith('.class'):
                    n += 1
                    newest = max(newest, int(os.stat(os.path.join(d, f)).st_mtime))
        return f'{n}:{newest}'
    st = os.stat(path)
    return f'{st.st_size}:{int(st.st_mtime)}'


def read(paths, cache_dir=None, threads=int(os.environ.get('CODEGRAPH_JAVAP_THREADS', '2'))):
    """javap every jar / class directory; results are cached per input."""
    def one(path):
        key = hashlib.sha1(f'{PARSER_VERSION}|{os.path.abspath(path)}|{_stamp(path)}'
                           .encode()).hexdigest()[:20]
        cf = os.path.join(cache_dir, key + '.json') if cache_dir else None
        if cf and os.path.exists(cf):
            with open(cf) as f:
                return json.load(f)
        res = javap(path, _class_names(path))
        for c in res.values():
            c['from'] = os.path.basename(path.rstrip('/'))
        if cf:
            os.makedirs(cache_dir, exist_ok=True)
            with open(cf + '.tmp', 'w') as f:
                json.dump(res, f)
            os.replace(cf + '.tmp', cf)
        return res
    t = time.time()
    classes = {}
    with ThreadPoolExecutor(threads) as ex:
        for res in ex.map(one, paths):
            for n, c in res.items():
                classes.setdefault(n, c)
    log(f'{len(classes)} classes from {len(paths)} jars/directories in {time.time()-t:.0f}s')
    return classes


def discover(repo):
    """Compiled main and test classes of a built checkout (Maven, Gradle, sbt)."""
    out = []
    for d, dirs, _ in os.walk(repo):
        dirs[:] = [x for x in dirs if x not in ('.git', 'node_modules', '.codegraph', 'src')]
        base = os.path.basename(d)
        parent = os.path.basename(os.path.dirname(d))
        if (parent == 'target' and base in ('classes', 'test-classes')) or \
                (base in ('main', 'test') and os.sep + os.path.join('build', 'classes') + os.sep in d) or \
                (parent.startswith('scala-') and base in ('classes', 'test-classes')):
            out.append(d)
            dirs[:] = []
    return sorted(out)


def expand(paths):
    """Directories of jars -> the jars; class directories and jars as they are."""
    out = []
    for p in paths:
        if os.path.isdir(p):
            jars = sorted(os.path.join(p, f) for f in os.listdir(p) if f.endswith('.jar')
                          and not f.endswith(('-sources.jar', '-javadoc.jar')))
            out += jars if jars else [p]
        elif os.path.exists(p):
            out.append(p)
    return out


def merge(ex, classes):
    """Fold bytecode facts into the exporter's relationship rows (call before depends_on)."""
    N, kind, parent, fqn = ex.nodes, ex.kind, ex.parent, ex.fqn
    st = ex.stats
    t0 = time.time()
    type_by_fqn = {}
    for nid, k in kind.items():
        if k == 'type':
            type_by_fqn.setdefault(fqn[nid], nid)
    methods_of, fields_of = defaultdict(dict), defaultdict(dict)
    for nid, k in kind.items():
        p = parent.get(nid)
        if p is None:
            continue
        if k == 'method':
            methods_of[p].setdefault(N[nid][1], nid)
        elif k == 'field':
            fields_of[p].setdefault(N[nid][1], nid)

    # javap prints nested supertypes of generic classes as a.Outer.Inner
    for c in classes.values():
        fixed = []
        for s in c['supers']:
            parts = s.split('.')
            for k in range(len(parts) - 1, 0, -1):
                if s in classes:
                    break
                cand = '.'.join(parts[:k]) + '$' + '$'.join(parts[k:])
                if cand in classes:
                    s = cand
            fixed.append(s)
        c['supers'] = fixed

    def gname(n):
        return n.replace('$', '.')

    def tnode(n):
        """graph Type node of a bytecode class: exact, or Scala object (Foo$ kept as is)"""
        t = type_by_fqn.get(gname(n))
        if t is None and n.endswith('$'):
            t = type_by_fqn.get(gname(n[:-1]) + '$')
        return t

    node_of = {}
    for n in classes:
        if not RE_ANON.search(n):
            t = tnode(n)
            if t is not None:
                node_of[n] = t
    st['bytecode_classes'] = len(classes)
    st['bytecode_classes_matched_to_types'] = len(node_of)
    if not node_of:
        log('no compiled class matches a type in the graph; nothing merged')
        return

    supers = {n: [s for s in c['supers'] if s in classes] for n, c in classes.items()}

    def declaring(cls, name, desc):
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

    def declaring_field(cls, name):
        seen, todo = set(), [cls]
        while todo:
            c = todo.pop(0)
            if c in seen or c not in classes:
                continue
            seen.add(c)
            if name in classes[c]['fields']:
                return c
            todo += supers[c]
        return None

    def simple(n):
        return n.rsplit('.', 1)[-1].rsplit('$', 1)[-1]

    def member_node(cls, name):
        """Source node for method `name` of compiled class `cls` (or the type for code
        without a source method: initializers, implicit members)."""
        t = node_of.get(cls)
        if t is None:
            return None
        if name == '<init>':
            return methods_of[t].get(simple(cls).rstrip('$')) or t
        return methods_of[t].get(name) or t

    def caller_node(cls, name, depth=0):
        """Where code of method `name` in class `cls` lives in the source graph. Lambdas
        belong to the method they are written in; anonymous and local classes to the
        method (or type) that encloses them."""
        if name.startswith('lambda$'):
            parts = name.split('$')
            name = {'new': '<init>', 'static': '<clinit>'}.get(parts[1], parts[1]) \
                if len(parts) > 1 else name
        if cls in node_of:
            if name == '<clinit>' or name.startswith('access$'):
                return node_of[cls]
            return member_node(cls, name)
        if depth > 6:
            return None
        enc = classes[cls].get('enclosing') if cls in classes else None
        if enc:
            ec, _, em = enc.rpartition('.') if '.' in enc and enc not in classes else (enc, '', '')
            if enc.replace('/', '.') in classes:
                ec, em = enc.replace('/', '.'), ''
            ec = ec.replace('/', '.')
            if ec in classes:
                return caller_node(ec, em.replace('"', '') or '<clinit>', depth + 1)
        if '$' in cls:
            return caller_node(cls.rsplit('$', 1)[0], '<clinit>', depth + 1)
        return None

    # index the rows the indexer produced
    idx = {}
    for typ in ('INVOKES', 'CREATES', 'READS', 'WRITES', 'EXTENDS', 'IMPLEMENTS'):
        idx[typ] = {(s, t): p for s, t, p in ex.rel_rows[typ]}
    compiled_nodes = set(node_of.values())
    ext_types, ext_methods = {}, {}

    def ext_type(n):
        key = 'xt:' + n
        if key not in ext_types:
            ext_types[key] = n
        return key

    def ext_method(cls, name):
        key = f'xm:{cls}.{name}'
        if key not in ext_methods:
            ext_methods[key] = (cls, name)
            ex.add_rel('DECLARES', ext_type(cls), key)
        return key

    def put(typ, s, t, line=0, desc=None):
        if s is None or t is None or s == t:
            return
        p = idx[typ].get((s, t))
        if p is None:
            p = {'origin': 'bytecode'}
            if typ in ('INVOKES', 'CREATES'):
                p.update(line=line or None, confidence=1.0, strategy='bytecode')
            idx[typ][(s, t)] = p
            ex.rel_rows[typ].append((s, t, p))
            st[f'bytecode_added_{typ}'] += 1
        elif p.get('origin') is None:
            p['origin'] = 'both'
            st[f'bytecode_confirmed_{typ}'] += 1
        if desc is not None:
            p.setdefault('_descs', set()).add(desc)

    overloads = defaultdict(set)         # method node -> readable signatures
    for n, c in classes.items():
        t = node_of.get(n)
        if t is not None:
            for s in c['supers']:
                if s in node_of:
                    is_if = classes[s]['kind'] == 'interface'
                    typ = 'IMPLEMENTS' if is_if and c['kind'] != 'interface' else 'EXTENDS'
                    other = 'EXTENDS' if typ == 'IMPLEMENTS' else 'IMPLEMENTS'
                    if (t, node_of[s]) in idx[other]:      # indexer chose the other label
                        idx[other][(t, node_of[s])].setdefault('origin', 'both')
                    else:
                        put(typ, t, node_of[s])
                elif s not in classes and s not in ('java.lang.Object', 'java.lang.Record') \
                        and not s.startswith('java.lang.Enum'):
                    put('IMPLEMENTS' if c['kind'] != 'interface' else 'EXTENDS', t, ext_type(s))
            for name, ms in c['methods'].items():
                mn = methods_of[t].get(simple(n).rstrip('$') if name == '<init>' else name)
                if mn is not None:
                    for m in ms:
                        if 'ACC_SYNTHETIC' not in m['flags'] and 'ACC_BRIDGE' not in m['flags']:
                            overloads[mn].add(readable(m['desc'], N[mn][1]))
        for name, ms in c['methods'].items():
            src = caller_node(n, name)
            if src is None:
                continue
            for m in ms:
                if 'ACC_BRIDGE' in m['flags']:
                    continue
                for ref, line in m['calls']:
                    rc, rn, rd = split_ref(ref, n)
                    if rn.startswith(('lambda$', 'access$')):
                        continue
                    if rc not in classes:                         # library / JDK
                        if rn == '<init>':
                            if rc != 'java.lang.Object':
                                put('CREATES', src, ext_type(rc), line)
                        else:
                            put('INVOKES', src, ext_method(rc, rn), line, readable(rd, rn))
                        continue
                    if rn == '<init>':
                        if name == '<init>' and (rc == n or rc in c['supers']):
                            continue                              # this(...) / super(...)
                        tt = node_of.get(rc)
                        if tt is not None:
                            put('CREATES', src, tt, line)
                            ctor = methods_of[tt].get(simple(rc).rstrip('$'))
                            if ctor is not None:
                                put('INVOKES', src, ctor, line, readable(rd, simple(rc)))
                        elif RE_ANON.search(rc):
                            # new Runnable() {...}: creates whatever the anonymous class is
                            for s in classes[rc]['supers']:
                                if s in node_of:
                                    put('CREATES', src, node_of[s], line)
                        continue
                    d = declaring(rc, rn, rd)
                    if d is None:
                        # declared by a library supertype of a repo class
                        continue
                    dt = node_of.get(d)
                    if dt is None:
                        continue
                    callee = methods_of[dt].get(rn)
                    if callee is None:
                        st['bytecode_callee_without_source_node'] += 1
                        continue
                    put('INVOKES', src, callee, line, readable(rd, rn))
                for op, ref, line in m['fields']:
                    rc, rn, _ = split_ref(ref, n)
                    d = declaring_field(rc, rn) if rc in classes else None
                    dt = node_of.get(d) if d else None
                    f = fields_of[dt].get(rn) if dt is not None else None
                    if f is not None and kind.get(src) == 'method':
                        put('READS' if op == 'get' else 'WRITES', src, f)

    # indexer edges out of compiled code that the compiler did not confirm
    for typ in ('INVOKES', 'CREATES', 'READS', 'WRITES', 'EXTENDS', 'IMPLEMENTS'):
        for (s, t), p in idx[typ].items():
            if p.get('origin') is None:
                enc = ex.enclosing_type(s) if isinstance(s, int) else None
                if enc in compiled_nodes:
                    p['origin'] = 'source'
                    st[f'bytecode_unconfirmed_{typ}'] += 1
            ds = p.pop('_descs', None)
            if ds and typ == 'INVOKES':
                p['overloads'] = ' | '.join(sorted(ds))[:500]

    ex.bytecode = {'overloads': {k: sorted(v) for k, v in overloads.items()},
                   'compiled_types': compiled_nodes,
                   'ext_types': ext_types, 'ext_methods': ext_methods}
    st['bytecode_external_types'] = len(ext_types)
    st['bytecode_external_methods'] = len(ext_methods)
    log(f'merged in {time.time()-t0:.0f}s: ' + ', '.join(
        f'{k[9:]} {v}' for k, v in sorted(st.items()) if k.startswith('bytecode_')))


def write_nodes(ex, w):
    """External (library/JDK) types and methods as nodes. `w` is the exporter's csv opener."""
    bc = getattr(ex, 'bytecode', None)
    if not bc:
        return
    f, wr, path = w('ext_types.csv', [':ID', ':LABEL', 'name', 'fqn', 'package',
                                      'external:boolean'])
    for key, n in bc['ext_types'].items():
        wr.writerow([key, 'External', n.rsplit('.', 1)[-1].replace('$', '.'), n.replace('$', '.'),
                     n.rsplit('.', 1)[0] if '.' in n else '', 'true'])
    f.close()
    ex.node_files.append(('Type', path))
    f, wr, path = w('ext_methods.csv', [':ID', ':LABEL', 'name', 'fqn', 'external:boolean'])
    for key, (cls, name) in bc['ext_methods'].items():
        wr.writerow([key, 'External', name, f'{cls.replace("$", ".")}.{name}', 'true'])
    f.close()
    ex.node_files.append(('Method', path))
