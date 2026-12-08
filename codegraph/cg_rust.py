"""Rust: the graph of the .rs files, from a rust-analyzer SCIP index.

`rust-analyzer scip` writes every definition and every resolved reference of a cargo
workspace. For Rust it plays the part the class files play for JVM code: the nodes and
edges of a file it covers are the compiler front end's, not a source parser's guess.

read_scip()   a small protobuf reader for the SCIP file (no dependency)
build(ex)     nodes and edges into the exporter
write_nodes() the csv files
"""
import bisect
import os
import re
import sys
import time
from collections import defaultdict, Counter


def log(msg):
    print(f'[codegraph] {msg}', file=sys.stderr, flush=True)


# ---------------------------------------------------------------- protobuf
def _varint(b, i):
    r = s = 0
    while True:
        c = b[i]
        i += 1
        r |= (c & 0x7F) << s
        if c < 0x80:
            return r, i
        s += 7


def _fields(b):
    i, n = 0, len(b)
    while i < n:
        k, i = _varint(b, i)
        f, t = k >> 3, k & 7
        if t == 0:
            v, i = _varint(b, i)
        elif t == 2:
            ln, i = _varint(b, i)
            v = b[i:i + ln]
            i += ln
        elif t == 1:
            v = b[i:i + 8]
            i += 8
        elif t == 5:
            v = b[i:i + 4]
            i += 4
        else:
            raise ValueError(f'SCIP: wire type {t}')
        yield f, t, v


def _ints(v):
    out, i, n = [], 0, len(v)
    while i < n:
        x, i = _varint(v, i)
        out.append(x)
    return out


def _range(r):
    return (r[0], r[1], r[0], r[2]) if len(r) == 3 else tuple(r[:4])


def _occurrence(b):
    rng = enc = None
    sym = ''
    roles = 0
    for f, t, v in _fields(b):
        if f == 1 and t == 2:
            rng = _range(_ints(v))
        elif f == 2:
            sym = bytes(v).decode('utf-8', 'replace')
        elif f == 3:
            roles = v
        elif f == 7 and t == 2:
            enc = _range(_ints(v))
    return rng, sym, roles, enc


def _symbol_info(b):
    sym = name = sig = ''
    kind = 0
    doc = []
    for f, t, v in _fields(b):
        if f == 1:
            sym = bytes(v).decode('utf-8', 'replace')
        elif f == 3:
            doc.append(bytes(v).decode('utf-8', 'replace'))
        elif f == 5:
            kind = v
        elif f == 6:
            name = bytes(v).decode('utf-8', 'replace')
        elif f == 7:
            for f2, t2, v2 in _fields(v):
                if f2 == 5:
                    sig = bytes(v2).decode('utf-8', 'replace')
    return sym, kind, name, sig, '\n'.join(doc)


def read_scip(path):
    """-> (project root, [(relative path, document bytes)])."""
    with open(path, 'rb') as f:
        data = memoryview(f.read())
    root, docs = '', []
    for f, t, v in _fields(data):
        if f == 1:
            for f2, t2, v2 in _fields(v):
                if f2 == 3:
                    root = bytes(v2).decode()
        elif f == 2:
            rel = ''
            for f2, t2, v2 in _fields(v):
                if f2 == 1:
                    rel = bytes(v2).decode('utf-8', 'replace')
                    break
            docs.append((rel, v))
    if root.startswith('file://'):
        root = root[len('file://'):]
    return root, docs


def document(b, want_occ=True, want_syms=True):
    occ, syms = [], []
    for f, t, v in _fields(b):
        if f == 2 and want_occ:
            occ.append(_occurrence(v))
        elif f == 3 and want_syms:
            syms.append(_symbol_info(v))
    return occ, syms


# ---------------------------------------------------------------- symbols
# SymbolInformation.Kind values rust-analyzer uses
K_ASSOC_TYPE, K_CONST, K_ENUM, K_VARIANT, K_FIELD, K_FUNCTION, K_MACRO, K_METHOD = \
    3, 8, 11, 12, 15, 17, 25, 26
K_MODULE, K_STATIC, K_STRUCT, K_TRAIT, K_TYPE_ALIAS, K_UNION, K_TRAIT_METHOD, K_STATIC_METHOD = \
    29, 45, 49, 53, 55, 59, 70, 80
TYPE_KINDS = {K_ENUM: 'Enum', K_STRUCT: 'Class;Struct', K_TRAIT: 'Interface;Trait',
              K_TYPE_ALIAS: 'TypeAlias', K_UNION: 'Class;Union'}
METHOD_KINDS = {K_FUNCTION, K_METHOD, K_TRAIT_METHOD, K_STATIC_METHOD, K_MACRO}
FIELD_KINDS = {K_FIELD, K_CONST, K_STATIC, K_VARIANT, 82}

_IDENT = re.compile(r'[A-Za-z0-9_+\-$]+')


def descriptors(s):
    """'a/b/T#m().' -> [('a','/'), ('b','/'), ('T','#'), ('m','(')] ; '[X]' -> ('X','[')."""
    out, i, n = [], 0, len(s)

    def name(i):
        if i < n and s[i] == '`':
            j = i + 1
            buf = []
            while j < n:
                if s[j] == '`':
                    if j + 1 < n and s[j + 1] == '`':
                        buf.append('`')
                        j += 2
                        continue
                    break
                buf.append(s[j])
                j += 1
            return ''.join(buf), j + 1
        m = _IDENT.match(s, i)
        return (m.group(0), m.end()) if m else ('', i)
    while i < n:
        c = s[i]
        if c == '[':
            nm, i = name(i + 1)
            out.append((nm, '['))
            i += 1          # ]
            continue
        if c == '(':
            nm, i = name(i + 1)
            i += 1          # )  a parameter: not part of a path
            continue
        nm, j = name(i)
        if j >= n:
            if nm:
                out.append((nm, '.'))
            break
        c = s[j]
        if c == '(':
            k = s.find(')', j)
            out.append((nm, '('))
            i = k + 2       # ).
        elif c in '/#.!:':
            out.append((nm, c))
            i = j + 1
        else:               # not understood: stop
            break
    return out


def split_symbol(sym):
    """-> (crate, descriptor string) or None for a local symbol."""
    if sym.startswith('local '):
        return None
    p = sym.split(' ', 4)
    if len(p) < 5:
        return None
    return p[2].replace('-', '_'), p[4]


_TYPE_HEAD = re.compile(r"^(?:&\s*(?:'\w+\s*)?(?:mut\s+)?|dyn\s+|\*(?:const|mut)\s+)*([\w:]+)")


def type_head(text):
    """'&'a mut Foo<T>' -> 'Foo'; '' when the text does not start with a named type."""
    m = _TYPE_HEAD.match(text.strip())
    return m.group(1).rsplit('::', 1)[-1] if m else ''


class Sym:
    __slots__ = ('crate', 'desc', 'kind', 'name', 'modpath', 'impl', 'chain')

    def __init__(self, sym):
        self.crate, d = split_symbol(sym)
        self.desc = ds = descriptors(d)
        self.name = ds[-1][0] if ds else ''
        self.kind = ds[-1][1] if ds else ''
        mods = []
        i = 0
        while i < len(ds) and ds[i][1] == '/':
            mods.append(ds[i][0])
            i += 1
        self.modpath = mods
        self.impl = None        # (self type text, trait text or '')
        rest = ds[i:]
        if rest and rest[0] == ('impl', '#'):
            params = [x[0] for x in rest[1:] if x[1] == '[']
            self.impl = (params[0] if params else '', params[1] if len(params) > 1 else '')
            rest = rest[1 + len(params):]
        self.chain = [x[0] for x in rest]      # names below the module (or the impl)


def ext_fqn(s):
    """The dotted name of a symbol outside the repository."""
    parts = [s.crate] + [m for m in s.modpath if m != 'crate']
    if s.impl:
        head = type_head(s.impl[0]) or s.impl[0]
        parts.append(head)
    return '.'.join(parts + s.chain)


# ---------------------------------------------------------------- source text
def blank_code(text):
    """Comments, strings and char literals replaced by spaces (same length, same lines)."""
    out = list(text)
    i, n = 0, len(text)

    def wipe(a, b):
        for k in range(a, min(b, n)):
            if out[k] != '\n':
                out[k] = ' '
    while i < n:
        c = text[i]
        if c == '/' and text.startswith('//', i):
            j = text.find('\n', i)
            j = n if j < 0 else j
            wipe(i, j)
            i = j
        elif c == '/' and text.startswith('/*', i):
            depth, j = 1, i + 2
            while j < n and depth:
                if text.startswith('/*', j):
                    depth += 1
                    j += 2
                elif text.startswith('*/', j):
                    depth -= 1
                    j += 2
                else:
                    j += 1
            wipe(i, j)
            i = j
        elif c == '"' or (c in 'rb' and re.match(r'(?:b?r#*"|b")', text[i:i + 12])
                          and (i == 0 or not (text[i - 1].isalnum() or text[i - 1] == '_'))):
            m = re.match(r'b?r(#*)"', text[i:i + 40])
            if m:
                end = '"' + m.group(1)
                j = text.find(end, i + m.end())
                j = n if j < 0 else j + len(end)
            else:
                j = i + (2 if c == 'b' else 1)
                while j < n and text[j] != '"':
                    j += 2 if text[j] == '\\' else 1
                j += 1
            wipe(i + 1, j - 1)
            i = j
        elif c == "'":
            m = re.match(r"'(?:\\(?:x[0-9a-fA-F]{2}|u\{[0-9a-fA-F_]+\}|.)|[^\\'\n])'", text[i:i + 14])
            if m:
                wipe(i + 1, i + m.end() - 1)
                i += m.end()
            else:
                i += 1          # a lifetime
        else:
            i += 1
    return ''.join(out)


RE_IMPL = re.compile(r'(?m)^[ \t]*(?:#\[[^\]\n]*\][ \t]*)*(?:default[ \t]+)?(?:unsafe[ \t]+)?impl\b')


def impl_blocks(code):
    """impl blocks of a file (comments and strings already blanked):
    [(header start offset, '{' offset, '}' offset, trait part or '', self part)]."""
    out = []
    for m in RE_IMPL.finditer(code):
        i = code.find('impl', m.start()) + 4
        depth = 0
        j = i
        n = len(code)
        while j < n:
            c = code[j]
            if c in '([':
                depth += 1
            elif c in ')]':
                depth -= 1
            elif c == '{' and depth == 0:
                break
            elif c == ';' and depth == 0:
                j = -1
                break
            j += 1
        if j < 0 or j >= n:
            continue
        head = code[i:j]
        # the closing brace
        k, d = j, 0
        while k < n:
            if code[k] == '{':
                d += 1
            elif code[k] == '}':
                d -= 1
                if d == 0:
                    break
            k += 1
        # generics after `impl`
        h = head
        off = 0
        s = h.lstrip()
        off += len(h) - len(s)
        if s.startswith('<'):
            a = 0
            for q, ch in enumerate(s):
                if ch == '<':
                    a += 1
                elif ch == '>' and s[q - 1] != '-':
                    a -= 1
                    if a == 0:
                        off += q + 1
                        break
        body = h[off:]
        # cut a where clause, find the top-level `for`
        a = 0
        cut = len(body)
        split = None
        for mm in re.finditer(r"->|[<>]|\bwhere\b|\bfor\b", body):
            tok = mm.group(0)
            if tok == '<':
                a += 1
            elif tok == '>':
                a -= 1
            elif tok == 'where' and a <= 0:
                cut = mm.start()
                break
            elif tok == 'for' and a <= 0 and split is None \
                    and not body[mm.end():].lstrip().startswith('<'):
                split = (mm.start(), mm.end())
        base = i + off
        if split:
            trait = (base, base + split[0])
            selft = (base + split[1], base + cut)
        else:
            trait = None
            selft = (base, base + cut)
        out.append((m.start(), j, k, trait, selft))
    return out


def sig_params(sig):
    """Parameter types of a fn signature, without self: 'fn f(&self, a: &str, b: T) -> X'
    -> ['&str', 'T']. None when it is not a fn signature."""
    m = re.search(r'\bfn\s+\w+', sig)
    if not m:
        return None, ''
    i = m.end()
    n = len(sig)
    if i < n and sig[i] == '<':             # generics
        a = 0
        while i < n:
            if sig[i] == '<':
                a += 1
            elif sig[i] == '>' and sig[i - 1] != '-':
                a -= 1
                if a == 0:
                    i += 1
                    break
            i += 1
    while i < n and sig[i] != '(':
        i += 1
    if i >= n:
        return None, ''
    depth, j, parts, cur = 0, i, [], []
    angle = 0
    while j < n:
        c = sig[j]
        if c in '([{':
            depth += 1
            if depth > 1:
                cur.append(c)
        elif c in ')]}':
            depth -= 1
            if depth == 0:
                break
            cur.append(c)
        elif c == '<':
            angle += 1
            cur.append(c)
        elif c == '>' and sig[j - 1] != '-':
            angle -= 1
            cur.append(c)
        elif c == ',' and depth == 1 and angle == 0:
            parts.append(''.join(cur))
            cur = []
        else:
            cur.append(c)
        j += 1
    if ''.join(cur).strip():
        parts.append(''.join(cur))
    types = []
    for p in parts:
        p = ' '.join(p.split())
        if re.match(r"^(?:mut\s+)?(?:&\s*(?:'\w+\s+)?(?:mut\s+)?)?self\b", p):
            continue
        k = _top_colon(p)
        types.append(p[k + 1:].strip() if k >= 0 else p)
    rest = sig[j + 1:]
    m = re.match(r'\s*->\s*(.*?)(?:\bwhere\b|$)', rest, re.S)
    ret = ' '.join(m.group(1).split()) if m else ''
    return types, ret


def _top_colon(p):
    d = 0
    for i, c in enumerate(p):
        if c in '([<{':
            d += 1
        elif c in ')]>}':
            d -= 1
        elif c == ':' and d == 0 and p[i:i + 2] != '::' and (i == 0 or p[i - 1] != ':'):
            return i
    return -1


RE_TEST_ATTR = re.compile(r'#\[\s*(?:[\w:]+::)?(?:test|rstest|bench|test_case|proptest)\b')
RE_CFG_TEST = re.compile(r'#\[\s*cfg\s*\(\s*(?:all\s*\(\s*)?test\b')
RE_TEST_PATH = re.compile(r'(^|/)(tests|benches|testing)/|(^|/)tests?\.rs$|_tests?\.rs$')
ASSIGN_AFTER = re.compile(r'\s*(?:=(?!=)|[-+*/%&|^]=|<<=|>>=)')


# ---------------------------------------------------------------- build
class Rust:
    def __init__(self, ex, scip_paths, edited=(), ir_paths=()):
        self.ir_paths = list(ir_paths)
        self.overrides = defaultdict(set)   # impl method -> trait methods
        self.edited = set(edited)       # .rs files changed since rust-analyzer ran
        self.stale = {}                 # symbol declared in one of them -> (kind, fqn)
        self.ex = ex
        self.scip_paths = scip_paths
        self.types = {}         # id -> row dict
        self.methods = {}
        self.fields = {}
        self.ext_types = {}     # id -> (name, fqn, package)
        self.ext_methods = {}   # id -> (name, fqn)
        self.packages = {}      # dotted module -> (name, path)
        self.node_of = {}       # symbol -> node id (the first definition)
        self.kind_of = {}       # node id -> 'type' | 'method' | 'field'
        self.sym_kind = {}      # symbol -> SCIP kind, of repository symbols
        self.sym_info = {}      # symbol -> (kind, name, signature, doc)
        self.owner = {}         # member node id -> type node id
        self.covered = set()    # relative paths with a SCIP document
        self.crates = set()     # crate names defined in the repository
        self.traits_by_name = defaultdict(set)   # display name -> trait symbols
        self.stats = Counter()
        self._n = 0
        self._sym = {}
        self._text = {}
        self._target = {}
        self.edges = defaultdict(dict)   # type -> (s, t) -> props

    def nid(self):
        self._n += 1
        return f'rs{self._n}'

    def sym(self, s):
        v = self._sym.get(s)
        if v is None:
            v = self._sym[s] = Sym(s)
        return v

    def text(self, path):
        t = self._text.get(path)
        if t is None:
            try:
                with open(os.path.join(self.ex.repo, path), encoding='utf-8',
                          errors='replace') as f:
                    raw = f.read()
            except OSError:
                raw = ''
            code = blank_code(raw)
            starts = [0]
            for m in re.finditer('\n', raw):
                starts.append(m.end())
            t = self._text[path] = (raw, code, starts)
        return t

    def edge(self, typ, s, t, line=None, **props):
        d = self.edges[typ]
        e = d.get((s, t))
        if e is None:
            e = d[(s, t)] = dict(props)
            e['_lines'] = set()
        if line:
            e['_lines'].add(line)
        for k, v in props.items():
            if v and not e.get(k):
                e[k] = v
        return e

    # ---- pass 1: definitions
    def load(self):
        ex = self.ex
        self.docs = []
        for sp in self.scip_paths:
            root, docs = read_scip(sp)
            rel_root = os.path.relpath(os.path.realpath(root), os.path.realpath(ex.repo)) \
                if root else '.'
            for rel, b in docs:
                path = os.path.normpath(os.path.join(rel_root, rel))
                if path.startswith('..') or not os.path.exists(os.path.join(ex.repo, path)):
                    continue        # a dependency's or generated file outside the repository
                if path in self.covered:
                    continue        # read for an earlier workspace already (a path dependency)
                if path in self.edited:
                    self.stale_doc(path, b)
                    continue
                self.docs.append((path, b))
                self.covered.add(path)
        # symbol information of every document first: a reference may come before its
        # definition's document
        self.defs = {}          # path -> [(range, enclosing range, symbol)]
        for path, b in self.docs:
            occ, syms = document(b)
            for sym, kind, name, sig, doc in syms:
                if sym.startswith('local '):
                    continue
                self.sym_info.setdefault(sym, (kind, name, sig, doc))
            self.defs[path] = [(rng, enc or rng, sym) for rng, sym, roles, enc in occ
                               if roles & 1 and rng and not sym.startswith('local ')]
        for sym, (kind, name, sig, doc) in self.sym_info.items():
            self.sym_kind[sym] = kind
            sp = split_symbol(sym)
            if sp:
                self.crates.add(sp[0])
            if kind == K_TRAIT:
                self.traits_by_name[name].add(sym)

    def target_of(self, path):
        """('tests', 'name') for a file of an integration test, example, bench or extra
        binary: each is a crate of its own that rust-analyzer names like the package."""
        t = self._target.get(path)
        if t is None:
            fi = self.ex.files.get(path)
            d = fi.artifact if fi is not None and fi.artifact is not None else None
            t = ()
            if d is not None:
                parts = (path[len(d) + 1:] if d else path).split('/')
                if parts[0] in ('tests', 'examples', 'benches') and len(parts) > 1:
                    t = (parts[0], os.path.splitext(parts[1])[0])
                elif parts[:2] == ['src', 'bin'] and len(parts) > 2:
                    t = ('bin', os.path.splitext(parts[2])[0])
            self._target[path] = t
        return t

    def module_fqn(self, s, path):
        mods = [m for m in s.modpath if m != 'crate']
        t = self.target_of(path)
        if t:
            if mods[:1] == [t[1]]:
                mods = mods[1:]
            return '.'.join([s.crate, t[0], t[1].replace('-', '_')] + mods)
        return '.'.join([s.crate] + mods)

    def make_nodes(self):
        ex = self.ex
        self.impls = {}         # path -> [(start line0, open line0, end line0, trait node, owner node)]
        self.spans = {}         # path -> (starts, [(start, end, node id, parent index)])
        pending_members = []    # (node id, symbol, path, range)
        for path, _ in self.docs:
            fi = ex.files.get(path)
            defs = self.defs[path]
            test_path = bool(RE_TEST_PATH.search(path))
            raw, code, starts = self.text(path)
            lines = None
            for rng, enc, sym in defs:
                info = self.sym_info.get(sym)
                if info is None:
                    continue
                kind, name, sig, doc = info
                s = self.sym(sym)
                if kind == K_MODULE:
                    mf = self.module_fqn(s, path)
                    self.packages.setdefault(mf, (mf.rsplit('.', 1)[-1], path))
                    continue
                if kind in TYPE_KINDS:
                    k = 'type'
                elif kind in METHOD_KINDS:
                    k = 'method'
                elif kind in FIELD_KINDS:
                    k = 'field'
                else:
                    continue
                if name == '' or (k == 'field' and name.isdigit() and kind == K_FIELD and False):
                    continue
                nid = self.nid()
                self.kind_of[nid] = k
                first = sym not in self.node_of
                if first:
                    self.node_of[sym] = nid
                else:
                    self.stats['duplicate_symbols'] += 1
                sl, el = enc[0] + 1, enc[2] + 1
                head = raw[starts[enc[0]]:starts[rng[0]] + rng[1]] if enc[0] < len(starts) \
                    and rng[0] < len(starts) else ''
                is_test = test_path or bool(RE_TEST_ATTR.search(head)) \
                    or any(m in ('tests', 'test') or m.endswith(('_tests', '_test')) for m in s.modpath) \
                    or bool(RE_CFG_TEST.search(head))
                row = {'id': nid, 'name': name, 'path': path, 'line': rng[0] + 1,
                       'start': sl, 'end': el, 'sig': ' '.join(sig.split()),
                       'doc': doc, 'test': is_test, 'kind': kind, 'sym': sym,
                       'module': self.module_fqn(s, path), 'crate': s.crate, 'col': rng[1]}
                if k == 'type':
                    self.types[nid] = row
                elif k == 'method':
                    self.methods[nid] = row
                else:
                    self.fields[nid] = row
                pending_members.append((nid, sym, path, rng))
        self.pending = pending_members

    def resolve_impls(self):
        """impl blocks from the source text: the type they are for and the trait."""
        ex = self.ex
        for path, b in self.docs:
            raw, code, starts = self.text(path)
            if 'impl' not in code:
                self.impls[path] = []
                continue
            blocks = impl_blocks(code)
            if not blocks:
                self.impls[path] = []
                continue
            occ, _ = document(b, want_syms=False)
            refs = sorted((starts[rng[0]] + rng[1], sym) for rng, sym, roles, enc in occ
                          if rng and not roles & 1 and rng[0] < len(starts))
            pos = [r[0] for r in refs]

            def first_type(a, z):
                """the first reference to a type in code[a:z], with its text position."""
                i = bisect.bisect_left(pos, a)
                while i < len(refs) and refs[i][0] < z:
                    sym = refs[i][1]
                    if sym.startswith('local '):
                        return refs[i]
                    sp = split_symbol(sym)
                    if sp and sp[1].endswith('#'):
                        return refs[i]
                    i += 1
                return None
            out = []
            for start, lb, rb, trait, selft in blocks:
                tnode = None
                ttext = ''
                if trait:
                    ttext = ' '.join(code[trait[0]:trait[1]].split()).lstrip('!')
                    r = first_type(trait[0], trait[1])
                    if r and not r[1].startswith('local '):
                        tnode = self.target_type(r[1])
                stext = ' '.join(code[selft[0]:selft[1]].split())
                r = first_type(selft[0], selft[1])
                owner = None
                head = type_head(stext)
                if r and not r[1].startswith('local ') and head:
                    s = self.sym(r[1])
                    if s.name == head and r[1] in self.node_of:
                        owner = self.node_of[r[1]]
                if owner is None:
                    # a type of another crate, a reference, a type parameter, a tuple:
                    # the impl is its own type-like node, so its methods have an owner
                    owner = self.nid()
                    self.kind_of[owner] = 'type'
                    l0 = bisect.bisect_right(starts, start) - 1
                    l0h = bisect.bisect_right(starts, code.find('impl', start)) - 1
                    l1 = bisect.bisect_right(starts, rb) - 1
                    modsym = None
                    crate = module = ''
                    for rng, enc, sym in self.defs[path]:
                        if rng[0] > l1:
                            break
                        if rng[0] >= l0h:
                            ss = self.sym(sym)
                            crate, module = ss.crate, self.module_fqn(ss, path)
                            break
                    if not module:
                        for rng, enc, sym in self.defs[path]:
                            ss = self.sym(sym)
                            crate, module = ss.crate, self.module_fqn(ss, path)
                            break
                    nm = f'<{stext} as {ttext}>' if ttext else f'<{stext}>'
                    self.types[owner] = {
                        'id': owner, 'name': stext, 'path': path, 'line': l0h + 1,
                        'start': l0h + 1, 'end': l1 + 1,
                        'sig': ' '.join(code[code.find('impl', start):lb].split()), 'doc': '',
                        'test': bool(RE_TEST_PATH.search(path)), 'kind': 0, 'sym': '',
                        'module': module, 'crate': crate, 'col': 0, 'impl': True,
                        'fqn': (module + '.' if module else '') + nm}
                    self.stats['impl_nodes'] += 1
                    if r and not r[1].startswith('local ') and head \
                            and self.sym(r[1]).name == head:
                        ext = self.target_type(r[1])
                        if ext:
                            self.edge('USES', owner, ext, l0h + 1)
                l0 = bisect.bisect_right(starts, code.find('impl', start)) - 1
                lo = bisect.bisect_right(starts, lb) - 1
                l1 = bisect.bisect_right(starts, rb) - 1
                out.append((l0, lo, l1, tnode, owner, ttext))
                if tnode:
                    self.edge('IMPLEMENTS', owner, tnode, l0 + 1, origin='compiler')
                    self.stats['impls_of_traits'] += 1
            self.impls[path] = out

    def impl_at(self, path, line0):
        best = None
        for b in self.impls.get(path, ()):
            if b[0] <= line0 <= b[2] and (best is None or b[0] >= best[0]):
                best = b
        return best

    def name_things(self):
        """fqn and owner of every node, DECLARES, OVERRIDES."""
        ex = self.ex
        for nid, sym, path, rng in self.pending:
            k = self.kind_of[nid]
            row = (self.types if k == 'type' else self.methods if k == 'method'
                   else self.fields)[nid]
            s = self.sym(sym)
            owner = None
            blk = None
            if s.impl is not None:
                blk = self.impl_at(path, rng[0])
                if blk:
                    owner = blk[4]
            elif len(s.chain) > 1:
                # Type#member, Trait#method, Enum#Variant, fn in fn
                parent_sym = self.parent_symbol(sym)
                owner = self.node_of.get(parent_sym)
            if owner is not None and self.kind_of.get(owner) == 'type':
                self.owner[nid] = owner
            row['_owner_any'] = owner
            row['_blk'] = blk
        # fqn: types first (top-level), then members by owner
        for nid, row in self.types.items():
            if 'fqn' in row:
                continue
            s = self.sym(row['sym'])
            row['fqn'] = '.'.join([row['module']] + s.chain)
        for rows in (self.methods, self.fields):
            for nid, row in rows.items():
                s = self.sym(row['sym'])
                o = row.get('_owner_any')
                if o is not None and o in self.types:
                    row['fqn'] = self.types[o]['fqn'] + '.' + row['name']
                elif o is not None and o in self.methods:
                    row['fqn'] = self.methods[o].get('fqn', row['module']) + '.' + row['name']
                else:
                    row['fqn'] = '.'.join([row['module']] + (s.chain if not s.impl
                                                             else [s.impl[0], row['name']]))
        # DECLARES
        for nid, k in self.kind_of.items():
            row = (self.types if k == 'type' else self.methods if k == 'method'
                   else self.fields)[nid]
            o = row.get('_owner_any')
            fi = ex.files.get(row['path'])
            if o is not None and o != nid:
                ex.add_rel('DECLARES', o, nid)
            elif fi is not None:
                ex.add_rel('DECLARES', fi.id, nid)
            if k == 'type' and fi is not None and o is not None:
                ex.add_rel('DECLARES', fi.id, nid)
        # OVERRIDES: a method in `impl Trait for T` and the trait's method of that name
        for nid, row in self.methods.items():
            blk = row.get('_blk')
            if not blk or not blk[3]:
                continue
            tnode = blk[3]
            tm = self.trait_method(tnode, row['name'])
            if tm:
                ex.add_rel('OVERRIDES', nid, tm)
                self.overrides[nid].add(tm)
                self.stats['overrides'] += 1

    def parent_symbol(self, sym):
        """The symbol one descriptor up: 'a/T#m().' -> 'a/T#'."""
        head, d = sym.rsplit(' ', 1) if ' ' in sym else ('', sym)
        p = sym.split(' ', 4)
        d = p[4]
        # cut the last descriptor
        m = re.search(r'(?:`(?:[^`]|``)*`|[A-Za-z0-9_+\-$]+)(?:\([^)]*\)\.|[/#.!:])$', d)
        if not m:
            return ''
        return ' '.join(p[:4]) + ' ' + d[:m.start()]

    def trait_method(self, tnode, name):
        """The node of method `name` of trait node `tnode` (in the repository or not)."""
        if tnode in self.types:
            sym = self.types[tnode]['sym']
            return self.node_of.get(f'{sym}{name}().')
        ext = self.ext_types.get(tnode)
        if ext:
            key = f'rsxm:{ext[1]}.{name}'
            self.ext_methods.setdefault(key, (name, f'{ext[1]}.{name}'))
            return key
        return None

    # ---- targets
    def target_type(self, sym):
        n = self.node_of.get(sym)
        if n is not None:
            return n if self.kind_of[n] == 'type' else None
        s = self.sym(sym)
        if s.crate in self.crates and sym in self.sym_info:
            return None
        if s.kind != '#' or s.impl is not None:
            return None
        if len(s.chain) > 1:        # a variant or an associated type of an outside type
            fq = '.'.join([s.crate] + [m for m in s.modpath if m != 'crate'] + s.chain[:1])
            name = s.chain[0]
        else:
            fq, name = ext_fqn(s), s.name
        key = 'rsxt:' + fq
        self.ext_types.setdefault(key, (name, fq, fq.rsplit('.', 1)[0] if '.' in fq else ''))
        return key

    def trait_by_text(self, text):
        """A trait named in an impl symbol (`[Clone]`): its node when the name is unique."""
        name = type_head(text)
        syms = self.traits_by_name.get(name) or self.ext_traits.get(name)
        if syms and len(syms) == 1:
            return self.target_type(next(iter(syms)))
        return None

    def target_method(self, sym):
        n = self.node_of.get(sym)
        if n is not None:
            return n if self.kind_of[n] == 'method' else None
        s = self.sym(sym)
        if s.kind not in ('(', '!'):
            return None
        if s.impl and s.impl[1] and s.crate in self.crates:
            # a method of a trait impl with no definition in the sources: a derive. It
            # becomes a method of the type, declared where the type is.
            d = self.derived_method(sym, s)
            if d:
                return d
        if s.crate in self.crates and not s.impl:
            return None             # generated by a macro: no node to point at
        fq = ext_fqn(s)
        key = 'rsxm:' + fq
        self.ext_methods.setdefault(key, (s.name + ('!' if s.kind == '!' else ''), fq))
        return key

    def derived_method(self, sym, s):
        head = type_head(s.impl[0])
        p = sym.split(' ', 4)
        tsym = ' '.join(p[:4]) + ' ' + ''.join(m + '/' for m in s.modpath) + head + '#'
        owner = self.node_of.get(tsym)
        if owner is None or self.kind_of.get(owner) != 'type':
            return None
        trow = self.types[owner]
        nid = self.nid()
        self.kind_of[nid] = 'method'
        self.node_of[sym] = nid
        self.owner[nid] = owner
        self.methods[nid] = {
            'id': nid, 'name': s.name, 'path': trow['path'], 'line': trow['line'],
            'start': trow['line'], 'end': trow['line'], 'sig': '', 'doc': '',
            'test': trow['test'], 'kind': K_METHOD, 'sym': sym, 'module': trow['module'],
            'crate': trow['crate'], 'col': 0, 'fqn': trow['fqn'] + '.' + s.name,
            '_owner_any': owner, '_blk': None, 'derived': s.impl[1]}
        self.ex.add_rel('DECLARES', owner, nid)
        t = self.trait_by_text(s.impl[1])
        tm = self.trait_method(t, s.name) if t else None
        if tm:
            self.ex.add_rel('OVERRIDES', nid, tm)
            self.overrides[nid].add(tm)
        self.stats['derived_methods'] += 1
        return nid

    # ---- pass 2: references
    def build_spans(self):
        by_path = defaultdict(list)
        for rows in (self.types, self.methods, self.fields):
            for nid, row in rows.items():
                if row.get('impl') or '_enc' not in row:
                    continue
                by_path[row['path']].append((row['_enc'][0], row['_enc'][1], nid))
        self.span = {}
        for path, items in by_path.items():
            items.sort(key=lambda x: (x[0], [-x[1][0], -x[1][1]]))
            parents, stack = [], []
            for i, (a, z, nid) in enumerate(items):
                while stack and items[stack[-1]][1] < a:
                    stack.pop()
                parents.append(stack[-1] if stack else -1)
                stack.append(i)
            self.span[path] = ([x[0] for x in items], items, parents)

    def enclosing(self, path, pos):
        sp = self.span.get(path)
        if not sp:
            return None
        starts, items, parents = sp
        i = bisect.bisect_right(starts, pos) - 1
        while i >= 0:
            if items[i][1] >= pos:
                return items[i][2]
            i = parents[i]
        return None

    def references(self):
        ex = self.ex
        st = self.stats
        # traits outside the repository, by name, for derives and generated impls
        self.ext_traits = defaultdict(set)
        derive_lines = []
        for path, b in self.docs:
            occ, _ = document(b, want_syms=False)
            raw, code, starts = self.text(path)
            fi = ex.files.get(path)
            nlines = len(starts)
            for rng, sym, roles, enc in occ:
                if roles & 1 or not rng or sym.startswith('local ') or not sym:
                    continue
                l0, c0, l1, c1 = rng
                if l0 >= nlines:
                    continue
                a = starts[l0] + c0
                z = starts[l1] + c1 if l1 < nlines else a
                written = raw[a:z]
                if not code[a:z].strip():
                    st['refs_in_comments'] += 1     # a link in a doc comment
                    continue
                s = self.sym(sym)
                kind = self.sym_kind.get(sym)
                line_text = code[starts[l0]:starts[l0 + 1] if l0 + 1 < nlines else len(code)]
                if s.kind == ':':
                    if re.match(r'\s*#!?\[\s*(?:cfg_attr\(.*)?derive\b', line_text):
                        derive_lines.append((path, l0, s.name, sym))
                    continue
                src = self.enclosing(path, (l0, c0))
                is_use = bool(re.match(r'\s*(?:pub(?:\([^)]*\))?\s+)?use\b', line_text))
                # ---- what is referred to
                self_type = None
                if s.impl is not None and s.kind == '[' and written == 'Self':
                    # `Self` refers to the impl block it is written in
                    blk = self.impl_at(path, l0)
                    if blk is None or blk[4] not in self.types or self.types[blk[4]].get('impl'):
                        continue
                    self_type = blk[4]
                    kind = self.types[self_type]['kind']
                if self_type or kind in TYPE_KINDS or (
                        kind is None and s.kind == '#' and not s.impl):
                    if kind is None and s.crate in self.crates and sym in self.sym_info:
                        continue
                    if kind is None and s.crate not in self.crates and len(s.chain) == 1 \
                            and s.name and s.name[0].isupper():
                        self.ext_traits[s.name].add(sym)
                    t = self_type or self.target_type(sym)
                    if t is None:
                        continue
                    if self_type and self.owner.get(src) == t:
                        # `Self` in the type's own methods: only where it is constructed
                        after = code[z:z + 40]
                        if re.match(r'\s*\{', after) and not self._pattern_or_block(code, a, z) \
                                or (kind == K_STRUCT and re.match(r'\s*\(', after)
                                    and not re.search(r'(?:->|:)\s*$', code[max(0, a - 6):a])):
                            self.edge('CREATES', src, t, l0 + 1, origin='compiler')
                        continue
                    if is_use or src is None:
                        if is_use and fi is not None:
                            ex.add_rel('IMPORTS', fi.id, t)
                        elif src is None:
                            blk = self.impl_at(path, l0)
                            if blk and l0 > blk[1] and blk[4] != t:
                                self.edge('USES', blk[4], t, l0 + 1, origin='compiler')
                        continue
                    if src == t:
                        continue
                    after = code[z:z + 80]
                    creates = False
                    if self.kind_of.get(src) == 'method' and kind in (K_STRUCT, K_UNION, None):
                        if re.match(r'\s*(?:::\s*<[^;{}()]*>\s*)?\{', after) \
                                and not self._pattern_or_block(code, a, z):
                            creates = True
                        elif kind == K_STRUCT and re.match(r'\s*\(', after) \
                                and not re.search(r'(?:\bfn\b|\bimpl\b|->|:)\s*$',
                                                  code[max(0, a - 12):a]):
                            creates = True
                    if creates:
                        self.edge('CREATES', src, t, l0 + 1, origin='compiler')
                    else:
                        self.edge('USES', src, t, l0 + 1, origin='compiler')
                    continue
                if kind in METHOD_KINDS or (kind is None and s.kind in ('(', '!')):
                    if is_use:
                        continue
                    t = self.target_method(sym)
                    if t is None:
                        st['refs_no_target'] += 1
                        continue
                    if src is None:
                        blk = self.impl_at(path, l0)
                        src = blk[4] if blk and l0 > blk[1] else None
                        if src is None:
                            st['refs_outside_declarations'] += 1
                            continue
                    name = s.name
                    explicit = written == name or written.lstrip('r#') == name
                    external = isinstance(t, str) and t.startswith('rsxm:')
                    if not explicit:
                        if external:
                            st['implicit_calls_to_libraries_left_out'] += 1
                            continue
                        self.edge('INVOKES', src, t, l0 + 1, origin='compiler', confidence=1.0,
                                  implicit=True)
                        continue
                    after = code[z:z + 200]
                    if s.kind == '!' or kind == K_MACRO:
                        call = True
                    else:
                        call = bool(re.match(r'\s*(?:::\s*<.*?>\s*)?\(', after, re.S))
                    if call:
                        if src == t:
                            st['recursive_calls'] += 1
                        self.edge('INVOKES', src, t, l0 + 1, origin='compiler', confidence=1.0)
                    else:
                        self.edge('REFERENCES', src, t, l0 + 1, origin='compiler')
                    continue
                if kind in FIELD_KINDS:
                    t = self.node_of.get(sym)
                    if t is None or self.kind_of[t] != 'field' or is_use:
                        if is_use and t is not None and kind == K_VARIANT and fi is not None:
                            o = self.owner.get(t)
                            if o:
                                ex.add_rel('IMPORTS', fi.id, o)
                        continue
                    if src is None:
                        blk = self.impl_at(path, l0)
                        src = blk[4] if blk and l0 > blk[1] else None
                        if src is None:
                            continue
                    if src == t:
                        continue
                    after = code[z:z + 6]
                    before = code[max(0, a - 2):a]
                    write = False
                    if kind in (K_FIELD, K_STATIC):
                        if ASSIGN_AFTER.match(after) and (before.endswith('.') or kind == K_STATIC):
                            write = True
                        elif kind == K_FIELD and not before.endswith('.') and \
                                re.match(r'\s*(?::(?!:)|[,}])', after):
                            write = self._in_literal(code, a)
                    self.edge('WRITES' if write else 'READS', src, t, l0 + 1, origin='compiler')
                    continue
                if kind is None and s.kind == '#' and s.impl is None:
                    continue
        self.derives(derive_lines)

    # ---- pass 3: what needs a type (conversions, drops, receivers)
    WRAPPERS = {'Box', 'Arc', 'Rc', 'Pin', 'Ref', 'RefMut', 'MutexGuard', 'RwLockReadGuard',
                'RwLockWriteGuard', 'Cow'}

    @staticmethod
    def _args(text):
        """'Result<A, B<C>>' -> ('Result', ['A', 'B<C>']); the path before the name is kept."""
        text = text.strip()
        i = text.find('<')
        if i < 0 or not text.endswith('>'):
            return text, []
        out, depth, last = [], 0, i + 1
        for j in range(i + 1, len(text) - 1):
            c = text[j]
            if c in '<([':
                depth += 1
            elif c in ')]' or (c == '>' and text[j - 1] != '-'):
                depth -= 1
            elif c == ',' and depth == 0:
                out.append(text[last:j].strip())
                last = j + 1
        out.append(text[last:-1].strip())
        return text[:i], [x for x in out if x]

    def strip_type(self, text, wrappers=True):
        """Without references, `dyn`, `impl`, lifetimes and smart pointers."""
        t = (text or '').strip()
        while True:
            m = re.match(r"(?:&\s*(?:'\w+\s+)?(?:mut\s+)?|dyn\s+|impl\s+|mut\s+)", t)
            if m:
                t = t[m.end():].strip()
                continue
            head, args = self._args(t)
            if wrappers and args and head.rsplit('::', 1)[-1] in self.WRAPPERS:
                t = args[-1] if head.endswith('Cow') else args[0]
                if t.startswith("'") and len(args) > 1:
                    t = args[1]
                continue
            return re.sub(r"\s*\+\s*(?:Send|Sync|'\w+|Unpin)\b", '', t).strip()

    def type_node(self, text, crate, ft=None):
        """A written type -> the repository type's node, or ('ext', name) outside it.
        ft: the types the file at hand names, by name."""
        t = self.strip_type(text)
        if t.startswith('@rs'):
            return t[1:]
        head = self._args(t)[0]
        if not head or not re.match(r'[A-Za-z_][\w:]*$', head):
            return None
        segs = head.split('::')
        name = segs[-1]
        cands = self.types_by_name.get(name)
        if not cands or segs[0] in ('std', 'core', 'alloc'):
            return ('ext', name, segs[-2] if len(segs) > 1 else '')
        if len(cands) == 1:
            return cands[0]
        if ft and ft.get(name):
            return ft[name]
        if len(segs) > 1:
            q = [c for c in cands if segs[-2] in (self.types[c]['crate'],
                                                  self.types[c]['module'].rsplit('.', 1)[-1])]
            if len(q) == 1:
                return q[0]
            if not q and segs[-2] not in ('crate', 'super', 'self'):
                return ('ext', name, segs[-2])      # `io::Error`, not one of ours
        q = [c for c in cands if self.types[c]['crate'] == crate]
        return q[0] if len(q) == 1 else None

    def result_parts(self, text, crate, ft=None):
        """(ok text, error node) of a Result type as written, through `Result<T>` aliases."""
        t = self.strip_type(text, wrappers=False)
        head, args = self._args(t)
        segs = head.split('::')
        if segs[-1] == 'Option' and args:
            return args[0], 'option'
        if not segs[-1].endswith('Result'):
            return None, None
        if len(args) >= 2 and segs[-1] == 'Result':
            return args[0], self.type_node(args[1], crate, ft)
        ok = args[0] if args else '()'
        if len(segs) > 1 and segs[-2] in ('io', 'fmt'):
            return ok, ('ext', 'Error', segs[-2])
        if len(segs) > 1 and segs[-2] not in ('crate', 'super', 'self'):
            al = [a for a in self.aliases.get(segs[-1], ())
                  if segs[-2] in (a[0], a[1].rsplit('.', 1)[-1])]
            if not al:
                return ok, ('ext', 'Error', segs[-2])
        else:
            al = [a for a in self.aliases.get(segs[-1], ()) if a[0] == crate] \
                or list(self.aliases.get(segs[-1], ()))
        errs = {a[2] for a in al}
        return ok, (errs.pop() if len(errs) == 1 else None)

    def typed_setup(self):
        self.types_by_name = defaultdict(list)
        self.alias_err = {}                  # alias node -> (name, error node)
        self.sig_alias = {}                  # method -> (alias name, error node) in its signature
        self.aliases = defaultdict(list)     # name -> [(crate, module, error node)]
        for nid, row in self.types.items():
            if row.get('impl'):
                continue
            if row['kind'] == K_TYPE_ALIAS:
                continue
            self.types_by_name[row['name']].append(nid)
        for nid, row in self.types.items():
            if row.get('kind') != K_TYPE_ALIAS or '=' not in row['sig']:
                continue
            head, args = self._args(row['sig'].split('=', 1)[1].strip().rstrip(';'))
            if head.rsplit('::', 1)[-1] == 'Result' and len(args) == 2:
                err = self.type_node(args[1], row['crate'])
                self.aliases[row['name']].append((row['crate'], row['module'], err))
                if isinstance(err, str):
                    self.alias_err[nid] = (row['name'], err)
        # From impls and Drop impls of repository types
        self.from_impls = defaultdict(list)  # self type node -> [(argument node, method)]
        self.from_by_arg = defaultdict(list)
        self.drop_of = {}
        self.deref_of = {}
        self.impl_method = {}                # (type, trait name, method name) -> method
        self.fields_of = defaultdict(list)
        for fid, row in self.fields.items():
            o = self.owner.get(fid)
            if o in self.types and row['kind'] == K_FIELD and ':' in row['sig']:
                self.fields_of[o].append(row['sig'].split(':', 1)[1].strip())
        for nid, row in self.methods.items():
            blk = row.get('_blk')
            if not blk or not blk[5]:
                continue
            ttext = blk[5]
            self.impl_method.setdefault((blk[4], type_head(ttext), row['name']), nid)
            if row['name'] == 'deref' and re.match(r'(?:\w+::)*Deref$', ttext):
                self.deref_of[blk[4]] = nid
            if row['name'] == 'from' and re.match(r'(?:\w+::)*From\s*<', ttext):
                arg = self.type_node(self._args(ttext)[1][0], row['crate']) \
                    if self._args(ttext)[1] else None
                if arg is not None:
                    self.from_impls[blk[4]].append((arg, nid))
                    self.from_by_arg[arg].append((blk[4], nid))
            elif row['name'] == 'drop' and re.match(r'(?:\w+::)*Drop$', ttext):
                self.drop_of[blk[4]] = nid

    CONTAINERS = {'Option', 'Vec', 'Box', 'VecDeque', 'HashMap', 'BTreeMap', 'HashSet',
                  'BTreeSet', 'SmallVec', 'Result'}

    def element_types(self, text, crate, ft=None, depth=0):
        """The repository types a value of this type holds by value: itself, or what a
        collection or Option of it holds."""
        t = self.strip_type(text, wrappers=False)
        head, args = self._args(t)
        if args and head.rsplit('::', 1)[-1] in self.CONTAINERS and depth < 3:
            out = []
            for a in args:
                out += self.element_types(a, crate, ft, depth + 1)
            return out
        n = self.type_node(t, crate, ft)
        return [n] if isinstance(n, str) else []

    def trait_impl_method(self, t, trait, name):
        """Method `name` of `impl trait for t`: written, or derived (a node is made)."""
        m = self.impl_method.get((t, trait, name))
        if m is not None:
            return m
        tr = self.trait_by_text(trait)
        e = self.edges['IMPLEMENTS'].get((t, tr)) if tr else None
        row = self.types.get(t)
        if not e or e.get('via') != 'derive' or not row or not row.get('sym'):
            return None
        tsym = row['sym']
        if not tsym.endswith(row['name'] + '#'):
            return None
        sym = f"{tsym[:-len(row['name']) - 1]}impl#[{row['name']}][{trait}]{name}()."
        n = self.target_method(sym)
        return n if n in self.methods else None

    def derived_bodies(self):
        """A derived method calls the same method on what the fields hold."""
        work = [n for n, row in self.methods.items() if row.get('derived')]
        seen = set(work)
        while work:
            m = work.pop()
            row = self.methods[m]
            t = self.owner.get(m)
            trait = type_head(row['derived'])
            if t not in self.types:
                continue
            for ftext in self.fields_of.get(t, ()):
                for f in self.element_types(ftext, self.types[t]['crate']):
                    if f == t:
                        continue
                    tm = self.trait_impl_method(f, trait, row['name'])
                    if tm is None:
                        continue
                    self.edge('INVOKES', m, tm, self.types[t]['line'], origin='compiler',
                              implicit=True, strategy='derive', confidence=0.8)
                    self.stats['derived_method_calls'] += 1
                    if self.methods[tm].get('derived') and tm not in seen:
                        seen.add(tm)
                        work.append(tm)

    def ret_type(self, nid):
        row = self.methods.get(nid)
        if not row:
            return None
        t = sig_params(row['sig'])[1].strip()
        if not t:
            return None
        o = self.owner.get(nid)
        if o in self.types and re.search(r'\bSelf\b', t):
            t = re.sub(r'\bSelf\b', self.types[o]['name'], t)
        err = self.sig_alias.get(nid)
        if err:
            head, args = self._args(t)
            if len(args) == 1 and head.rsplit('::', 1)[-1] == err[0]:
                t = f'Result<{args[0]}, @{err[1]}>'     # the alias, written out
        return t

    def typed_pass(self):
        """Edges that need the type of an expression. rust-analyzer writes the inferred
        type of every local variable; with the signatures of the functions called that
        gives the type before a `?`, an `.into()` or a method call often enough."""
        self.typed_setup()
        st = self.stats
        qmark = re.compile(r'\?(?![A-Za-z_])')
        # which `Result` alias each signature names: the name alone does not say
        sig_end = {}
        for path, b in self.docs:
            if not self.alias_err:
                break
            occ, _ = document(b, want_syms=False)
            raw, code, starts = self.text(path)
            for rng, sym, roles, enc in occ:
                n = self.node_of.get(sym)
                if roles & 1 or n not in self.alias_err or rng[0] >= len(starts):
                    continue
                m = self.enclosing(path, (rng[0], rng[1]))
                if m not in self.methods or m in self.sig_alias:
                    continue
                if m not in sig_end:
                    row = self.methods[m]
                    a = starts[row['line'] - 1] + row['col'] if row['line'] <= len(starts) else 0
                    mm = re.compile(r'[{;]').search(code, a)
                    sig_end[m] = mm.start() if mm else a
                if starts[rng[0]] + rng[1] <= sig_end[m]:
                    self.sig_alias[m] = self.alias_err[n]
        for path, b in self.docs:
            occ, syms = document(b)
            raw, code, starts = self.text(path)
            nlines = len(starts)
            ft = {}
            for rng, sym, roles, enc in occ:
                n = self.node_of.get(sym)
                if n in self.types and not sym.startswith('local '):
                    row = self.types[n]
                    if row['kind'] != K_TYPE_ALIAS:
                        ft[row['name']] = n if ft.get(row['name'], n) == n else None
            ltype = {}
            for sym, kind, name, sig, doc in syms:
                if sym.startswith('local ') and ':' in sig:
                    ltype[sym] = sig.split(':', 1)[1].strip()
            by_end, local_defs, calls = {}, [], []
            moved = set()
            for rng, sym, roles, enc in occ:
                if not rng or rng[0] >= nlines or rng[2] >= nlines:
                    continue
                a, z = starts[rng[0]] + rng[1], starts[rng[2]] + rng[3]
                if roles & 1:
                    if sym.startswith('local '):
                        local_defs.append((a, z, sym, rng[0]))
                    continue
                by_end[z] = (a, sym)
                if sym.startswith('local '):
                    # used as a value (passed on, returned, stored): it moves away
                    if code[z:z + 1] != '.' and not re.search(r'&\s*(?:mut\s+)?$',
                                                              code[max(0, a - 6):a]):
                        moved.add(sym)
                if not sym.startswith('local ') and code[z:z + 1] in ('(', ':') \
                        and code[a - 1:a] == '.':
                    calls.append((a, z, sym, rng[0]))
            crate_of = {}

            def crate_at(src):
                row = self.methods.get(src) or self.types.get(src) or {}
                return row.get('crate', '')

            def texpr(e, crate, depth=0):
                """The type, as text, of the expression that ends at offset e."""
                while e > 0 and code[e - 1] in ' \t\n':
                    e -= 1
                if depth > 6 or e <= 0:
                    return None
                c = code[e - 1]
                if c == '?':
                    t = texpr(e - 1, crate, depth + 1)
                    return self.result_parts(t, crate, ft)[0] if t else None
                if code[e - 6:e] == '.await':
                    return texpr(e - 6, crate, depth + 1)
                if c == ')':
                    d, j = 0, e - 1
                    while j >= 0:
                        if code[j] == ')':
                            d += 1
                        elif code[j] == '(':
                            d -= 1
                            if d == 0:
                                break
                        j -= 1
                    if j <= 0:
                        return None
                    k = j
                    if code[k - 1] == '>':            # a turbofish
                        d = 0
                        while k > 0:
                            k -= 1
                            if code[k] == '>' and code[k - 1] != '-':
                                d += 1
                            elif code[k] == '<':
                                d -= 1
                                if d == 0:
                                    break
                        if code[k - 2:k] != '::':
                            return None
                        k -= 2
                    hit = by_end.get(k)
                    if not hit:
                        return None
                    a0, sym = hit
                    if not sym:
                        return None
                    if sym.startswith('local '):        # a closure or a function passed in
                        fm = re.search(r'\)\s*->\s*(.*)$', ltype.get(sym, ''))
                        return fm.group(1).strip() if fm else None
                    n = self.node_of.get(sym)
                    if n is not None and self.kind_of[n] == 'method':
                        return self.ret_type(n)
                    if n is not None and self.kind_of[n] == 'type':
                        return self.types[n]['name']
                    if n is not None and self.kind_of[n] == 'field':
                        o = self.owner.get(n)       # a variant with fields
                        return self.types[o]['name'] if o in self.types else None
                    s = self.sym(sym)
                    if s.kind == '(' and code[a0 - 1:a0] == '.':
                        if s.name in ('clone', 'to_owned', 'borrow', 'borrow_mut', 'as_ref',
                                      'as_mut', 'lock', 'read', 'write', 'get_mut'):
                            return texpr(a0 - 1, crate, depth + 1)
                        if s.name in ('unwrap', 'expect', 'unwrap_or_default'):
                            t = texpr(a0 - 1, crate, depth + 1)
                            return self.result_parts(t, crate, ft)[0] if t else None
                    return None
                hit = by_end.get(e)
                if not hit:
                    return None
                a0, sym = hit
                if sym.startswith('local '):
                    return ltype.get(sym)
                n = self.node_of.get(sym)
                if n is not None and self.kind_of[n] == 'field':
                    row = self.fields[n]
                    if row['kind'] == K_VARIANT:
                        o = self.owner.get(n)
                        return self.types[o]['name'] if o in self.types else None
                    return row['sig'].split(':', 1)[1].split('=')[0].strip() \
                        if ':' in row['sig'] else None
                return None

            def convert(src, x, t, line, how):
                """An edge to `impl From<x> for t`, when the repository has it."""
                if not isinstance(t, str) or t not in self.from_impls:
                    return False
                if x == t:
                    if how != 'into':
                        return False
                    # rust-analyzer prints a type without its path: `io::Error` and the
                    # repository's `Error` read the same. `.into()` to the same type is
                    # not written, so it is the library type of that name.
                    x = ('ext', self.types[t]['name'], '')
                if x is not None:
                    hits = [m for arg, m in self.from_impls[t]
                            if arg == x or (isinstance(arg, tuple) and isinstance(x, tuple)
                                            and arg[1] == x[1] and (not arg[2] or not x[2]
                                                                    or arg[2] == x[2]))]
                else:
                    hits = [m for arg, m in self.from_impls[t]] \
                        if len(self.from_impls[t]) == 1 else []
                for m in hits[:1]:
                    self.edge('INVOKES', src, m, line, origin='compiler', implicit=True,
                              strategy=how, confidence=0.8 if x is not None else 0.6)
                    st['conversions_' + how] += 1
                return bool(hits)

            # `?`: the error of the expression becomes the error the function returns
            for m in qmark.finditer(code):
                e = m.start()
                if e == 0 or not (code[e - 1].isalnum() or code[e - 1] in ')]_}'):
                    continue
                l0 = bisect.bisect_right(starts, e) - 1
                src = self.enclosing(path, (l0, e - starts[l0]))
                if src is None or self.kind_of.get(src) != 'method':
                    continue
                crate = crate_at(src)
                rt = self.ret_type(src)
                if not rt:
                    continue
                want = self.result_parts(rt, crate, ft)[1]
                if not isinstance(want, str):
                    continue
                t = texpr(e, crate)
                have = self.result_parts(t, crate, ft)[1] if t else None
                if have == 'option':
                    continue
                if have is None:
                    # the call before the `?` is a library's: its error type is not known
                    k = e
                    hit = None
                    if code[e - 1] == ')':
                        d, j = 0, e - 1
                        while j >= 0:
                            if code[j] == ')':
                                d += 1
                            elif code[j] == '(':
                                d -= 1
                                if d == 0:
                                    break
                            j -= 1
                        hit = by_end.get(j)
                    if hit and self.node_of.get(hit[1]) is None \
                            and not hit[1].startswith('local '):
                        s = self.sym(hit[1])
                        ext = [(arg, mm) for arg, mm in self.from_impls[want]
                               if isinstance(arg, tuple)]
                        fam = {'fs': 'io', 'net': 'io', 'io': 'io', 'process': 'io',
                               'os': 'io'}.get(s.modpath[0] if s.modpath else '', None)
                        pick = [mm for arg, mm in ext
                                if (fam and arg[2] == fam) or
                                (s.crate not in ('std', 'core', 'alloc') and arg[2] == s.crate)]
                        if len(pick) == 1 and s.name not in (
                                'map_err', 'ok_or', 'ok_or_else', 'context', 'with_context'):
                            self.edge('INVOKES', src, pick[0], l0 + 1, origin='compiler',
                                      implicit=True, strategy='question_mark', confidence=0.6)
                            st['conversions_question_mark'] += 1
                    continue
                convert(src, have, want, l0 + 1, 'question_mark')

            # `.into()` and method calls with a receiver
            for a, z, sym, l0 in calls:
                s = self.sym(sym)
                src = self.enclosing(path, (l0, a - starts[l0]))
                if src is None or self.kind_of.get(src) != 'method':
                    continue
                crate = crate_at(src)
                n = self.node_of.get(sym)
                if n is None and s.name == 'into' and 'convert/' in sym and 'Into' in sym:
                    xt = texpr(a - 1, crate)
                    x = self.type_node(xt, crate, ft) if xt else None
                    after = code[z:z + 40]
                    t = None
                    line_text = code[starts[l0]:a]
                    lm = re.match(r'\s*let\s+(?:mut\s+)?(\w+)', line_text)
                    if lm and re.match(r'\(\s*\)\s*;', after):
                        pos = starts[l0] + lm.start(1)
                        for da, dz, dsym, dl in local_defs:
                            if da == pos:
                                t = self.type_node(ltype.get(dsym, ''), crate, ft)
                                break
                    elif re.match(r'\(\s*\)\s*\)', after) and re.search(r'\bErr\s*\([^()]*$',
                                                                      line_text):
                        rt = self.ret_type(src)
                        t = self.result_parts(rt, crate, ft)[1] if rt else None
                    elif re.match(r'\(\s*\)\s*(?:\n\s*\}|;?\s*$)', after) and (
                            re.match(r'\s*(?:return\s+)?[\w.()&]*$', line_text)):
                        rt = self.ret_type(src)
                        t = self.type_node(rt, crate, ft) if rt else None
                    if isinstance(t, str):
                        convert(src, x, t, l0 + 1, 'into')
                    elif isinstance(x, str) and len(self.from_by_arg.get(x, ())) == 1:
                        self.edge('INVOKES', src, self.from_by_arg[x][0][1], l0 + 1,
                                  origin='compiler', implicit=True, strategy='into',
                                  confidence=0.6)
                        st['conversions_into'] += 1
                    continue
                xt0 = None
                if code[a - 1:a] == '.' and self.deref_of:
                    xt0 = texpr(a - 1, crate)
                if xt0 and self.deref_of:
                    # a method the receiver's type does not have: reached through Deref
                    x0 = self.type_node(self.strip_type(xt0, wrappers=False), crate, ft)
                    d0 = self.deref_of.get(x0) if isinstance(x0, str) else None
                    if d0 and d0 != src and self.owner.get(n) != x0 and not (
                            n in self.methods and self.methods[n].get('derived')):
                        own = self.owner.get(n)
                        impls = self.edges['IMPLEMENTS'].get((x0, own)) if own else None
                        if not impls:
                            self.edge('INVOKES', src, d0, l0 + 1, origin='compiler',
                                      implicit=True, strategy='auto_deref', confidence=0.6)
                            st['auto_derefs'] += 1
                if n is None or self.kind_of[n] != 'method':
                    continue
                e = self.edges['INVOKES'].get((src, n))
                if e is None:
                    continue
                row = self.methods[n]
                o = self.owner.get(n)
                recv = None
                in_trait = o in self.types and self.types[o]['kind'] == K_TRAIT
                if not in_trait:
                    recv = o
                else:
                    xt = texpr(a - 1, crate)
                    x = self.type_node(xt, crate, ft) if xt else None
                    if isinstance(x, str):
                        recv = x
                if recv in self.types:
                    e.setdefault('_recv', set()).add(self.types[recv]['fqn'])
                    st['calls_with_receiver'] += 1
                elif in_trait:
                    st['trait_calls_without_receiver'] += 1

            # a local of a type with `impl Drop` is dropped by the function that holds it
            if self.drop_of:
                for da, dz, dsym, dl in local_defs:
                    if dsym in moved:
                        continue
                    lt = ltype.get(dsym)
                    if not lt or lt.lstrip().startswith(('&', '*')) or dsym in moved:
                        continue
                    src = self.enclosing(path, (dl, da - starts[dl]))
                    if src is None or self.kind_of.get(src) != 'method':
                        continue
                    # the value itself, not a guard, a reference count or a borrow of it
                    lt = self.strip_type(lt, wrappers=False)
                    h, ar = self._args(lt)
                    if h.rsplit('::', 1)[-1] == 'Box' and ar:
                        lt = ar[0]
                    elif h.rsplit('::', 1)[-1] in self.WRAPPERS:
                        continue
                    # only the type's own `impl Drop`: following fields and collections
                    # was right about half the time against the compiler's output
                    t = self.type_node(lt, crate_at(src), ft)
                    d = self.drop_of.get(t) if isinstance(t, str) else None
                    if d and d != src:
                        self.edge('INVOKES', src, d, dl + 1, origin='compiler', implicit=True,
                                  strategy='scope_end', confidence=0.6)
                        st['drops_at_scope_end'] += 1

    @staticmethod
    def _pattern_or_block(code, a, z):
        """`Name {` that is not a struct literal: after match/if/while/for ... in a header,
        `impl Name {`, `struct Name {`, or a pattern followed by `=>` or `=`."""
        before = code[max(0, a - 200):a]
        last = before.rsplit('\n', 1)[-1] if False else before
        if re.search(r'\b(?:impl|struct|enum|union|trait|for|mod)\s+(?:[\w:<>\', ]*\s)?$', last[-60:]):
            return True
        # the closing brace, then what follows it
        i = code.find('{', z)
        d, k, n = 0, i, len(code)
        while k < n and k < i + 4000:
            c = code[k]
            if c == '{':
                d += 1
            elif c == '}':
                d -= 1
                if d == 0:
                    break
            k += 1
        tail = code[k + 1:k + 40]
        if re.match(r'\s*(?:=>|=(?!=)|\|(?!\|)|if\b)', tail):
            return True             # a pattern
        # `if let Name { .. } = x`, `match x { Name { .. } => ..`: covered above. A header
        # `if x == Name {` cannot be told apart cheaply; rustc itself rejects it.
        stmt = before[max(before.rfind(';'), before.rfind('{'), before.rfind('}')) + 1:]
        if re.match(r'\s*(?:if|while|match|for)\b', stmt) and not re.search(r'[=(,]\s*$', stmt) \
                and not re.search(r'\b(?:let|in)\b', stmt) is None:
            return False
        if re.match(r'\s*(?:let|if\s+let|while\s+let)\b', stmt) and '=' not in stmt:
            return True
        return False

    @staticmethod
    def _in_literal(code, a):
        """Is offset `a` directly inside `Name { ... }` (a struct literal or pattern)?"""
        d, k = 0, a - 1
        lo = max(0, a - 3000)
        while k >= lo:
            c = code[k]
            if c == '}':
                d += 1
            elif c == '{':
                if d == 0:
                    pre = code[max(0, k - 80):k].rstrip()
                    return bool(re.search(r'[\w>]$', pre)) and not re.search(
                        r'(?:\belse|\bloop|\bunsafe|\bmatch\s[^{]*|=>|\)|\bmove)$', pre)
                d -= 1
            elif c == ';' and d == 0:
                return False
            k -= 1
        return False

    def derives(self, derive_lines):
        """#[derive(Clone)] on a type: the type implements Clone."""
        for path, l0, name, sym in derive_lines:
            # the type declared right after the attribute
            sp = self.span.get(path)
            if not sp:
                continue
            starts, items, parents = sp
            i = bisect.bisect_left(starts, (l0, 0))
            target = None
            for j in (i - 1, i, i + 1):
                if 0 <= j < len(items):
                    a, z, nid = items[j]
                    if self.kind_of.get(nid) == 'type' and a[0] <= l0 <= z[0] \
                            and l0 <= self.types[nid]['line'] - 1:
                        target = nid
            if target is None:
                continue
            syms = self.traits_by_name.get(name) or self.ext_traits.get(name)
            if syms and len(syms) == 1:
                t = self.target_type(next(iter(syms)))
            else:
                s = self.sym(sym)
                fq = f'{s.crate}.{name}'
                t = 'rsxt:' + fq
                self.ext_types.setdefault(t, (name, fq, s.crate))
            if t and t != target:
                self.edge('IMPLEMENTS', target, t, l0 + 1, origin='compiler', via='derive')
                self.stats['derived_impls'] += 1

    def supertraits(self):
        """`trait A: B + C`: A extends B and C."""
        for path, b in self.docs:
            traits = [(nid, row) for nid, row in self.types.items()
                      if row['path'] == path and row['kind'] == K_TRAIT]
            if not traits:
                continue
            occ, _ = document(b, want_syms=False)
            raw, code, starts = self.text(path)
            for nid, row in traits:
                l0, c0 = row['line'] - 1, row['col']
                a = starts[l0] + c0
                z = a
                n = len(code)
                while z < n and code[z] not in '{;':
                    z += 1
                head = code[a:z]
                m = re.match(r"\w+\s*(?:<[^{;]*?>)?\s*:(?!:)", head)
                if not m:
                    continue
                bound_end = a + (head.find(' where ') if ' where ' in head else len(head))
                wh = re.search(r'\bwhere\b', head)
                bound_end = a + (wh.start() if wh else len(head))
                bound_start = a + m.end()
                depth_at = {}
                d = 0
                for i in range(bound_start, bound_end):
                    c = code[i]
                    if c in '<(':
                        d += 1
                    elif c in '>)' and code[i - 1] != '-':
                        d -= 1
                    depth_at[i] = d
                for rng, sym, roles, enc in occ:
                    if roles & 1 or not rng or rng[0] >= len(starts):
                        continue
                    p = starts[rng[0]] + rng[1]
                    if bound_start <= p < bound_end and depth_at.get(p, 0) == 0 \
                            and not sym.startswith('local '):
                        s = self.sym(sym)
                        if s.kind != '#':
                            continue
                        t = self.target_type(sym)
                        if t and t != nid:
                            self.edge('EXTENDS', nid, t, row['line'], origin='compiler')
                            self.stats['supertraits'] += 1

    RE_BODY_CALL = re.compile(r'(?<![\w$])([A-Za-z_]\w*)\s*(!\s*[(\[{]|(?:::\s*<[^<>;]*>\s*)?\()')
    NOT_CALLS = {'if', 'while', 'for', 'match', 'return', 'fn', 'Some', 'Ok', 'Err', 'None',
                 'loop', 'in', 'as', 'let', 'move', 'where', 'impl', 'dyn', 'pub', 'crate',
                 'super', 'self', 'Self', 'mut', 'ref', 'else', 'unsafe', 'async', 'await'}

    def macro_bodies(self):
        """A call written in the body of a macro_rules! definition. rust-analyzer resolves
        the tokens a caller passes to a macro, not the ones the definition adds, so these
        calls are in no reference. A name that only one function (or macro) of the
        repository has is linked from the macro, as a name match."""
        fns, macros = defaultdict(list), defaultdict(list)
        for nid, row in self.methods.items():
            if row.get('derived'):
                continue
            (macros if row['kind'] == K_MACRO else fns)[row['name']].append(nid)
        st = self.stats
        known = set(self.edges['INVOKES'])
        for nid, row in list(self.methods.items()):
            if row['kind'] != K_MACRO or '_enc' not in row:
                continue
            raw, code, starts = self.text(row['path'])
            (l0, c0), (l1, c1) = row['_enc']
            if l1 >= len(starts):
                continue
            a, z = starts[l0] + c0, starts[l1] + c1
            body = code[a:z]
            for m in self.RE_BODY_CALL.finditer(body):
                name = m.group(1)
                if name in self.NOT_CALLS or body[max(0, m.start() - 1):m.start()] == '$':
                    continue
                cands = (macros if m.group(2).startswith('!') else fns).get(name, ())
                if len(cands) != 1:
                    if len(cands) > 1:
                        st['macro_body_names_ambiguous'] += 1
                    continue
                t = cands[0]
                if t == nid or (nid, t) in known:
                    continue
                line = bisect.bisect_right(starts, a + m.start())
                self.edge('INVOKES', nid, t, line, confidence=0.5, strategy='macro_body')
                st['macro_body_calls'] += 1

    # ---- files rust-analyzer did not read
    SRC_KINDS = {'Struct': ('type', K_STRUCT), 'Class': ('type', K_STRUCT),
                 'Enum': ('type', K_ENUM), 'Interface': ('type', K_TRAIT),
                 'Trait': ('type', K_TRAIT), 'Type': ('type', K_TYPE_ALIAS),
                 'Union': ('type', K_UNION), 'Method': ('method', K_METHOD),
                 'Function': ('method', K_FUNCTION), 'Macro': ('method', K_MACRO),
                 'Field': ('field', K_FIELD), 'Variable': ('field', K_STATIC)}
    TRUSTED = ('qualified_suffix', 'import_map')

    def ir_merge(self, ll_paths):
        """The compiler's direct calls (LLVM IR of a build) over the graph's: a call both
        have is marked confirmed, one only the compiler has is added. What class files are
        to the JVM graph. Calls through `dyn` are not direct calls there and stay as they
        are; functions of files edited since rust-analyzer ran are left alone."""
        import cg_rust_ir
        st = self.stats
        calls, name = cg_rust_ir.read_ll(ll_paths)
        if not calls:
            log('rust: no functions with v0 symbol names in the LLVM IR given (build with '
                '`-C symbol-mangling-version=v0`): nothing merged')
            return

        def key(row):
            if row['name'] == 'from' and row['kind'] != K_MACRO:
                types = sig_params(row['sig'])[0]
                if types:
                    return row['fqn'] + '(' + cg_rust_ir.head(types[0]) + ')'
            return row['fqn']
        known = defaultdict(list)
        for nid, row in self.methods.items():
            if row['kind'] != K_MACRO:
                known[key(row)].append(nid)
        # a binary named differently from its package (`rg` of ripgrep) has that name in
        # the IR: map it to the crate most of its functions are found in
        heads = defaultdict(list)
        for sym in calls:
            f = name[sym][0]
            if f and '.' in f and f not in known:
                heads[f.split('.', 1)[0]].append(f.split('.', 1)[1])
        ren = {}
        for h, rests in heads.items():
            if h in self.crates:
                continue
            best = max(self.crates, key=lambda c: sum(1 for r in rests if c + '.' + r in known),
                       default=None)
            if best and sum(1 for r in rests if best + '.' + r in known) * 2 > len(rests):
                ren[h] = best
        if ren:
            def rn(v):
                f, tr = v
                h = f.split('.', 1)[0] if f else ''
                return (ren[h] + f[len(h):], tr) if h in ren else v
            name = {k: rn(v) for k, v in name.items()}
        inv, refs = self.edges['INVOKES'], self.edges['REFERENCES']
        over = self.overrides
        macro_calls = defaultdict(set)      # caller -> what the macros it uses call
        macros = {n for n, row in self.methods.items() if row['kind'] == K_MACRO}
        out = defaultdict(set)
        for (s, t) in inv:
            out[s].add(t)
        for s, ts in out.items():
            for mac in ts & macros:
                for t in out.get(mac, ()):
                    macro_calls[s].add(t)
                    macro_calls[s] |= out.get(t, set()) if t in macros else set()
        seen_callers = set()
        ir_pairs = set()
        # a file changed after the build: the build does not speak for it
        built = min(os.path.getmtime(p) for p in ll_paths)
        newer = {}

        def fresh(path):
            v = newer.get(path)
            if v is None:
                try:
                    v = os.path.getmtime(os.path.join(self.ex.repo, path)) <= built
                except OSError:
                    v = False
                newer[path] = v
            return v
        for c, callees in calls.items():
            cf = name[c][0]
            if not cf or cf not in known:
                continue
            cns = [n for n in known[cf] if self.methods[n]['path'] not in self.edited
                   and fresh(self.methods[n]['path'])]
            if not cns:
                continue
            seen_callers.update(cns)
            done, todo = set(), [(t, 0) for t in callees]
            while todo:
                t, depth = todo.pop()
                if t in done:
                    continue
                done.add(t)
                tf, tr = name[t]
                if tr == '{closure}':
                    continue
                if tf and tf in known:
                    if tf == cf:
                        continue
                    tns = known[tf]
                    hit = [(a, b) for a in cns for b in tns if (a, b) in inv]
                    if not hit:
                        hit = [(a, x) for a in cns for b in tns for x in over.get(b, ())
                               if (a, x) in inv]
                    for k in hit:
                        ir_pairs.add(k)
                        if not inv[k].get('confirmed'):
                            inv[k]['confirmed'] = True
                            st['ir_confirmed_INVOKES'] += 1
                    if hit:
                        continue
                    if any((a, b) in refs for a in cns for b in tns):
                        st['ir_passed_as_value'] += 1
                    elif any(b in macro_calls.get(a, ()) for a in cns for b in tns):
                        st['ir_confirmed_INVOKES_through_macro'] += 1
                    else:
                        e = self.edge('INVOKES', cns[0], tns[0], origin='compiler',
                                      confidence=1.0, strategy='llvm_ir', confirmed=True,
                                      through='a library generic' if depth else None)
                        ir_pairs.add((cns[0], tns[0]))
                        st['ir_added_INVOKES'] += 1
                elif depth < 3 and t in calls:
                    todo += [(x, depth + 1) for x in calls[t]]
        for (s, t), e in inv.items():
            if s in seen_callers and t in self.methods and t not in macros \
                    and not e.get('confirmed'):
                st['ir_unconfirmed_INVOKES'] += 1
        st['ir_functions'] = len(seen_callers)
        stale = sorted(p for p, ok in newer.items() if not ok)
        self.ex.rust_ir_stale_files = stale
        if stale:
            log(f'rust: {len(stale)} .rs files are newer than the LLVM IR: their calls are '
                'not checked against it (build again, then index)')
        log(f'rust: the compiler\'s calls (LLVM IR, {len(ll_paths)} files) for '
            f'{len(seen_callers)} functions: {st["ir_confirmed_INVOKES"]} calls confirmed, '
            f'{st["ir_added_INVOKES"]} added, {st["ir_unconfirmed_INVOKES"]} not in it '
            '(a call through a trait object, or code that build did not have on)')

    def stale_doc(self, path, b):
        """A file edited since rust-analyzer ran. Its own document is not used, but what
        the other files say about its symbols still holds for the ones that are still
        there: remember them by name."""
        occ, syms = document(b)
        for sym, kind, name, sig, doc in syms:
            if sym.startswith('local ') or not name:
                continue
            k = 'type' if kind in TYPE_KINDS else 'method' if kind in METHOD_KINDS \
                else 'field' if kind in FIELD_KINDS else None
            if k is None:
                continue
            s = self.sym(sym)
            mod = self.module_fqn(s, path)
            if s.impl is not None:
                fq = '.'.join([mod, type_head(s.impl[0]), name])
            else:
                fq = '.'.join([mod] + s.chain)
            self.stale[sym] = (k, fq, kind)

    def adopt_stale(self):
        """Symbols of edited files -> the nodes source parsing made for them."""
        if not self.stale:
            return
        by = {}
        for k, rows in (('type', self.types), ('method', self.methods), ('field', self.fields)):
            for rid, row in rows.items():
                if row.get('source_only') and row['path'] in self.edited:
                    by.setdefault((k, row['fqn']), rid)
        for sym, (k, fq, kind) in self.stale.items():
            rid = by.get((k, fq))
            if rid is not None:
                self.node_of[sym] = rid
                self.sym_kind[sym] = kind
                self.stats['edited_file_symbols_kept'] += 1
            else:
                self.stats['edited_file_symbols_gone'] += 1

    def module_from_path(self, path):
        fi = self.ex.files.get(path)
        d = fi.artifact if fi is not None and fi.artifact is not None else ''
        crate = (self.ex.artifacts.get(d, ('', ''))[0] or os.path.basename(d) or 'crate')
        parts = os.path.splitext(path[len(d) + 1:] if d else path)[0].split('/')
        t = self.target_of(path)
        if t:
            parts = [t[0], t[1]] + parts[2 + (parts[0] == 'src'):]
        elif parts[:1] == ['src']:
            parts = parts[1:]
        if parts and parts[-1] in ('mod', 'lib', 'main'):
            parts = parts[:-1]
        return '.'.join([crate.replace('-', '_')] + [x.replace('-', '_') for x in parts])

    def source_only(self):
        """A .rs file without a SCIP document (behind a cfg that is off, a crate outside
        the workspaces read): its declarations and its type-resolved calls as the indexer
        parsed them."""
        ex = self.ex
        N = ex.nodes
        files = {p for p, fi in ex.files.items() if fi.ext == '.rs' and p not in self.covered}
        self.source_only_files = sorted(files)
        if not files:
            return
        st = self.stats
        idx = {}
        qn_of = {}
        for nid, (label, name, qn, path, sl, el, p) in N.items():
            if path not in files or label not in self.SRC_KINDS:
                continue
            k, kind = self.SRC_KINDS[label]
            fi = ex.files[path]
            module = self.module_from_path(path)
            rest = qn[len(fi.modqn) + 1:] if qn.startswith(fi.modqn + '.') else name
            rid = self.nid()
            idx[nid] = rid
            qn_of[qn] = rid
            self.kind_of[rid] = k
            row = {'id': rid, 'name': name, 'path': path, 'line': sl or 1, 'start': sl or 1,
                   'end': el or sl or 1, 'sig': p.get('signature') or '',
                   'doc': p.get('docstring') or '',
                   'test': bool(p.get('is_test') or RE_TEST_PATH.search(path)), 'kind': kind,
                   'sym': '', 'module': module, 'crate': module.split('.')[0], 'col': 0,
                   'fqn': module + '.' + rest.replace('::', '.'), 'source_only': True,
                   '_owner_any': None, '_blk': None, '_qn': qn}
            (self.types if k == 'type' else self.methods if k == 'method' else self.fields)[rid] = row
            st['source_only_' + k + 's'] += 1
        for rows in (self.methods, self.fields, self.types):
            for rid, row in rows.items():
                if not row.get('source_only'):
                    continue
                o = qn_of.get(row['_qn'].rsplit('.', 1)[0])
                fi = ex.files[row['path']]
                if o is not None and o != rid and self.kind_of[o] == 'type':
                    row['_owner_any'] = o
                    self.owner[rid] = o
                    ex.add_rel('DECLARES', o, rid)
                else:
                    ex.add_rel('DECLARES', fi.id, rid)
        # a target in a file rust-analyzer did read: the node declared at that place
        by_place = defaultdict(list)
        for rows in (self.methods, self.types, self.fields):
            for rid, row in rows.items():
                if not row.get('source_only') and not row.get('derived'):
                    by_place[(row['path'], row['name'])].append((row['line'], rid))

        def target(t):
            r = idx.get(t)
            if r is not None:
                return r
            label, name, qn, path, sl, el, p = N[t]
            for line, rid in by_place.get((path, name), ()):
                if (sl or 0) <= line <= (el or 10 ** 9):
                    return rid
            return None
        ids = list(idx)
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            q = ','.join('?' * len(chunk))
            for s_, t_, typ, props in ex.db.execute(
                    f'select source_id,target_id,type,properties from edges where source_id in ({q}) '
                    "and type in ('CALLS','IMPLEMENTS','INHERITS')", chunk):
                if t_ not in N:
                    continue
                t = target(t_)
                if t is None:
                    continue
                s = idx[s_]
                if typ == 'CALLS':
                    try:
                        p = __import__('json').loads(props) if props else {}
                    except ValueError:
                        p = {}
                    stg = p.get('strategy') or ''
                    if not (stg.startswith('lsp_') or stg in self.TRUSTED):
                        st['source_only_name_guesses_left_out'] += 1
                        continue
                    if self.kind_of.get(t) != 'method':
                        continue
                    self.edge('INVOKES', s, t, p.get('line'), confidence=0.9, strategy=stg)
                    st['source_only_calls'] += 1
                elif self.kind_of.get(s) == 'type' and self.kind_of.get(t) == 'type':
                    self.edge('IMPLEMENTS', s, t, self.types[s]['line'])

    def run(self):
        t0 = time.time()
        ex = self.ex
        self.load()
        self.make_nodes()
        # enclosing ranges, for spans
        enc_of = {}
        for path in self.defs:
            for rng, enc, sym in self.defs[path]:
                enc_of[(path, rng[0], rng[1])] = enc
        for rows in (self.types, self.methods, self.fields):
            for nid, row in rows.items():
                e = enc_of.get((row['path'], row['line'] - 1, row['col']))
                row['_enc'] = ((e[0], e[1]), (e[2], e[3])) if e else \
                    ((row['line'] - 1, 0), (row['line'] - 1, 10 ** 6))
        self.ext_traits = defaultdict(set)
        self.resolve_impls()
        self.name_things()
        self.build_spans()
        self.source_only()
        self.adopt_stale()
        self.references()
        self.typed_pass()
        self.derived_bodies()
        self.supertraits()
        self.macro_bodies()
        if self.ir_paths:
            self.ir_merge(self.ir_paths)
        for typ, d in self.edges.items():
            for (s, t), p in d.items():
                ls = sorted(p.pop('_lines'))
                rv = p.pop('_recv', None)
                if rv:
                    p['receiver'] = ' | '.join(sorted(rv))
                if ls:
                    p['line'] = ls[0]
                    if len(ls) > 1:
                        p['lines'] = ls
                ex.add_rel(typ, s, t, **p)
                self.stats['edges_' + typ] += 1
        # type-level dependencies, as for JVM code
        w = Counter()

        def enc(n):
            return n if self.kind_of.get(n) == 'type' else self.owner.get(n)
        for typ in ('EXTENDS', 'IMPLEMENTS', 'INVOKES', 'CREATES', 'USES', 'READS', 'WRITES',
                    'REFERENCES'):
            for (s, t) in self.edges[typ]:
                a, b = enc(s), enc(t) if t in self.kind_of else (t if t in self.ext_types else None)
                if a is None or b is None or a == b or b in self.ext_types:
                    continue
                w[(a, b)] += 1
        for (a, b), c in w.items():
            ex.add_rel('DEPENDS_ON', a, b, weight=c)
        st = self.stats
        st['files'] = len(self.docs)
        st['types'], st['methods'], st['fields'] = len(self.types), len(self.methods), \
            len(self.fields)
        st['library_types'], st['library_methods'] = len(self.ext_types), len(self.ext_methods)
        if self.source_only_files:
            log(f'rust: {len(self.source_only_files)} .rs files are not in what rust-analyzer '
                'read (behind a cfg, another target, or a crate outside the workspace): '
                'their declarations and calls come from source parsing only')
        log(f'rust: {st["files"]} files from rust-analyzer: {st["types"]} types, '
            f'{st["methods"]} functions and methods, {st["fields"]} fields, '
            f'{st["edges_INVOKES"]} calls, {st["impls_of_traits"]} trait impls '
            f'(+{st["derived_impls"]} derived) in {time.time() - t0:.1f}s')
        for k, v in st.items():
            ex.stats['rust_' + k] = v
        return self


def build(ex, scip_paths, edited=(), ir_paths=()):
    r = Rust(ex, scip_paths, edited, ir_paths).run()
    ex.rust = r
    # the indexer's own nodes of the covered files are replaced by these
    ex.rust_uncovered_files = r.source_only_files
    return r


def _clean(s, limit=0):
    s = ' '.join(str(s or '').split())
    return s[:limit] if limit else s


def write_nodes(ex, w):
    r = getattr(ex, 'rust', None)
    if r is None:
        return
    crate_art = {}
    for d, (name, group) in ex.artifacts.items():
        crate_art[name.replace('-', '_')] = name
    supers = defaultdict(list)
    for typ in ('IMPLEMENTS', 'EXTENDS'):
        for (s, t), p in r.edges[typ].items():
            n = r.types[t]['name'] if t in r.types else r.ext_types.get(t, ('?',))[0]
            if n not in supers[s]:
                supers[s].append(n)
    f, wr, path = w('rust_types.csv', [':ID', ':LABEL', 'name', 'fqn', 'path', 'startLine:int',
                                       'endLine:int', 'package', 'artifact', 'language',
                                       'isTest:boolean', 'doc', 'superTypes',
                                       'compiled:boolean', 'signature'])
    for nid, row in r.types.items():
        labels = (TYPE_KINDS.get(row['kind']) or 'Class;Impl') + ';Rust'
        wr.writerow([nid, labels, row['name'], row['fqn'], row['path'], row['line'], row['end'],
                     row['module'], crate_art.get(row['crate'], row['crate']), 'Rust',
                     'true' if row['test'] else 'false', _clean(row['doc'], 400),
                     _clean(', '.join(supers.get(nid, ())), 400),
                     '' if row.get('source_only') else 'true',
                     _clean(row['sig'], 400)])
    f.close()
    ex.node_files.append(('Type', path))
    # methods: several of one fqn (impls of one trait for a type, cfg variants) are told
    # apart by their parameters, as overloads are
    by_fqn = defaultdict(list)
    for nid, row in r.methods.items():
        by_fqn[row['fqn']].append(nid)
    f, wr, path = w('rust_methods.csv', [':ID', ':LABEL', 'name', 'fqn', 'signature', 'returnType',
                                         'path', 'startLine:int', 'endLine:int', 'lines:int',
                                         'complexity:int', 'isTest:boolean', 'doc',
                                         'overloadCount:int', 'overloads', 'params',
                                         'arity:int', 'sig', 'language'])
    cx = getattr(ex, 'rust_complexity', {})
    for nid, row in r.methods.items():
        labels = ['Rust']
        if row.get('derived'):
            labels.append('Derived')
            row['doc'] = f'Generated by #[derive({row["derived"]})] on the type.'
        if row['kind'] == K_MACRO:
            labels.append('Macro')
            types, ret = None, ''
        else:
            types, ret = sig_params(row['sig'])
            if row['_owner_any'] is None or row['_owner_any'] not in r.types:
                labels.append('Function')
        params = '(' + ', '.join(types) + ')' if types is not None else ''
        same = by_fqn[row['fqn']]
        ov = ''
        if len(same) > 1:
            ov = ' | '.join(
                '(' + ', '.join(sig_params(r.methods[x]['sig'])[0] or ()) + ')' for x in same)
        # as for JVM methods: from the parameter list on
        m = re.search(r'\bfn\s+\w+\s*', row['sig'])
        short = row['sig'][m.end():] if m else (row['sig'] if row.get('source_only') else '')
        wr.writerow([nid, ';'.join(labels), row['name'], row['fqn'], _clean(short, 600),
                     _clean(ret, 200), row['path'], row['line'], row['end'],
                     row['end'] - row['start'] + 1, cx.get((row['path'], row['line']), 0),
                     'true' if row['test'] else 'false', _clean(row['doc'], 400),
                     len(same) if len(same) > 1 else '', ov[:1500], params,
                     len(types) if types is not None else '',
                     row['fqn'] + (params if len(same) > 1 else ''), 'Rust'])
    f.close()
    ex.node_files.append(('Method', path))
    f, wr, path = w('rust_fields.csv', [':ID', ':LABEL', 'name', 'fqn', 'type', 'path',
                                        'startLine:int', 'compiled:boolean'])
    for nid, row in r.fields.items():
        lab = {K_VARIANT: 'Variant', K_CONST: 'Constant', K_STATIC: 'Variable'}.get(row['kind'], '')
        sig = row['sig']
        k = _top_colon(sig)
        typ = sig[k + 1:].split('=')[0].strip() if k >= 0 and row['kind'] != K_VARIANT else ''
        wr.writerow([nid, lab, row['name'], row['fqn'], _clean(typ, 200), row['path'],
                     row['line'], '' if row.get('source_only') else 'true'])
    f.close()
    ex.node_files.append(('Field', path))
    f, wr, path = w('rust_ext_types.csv', [':ID', ':LABEL', 'name', 'fqn', 'package',
                                           'external:boolean'])
    for key, (name, fq, pkg) in r.ext_types.items():
        wr.writerow([key, 'External', name, fq, pkg, 'true'])
    f.close()
    ex.node_files.append(('Type', path))
    f, wr, path = w('rust_ext_methods.csv', [':ID', ':LABEL', 'name', 'fqn', 'external:boolean',
                                             'sig'])
    for key, (name, fq) in r.ext_methods.items():
        wr.writerow([key, 'External', name, fq, 'true', fq])
    f.close()
    ex.node_files.append(('Method', path))
    # modules are the packages
    pk = set(r.packages)
    for rows in (r.types, r.methods, r.fields):
        for row in rows.values():
            if row['module']:
                pk.add(row['module'])
    allp = set()
    for p in pk:
        parts = p.split('.')
        for i in range(1, len(parts) + 1):
            allp.add('.'.join(parts[:i]))
    f, wr, path = w('rust_packages.csv', [':ID', 'fqn', 'name'])
    for p in sorted(allp):
        wr.writerow(['pkg:' + p, p, p.rsplit('.', 1)[-1]])
        if '.' in p:
            ex.add_rel('CONTAINS', 'pkg:' + p.rsplit('.', 1)[0], 'pkg:' + p)
    f.close()
    ex.node_files.append(('Package', path))
    for nid, row in r.types.items():
        if row.get('_owner_any') is None or row.get('impl'):
            if row['module']:
                ex.add_rel('CONTAINS', 'pkg:' + row['module'], nid)
            fi = ex.files.get(row['path'])
            if fi is not None and fi.artifact is not None:
                ex.add_rel('CONTAINS', 'art:' + fi.artifact, nid)
    # the files: language and module
    mod_of = {}
    for rows in (r.types, r.methods, r.fields):
        for row in rows.values():
            m = mod_of.get(row['path'])
            if m is None or len(row['module']) < len(m):
                mod_of[row['path']] = row['module']
    for p, fr in ex.file_rows.items():
        if p.endswith('.rs'):
            fr[7] = 'Rust'
            fr[5] = mod_of.get(p, '')
            if RE_TEST_PATH.search(p):
                fr[8] = 'true'
