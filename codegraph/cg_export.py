"""Export a codebase-memory-mcp SQLite index into CSV files for `relate import`.

The indexer's raw graph is not copied 1:1. This module
  * maps labels / edge types onto a jQAssistant-like schema,
  * derives real JVM fully qualified names (the indexer's are path based),
  * re-derives imports from the source text (the indexer's IMPORTS edges
    point at arbitrary files of the imported package),
  * drops or rebinds name-matched edges that the source's imports contradict,
  * derives Package / Artifact nodes and Type-level DEPENDS_ON,
  * adds git history (Person / Commit / TOUCHED / CO_CHANGED) keyed on File.path,
    with the same shape Relate's own git-to-graph importer writes.

Stdlib only, on purpose.
"""
import bisect
import csv
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
from collections import defaultdict, Counter

JVM_EXT = {'.java': 'Java', '.kt': 'Kotlin', '.kts': 'Kotlin', '.scala': 'Scala',
           '.groovy': 'Groovy'}
TYPE_LABELS = {'Class': 'Class', 'Interface': 'Interface', 'Enum': 'Enum', 'Type': 'TypeAlias'}
MEMBER_LABELS = {'Method', 'Function', 'Field', 'Variable'}

# `package object name` (Scala) declares members of package `name`
RE_PKG = re.compile(r'^\s*package\s+(?:object\s+)?([\w.]+)', re.M)
RE_PKG_OBJECT = re.compile(r'^\s*package\s+object\s+(\w+)', re.M)
RE_JAVA_IMPORT = re.compile(r'^\s*import\s+(static\s+)?([\w.]+?)(\.\*)?\s*;', re.M)
RE_KT_IMPORT = re.compile(r'^\s*import\s+([\w.]+?)(\.\*)?(?:\s+as\s+(\w+))?\s*$', re.M)
# one clause, with a selector list that may run over several lines
RE_SCALA_IMPORT = re.compile(r'^\s*import\s+((?:[^\n{]|\{[^}]*\})+?)\s*$', re.M)
RE_SCALA_NOISE = re.compile(r'/\*.*?\*/|//[^\n]*|""".*?"""|"(?:\\.|[^"\\\n])*"', re.S)
RE_WS = re.compile(r'\s+')
# an unqualified or this-qualified call: group 1 the `this.`, group 2 the name
RE_SELF_CALL = re.compile(r'(?<![\w$:.])(this\s*\.\s*)?([A-Za-z_$][\w$]*)\s*\(')


def log(msg):
    print(f'[codegraph] {msg}', file=sys.stderr, flush=True)


class FileInfo:
    __slots__ = ('id', 'path', 'ext', 'lang', 'package', 'imports', 'wild', 'static_imports',
                 'modqn', 'stem', 'artifact', 'is_test', 'pkg_object')

    def __init__(self):
        self.imports = {}        # simple name -> fqn (explicit imports)
        self.wild = []           # wildcard-imported packages / types
        self.static_imports = {}  # member name -> owner fqn
        self.package = ''
        self.artifact = ''
        self.pkg_object = ''     # Scala: name of the file's `package object`


# comments, string and char literals of a Java file (blanked before scanning it)
RE_JAVA_NOISE = re.compile(
    r'''/\*.*?\*/|//[^\n]*|""".*?"""|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])+' ''', re.S | re.X)
RE_TRY_RESOURCES = re.compile(r'\btry\s*\(')
# one declared resource: `[final] Type[<...>] name =` (not `var`, whose type is not written)
RE_RESOURCE = re.compile(r'(?:^|[(;])\s*(?:final\s+)?([A-Z][\w.]*)(?:<[^=;]*>)?\s+\w+\s*=')
# `Type.member` or `Outer.Inner.member` that is not a call and not an assignment target
# a bare identifier that is read: not after `.`/`::`/`@`, not a call, not assigned
# (`x = ...`, `x += ...`, `x++`), not a `case X` label
# below this indexer confidence a Java suffix_match guess is dropped (FINDINGS)
RE_ANNOTATION = re.compile(r'@[\w.]+(?:\s*\([^)]*\))?')
LOW_GUESS = 0.2
# Methods of Scala's collections, Option and Any that project classes also declare; a
# name-only guess at a call of one of these on a receiver is almost never the project's
SCALA_LIBRARY_NAMES = set('''map flatMap filter filterNot foreach forall exists foldLeft
foldRight fold reduce reduceLeft reduceOption collect collectFirst find contains getOrElse
orElse head headOption last lastOption tail init take drop takeWhile dropWhile zip
zipWithIndex groupBy partition sortBy sortWith sorted distinct size length isEmpty nonEmpty
isDefined toList toSeq toSet toMap toVector toArray toIndexedSeq mkString copy get put
update updated add remove result min max minBy maxBy sum count indexOf iterator flatten
concat equals hashCode toString asScala asJava withFilter transform keys values keySet
mapValues view apply unapply andThen compose getClass isInstanceOf asInstanceOf startsWith
endsWith split trim length append prepend clear subsetOf union intersect diff'''.split())
# ... that Scala code also calls without a receiver dot (`a union b`, `xs contains x`) or on
# the enclosing case class (`copy(..)`)
SCALA_INFIX_NAMES = {'copy', 'map', 'foreach', 'filter', 'contains', 'union', 'intersect',
                     'diff', 'subsetOf', 'zip', 'min', 'max', 'getOrElse', 'orElse', 'exists',
                     'forall'}
RE_BARE_NAME = re.compile(
    r'(?<![\w.$@:])(?<!case )(?<!::)([A-Za-z_]\w*)\b(?!\s*(?:\(|[-+*/%&|^]?=[^=]|\+\+|--|::|\.class\b))')
# a field assignment or increment: `[this.]name op= `, `name++`, `--name` (groups 1/3:
# `this.`, 2/4: the name)
RE_FIELD_WRITE = re.compile(
    r'(?<![\w$@:.])(this\s*\.\s*)?([A-Za-z_]\w*)\s*(?:(?:[-+*/%&|^]|<<|>>>?)?=(?!=)|\+\+|--)'
    r'|(?:\+\+|--)\s*(this\s*\.\s*)?([A-Za-z_]\w*)\b')
RE_VAR_FIELD = re.compile(r'(?<![\w$.])([a-z_]\w*)\s*\.\s*([A-Za-z_]\w*)\b(?!\s*(?:\(|=(?!=)))')
RE_VAR_FIELD_WRITE = re.compile(
    r'(?<![\w$.])([a-z_]\w*)\s*\.\s*([A-Za-z_]\w*)\s*(?:(?:[-+*/%&|^]|<<|>>>?)?=(?!=)|\+\+|--)')
RE_THIS_READ = re.compile(r'(?<![\w$.])this\s*\.\s*([A-Za-z_]\w*)\b(?!\s*(?:\(|=(?!=)))')
RE_QUALIFIED_MEMBER = re.compile(
    r'(?<![\w.$@])([A-Z]\w*(?:\.[A-Z]\w*)*)\.([A-Za-z_]\w*)\b(?!\s*(?:\(|=[^=]|\.class\b))')


RE_VAR_RESOURCE = re.compile(r'(?:^|[(;])\s*(?:final\s+)?var\s+\w+\s*=\s*')


def _java_top_expr(text, start, end):
    """The expression from `start` up to the first top-level `;` or `end`."""
    depth, i = 0, start
    while i < end:
        c = text[i]
        if c in '([{':
            depth += 1
        elif c in ')]}':
            if depth == 0:
                break
            depth -= 1
        elif c == ';' and depth == 0:
            break
        i += 1
    return text[start:i].strip()


def _java_last_call(expr):
    """Name of the call an expression ends with: `db.beginTx()` -> beginTx,
    `a.b(c(d)).e(f)` -> e. None when it does not end with a call."""
    expr = expr.rstrip()
    if not expr.endswith(')'):
        return None
    depth, i = 0, len(expr) - 1
    while i >= 0:
        depth += {')': 1, '(': -1}.get(expr[i], 0)
        if depth == 0:
            break
        i -= 1
    m = re.search(r'(\w+)\s*(?:<[^<>]*>)?\s*$', expr[:i])
    return m.group(1) if m else None


JAVA_NOT_TYPE = {'return', 'throw', 'else', 'case', 'new', 'yield', 'assert', 'instanceof',
                 'extends', 'super', 'this', 'do', 'default', 'import', 'package'}
RE_LAMBDA_PARAMS = re.compile(r'(?:\(([^()]*)\)|\b([A-Za-z_]\w*))\s*->')


def _java_declares(body, name):
    """Does Java method body text declare `name`: `Type name =`, `Type name;`,
    `for (Type name :`, `catch (E name)`, `instanceof T name`, or a lambda parameter?"""
    n = re.escape(name)
    for m in re.finditer(r'([\w>\]]+)\s+' + n + r'\s*(?:[=;:,)&|]|$)', body):
        if m.group(1) not in JAVA_NOT_TYPE:
            return True
    for m in RE_LAMBDA_PARAMS.finditer(body):
        params = m.group(1) if m.group(1) is not None else m.group(2)
        if name in re.findall(r'\w+', params or ''):
            return True
    return False


def parse_scala_imports(text, fi):
    def absolute(name):
        # `import org.apache.pekko` and then `import pekko.dispatch.X`
        name = name.removeprefix('_root_.')
        head, dot, rest = name.partition('.')
        full = fi.imports.get(head)
        if dot and full and head[:1].islower() and not name.startswith(full):
            return full + '.' + rest
        return name

    for m in RE_SCALA_IMPORT.finditer(text):
        clause = re.sub(r'//[^\n]*', '', m.group(1))
        clause = ' '.join(clause.split())
        for part in split_top(clause):
            part = absolute(part.strip())
            if '{' in part:
                base, _, sel = part.partition('{')
                base = base.rstrip('.').strip()
                for s in sel.rstrip('}').split(','):
                    s = s.strip()
                    if not s:
                        continue
                    if s in ('_', '*'):
                        fi.wild.append(base)
                    else:
                        name = re.split(r'\s*(?:=>|\bas\b)\s*', s)
                        orig, local = name[0], name[-1]
                        if local not in ('_',):
                            fi.imports[local] = base + '.' + orig
            elif part.endswith('._') or part.endswith('.*'):
                fi.wild.append(part[:-2])
            elif re.fullmatch(r'[\w.]+', part):
                fi.imports[part.rsplit('.', 1)[-1]] = part


def scala_bases(clause):
    """Supertype names from a Scala `extends A(args)[T] with B with C` clause, which the
    indexer stores as one string. Constructor arguments, type arguments, self types and
    refinements are dropped."""
    out, depth, cur = [], 0, ''
    for ch in clause:
        if ch in '([{':
            depth += 1
        elif ch in ')]}':
            depth = max(0, depth - 1)
        elif depth == 0:
            cur += ch
    for part in re.split(r'\b(?:extends|with|derives)\b', cur):
        name = part.strip().split()[0] if part.strip() else ''
        name = name.strip(',').removeprefix('_root_.')
        if re.match(r'^[A-Za-z_][\w.]*$', name):
            out.append(name)
    return out


def split_top(s):
    out, depth, cur = [], 0, ''
    for ch in s:
        if ch == '{':
            depth += 1
        elif ch == '}':
            depth -= 1
        if ch == ',' and depth == 0:
            out.append(cur)
            cur = ''
        else:
            cur += ch
    if cur.strip():
        out.append(cur)
    return out


def parse_source(repo, fi):
    try:
        with open(os.path.join(repo, fi.path), 'r', encoding='utf-8', errors='replace') as f:
            text = f.read()
    except OSError:
        return
    if fi.lang == 'Scala':
        fi.package = '.'.join(m.group(1) for m in RE_PKG.finditer(text[:20000]))
        m = RE_PKG_OBJECT.search(text[:20000])
        if m and fi.package.endswith(m.group(1)):
            fi.pkg_object = m.group(1)
        parse_scala_imports(text, fi)
        return
    m = RE_PKG.search(text[:20000])
    if m:
        fi.package = m.group(1)
    if fi.lang == 'Java' or fi.lang == 'Groovy':
        for m in RE_JAVA_IMPORT.finditer(text):
            static, name, wild = m.groups()
            if static:
                if wild:
                    fi.wild.append(name)
                else:
                    owner, _, member = name.rpartition('.')
                    fi.static_imports[member] = owner
            elif wild:
                fi.wild.append(name)
            else:
                fi.imports[name.rsplit('.', 1)[-1]] = name
    else:  # Kotlin
        for m in RE_KT_IMPORT.finditer(text):
            name, wild, alias = m.groups()
            if wild:
                fi.wild.append(name)
            else:
                fi.imports[alias or name.rsplit('.', 1)[-1]] = name


GIT_LOG_VERSION = 'v2'          # cache format: --name-status with rename detection
GIT_LOG_ARGS = ['log', '--no-merges', '--no-color', '--no-ext-diff', '--no-textconv',
                '--name-status', '-M', '--format=%x1e%H%x1f%aN%x1f%aE%x1f%aI%x1f%s']


def git(repo, *args):
    return subprocess.run(['git', '-C', repo, '-c', 'core.quotepath=off', '-c',
                           'log.showSignature=false', '--no-pager', *args],
                          capture_output=True, check=True).stdout.decode('utf-8', 'replace')


class Exporter:
    def __init__(self, db_path, repo, out_dir, with_git=True, max_changeset=50,
                 min_cochange=2, max_commits=0, bytecode_paths=None, bytecode_cache=None,
                 bytecode_libs=None,
                 git_cache=None, rust_scip=None, rust_edited=None, rust_ir=None):
        self.git_cache = git_cache
        self.rust_scip = rust_scip or []
        self.rust_edited = set(rust_edited or [])
        self.rust_ir = list(rust_ir or [])
        self.rust = None
        self.bytecode_paths = bytecode_paths or []
        self.bytecode_cache = bytecode_cache
        self.bytecode_libs = bytecode_libs or {}
        self.bytecode = None
        self.db = sqlite3.connect(f'file:{db_path}?mode=ro', uri=True)
        self.db.text_factory = lambda b: b.decode('utf-8', 'replace')
        self.repo = os.path.abspath(repo)
        self.out = out_dir
        self.with_git = with_git
        self.max_changeset = max_changeset
        self.min_cochange = min_cochange
        self.max_commits = max_commits
        os.makedirs(out_dir, exist_ok=True)
        self.stats = Counter()
        self.node_files = []   # (tag, path)
        self.rel_rows = defaultdict(list)  # type -> rows (start, end, props dict)

    # ------------------------------------------------------------------ load
    def load(self):
        t = time.time()
        names = [r[0] for r in self.db.execute('select name from projects')]
        self.project = sorted(names, key=lambda n: ('::' in n, len(n)))[0]
        plen = len(self.project) + 1
        self.nodes = {}
        self.files = {}          # path -> FileInfo
        files_by_id = {}
        for nid, label, name, qn, path, sl, el, props in self.db.execute(
                'select id,label,name,qualified_name,file_path,start_line,end_line,properties '
                'from nodes where project=?', (self.project,)):
            try:
                p = json.loads(props) if props and props != '{}' else {}
            except ValueError:
                p = {}
            self.nodes[nid] = [label, name, qn, path or '', sl, el, p]
            if label == 'File':
                fi = FileInfo()
                fi.id = nid
                fi.path = path
                fi.ext = os.path.splitext(path)[1].lower()
                fi.lang = JVM_EXT.get(fi.ext)
                fi.stem = os.path.splitext(os.path.basename(path))[0]
                # "<proj>.<dotted path>.<ext>.__file__" -> module qn without extension
                mq = qn[:-len('.__file__')] if qn.endswith('.__file__') else qn
                if fi.ext and mq.endswith(fi.ext):
                    mq = mq[:-len(fi.ext)]
                fi.modqn = mq
                fi.package = p.get('package', '') or ''
                fi.is_test = bool(re.search(r'(^|/)(src/)?(test|tests|it|integration-test)/', path))
                self.files[path] = fi
                files_by_id[nid] = fi
        self.files_by_id = files_by_id
        self.plen = plen
        log(f'loaded {len(self.nodes)} nodes, {len(self.files)} files in {time.time()-t:.1f}s')
        t = time.time()
        n = 0
        for fi in self.files.values():
            if fi.lang:
                parse_source(self.repo, fi)
                n += 1
        log(f'parsed package/imports of {n} JVM source files in {time.time()-t:.1f}s')
        self.assign_artifacts()

    def assign_artifacts(self):
        """Nearest ancestor directory holding a build file = the artifact (Maven module)."""
        arts = {}
        for path in self.files:
            base = os.path.basename(path)
            if base in ('pom.xml', 'build.gradle', 'build.gradle.kts', 'build.sbt',
                        'Cargo.toml'):
                d = os.path.dirname(path)
                name = os.path.basename(d) or os.path.basename(self.repo)
                group = ''
                if base == 'Cargo.toml':
                    # a crate; a workspace manifest without [package] is not one
                    try:
                        with open(os.path.join(self.repo, path), encoding='utf-8',
                                  errors='replace') as f:
                            toml = f.read()
                    except OSError:
                        continue
                    m = re.search(r'(?ms)^\[package\]\s*$(.*?)(?=^\[|\Z)', toml)
                    if not m:
                        continue
                    m = re.search(r'(?m)^\s*name\s*=\s*["\']([^"\']+)', m.group(1))
                    if m:
                        name = m.group(1)
                if base == 'pom.xml':
                    try:
                        with open(os.path.join(self.repo, path), encoding='utf-8',
                                  errors='replace') as f:
                            xml = f.read()
                        body = re.sub(r'<parent>.*?</parent>', '', xml, flags=re.S)
                        body = re.sub(r'<(dependencies|build|dependencyManagement|profiles)>.*',
                                      '', body, flags=re.S)
                        m = re.search(r'<artifactId>\s*([^<\s]+)', body)
                        if m:
                            name = m.group(1)
                        m = re.search(r'<groupId>\s*([^<\s]+)', xml)
                        if m:
                            group = m.group(1)
                    except OSError:
                        pass
                arts[d] = (name, group)
        self.artifacts = arts
        cache = {}

        def find(d):
            if d in cache:
                return cache[d]
            cur = d
            while True:
                if cur in arts:
                    cache[d] = cur
                    return cur
                if not cur:
                    cache[d] = None
                    return None
                cur = os.path.dirname(cur)
        for fi in self.files.values():
            a = find(os.path.dirname(fi.path))
            fi.artifact = a if a is not None else None

    # ------------------------------------------------------------------ fqn
    def compute_fqns(self):
        """fqn per code node; parent links; lookup tables."""
        self.fqn = {}
        self.kind = {}           # id -> 'type' | 'method' | 'field' | 'other'
        self.parent = {}         # member/nested type id -> enclosing type id
        self.pkg_object_types = set()   # Scala `package object` type nodes (fqn = the package)
        self._lines = {}                # path -> source lines (node_text)
        self._inner_spans = None        # type -> spans of its methods and nested types
        self.scala_ctor_params = set()  # Scala constructor parameters (Field nodes)
        self.type_by_fqn = {}
        self.types_by_name = defaultdict(list)
        self.types_by_pkg = defaultdict(dict)   # package -> simple name -> id (top-level)
        self.primary_type = {}   # file path -> id of the type named like the file
        by_qn = {}
        for nid, (label, name, qn, path, sl, el, p) in self.nodes.items():
            by_qn[qn] = nid
        self.by_qn = by_qn
        for nid, (label, name, qn, path, sl, el, p) in self.nodes.items():
            fi = self.files.get(path)
            if fi is None or not fi.lang:
                # the indexer also parses XML, YAML, scripts: a pom.xml element comes
                # back as a Class. Only JVM source files declare types and members here.
                continue
            if label in TYPE_LABELS:
                self.kind[nid] = 'type'
            elif label in ('Method', 'Function'):
                self.kind[nid] = 'method'
            elif label in ('Field', 'Variable'):
                self.kind[nid] = 'field'
            else:
                continue
            local = None
            if fi is not None and fi.lang:
                if qn == fi.modqn:
                    local = fi.stem
                elif qn.startswith(fi.modqn + '.'):
                    rest = qn[len(fi.modqn) + 1:]
                    # Java names the top-level type like the file: modqn == type qn.
                    # Scala/Kotlin put declarations *under* the file module.
                    local = fi.stem + '.' + rest if fi.lang in ('Java', 'Groovy') else rest
                else:
                    # a second top-level type in a file named after another one
                    dirqn = fi.modqn.rsplit('.', 1)[0]
                    if qn.startswith(dirqn + '.'):
                        local = qn[len(dirqn) + 1:]
            if local is not None and fi.pkg_object:
                # the package object is the package itself: drop its name once
                po = fi.pkg_object
                if local in (po, po + '#object'):
                    local = ''
                elif local.startswith(po + '.'):
                    local = local[len(po) + 1:]
            if local == '':
                self.fqn[nid] = fi.package
                self.pkg_object_types.add(nid)
            elif local is not None:
                local = local.replace('#object', '$')
                self.fqn[nid] = (fi.package + '.' + local) if fi.package else local
            else:
                self.fqn[nid] = qn[self.plen:] if qn.startswith(self.project + '.') else qn
        # parents: nearest enclosing type by qualified-name prefix
        for nid, k in self.kind.items():
            qn = self.nodes[nid][2]
            cur = qn
            while '.' in cur:
                cur = cur.rsplit('.', 1)[0]
                pid = by_qn.get(cur)
                if pid is not None and self.kind.get(pid) == 'type' and \
                        self.nodes[pid][3] == self.nodes[nid][3]:
                    self.parent[nid] = pid
                    break
        # Scala: a val in a class or object body has a file-level qualified name; the
        # indexer names its owner in `parent_class`. A constructor parameter is named
        # under its class and already has it as parent.
        for nid, k in self.kind.items():
            n = self.nodes[nid]
            if k != 'field' or not (n[3] or '').endswith(('.scala', '.sc')):
                continue
            if nid in self.parent:
                if n[2] == self.nodes[self.parent[nid]][2] + '.' + n[1]:
                    self.scala_ctor_params.add(nid)
                continue
            pid = by_qn.get(n[6].get('parent_class') or '')
            if pid is not None and self.kind.get(pid) == 'type' and self.nodes[pid][3] == n[3] \
                    and pid in self.fqn:
                self.parent[nid] = pid
                self.fqn[nid] = self.fqn[pid] + '.' + n[1]
        for nid, k in self.kind.items():
            if k != 'type':
                continue
            label, name, qn, path, sl, el, p = self.nodes[nid]
            f = self.fqn[nid]
            self.type_by_fqn.setdefault(f, nid)
            self.types_by_name[name].append(nid)
            fi = self.files.get(path)
            if fi is not None and fi.lang:
                if nid not in self.parent:
                    self.types_by_pkg[fi.package].setdefault(name, nid)
                    if name == fi.stem and path not in self.primary_type:
                        self.primary_type[path] = nid
        # nested types of each type, by simple name
        self.nested = defaultdict(dict)
        for nid, pid in self.parent.items():
            if self.kind[nid] == 'type':
                self.nested[pid][self.nodes[nid][1]] = nid

    def top_type(self, nid):
        seen = 0
        while nid in self.parent and seen < 20:
            nid = self.parent[nid]
            seen += 1
        return nid

    def node_text(self, nid):
        """Source text of a node (its lines), '' when the file cannot be read."""
        n = self.nodes[nid]
        lines = self._lines.get(n[3])
        if lines is None:
            try:
                with open(os.path.join(self.repo, n[3]), encoding='utf-8', errors='replace') as f:
                    lines = f.read().split('\n')
            except OSError:
                lines = []
            self._lines[n[3]] = lines
        return '\n'.join(lines[max(0, (n[4] or 0) - 1):n[5] or 0])

    def scala_method_ends(self):
        """The Scala parser ends a method without braces (`def f(a: A): B =` and an
        expression on the next line) on the line the next method starts on. The rules
        that read a method's text then read the head of the next one. A method, or one
        of its declarations, that runs into another that does not end inside it stops
        on the line before."""
        N = self.nodes
        by_file = defaultdict(list)
        for nid, k in self.kind.items():
            if k == 'method' and (N[nid][3] or '').endswith(('.scala', '.sc')):
                n = N[nid]
                if n[4] and n[5]:
                    by_file[n[3]].append((n[4], n[5], nid, None))
                for v in n[6].get('variants') or ():
                    if (v.get('file_path') or n[3]) == n[3] and v.get('start_line') \
                            and v.get('end_line'):
                        by_file[n[3]].append((v['start_line'], v['end_line'], nid, v))
        fixed = 0
        for spans in by_file.values():
            spans.sort(key=lambda x: (x[0], -x[1]))
            starts = [x[0] for x in spans]
            for a, b, nid, v in spans:
                end = b
                i = bisect.bisect_right(starts, a)
                while i < len(spans) and spans[i][0] <= b:
                    s2, e2 = spans[i][0], spans[i][1]
                    # the next one starts on our last line, or the two overlap: not nested
                    if s2 > a and (s2 == b or e2 > b):
                        end = min(end, s2 - 1)
                        break
                    i += 1
                if end < b and end >= a:
                    fixed += 1
                    if v is not None:
                        v['end_line'] = end
                    else:
                        n = N[nid]
                        N[nid] = type(n)(list(n[:5]) + [end] + list(n[6:]))
        self.stats['scala_method_ends_fixed'] = fixed

    def scala_spans(self, nid):
        """(first line, code) of a method node; one per declaration when the node
        stands for several overloads in its file."""
        n = self.nodes[nid]
        if self.kind.get(nid) == 'type':
            # a class body: its own lines without the methods and types declared in it
            # (a test suite is mostly this: `test("...") { ... }` in the body)
            if self._inner_spans is None:
                self._inner_spans = defaultdict(list)
                for c, p in self.parent.items():
                    cn = self.nodes[c]
                    if self.kind.get(c) in ('method', 'type') and cn[4] and cn[5]:
                        self._inner_spans[p].append((cn[4], cn[5]))
                        for v in cn[6].get('variants') or ():
                            if v.get('start_line') and v.get('end_line'):
                                self._inner_spans[p].append((v['start_line'], v['end_line']))
            if not n[4] or not n[5]:
                return []
            self.node_text(nid)
            lines = list((self._lines.get(n[3]) or [])[n[4] - 1:n[5]])
            for a, b in self._inner_spans.get(nid, ()):
                for k in range(max(a, n[4]) - n[4], min(b, n[5]) - n[4] + 1):
                    if 0 <= k < len(lines):
                        lines[k] = ''
            if lines:
                lines[0] = ''                     # the head: `class A(x: X) extends B(f(x))`
            return [(n[4], RE_SCALA_NOISE.sub(lambda m: re.sub(r'[^\n]', ' ', m.group(0)),
                                              '\n'.join(lines)))]
        spans = sorted({(v['start_line'], v['end_line']) for v in n[6].get('variants') or ()
                        if (v.get('file_path') or n[3]) == n[3]
                        and 0 < (v.get('start_line') or 0) <= (v.get('end_line') or 0)})
        if len(spans) < 2:
            return [(n[4] or 0, self.scala_code(nid))]
        self.node_text(nid)                       # reads the file
        lines = self._lines.get(n[3]) or []

        def blank(m):
            return re.sub(r'[^\n]', ' ', m.group(0))
        return [(a, RE_SCALA_NOISE.sub(blank, '\n'.join(lines[a - 1:b]))) for a, b in spans]

    def scala_code(self, nid):
        """node_text with comments and string contents blanked (same length and lines),
        so that text rules do not read names out of prose."""
        text = self.node_text(nid)

        def blank(m):
            return re.sub(r'[^\n]', ' ', m.group(0))
        return RE_SCALA_NOISE.sub(blank, text)

    def enclosing_type(self, nid):
        k = self.kind.get(nid)
        if k == 'type':
            return nid
        return self.parent.get(nid)

    # ------------------------------------------------------ name resolution
    def resolve_type_name(self, fi, name, ctx_type=None):
        """Resolve a simple (or Outer.Inner) type name as seen from file `fi`.
        Returns (node id | None, 'external' | 'unknown' | 'ok')."""
        head, _, tail = name.partition('.')
        nid = None
        status = 'unknown'
        # nested / enclosing types in scope
        t = ctx_type
        hops = 0
        while t is not None and hops < 20:
            if self.nodes[t][1] == head:
                nid = t
                break
            if head in self.nested.get(t, ()):
                nid = self.nested[t][head]
                break
            t = self.parent.get(t)
            hops += 1
        if nid is None and head in fi.imports:
            nid = self.type_by_fqn.get(fi.imports[head])
            if nid is None:
                return None, 'external'
        if nid is None:
            nid = self.types_by_pkg.get(fi.package, {}).get(head)
        if nid is None:
            for w in fi.wild:
                nid = self.types_by_pkg.get(w, {}).get(head)
                if nid is None:
                    owner = self.type_by_fqn.get(w)
                    if owner is not None:
                        nid = self.nested.get(owner, {}).get(head)
                if nid is not None:
                    break
        if nid is None:
            return None, status
        while tail:
            head, _, tail = tail.partition('.')
            nxt = self.nested.get(nid, {}).get(head)
            if nxt is None:
                break
            nid = nxt
        return nid, 'ok'

    # ------------------------------------------------------------- edges
    def add_rel(self, typ, s, t, **props):
        self.rel_rows[typ].append((s, t, props))

    def src_of(self, sid):
        """Map an edge source to an exported node: methods/types as is; file- or
        module-level code is attributed to the file's primary type, else the File."""
        label = self.nodes[sid][0]
        if sid in self.kind:
            return sid
        if label in ('File', 'Module'):
            path = self.nodes[sid][3]
            pt = self.primary_type.get(path)
            if pt is not None:
                return pt
            fi = self.files.get(path)
            return fi.id if fi is not None else None
        return sid

    def supertypes_closure(self):
        sup = defaultdict(set)
        for s, t, _ in self.rel_rows['EXTENDS'] + self.rel_rows['IMPLEMENTS']:
            sup[s].add(t)
        memo = {}

        def closure(t, depth=0):
            if t in memo:
                return memo[t]
            memo[t] = set()
            out = set()
            for s in sup.get(t, ()):
                out.add(s)
                if depth < 30:
                    out |= closure(s, depth + 1)
            memo[t] = out
            return out
        self.super_closure = closure

    def map_edges(self):
        N = self.nodes
        kind = self.kind
        st = self.stats
        # pass 1: structure + inheritance (needed for field visibility)
        cur = self.db.execute("select source_id,target_id,type from edges where type in "
                              "('INHERITS','IMPLEMENTS','OVERRIDE')")
        for s, t, typ in cur:
            if s not in N or t not in N:
                continue
            if typ != 'OVERRIDE':
                # the indexer links supertypes by simple name; check against the imports
                fi = self.files.get(N[s][3])
                if t in self.pkg_object_types:
                    # nothing extends a package object: the indexer matched a package
                    # segment of the supertype's import (`io.netty.util.X` -> `util`)
                    self.stats['dropped_supertype_package_object'] += 1
                    continue
                if fi is not None and fi.lang and fi.lang != 'Scala' and self.kind.get(t) == 'type':
                    # resolve the name as written (Outer.Inner keeps its qualifier)
                    written = N[t][1]
                    for base in N[s][6].get('base_classes') or ():
                        base = re.sub(r'<.*', '', base).strip()
                        if base.rsplit('.', 1)[-1] == written:
                            written = base
                            break
                    got, status = self.resolve_type_name(fi, written, self.parent.get(s))
                    if got == s or (got is None and t == s):
                        self.stats['dropped_supertype_self'] += 1
                        continue        # resolve_missing_supertypes retries from the text
                    if got is None and status == 'external':
                        self.stats['dropped_supertype_external'] += 1
                        continue
                    if got is None and fi.package != self.files[N[t][3]].package \
                            and N[t][3] != N[s][3] and len(self.types_by_name[N[t][1]]) > 1:
                        self.stats['dropped_supertype_not_visible'] += 1
                        continue
                    if got is not None and got != t:
                        self.stats['rebound_supertype'] += 1
                        t = got
            if typ == 'OVERRIDE':
                self.add_rel('OVERRIDES', s, t)
            elif typ == 'INHERITS' or (N[s][0] == 'Interface' and N[t][0] == 'Interface'):
                self.add_rel('EXTENDS', s, t)
            else:
                self.add_rel('IMPLEMENTS', s, t)
        self.resolve_missing_supertypes()
        self.supertypes_closure()
        for nid, pid in self.parent.items():
            self.add_rel('DECLARES', pid, nid)
        for nid in self.scala_ctor_params:        # the primary constructor assigns them
            self.add_rel('WRITES', self.parent[nid], nid)
        for nid, k in kind.items():
            if k == 'type':
                fi = self.files.get(N[nid][3])
                if fi is not None:
                    self.add_rel('DECLARES', fi.id, nid)
            elif nid not in self.parent:
                fi = self.files.get(N[nid][3])
                if fi is not None:   # top-level functions / scala module-level defs
                    self.add_rel('DECLARES', fi.id, nid)

        def jvm_file(nid):
            fi = self.files.get(N[nid][3])
            return fi if fi is not None and fi.lang else None

        def last_ident(callee):
            if not callee:
                return ''
            # the callee text ends with the invoked name: `a.b(x).name`, `Type`, `pkg.Type`
            m = re.search(r'([A-Za-z_$][\w$]*)\s*$', callee)
            return m.group(1) if m else ''

        def check_type_ref(s, t, callee):
            """Validate / rebind a reference from code node s to type t named `callee`."""
            fi = jvm_file(s)
            if fi is None or fi.lang == 'Scala':
                return t
            name = callee or N[t][1]
            got, status = self.resolve_type_name(fi, name, self.enclosing_type(s))
            if got is not None:
                if got != t:
                    st['rebound_by_import'] += 1
                return got
            if status == 'external':
                st['dropped_external_import'] += 1
                return None
            tf = self.files.get(N[t][3])
            if tf is not None and tf is fi:
                return t
            # inherited member types and fully qualified references
            enc = self.enclosing_type(s)
            if enc is not None:
                for sup in self.super_closure(enc):
                    if N[t][1] in self.nested.get(sup, ()):
                        return self.nested[sup][N[t][1]]
            if len(self.types_by_name.get(N[t][1], ())) == 1 and name[:1].isupper() \
                    and not is_java_lang(name):
                st['kept_unique_name'] += 1
                return t
            st['dropped_not_visible'] += 1
            return None

        fields_of = defaultdict(dict)        # type id -> field name -> field id
        for nid, k in self.kind.items():
            if k == 'field' and self.parent.get(nid) is not None:
                fields_of[self.parent[nid]].setdefault(N[nid][1], nid)
        re_cache = {}

        def field_in_scope(s, name):
            """The field a bare identifier `name` in s refers to: declared by the enclosing
            type, one of its supertypes, or an outer type (or its supertypes)."""
            enc = self.enclosing_type(s)
            while enc is not None:
                f = fields_of.get(enc, {}).get(name)
                if f is not None:
                    return f
                for sup in self.super_closure(enc):
                    f = fields_of.get(sup, {}).get(name)
                    if f is not None:
                        return f
                enc = self.parent.get(enc)
            return None

        def shadowed_by_param(s, name):
            sig = N[s][6].get('signature') or ''
            if name not in sig:
                return False
            rx = re_cache.get(name)
            if rx is None:
                rx = re_cache[name] = re.compile(r'\b' + re.escape(name) + r'\s*(?:,|\)|$)')
            return bool(rx.search(sig))

        def resolve_field(s, t, callee, write=False):
            """Field usage edges from the indexer are matched by name only. For a bare or
            this-qualified identifier in Java/Kotlin, bind to the field actually in scope."""
            fi = jvm_file(s)
            if fi is not None and fi.lang == 'Scala':
                if scala_val_visible(fi, s, t):
                    return t
                st['dropped_scala_val_not_visible'] += 1
                return None
            if fi is None:
                return t if member_visible(s, t) else None
            name = N[t][1]
            qual = callee.rpartition('.')[0].strip() if callee else ''
            if qual and qual != 'this':
                return t if member_visible(s, t) else None      # receiver type unknown
            if not qual and not write and shadowed_by_param(s, name):
                st['dropped_field_shadowed_by_parameter'] += 1
                return None
            f = field_in_scope(s, name)
            if f is not None:
                if f != t:
                    st['rebound_field_in_scope'] += 1
                return f
            if fi.static_imports.get(name) in (self.fqn.get(self.parent.get(t)),):
                return t
            st['dropped_field_not_in_scope'] += 1
            return None

        def scala_val_visible(fi, s, t):
            """A use of a Scala val is matched by name only. Keep it when the val's owner
            is in scope without a receiver: the enclosing types, their supertypes and
            companions, an enclosing package object, an import of the owner's members,
            `Owner.name` written in the text, or `x.name` where the text declares
            `x: Owner`. Any other `x.name` is a guess (about 1 in 5 right on neo4j)
            and is dropped."""
            owner = self.parent.get(t)
            if owner is None:
                return True
            name = N[t][1]
            ofqn = self.fqn.get(owner, '').rstrip('$')
            enc = self.enclosing_type(s)
            e, hops = enc, 0
            while e is not None and hops < 20:
                if owner == e or owner in self.super_closure(e) \
                        or self.fqn.get(e, '').rstrip('$') == ofqn:
                    return True
                e = self.parent.get(e)
                hops += 1
            if owner in self.pkg_object_types and \
                    (fi.package == ofqn or fi.package.startswith(ofqn + '.')):
                return True
            if fi.imports.get(name) == ofqn + '.' + name:
                return True
            for w in fi.wild:                  # Scala imports may be relative
                if w == ofqn or ofqn.endswith('.' + w):
                    return True
            if owner in self.pkg_object_types:
                return False
            # `x.name` where the text declares `x: Owner` (or a subtype of it)
            text = self.node_text(s)
            for m in re.finditer(r'(?<![\w.])(\w+)\s*\.\s*' + re.escape(name) + r'\b', text):
                d = re.search(r'(?<![\w.])' + re.escape(m.group(1)) + r'\s*:\s*([A-Z][\w.]*)', text)
                if d is None:
                    continue
                got, _ = self.resolve_type_name(fi, d.group(1), enc)
                if got is not None and (got == owner or owner in self.super_closure(got)
                                        or self.fqn.get(got, '').rstrip('$') == ofqn):
                    st['scala_val_by_declared_receiver'] += 1
                    return True
            oname = N[owner][1]
            if re.search(r'(?<![\w.])' + re.escape(oname) + r'\s*\.\s*' + re.escape(name) + r'\b',
                         self.node_text(s)):
                got, _ = self.resolve_type_name(fi, oname, enc)
                if got is not None and self.fqn.get(got, '').rstrip('$') == ofqn:
                    return True
            return False

        def member_visible(s, t):
            """Is member t (field/method) plausibly what code in s refers to by name?"""
            fi = jvm_file(s)
            if fi is None or fi.lang == 'Scala':
                return True
            owner = self.parent.get(t)
            if owner is None:
                return True
            enc = self.enclosing_type(s)
            if enc is not None:
                if N[owner][3] == N[enc][3]:
                    return True
                if owner in self.super_closure(enc):
                    return True
                e2 = self.parent.get(enc)
                while e2 is not None:
                    if owner == e2 or owner in self.super_closure(e2):
                        return True
                    e2 = self.parent.get(e2)
            oname = N[self.top_type(owner)][1]
            ofqn = self.fqn.get(self.top_type(owner), '')
            if fi.imports.get(oname) == ofqn:
                return True
            if fi.static_imports.get(N[t][1]) in (self.fqn.get(owner), ofqn):
                return True
            of = self.files.get(N[owner][3])
            if of is not None and of.package == fi.package:
                return True
            for w in fi.wild:
                if w == (of.package if of else None) or w == self.fqn.get(owner):
                    return True
            return False

        cur = self.db.execute("select source_id,target_id,type,properties from edges where type "
                              "not in ('INHERITS','IMPLEMENTS','OVERRIDE','DEFINES',"
                              "'DEFINES_METHOD','IMPORTS','CONTAINS_FILE','CONTAINS_FOLDER')")
        ctor_of = {}                   # type id -> its constructor node (overloads share it)
        for nid, k in self.kind.items():
            pid = self.parent.get(nid)
            if k == 'method' and pid is not None and N[nid][1] == N[pid][1]:
                ctor_of.setdefault(pid, nid)
        seen = set()
        for s0, t, typ, props in cur:
            if s0 not in N or t not in N:
                continue
            try:
                p = json.loads(props) if props and props != '{}' else {}
            except ValueError:
                p = {}
            s = self.src_of(s0)
            if s is None:
                continue
            tl = N[t][0]
            tk = kind.get(t)
            sfi = jvm_file(s)
            if sfi is not None and tk is not None and jvm_file(t) is None:
                st['dropped_jvm_to_nonjvm'] += 1
                continue
            callee = p.get('callee') or ''
            li = last_ident(callee)
            out = None
            if typ == 'CALLS':
                conf = round(float(p.get('confidence') or 0), 2)
                extra = dict(line=p.get('line'), confidence=conf, strategy=p.get('strategy'))
                if isinstance(p.get('sites'), list) and len(p['sites']) > 1:
                    extra['lines'] = p['sites']          # every call site (indexer >= sites)
                if tk == 'method':
                    if li and li != N[t][1] and not (N[t][1] == 'apply' or li in ('this', 'super')) \
                            and not (p.get('strategy') or '').startswith('lsp_'):
                        owner = self.parent.get(t)
                        if owner is None or N[owner][1] != li:
                            st['dropped_call_name_mismatch'] += 1; self.debug_drop('dropped_call_name_mismatch', s, t, p)
                            continue
                    strategy = p.get('strategy') or ''
                    if strategy == 'suffix_match' and conf < LOW_GUESS:
                        # a name guess among many candidates: on neo4j Java, 32% of those
                        # under 0.1 and 48% under 0.2 were the compiler's call, 89% above
                        jf = jvm_file(s)
                        if jf is not None and jf.lang == 'Java':
                            st['dropped_call_low_confidence_guess'] += 1
                            self.debug_drop('dropped_call_low_confidence_guess', s, t, p)
                            continue
                    if strategy in ('suffix_match', 'unique_name') and conf < 0.5:
                        # Scala: an operator (`+`, `->`, `&&`) or a collection/Any method on
                        # a receiver (`xs.map`, `opt.getOrElse`) matched by name alone to a
                        # project method of that name. Sampled on neo4j: these were wrong,
                        # while bare calls of ordinary names (`varFor(..)`) were mostly right.
                        jf = jvm_file(s)
                        if jf is not None and jf.lang == 'Scala':
                            name = N[t][1] or ''
                            op = not re.search(r'[A-Za-z0-9_]', name)
                            lib = name in SCALA_LIBRARY_NAMES and (
                                '.' in callee or name in SCALA_INFIX_NAMES)
                            if op or lib:
                                st['dropped_scala_library_name_guess'] += 1
                                self.debug_drop('dropped_scala_library_name_guess', s, t, p)
                                continue
                    if strategy == 'lsp_static_import_text':
                        # matched by the name in a static import, not by type: the target
                        # must be declared by the class that import names (on neo4j every
                        # such edge was wrong without this: `mock` from Mockito linked to
                        # a project method called mock)
                        jf = jvm_file(s)
                        owner_fqn = self.fqn.get(self.parent.get(t))
                        if jf is not None and owner_fqn != jf.static_imports.get(li) \
                                and owner_fqn not in jf.wild:
                            st['dropped_call_other_static_import'] += 1; self.debug_drop('dropped_call_other_static_import', s, t, p)
                            continue
                    elif strategy == 'lsp_constructor_synth':
                        # constructor matched by the class's simple name: the class must be
                        # the one this file's imports / package resolve that name to (on
                        # neo4j all of these were another class with the same simple name)
                        jf = jvm_file(s)
                        owner = self.parent.get(t)
                        if jf is not None and owner is not None:
                            got, _ = self.resolve_type_name(jf, N[owner][1], self.parent.get(s))
                            if got != owner:
                                st['dropped_ctor_other_class'] += 1; self.debug_drop('dropped_ctor_other_class', s, t, p)
                                continue
                    elif not strategy.startswith('lsp_'):
                        # not type-resolved: believe it only if the source's imports and
                        # the enclosing hierarchy make the target a plausible referent
                        jf = jvm_file(s)
                        if jf is not None and jf.lang != 'Scala' and '.' not in callee \
                                and li in jf.static_imports:
                            owner = self.parent.get(t)
                            if owner is None or jf.static_imports[li] != self.fqn.get(owner):
                                st['dropped_call_other_static_import'] += 1; self.debug_drop('dropped_call_other_static_import', s, t, p)
                                continue
                        elif not member_visible(s, t):
                            st['dropped_call_not_visible'] += 1; self.debug_drop('dropped_call_not_visible', s, t, p)
                            continue
                    out = ('INVOKES', s, t, extra)
                elif tk == 'type':
                    if li and li != N[t][1]:
                        st['dropped_call_name_mismatch'] += 1; self.debug_drop('dropped_call_name_mismatch', s, t, p)
                        continue
                    t2 = check_type_ref(s, t, li) if conf < 0.9 or p.get('strategy') in (
                        'import_map', 'unique_name', 'suffix_match') else t
                    if t2 is None:
                        continue
                    out = ('CREATES', s, t2, extra)
                    # `new X(...)` resolved to the class: the compiler also calls X's
                    # constructor, and `usages` of a constructor lists INVOKES. All
                    # overloads share one node, so the class's constructor node is it.
                    ctor = ctor_of.get(t2)
                    if ctor is not None and ctor != s:
                        key = ('INVOKES', s, ctor, extra.get('line'))
                        if key not in seen:
                            seen.add(key)
                            self.add_rel('INVOKES', s, ctor, **dict(
                                extra, strategy='ctor_of_new:' + (extra.get('strategy') or '')))
                            st['invokes_ctor_of_new'] += 1
                elif tk == 'field':
                    continue
                else:
                    out = (typ, s, t, extra)
            elif typ == 'USAGE':
                if tl == 'Decorator':
                    continue
                if li and li != N[t][1]:
                    st['dropped_usage_name_mismatch'] += 1
                    continue
                if tk == 'type':
                    t2 = check_type_ref(s, t, li)
                    if t2 is None:
                        continue
                    out = ('USES', s, t2, {})
                elif tk == 'field':
                    t2 = resolve_field(s, t, callee)
                    if t2 is None:
                        st['dropped_field_not_visible'] += 1; self.debug_drop('dropped_field_not_visible', s, t, p)
                        continue
                    out = ('READS', s, t2, {})
                elif tk == 'method':
                    if not member_visible(s, t):
                        st['dropped_methodref_not_visible'] += 1
                        continue
                    out = ('REFERENCES', s, t, {})
                else:
                    out = ('USES', s, t, {})
            elif typ == 'CALL_REFERENCE':
                if tk == 'method':
                    out = ('REFERENCES', s, t, {})
            elif typ == 'WRITES':
                if tk == 'field':
                    if t in self.scala_ctor_params:
                        # `copy(x = 1)`, `Foo(x = 1)`: a named argument, not an assignment
                        st['dropped_scala_named_argument'] += 1
                        continue
                    t2 = resolve_field(s, t, callee, write=True)
                    if t2 is None:
                        st['dropped_field_not_visible'] += 1; self.debug_drop('dropped_field_not_visible', s, t, p)
                        continue
                    out = ('WRITES', s, t2, {})
                else:
                    continue
            elif typ == 'DECORATES':
                dec = p.get('decorator') or ''
                m = re.match(r'@\s*([\w.]+)', dec)
                dname = m.group(1).rsplit('.', 1)[-1] if m else ''
                if tl == 'Decorator':
                    out = ('ANNOTATED_BY', s, t, {'text': dec[:200]})
                elif tk == 'type':
                    if dname and dname != N[t][1]:
                        st['dropped_annotation_name_mismatch'] += 1
                        continue
                    t2 = check_type_ref(s, t, dname)
                    if t2 is None:
                        continue
                    out = ('ANNOTATED_BY', s, t2, {'text': dec[:200]})
                else:
                    st['dropped_annotation_bad_target'] += 1
                    continue
            elif typ in ('THROWS', 'RAISES'):
                if tk == 'type':
                    t2 = check_type_ref(s, t, '')
                    if t2 is None:
                        continue
                    out = ('THROWS', s, t2, {})
                else:
                    continue
            elif typ == 'TESTS':
                out = ('TESTS', s, t, {})
            elif typ == 'FILE_CHANGES_WITH':
                continue  # replaced by git CO_CHANGED
            else:
                # everything else (routes, docs, infra, similarity ...) passes through as is
                keep = {k: v for k, v in p.items() if isinstance(v, (str, int, float, bool))}
                self.raw_rel_types.add(typ)
                out = (typ, s, t, keep)
            if out is None:
                continue
            typ2, s2, t2, extra = out
            if typ2 not in ('INVOKES', 'CREATES'):
                key = (typ2, s2, t2)
                if key in seen:
                    continue
                seen.add(key)
            elif (typ2, s2, t2, extra.get('line')) in seen:
                continue
            else:
                seen.add((typ2, s2, t2, extra.get('line')))
            self.add_rel(typ2, s2, t2, **extra)

        # Reads of another type's field through its name (`Values.NO_VALUE`,
        # `EntityType.NODE`): the indexer records the bare field name and binds it by
        # name alone, so most of these were dropped above. The type name in front of the
        # field resolves through the file's imports, which makes the reference exact.
        calls_at = None                  # (caller, line) -> callees, for `try (var x = ...)`
        field_names = set()
        for _t, fs in fields_of.items():
            field_names.update(fs)
        decl_cache = {}

        def declared_in(text, line_starts, span, name):
            """Does the method's text declare `name` as a local, catch, for or lambda
            parameter? (text has comments and strings blanked)"""
            key = (span[2], name)
            if key not in decl_cache:
                a = line_starts[span[0] - 1] if span[0] - 1 < len(line_starts) else 0
                b = line_starts[span[1]] if span[1] < len(line_starts) else len(text)
                body = text[a:b]
                brace = body.find('{')
                body = body[brace:] if brace >= 0 else body   # parameters: shadowed_by_param
                decl_cache[key] = _java_declares(body, name)
            return decl_cache[key]

        def var_type_text(text, line_starts, span, var, pos):
            """The written type of `var` in the method: the last `Type var` (parameter or
            local, `var x` excluded) before `pos`; None when there is none."""
            a = line_starts[span[0] - 1] if span[0] - 1 < len(line_starts) else 0
            rx = re_cache.get(('decl', var))
            if rx is None:
                rx = re_cache[('decl', var)] = re.compile(
                    r'(?<![\w$.])([A-Z][\w.]*(?:<[^;(){}=]*?>)?(?:\[\])*)\s+'
                    + re.escape(var) + r'\s*[=;:,)]')
            got = None
            for d in rx.finditer(text, a, pos):
                got = d.group(1)
            return got

        def static_field(fi, name):
            owner = fi.static_imports.get(name)
            cands = [owner] if owner else list(fi.wild)
            for o in cands:
                t = self.type_by_fqn.get(o)
                if t is None:
                    continue
                f = fields_of.get(t, {}).get(name)
                if f is None:
                    f = next((fields_of[sup][name] for sup in self.super_closure(t)
                              if name in fields_of.get(sup, {})), None)
                if f is not None:
                    return f
            return None

        by_file = defaultdict(list)
        close_of = {}                    # type -> its own close() method
        for nid, k in self.kind.items():
            if k == 'method' and N[nid][4] and N[nid][5]:
                by_file[N[nid][3]].append((N[nid][4], N[nid][5], nid))
            if k == 'method' and N[nid][1] == 'close' and self.parent.get(nid) is not None:
                close_of.setdefault(self.parent[nid], nid)
        # instance field initializers run in every constructor of the type
        ctors_of = defaultdict(list)
        fields_in_file = defaultdict(list)
        for nid, k in self.kind.items():
            p0 = self.parent.get(nid)
            if p0 is None:
                continue
            if k == 'method' and N[nid][1] == N[p0][1]:
                ctors_of[p0].append(nid)
            elif k == 'field' and N[nid][4]:
                fields_in_file[N[nid][3]].append(nid)
        for path, fi in self.files.items():
            if fi.lang != 'Java' or path not in by_file:
                continue
            try:
                with open(os.path.join(self.repo, path), encoding='utf-8', errors='replace') as f:
                    text = f.read()
            except OSError:
                continue
            text = RE_JAVA_NOISE.sub(lambda m: re.sub(r'[^\n]', ' ', m.group(0)), text)
            spans = sorted(by_file[path], key=lambda x: x[1] - x[0])     # innermost first
            line_starts = [0] + [m.end() for m in re.finditer('\n', text)]
            # try (Type x = ...) { }: the compiler calls x.close() at the end of the block
            for m in RE_TRY_RESOURCES.finditer(text):
                depth, i = 1, m.end()
                while i < len(text) and depth:
                    depth += {'(': 1, ')': -1}.get(text[i], 0)
                    i += 1
                line = bisect.bisect_right(line_starts, m.start())
                src = next((n for a, b, n in spans if a <= line <= b), None)
                if src is None:
                    continue
                for r in RE_RESOURCE.finditer(text, m.end() - 1, i):
                    tnid, _ = self.resolve_type_name(fi, r.group(1), self.enclosing_type(src))
                    if tnid is None:
                        continue
                    close = next((close_of[t] for t in [tnid] + list(self.super_closure(tnid))
                                  if t in close_of), None)
                    if close is None or close == src or ('INVOKES', src, close, line) in seen:
                        continue
                    seen.add(('INVOKES', src, close, line))
                    st['close_from_try_with_resources'] += 1
                    self.add_rel('INVOKES', src, close, line=line, confidence=0.9,
                                 strategy='try_with_resources')
                # `var x = expr`: the type is new X(...)'s, or the return type of the method
                # the expression ends with (its INVOKES edge on that line names it)
                for r in RE_VAR_RESOURCE.finditer(text, m.end() - 1, i):
                    expr = _java_top_expr(text, r.end(), i - 1)
                    eline = bisect.bisect_right(line_starts, r.end())
                    tnid = None
                    nm = re.match(r'new\s+([A-Z][\w.]*)', expr)
                    if nm:
                        tnid, _ = self.resolve_type_name(fi, nm.group(1), self.enclosing_type(src))
                    else:
                        last = _java_last_call(expr)
                        if last:
                            if calls_at is None:
                                calls_at = defaultdict(list)
                                for s0, t0, p0 in self.rel_rows['INVOKES']:
                                    for l0 in (p0.get('lines') or [p0.get('line')]):
                                        if l0:
                                            calls_at[(s0, l0)].append(t0)
                            for t0 in calls_at.get((src, eline), ()):
                                if N[t0][1] != last:
                                    continue
                                rt = (N[t0][6].get('return_type') or '').split('<')[0].strip()
                                tfi = self.files.get(N[t0][3])
                                if rt and tfi is not None:
                                    tnid, _ = self.resolve_type_name(tfi, rt, self.enclosing_type(t0))
                                if tnid is not None:
                                    break
                    if tnid is None:
                        continue
                    close = next((close_of[t] for t in [tnid] + list(self.super_closure(tnid))
                                  if t in close_of), None)
                    if close is None or close == src or ('INVOKES', src, close, line) in seen:
                        continue
                    seen.add(('INVOKES', src, close, line))
                    st['close_from_try_with_var'] += 1
                    self.add_rel('INVOKES', src, close, line=line, confidence=0.9,
                                 strategy='try_with_resources')
            for m in RE_QUALIFIED_MEMBER.finditer(text):
                line = bisect.bisect_right(line_starts, m.start())
                src = next((n for a, b, n in spans if a <= line <= b), None)
                if src is None:
                    continue
                tnid, _ = self.resolve_type_name(fi, m.group(1), self.enclosing_type(src))
                if tnid is None:
                    continue
                fld = fields_of.get(tnid, {}).get(m.group(2))
                if fld is None:
                    fld = next((fields_of[sup][m.group(2)] for sup in self.super_closure(tnid)
                                if m.group(2) in fields_of.get(sup, {})), None)
                if fld is None or ('READS', src, fld) in seen:
                    continue
                seen.add(('READS', src, fld))
                st['reads_from_qualified_name'] += 1
                self.add_rel('READS', src, fld)
            # `this.f` reads (`return this.status;`, `this.fsm.process(...)`, `this.n += 1`);
            # a plain assignment `this.f = ...` is a write only
            for m in RE_THIS_READ.finditer(text):
                name = m.group(1)
                if name not in field_names:
                    continue
                line = bisect.bisect_right(line_starts, m.start())
                src = next((n for a, b, n in spans if a <= line <= b), None)
                if src is None:
                    continue
                fld = field_in_scope(src, name)
                if fld is None or ('READS', src, fld) in seen:
                    continue
                seen.add(('READS', src, fld))
                st['reads_from_this_field'] += 1
                self.add_rel('READS', src, fld)
            # `x.f` reads where x is a parameter, a local declared with its type, or a
            # field of the enclosing type: the type resolves through the file's imports
            for m in RE_VAR_FIELD.finditer(text):
                var, name = m.group(1), m.group(2)
                if name not in field_names or var in JAVA_NOT_TYPE:
                    continue
                line = bisect.bisect_right(line_starts, m.start())
                span = next(((a, b, n) for a, b, n in spans if a <= line <= b), None)
                if span is None:
                    continue
                src = span[2]
                ttext = var_type_text(text, line_starts, span, var, m.start())
                if ttext is None:
                    vf = field_in_scope(src, var)
                    ttext = (N[vf][6].get('return_type') or '') if vf is not None else ''
                if not ttext or '[' in ttext or not ttext[:1].isupper():
                    continue
                tnid, _ = self.resolve_type_name(fi, ttext.split('<')[0].strip(),
                                                 self.enclosing_type(src))
                if tnid is None:
                    continue
                fld = fields_of.get(tnid, {}).get(name)
                if fld is None:
                    fld = next((fields_of[sup][name] for sup in self.super_closure(tnid)
                                if name in fields_of.get(sup, {})), None)
                if fld is None or ('READS', src, fld) in seen:
                    continue
                seen.add(('READS', src, fld))
                st['reads_from_typed_variable'] += 1
                self.add_rel('READS', src, fld)
            for m in RE_VAR_FIELD_WRITE.finditer(text):
                var, name = m.group(1), m.group(2)
                if name not in field_names or var in JAVA_NOT_TYPE:
                    continue
                line = bisect.bisect_right(line_starts, m.start())
                span = next(((a, b, n) for a, b, n in spans if a <= line <= b), None)
                if span is None:
                    continue
                src = span[2]
                ttext = var_type_text(text, line_starts, span, var, m.start())
                if ttext is None:
                    vf = field_in_scope(src, var)
                    ttext = (N[vf][6].get('return_type') or '') if vf is not None else ''
                if not ttext or '[' in ttext or not ttext[:1].isupper():
                    continue
                tnid, _ = self.resolve_type_name(fi, ttext.split('<')[0].strip(),
                                                 self.enclosing_type(src))
                if tnid is None:
                    continue
                fld = fields_of.get(tnid, {}).get(name)
                if fld is None:
                    fld = next((fields_of[sup][name] for sup in self.super_closure(tnid)
                                if name in fields_of.get(sup, {})), None)
                if fld is None or ('WRITES', src, fld) in seen:
                    continue
                seen.add(('WRITES', src, fld))
                st['writes_from_typed_variable'] += 1
                self.add_rel('WRITES', src, fld)
            # Bare reads of a field in scope (`return extensions;`, `reader.close()`) and of
            # a statically imported constant. The indexer binds a bare name project-wide
            # and gives up on common names (random, reader, path), so most were missing.
            # Skipped when the method declares a local, parameter or lambda parameter of
            # that name; writes (`x = ...`) are left to the indexer.
            for m in RE_BARE_NAME.finditer(text):
                name = m.group(1)
                if name not in field_names:
                    continue
                line = bisect.bisect_right(line_starts, m.start())
                span = next(((a, b, n) for a, b, n in spans if a <= line <= b), None)
                if span is None:
                    continue
                src = span[2]
                fld = field_in_scope(src, name)
                if fld is None:
                    fld = static_field(fi, name)
                    if fld is None:
                        continue
                if ('READS', src, fld) in seen:
                    continue
                if shadowed_by_param(src, name) or declared_in(text, line_starts, span, name):
                    seen.add(('READS', src, fld))
                    st['bare_read_shadowed'] += 1
                    continue
                seen.add(('READS', src, fld))
                st['reads_from_bare_name'] += 1
                self.add_rel('READS', src, fld)
            # Recursion and delegation between overloads (`fmt(b) { return fmt(b, true); }`):
            # overloads share one node, so the call is a self-loop, which the indexer drops.
            # An unqualified or this-qualified call of the method's own name inside the body
            # of one of its declarations (each overload's own span, from `variants`).
            vspans = []
            for a, b, nid in spans:
                var = N[nid][6].get('variants') or []
                got = [(v.get('start_line'), v.get('end_line'), nid) for v in var
                       if v.get('start_line') and v.get('end_line')
                       and (v.get('file_path') or path) == path]
                vspans += got or [(a, b, nid)]
            vspans.sort(key=lambda x: x[1] - x[0])
            self_lines = defaultdict(set)
            calls_by_name = defaultdict(list)
            if vspans:
                for m in RE_SELF_CALL.finditer(text):
                    calls_by_name[m.group(2)].append((m.start(), m.group(1) is not None))
            for a, b, nid in vspans:
                name = N[nid][1]
                if not name or name[:1].isupper():
                    continue
                lo = line_starts[a - 1] if a - 1 < len(line_starts) else len(text)
                hi = line_starts[b] if b < len(line_starts) else len(text)
                brace = text.find('{', lo, hi)
                if brace < 0:
                    continue
                for st0, this_q in calls_by_name.get(name, ()):
                    if st0 < brace or st0 >= hi:
                        continue
                    if not this_q:
                        before = text[max(0, st0 - 40):st0].rstrip()
                        w = re.search(r'([\w>\]]+)$', before)
                        if w and w.group(1) not in JAVA_NOT_TYPE:
                            continue                         # a declaration `void name(`
                    elif st0 > 0 and text[st0 - 1] == '.':
                        continue
                    line = bisect.bisect_right(line_starts, st0)
                    inner = next((n for a2, b2, n in vspans if a2 <= line <= b2), None)
                    if inner == nid:
                        self_lines[nid].add(line)
            for nid, ls in self_lines.items():
                ls = sorted(ls)
                st['invokes_self_from_source'] += 1
                self.add_rel('INVOKES', nid, nid, line=ls[0], lines=ls[:200], confidence=0.9,
                             strategy='self_call')
            # Writes: `this.f = ...`, `f = ...`, `f += ...`, `f++`, `--f` (bare ones as for reads)
            for m in RE_FIELD_WRITE.finditer(text):
                this, name = m.group(1) or m.group(3), m.group(2) or m.group(4)
                if name not in field_names:
                    continue
                line = bisect.bisect_right(line_starts, m.start())
                span = next(((a, b, n) for a, b, n in spans if a <= line <= b), None)
                if span is None:
                    continue
                ls = line_starts[line - 1]
                if text[ls:m.start()].lstrip().startswith('@'):    # @Ann(name = ...)
                    continue
                src = span[2]
                fld = field_in_scope(src, name) or (None if this else static_field(fi, name))
                if fld is None or ('WRITES', src, fld) in seen:
                    continue
                if not this and (shadowed_by_param(src, name)
                                 or declared_in(text, line_starts, span, name)):
                    continue
                seen.add(('WRITES', src, fld))
                st['writes_from_source_scan'] += 1
                self.add_rel('WRITES', src, fld)
            # `private final LongAdder hits = new LongAdder();`: javac writes the field in
            # every constructor (the type itself when it declares none: its default one)
            for fid in fields_in_file.get(path, ()):
                owner = self.parent.get(fid)
                a = N[fid][4]
                if owner is None or a - 1 >= len(line_starts) or N[owner][0] == 'Interface':
                    continue
                if N[owner][0] == 'Enum' and N[fid][0] == 'Variable':
                    # an enum constant: the enum's static initializer creates and writes it
                    if ('WRITES', owner, fid) not in seen:
                        seen.add(('WRITES', owner, fid))
                        st['writes_of_enum_constants'] += 1
                        self.add_rel('WRITES', owner, fid)
                    continue
                lo = line_starts[a - 1]
                semi = text.find(';', lo)
                if semi < 0:
                    continue
                decl = RE_ANNOTATION.sub(' ', text[lo:semi])
                am = re.search(r'(?<![\w$])' + re.escape(N[fid][1]) + r'\s*=(?!=)', decl)
                if not am:
                    continue
                if re.search(r'\bstatic\b', decl):
                    # the static initializer writes it, unless it is a compile-time
                    # constant (a final primitive or String with no call or `new`)
                    init = decl[am.end():]
                    if re.search(r'\bfinal\b', decl) and '(' not in init \
                            and not re.search(r'\bnew\b', init) and re.search(
                                r'\b(?:int|long|short|byte|char|boolean|float|double|String)\s+'
                                + re.escape(N[fid][1]) + r'\b', decl):
                        continue
                    if ('WRITES', owner, fid) not in seen:
                        seen.add(('WRITES', owner, fid))
                        st['writes_from_static_initializer'] += 1
                        self.add_rel('WRITES', owner, fid)
                    continue
                for c0 in ctors_of.get(owner) or [owner]:
                    if ('WRITES', c0, fid) in seen:
                        continue
                    seen.add(('WRITES', c0, fid))
                    st['writes_from_field_initializer'] += 1
                    self.add_rel('WRITES', c0, fid)

        # An enum's constant declarations (`NONE(0, 0),`) come from the indexer as reads
        # by the enum of its own constants; nothing reads them there.
        before = len(self.rel_rows['READS'])
        self.rel_rows['READS'] = [
            r for r in self.rel_rows['READS']
            if not (N[r[0]][0] == 'Enum' and N[r[1]][0] == 'Variable'
                    and self.parent.get(r[1]) == r[0])]
        st['dropped_enum_constant_declaration_read'] += before - len(self.rel_rows['READS'])

    def resolve_missing_supertypes(self):
        """The indexer stores declared supertypes by name (base_classes) but only links
        some of them. Link the rest when the name resolves through imports/package."""
        N = self.nodes
        have = defaultdict(set)
        for typ in ('EXTENDS', 'IMPLEMENTS'):
            for s, t, _ in self.rel_rows[typ]:
                have[s].add(N[t][1])
        added = 0
        for nid, k in self.kind.items():
            if k != 'type':
                continue
            bases = N[nid][6].get('base_classes')
            if not bases:
                continue
            fi = self.files.get(N[nid][3])
            if fi is None or not fi.lang:
                continue
            if fi.lang == 'Scala':
                bases = [b for clause in bases for b in scala_bases(clause)]
            for b in dict.fromkeys(bases):
                b = re.sub(r'<.*', '', b).strip()
                if fi.lang == 'Kotlin' and re.fullmatch(r'[a-z]\w*', b) and N[nid][4]:
                    # `class A : okhttp3.Authenticator` arrives as `okhttp3`
                    at = N[nid][4]
                    head = ' '.join(self.lines_of(N[nid][3])[at - 1:at + 5])
                    m = re.search(r'[:,]\s*(' + re.escape(b) + r'(?:\.\w+)+)', head)
                    if m:
                        b = m.group(1)
                simple = b.rsplit('.', 1)[-1]
                if not simple or simple in have[nid]:
                    continue
                t = self.type_by_fqn.get(b)
                if t is None:
                    t, _ = self.resolve_type_name(fi, b, self.parent.get(nid))
                if t is not None and fi.lang == 'Scala' and self.fqn.get(t, '').endswith('$'):
                    # nothing extends an object: the name means its companion class/trait
                    t = self.type_by_fqn.get(self.fqn[t][:-1], t)
                if t is None or t == nid:
                    continue
                sl, tl = N[nid][0], N[t][0]
                if tl == 'Interface' and sl != 'Interface':
                    self.add_rel('IMPLEMENTS', nid, t)
                else:
                    self.add_rel('EXTENDS', nid, t)
                have[nid].add(simple)
                added += 1
        self.stats['supertypes_linked_by_exporter'] = added

    def scala_apply_calls(self):
        """Scala `Foo(x)` and `Foo[T](x)` call `object Foo`'s apply. The indexer records
        them as a use of the type Foo; add the call when the method's text has the name
        followed by `(` or `[`, and not as `new Foo(`, a type ascription or a parent."""
        N = self.nodes
        apply_of, unapply_of = {}, {}
        for nid, k in self.kind.items():
            if k == 'method' and N[nid][1] in ('apply', 'unapply', 'unapplySeq'):
                p = self.parent.get(nid)
                if p is not None and self.fqn.get(p, '').endswith('$'):
                    (apply_of if N[nid][1] == 'apply' else unapply_of).setdefault(p, nid)
        if not apply_of and not unapply_of:
            return
        target = {}                      # type node -> (its object's apply, its unapply)
        for obj in set(apply_of) | set(unapply_of):
            pair = (apply_of.get(obj), unapply_of.get(obj))
            target[obj] = pair
            cls = self.type_by_fqn.get(self.fqn[obj][:-1])
            if cls is not None:
                target[cls] = pair
        lines_of, added = {}, 0
        have = {(s, t) for s, t, _ in self.rel_rows['INVOKES']}
        for typ in ('USES', 'CREATES'):
            for s, t, _ in list(self.rel_rows[typ]):
                pair = target.get(t)
                if pair is None or self.kind.get(s) != 'method':
                    continue
                path = N[s][3]
                if not path.endswith('.scala'):
                    continue
                if path not in lines_of:
                    try:
                        with open(os.path.join(self.repo, path), encoding='utf-8',
                                  errors='replace') as f:
                            lines_of[path] = f.read().split('\n')
                    except OSError:
                        lines_of[path] = []
                lines = lines_of[path]
                a, b = N[s][4] or 0, N[s][5] or 0
                body = '\n'.join(lines[max(0, a - 1):b])
                name = re.escape(N[t][1].rstrip('$'))
                for m in re.finditer(r'(?<![\w.$])' + name + r'\s*[\[(]', body):
                    before = body[:m.start()].rstrip()
                    if before.endswith(('new', ':', 'extends', 'with', '[', 'classOf')):
                        continue
                    line_start = body.rfind('\n', 0, m.start()) + 1
                    head = body[line_start:m.start()]
                    pattern = before.endswith(('case', '@')) or (
                        head.lstrip().startswith('case ') and '=>' not in head)
                    callee = pair[1] if pattern else pair[0]   # case Foo(x) is Foo.unapply
                    if callee is None or (s, callee) in have:
                        continue
                    self.add_rel('INVOKES', s, callee, line=a + body[:m.start()].count('\n'),
                                 confidence=0.8,
                                 strategy='scala_unapply' if pattern else 'scala_apply')
                    have.add((s, callee))
                    added += 1
        self.stats['scala_apply_calls'] = added

    def scala_declared_receiver_calls(self):
        """Scala `x.name(...)` where the receiver's type is written down. The indexer
        has no types for Scala, so such a call is missing or a name guess. Three
        sources of a type, each its own strategy:
        - `x: Owner` or `x = new Owner(` in the method's text or the enclosing type's
          (parameters, typed vals, constructor parameters): scala_declared_receiver
        - `x` is a member of the enclosing types or their supertypes with a declared
          result type: scala_member_receiver
        - the receiver is a call resolved by one of these rules, and that method
          declares its result type (`x.f(a).g`): scala_call_chain
        The call is added when the type, or a supertype, has a method `name`."""
        N = self.nodes
        methods = {}                     # type node -> {name: method node}
        for nid, k in self.kind.items():
            if k == 'method' and N[nid][3].endswith(('.scala', '.java', '.kt')):
                p = self.parent.get(nid)
                if p is not None:
                    methods.setdefault(p, {}).setdefault(N[nid][1], nid)

        def lookup(t, name):
            got = methods.get(t, {}).get(name)
            if got is None:
                for sup in self.super_closure(t):
                    got = methods.get(sup, {}).get(name)
                    if got is not None:
                        break
            return got

        fields = {}                      # type node -> {name: field node}
        for nid, k in self.kind.items():
            if k == 'field' and N[nid][3].endswith('.scala') and nid in self.parent:
                fields.setdefault(self.parent[nid], {}).setdefault(N[nid][1], nid)
        val_cache = {}

        def val_type(t, name):
            """Type node of `val name: T` declared in `t` or a supertype (TestKit's
            `system: ActorSystem`, an actor's `context`), None when no type is written."""
            key = (t, name)
            if key not in val_cache:
                got = None
                for c in [t] + list(self.super_closure(t)):
                    f = fields.get(c, {}).get(name)
                    if f is None:
                        continue
                    fi2, at = self.files.get(N[f][3]), N[f][4] or 0
                    text = ' '.join(self.lines_of(N[f][3])[at - 1:at + 1]) if at else ''
                    d = re.search(r'(?<![\w.$])' + re.escape(name) + r'\s*:\s*([A-Z][\w.]*)',
                                  text)
                    if d is not None and fi2 is not None:
                        got = self.resolve_type_name(fi2, d.group(1), c)[0]
                    break
                val_cache[key] = got
            return val_cache[key]

        ret_cache = {}

        def result_type(m):
            """Type node of a method's declared result type, None for generics' outer
            types we do not have (Option[X], Seq[X]) and for types outside the project."""
            if m not in ret_cache:
                rt = (N[m][6].get('return_type') or '').strip()
                t = None
                if re.fullmatch(r'[A-Z][\w.]*', rt):
                    fi = self.files.get(N[m][3])
                    if fi is not None:
                        t = self.resolve_type_name(fi, rt, self.enclosing_type(m))[0]
                ret_cache[m] = t
            return ret_cache[m]

        def after_args(body, i):
            """Index after optional `[...]` and `(...)` groups starting at i, or -1 when
            a group does not close."""
            n = len(body)
            while i < n and body[i] in '[(':
                depth, j = 0, i
                while j < n:
                    c = body[j]
                    if c in '[(':
                        depth += 1
                    elif c in '])':
                        depth -= 1
                        if depth == 0:
                            break
                    j += 1
                if j >= n:
                    return -1
                i = j + 1
            return i

        re_use = re.compile(r'(?<![\w.$)\]}`])([a-z_][\w$]*)\s*\.\s*([A-Za-z_][\w$]*)')
        re_next = re.compile(r'\s*\.\s*([A-Za-z_][\w$]*)')
        re_obj = re.compile(r'(?<![\w.$)\]}`])(?:[a-z_]\w*\.)*([A-Z][\w$]*)\s*\.\s*([a-z_][\w$]*)'
                            r'(?=\s*[(\[{])')

        def member(enc, name):
            e, hops = enc, 0
            while e is not None and hops < 20:
                got = lookup(e, name)
                if got is not None:
                    return got
                e, hops = self.parent.get(e), hops + 1
            return None

        def rhs_type(recv, body, enc, fi, depth):
            """Type of `val recv = <expr>` when the expression is `new T(..)`, `T(..)`
            (a case class or an apply that is taken to give T), a typed name or a call
            of a method with a declared result type, each followed by a chain of such
            methods up to the end of the line. None for anything else."""
            v = re.search(r'\b(?:val|var)\s+' + re.escape(recv) + r'\s*=[ \t]*([^\n]*)', body)
            if v is None or depth > 2:
                return None
            rhs, t, pos = v.group(1), None, 0
            m1 = re.match(r'(?:new\s+)?([A-Z][\w.]*)\s*(?=[\[(])', rhs)
            m2 = re.match(r'([a-z_][\w$]*)', rhs)
            if m1 is not None:
                t = self.resolve_type_name(fi, m1.group(1), enc)[0]
                pos = after_args(rhs, m1.end())
            elif m2 is not None and m2.group(1) != recv:
                name, pos = m2.group(1), m2.end()
                if rhs[pos:pos + 1] in ('(', '['):
                    got = member(enc, name)
                    t = result_type(got) if got is not None else None
                    pos = after_args(rhs, pos)
                else:
                    d = re.search(r'(?<![\w.$])' + re.escape(name)
                                  + r'(?:\s*:\s*|\s*=\s*new\s+)([A-Z][\w.]*)', body)
                    if d is not None:
                        t = self.resolve_type_name(fi, d.group(1), enc)[0]
                    else:
                        t = rhs_type(name, body, enc, fi, depth + 1)
            while t is not None and pos >= 0:
                nx = re_next.match(rhs, pos)
                if nx is None:
                    break
                got = lookup(t, nx.group(1))
                t = result_type(got) if got is not None else None
                pos = after_args(rhs, nx.end())
            if t is None or pos < 0 or rhs[pos:].strip() not in ('', ';'):
                return None
            return t
        have = {(s, t) for s, t, _ in self.rel_rows['INVOKES']}
        st = self.stats
        obj_calls = {}
        for s, k in list(self.kind.items()):
            if k not in ('method', 'type') or not N[s][3].endswith('.scala'):
                continue
            fi = self.files.get(N[s][3])
            if fi is None:
                continue
            for base, body in self.scala_spans(s):
                if '.' not in body:
                    continue
                enc = self.enclosing_type(s)
                outer = None                 # text of the enclosing type, read when needed
                typed = {}                   # receiver name -> (type node | None, strategy)
                # `Chain.fromSeq(x)`: a method of the object Chain, or of a trait the
                # object extends (the indexer finds it only when the object declares it)
                for m in re_obj.finditer(body):
                    t = self.resolve_type_name(fi, m.group(1), enc)[0]
                    q = m.group(0)[:m.start(1) - m.start()]       # `scaladsl.` before it
                    if q:
                        # a package, relative to an import or to the file's own packages
                        q, t = q.replace(' ', '') + m.group(1), None
                        head = q.split('.')[0]
                        pk = (fi.package or '').split('.')
                        for full in ([fi.imports[head] + q[len(head):]] if head in fi.imports
                                     else []) + ['.'.join(pk[:i] + [q])
                                                 for i in range(len(pk), -1, -1)]:
                            t = self.type_by_fqn.get(full + '$') or self.type_by_fqn.get(full)
                            if t is not None:
                                break
                    if t is None:
                        continue
                    f = self.fqn.get(t, '')
                    obj = t if f.endswith('$') else self.type_by_fqn.get(f + '$')
                    callee = (lookup(obj, m.group(2)) if obj is not None else None) \
                        or (lookup(t, m.group(2)) if N[t][3].endswith('.java') else None)
                    ln = base + body[:m.start()].count('\n')
                    if callee is not None and callee != s and (s, callee) not in have:
                        obj_calls[(s, callee)] = p = dict(
                            line=ln, confidence=0.8, strategy='scala_object_member')
                        self.rel_rows['INVOKES'].append((s, callee, p))
                        have.add((s, callee))
                        st['scala_object_member_calls'] += 1
                    elif (s, callee) in obj_calls:        # every line it is called on
                        p = obj_calls[(s, callee)]
                        if ln not in p.setdefault('lines', [p['line']]):
                            p['lines'].append(ln)
                for m in re_use.finditer(body):
                    recv, name = m.group(1), m.group(2)
                    if recv in ('this', 'super'):
                        continue
                    if recv not in typed:
                        decl = r'(?<![\w.$])' + re.escape(recv) + \
                               r'(?:\s*:\s*|\s*=\s*new\s+)([A-Z][\w.]*)'
                        d = re.search(decl, body)
                        if d is None and enc is not None:
                            if outer is None:
                                outer = self.node_text(enc)
                            d = re.search(decl, outer)
                        if d is not None:
                            typed[recv] = (self.resolve_type_name(fi, d.group(1), enc)[0],
                                           'scala_declared_receiver')
                        else:
                            t = rhs_type(recv, body, enc, fi, 0)
                            if t is not None:
                                typed[recv] = (t, 'scala_inferred_receiver')
                        if recv not in typed:
                            t = None
                            local = re.search(r'\b(?:val|var|def|case)\s+' + re.escape(recv)
                                              + r'\b|(?<![\w.$])' + re.escape(recv)
                                              + r'\s*(?:=>|<-|@)', body)
                            if local is None:
                                e, hops = enc, 0
                                while t is None and e is not None and hops < 20:
                                    mem = lookup(e, recv)
                                    if mem is not None:
                                        t = result_type(mem)
                                        break
                                    t = val_type(e, recv)
                                    e, hops = self.parent.get(e), hops + 1
                            typed[recv] = (t, 'scala_member_receiver')
                    t, strategy = typed[recv]
                    pos = m.end()
                    while t is not None:
                        callee = lookup(t, name)
                        if callee is None:
                            break
                        if (s, callee) not in have:
                            self.add_rel('INVOKES', s, callee,
                                         line=base + body[:pos].count('\n'),
                                         confidence=0.7, strategy=strategy)
                            have.add((s, callee))
                            st[strategy + '_calls'] += 1
                        pos = after_args(body, pos)
                        nx = re_next.match(body, pos) if pos >= 0 else None
                        if nx is None:
                            break
                        t, name, pos, strategy = result_type(callee), nx.group(1), nx.end(), \
                            'scala_call_chain'

    def scala_unqualified_calls(self):
        """Scala `name(...)` without a receiver: a method of the enclosing types, their
        supertypes or companions, or one imported from an object (`import Obj.name`,
        `import Obj._`). Added when no call to a method of that name is there yet."""
        N = self.nodes
        methods = {}
        for nid, k in self.kind.items():
            if k == 'method':
                p = self.parent.get(nid)
                if p is not None:
                    methods.setdefault(p, {}).setdefault(N[nid][1], nid)
        vals = {}                        # type node -> names of its vals
        for nid, k in self.kind.items():
            if k == 'field' and nid in self.parent:
                vals.setdefault(self.parent[nid], set()).add(N[nid][1])
        named = {}                       # caller -> names it already calls
        guess = {}                       # (caller, callee) -> a guess by name alone
        for s, t, p in self.rel_rows['INVOKES']:
            if p.get('strategy') in ('suffix_match', 'unique_name'):
                # not a reason to skip the name: the guess may be another method, and
                # the merge drops a guess the compiler does not have (an inlined call)
                guess[(s, t)] = p
            else:
                named.setdefault(s, set()).add(N[t][1])
        re_call = re.compile(r'(?<![\w.$`])([a-z_][\w$]*)\s*[\[(]')
        skip = {'if', 'while', 'for', 'match', 'case', 'new', 'def', 'val', 'var', 'this',
                'super', 'catch', 'try', 'else', 'return', 'throw', 'with', 'yield', 'do'}

        def in_type(t, name):
            for c in (t, self.type_by_fqn.get(self.fqn.get(t, '') + '$'),
                      self.type_by_fqn.get(self.fqn.get(t, '$')[:-1])
                      if self.fqn.get(t, '').endswith('$') else None):
                if c is None:
                    continue
                got = methods.get(c, {}).get(name)
                if got is not None:
                    return got
                for sup in self.super_closure(c):
                    got = methods.get(sup, {}).get(name)
                    if got is not None:
                        return got
            return None

        re_bare = re.compile(r'(?<![\w.$`"])([a-z_][\w$]*)(?![\w$`"]|\s*[\[(=:])')
        added = bare = 0
        for s, k in list(self.kind.items()):
            if k not in ('method', 'type') or not N[s][3].endswith('.scala'):
                continue
            fi = self.files.get(N[s][3])
            if fi is None:
                continue
            for base, body in self.scala_spans(s):
                # skip the def's own name and parameter list
                head_end = body.find('=') if k == 'method' else 0
                seen = named.setdefault(s, set())
                for m in re_bare.finditer(body, max(head_end, 0)):
                    name = m.group(1)
                    if name in skip or name in seen:
                        continue
                    e, hops, callee = self.enclosing_type(s), 0, None
                    while callee is None and e is not None and hops < 20:
                        callee = in_type(e, name)
                        e, hops = self.parent.get(e), hops + 1
                    if callee is None or callee == s or \
                            (N[callee][6].get('param_count') or 0) != 0:
                        continue
                    seen.add(name)
                    e, hops, is_val = self.enclosing_type(s), 0, False
                    while not is_val and e is not None and hops < 20:
                        is_val = name in vals.get(e, ()) or any(
                            name in vals.get(sup, ()) for sup in self.super_closure(e))
                        e, hops = self.parent.get(e), hops + 1
                    if is_val:
                        continue             # the nearest member may be the val: a read
                    ls = body.rfind('\n', 0, m.start()) + 1
                    if body[ls:m.start()].lstrip().startswith('case ') and \
                            '=>' not in body[ls:m.start()]:
                        continue             # a name bound by a pattern
                    if re.search(r'\b(?:val|var|def|case)\s+' + re.escape(name) + r'\b|(?<![\w.$])'
                                 + re.escape(name) + r'\s*(?:=>|<-|@|:)', body[1:]):
                        continue             # a local name
                    if (s, callee) in guess:
                        guess[(s, callee)].update(confidence=0.6, strategy='scala_bare_member')
                    else:
                        self.add_rel('INVOKES', s, callee,
                                     line=base + body[:m.start()].count('\n'),
                                     confidence=0.6, strategy='scala_bare_member')
                    bare += 1
                for m in re_call.finditer(body, max(head_end, 0)):
                    name = m.group(1)
                    if name in skip or name in seen:
                        continue
                    seen.add(name)
                    if re.search(r'\b(?:def|val|var)\s+' + re.escape(name) + r'\b', body[1:]):
                        continue             # a local def or val
                    callee, e, hops = None, self.enclosing_type(s), 0
                    while callee is None and e is not None and hops < 20:
                        callee = in_type(e, name)
                        e, hops = self.parent.get(e), hops + 1
                    if callee is None and name in fi.imports:
                        o = fi.imports[name].rsplit('.', 1)[0]
                        for c in (self.type_by_fqn.get(o + '$'), self.type_by_fqn.get(o)):
                            if c is not None and callee is None:
                                callee = methods.get(c, {}).get(name)
                    if callee is None:
                        for w in fi.wild:
                            for c in (self.type_by_fqn.get(w + '$'), self.type_by_fqn.get(w)):
                                if c is not None and callee is None:
                                    callee = methods.get(c, {}).get(name)
                    if callee is None or callee == s:
                        continue
                    if (s, callee) in guess:
                        guess[(s, callee)].update(confidence=0.7, strategy='scala_unqualified')
                    else:
                        self.add_rel('INVOKES', s, callee,
                                     line=base + body[:m.start()].count('\n'),
                                     confidence=0.7, strategy='scala_unqualified')
                    added += 1
        self.stats['scala_unqualified_calls'] = added
        self.stats['scala_bare_member_calls'] = bare

    def scala_drop_superseded_guesses(self):
        """A Scala name guess (suffix_match, unique_name) from a method to `name` is
        dropped when a typed rule above resolved a call to `name` from the same method
        to another callee: the guess picked a method that only shares the name."""
        N = self.nodes
        typed = ('scala_declared_receiver', 'scala_member_receiver', 'scala_call_chain', 'scala_object_member',
                 'scala_unqualified', 'scala_bare_member')
        resolved = {}
        for s, t, p in self.rel_rows['INVOKES']:
            if p.get('strategy') in typed:
                resolved.setdefault((s, N[t][1]), set()).add(t)
        keep, dropped = [], 0
        for row in self.rel_rows['INVOKES']:
            s, t, p = row
            got = resolved.get((s, N[t][1])) if p.get('strategy') in ('suffix_match', 'unique_name') \
                else None
            if got is not None and t not in got:
                dropped += 1
            else:
                keep.append(row)
        self.rel_rows['INVOKES'] = keep
        self.stats['dropped_scala_guess_superseded'] = dropped

    def service_providers(self):
        """(:Type)-[:PROVIDED_BY {file}]->(:Type) from META-INF/services/<interface> files
        (java.util.ServiceLoader), in the repository and in the class directories and jars
        given for bytecode (annotation processors write them there at build time)."""
        import zipfile
        found = []                       # (interface fqn, provider fqn, where)
        def parse(service, text, where):
            for line in text.splitlines():
                impl = line.split('#', 1)[0].strip()
                if impl:
                    found.append((service, impl, where))
        for fi in self.files.values():
            if '/META-INF/services/' in '/' + fi.path:
                try:
                    with open(os.path.join(self.repo, fi.path), encoding='utf-8',
                              errors='replace') as f:
                        parse(os.path.basename(fi.path), f.read(), fi.path)
                except OSError:
                    pass
        for bp in self.bytecode_paths:
            if os.path.isdir(bp):
                d = os.path.join(bp, 'META-INF', 'services')
                if os.path.isdir(d):
                    for name in os.listdir(d):
                        with open(os.path.join(d, name), encoding='utf-8', errors='replace') as f:
                            parse(name, f.read(), os.path.relpath(os.path.join(d, name), self.repo))
            elif bp.endswith('.jar'):
                try:
                    with zipfile.ZipFile(bp) as z:
                        for n in z.namelist():
                            if n.startswith('META-INF/services/') and not n.endswith('/'):
                                parse(n.rsplit('/', 1)[1], z.read(n).decode('utf-8', 'replace'),
                                      os.path.basename(bp))
                except (OSError, zipfile.BadZipFile):
                    pass
        seen = set()
        for service, impl, where in found:
            a = self.type_by_fqn.get(service.replace('$', '.'))
            b = self.type_by_fqn.get(impl.replace('$', '.'))
            if a is None or b is None or (a, b) in seen:
                continue
            seen.add((a, b))
            self.add_rel('PROVIDED_BY', a, b, file=where)
        self.stats['service_providers'] = len(seen)
        self.stats['service_provider_lines'] = len(found)

    def copies_in_the_same_tree(self):
        """A declaration that exists in several source trees under one qualified name
        (guava and android/guava, a cross-built module's jvm and js directories, a
        sample copied per language): the parser resolves a name to any of the copies.
        An edge goes to the copy nearest to where it starts: the one that shares the
        longest leading path with the source."""
        N, st = self.nodes, self.stats
        groups = defaultdict(list)
        for nid, k in self.kind.items():
            f = self.fqn.get(nid)
            if f and N[nid][3]:
                groups[(k, f)].append(nid)
        copy = {}
        for ids in groups.values():
            if len({N[i][3] for i in ids}) > 1:
                for i in ids:
                    copy[i] = ids
        if not copy:
            return
        st['declarations_with_copies'] = len(copy)
        memo = {}

        def near(s_, t_):
            sp = N[s_][3] if s_ in N else None
            if not sp:
                return t_
            k = (os.path.dirname(sp), t_)
            if k not in memo:
                a = sp.split('/')

                def shared(i):
                    b = N[i][3].split('/')
                    n = 0
                    while n < min(len(a), len(b)) and a[n] == b[n]:
                        n += 1
                    return n
                best = max(copy[t_], key=lambda i: (shared(i), i == t_))
                memo[k] = best if shared(best) > shared(t_) else t_
            return memo[k]

        for typ, rows in self.rel_rows.items():
            if typ in ('DECLARES', 'CONTAINS', 'OVERRIDES', 'SIMILAR_TO',
                       'SEMANTICALLY_RELATED', 'CO_CHANGED'):
                continue
            out, seen, moved = [], set(), 0
            for s_, t_, p_ in rows:
                if t_ in copy:
                    b = near(s_, t_)
                    if b != t_:
                        moved += 1
                        if (s_, b) in seen:
                            continue
                        t_ = b
                    seen.add((s_, t_))
                out.append((s_, t_, p_))
            if moved:
                self.rel_rows[typ] = out
                st[f'copies_rebound_{typ}'] = moved

    def kotlin_property_twins(self):
        """Kotlin: the indexer gives a member property twice, as a Field of its class
        and as a file-level Variable (`pkg.name`), and points the reads and writes it
        resolved at the Variable. The class files name the Field. One node: edges
        move to the Field and the Variable goes. A file-level Variable inside a
        function body is a local and goes too; one inside a class body with no
        Field of its name becomes a member of that class."""
        N, st = self.nodes, self.stats
        by_file = defaultdict(lambda: ([], []))            # path -> (types, methods)
        for nid, k in self.kind.items():
            path = N[nid][3] or ''
            if path.endswith(('.kt', '.kts')) and k in ('type', 'method'):
                by_file[path][k == 'method'].append(nid)
        fields = defaultdict(dict)                          # type -> name -> field
        for nid, k in self.kind.items():
            if k == 'field' and nid in self.parent:
                fields[self.parent[nid]].setdefault(N[nid][1], nid)
        alias = {}

        def inner(ids, line):
            got = [i for i in ids if N[i][4] and N[i][5] and N[i][4] < line <= N[i][5]]
            return max(got, key=lambda i: N[i][4]) if got else None

        for nid, k in list(self.kind.items()):
            label, name, qn, path, sl, el, _ = N[nid]
            if k != 'field' or label != 'Variable' or nid in self.parent \
                    or not (path or '').endswith(('.kt', '.kts')) or not sl:
                continue
            types, methods = by_file[path]
            t = inner(types, sl)
            if t is None:
                continue                                    # a top-level property
            twin = fields[t].get(name)
            m = inner(methods, sl)
            if twin is not None and twin != nid:
                alias[nid] = twin
                st['kotlin_property_twins'] += 1
            elif m is not None and N[m][4] > N[t][4]:
                alias[nid] = None
                st['kotlin_locals_dropped'] += 1
            elif t in self.fqn:
                self.parent[nid] = t
                self.fqn[nid] = self.fqn[t] + '.' + name
                fields[t][name] = nid
                st['kotlin_properties_reparented'] += 1
        if not alias:
            return
        for typ, rows in self.rel_rows.items():
            out, seen = [], set()
            for s_, t_, p_ in rows:
                if s_ in alias or t_ in alias:
                    s_, t_ = alias.get(s_, s_), alias.get(t_, t_)
                    if s_ is None or t_ is None or s_ == t_ or (s_, t_) in seen:
                        continue
                    seen.add((s_, t_))
                out.append((s_, t_, p_))
            self.rel_rows[typ] = out
        for nid in alias:
            self.kind.pop(nid, None)
            self.fqn.pop(nid, None)

    def import_edges(self):
        n = 0
        for fi in self.files.values():
            if not fi.lang:
                continue
            seen = set()
            for local, fqn in fi.imports.items():
                t = self.type_by_fqn.get(fqn)
                if t is None and fi.lang == 'Scala':
                    t = self.type_by_fqn.get(fqn + '$')
                if t is not None and t not in seen:
                    seen.add(t)
                    self.add_rel('IMPORTS', fi.id, t)
                    n += 1
            for member, owner in fi.static_imports.items():
                t = self.type_by_fqn.get(owner)
                if t is not None and t not in seen:
                    seen.add(t)
                    self.add_rel('IMPORTS', fi.id, t)
                    n += 1
        self.stats['imports_from_source'] = n

    def depends_on(self):
        w = Counter()
        enc = self.enclosing_type
        for typ in ('EXTENDS', 'IMPLEMENTS', 'INVOKES', 'CREATES', 'USES', 'READS', 'WRITES',
                    'REFERENCES', 'THROWS', 'ANNOTATED_BY'):
            for s, t, _ in self.rel_rows[typ]:
                a, b = enc(s), enc(t)
                if a is None or b is None or a == b:
                    continue
                w[(a, b)] += 1
        for s, t, _ in self.rel_rows['IMPORTS']:
            fi = self.files_by_id.get(s)
            a = self.primary_type.get(fi.path) if fi else None
            if a is not None and a != t and (a, t) not in w:
                w[(a, t)] = 1
        for (a, b), c in w.items():
            self.add_rel('DEPENDS_ON', a, b, weight=c)

    # -------------------------------------------------------------- writing
    def write_nodes(self):
        N = self.nodes
        out = self.out

        def w(name, header):
            path = os.path.join(out, name)
            f = open(path, 'w', newline='', encoding='utf-8')
            wr = csv.writer(f)
            wr.writerow(header)
            return f, wr, path

        def clean(s, limit=0):
            if s is None:
                return ''
            s = RE_WS.sub(' ', str(s)).strip()
            return s[:limit] if limit else s

        # --- types
        f, wr, path = w('types.csv', [':ID', ':LABEL', 'name', 'fqn', 'path', 'startLine:int',
                                      'endLine:int', 'package', 'artifact', 'language',
                                      'isTest:boolean', 'doc', 'superTypes', 'compiled:boolean'])
        compiled = self.bytecode['compiled_types'] if self.bytecode else ()
        over = self.bytecode['overloads'] if self.bytecode else {}
        src_over = getattr(self, 'src_overloads', {})
        decl_info = getattr(self, 'decl_info', {})
        for nid, k in self.kind.items():
            if k != 'type':
                continue
            label, name, qn, fp, sl, el, p = N[nid]
            fi = self.files.get(fp)
            labels = [TYPE_LABELS[label]]
            if fi is not None and fi.lang:
                labels.append(fi.lang)
            if name.endswith('#object') or self.fqn[nid].endswith('$'):
                labels.append('Object')
            art = self.artifacts.get(fi.artifact, ('', ''))[0] if fi and fi.artifact is not None \
                else ''
            wr.writerow([nid, ';'.join(labels), name.replace('#object', ''), self.fqn[nid], fp,
                         sl, el, fi.package if fi else '', art, (fi.lang or '') if fi else '',
                         'true' if (p.get('is_test') or (fi and fi.is_test)) else 'false',
                         clean(p.get('docstring'), 400),
                         clean(', '.join(dict.fromkeys(p.get('base_classes') or [])), 400),
                         'true' if nid in compiled else ''])
        f.close()
        self.node_files.append(('Type', path))
        # --- methods
        f, wr, path = w('methods.csv', [':ID', ':LABEL', 'name', 'fqn', 'signature', 'returnType',
                                        'path', 'startLine:int', 'endLine:int', 'lines:int',
                                        'complexity:int', 'isTest:boolean', 'doc',
                                        'overloadCount:int', 'overloads', 'params',
                                        'arity:int', 'sig'])
        for nid, k in self.kind.items():
            if k != 'method':
                continue
            label, name, qn, fp, sl, el, p = N[nid]
            labels = []
            par = self.parent.get(nid)
            if par is not None and N[par][1].replace('#object', '') == name:
                labels.append('Constructor')
            if label == 'Function':
                labels.append('Function')
            types = self.param_types(nid)
            params = '(' + ', '.join(types) + ')' if types is not None else ''
            wr.writerow([nid, ';'.join(labels), name, self.fqn[nid], clean(p.get('signature'), 600),
                         clean(p.get('return_type'), 200), fp, sl, el, p.get('lines') or 0,
                         p.get('complexity') or 0,
                         'true' if p.get('is_test') else 'false', clean(p.get('docstring'), 400),
                         len(over[nid]) if nid in over else
                         (len(src_over[nid]) if nid in src_over else ''),
                         ' | '.join(over[nid])[:1500] if nid in over else
                         (' | '.join(src_over[nid])[:1500] if nid in src_over else ''),
                         params, len(types) if types is not None else '',
                         # one node: the fqn, with the parameters where the name has several
                         self.fqn[nid] + (params if nid in decl_info else '')])
        f.close()
        self.node_files.append(('Method', path))
        # --- fields
        f, wr, path = w('fields.csv', [':ID', ':LABEL', 'name', 'fqn', 'type', 'path',
                                       'startLine:int'])
        for nid, k in self.kind.items():
            if k != 'field':
                continue
            label, name, qn, fp, sl, el, p = N[nid]
            # the indexer names a field that shares its name with a method `x#field`
            wr.writerow([nid, 'Variable' if label == 'Variable' else '', name,
                         self.fqn[nid].removesuffix('#field'),
                         clean(p.get('return_type'), 200), fp, sl])
        f.close()
        self.node_files.append(('Field', path))
        # --- files (index + git-only paths are added by write_git)
        self.file_rows = {}
        for fi in self.files.values():
            art = self.artifacts.get(fi.artifact, ('', ''))[0] if fi.artifact is not None else ''
            self.file_rows[fi.path] = [fi.id, '', fi.path, os.path.basename(fi.path),
                                       fi.ext, fi.package, art, fi.lang or '',
                                       'true' if fi.is_test else 'false', 'true']
        # --- directories
        f, wr, path = w('directories.csv', [':ID', 'path', 'name'])
        dir_ids = {}
        for nid, (label, name, qn, fp, sl, el, p) in N.items():
            if label == 'Folder':
                wr.writerow([nid, fp, name])
                dir_ids[fp] = nid
        f.close()
        self.node_files.append(('Directory', path))
        for fi in self.files.values():
            d = os.path.dirname(fi.path)
            if d in dir_ids:
                self.add_rel('CONTAINS', dir_ids[d], fi.id)
        for d, nid in dir_ids.items():
            pd = os.path.dirname(d)
            if d and pd in dir_ids:
                self.add_rel('CONTAINS', dir_ids[pd], nid)
        # --- packages
        f, wr, path = w('packages.csv', [':ID', 'fqn', 'name'])
        pkgs = set()
        for fi in self.files.values():
            if fi.lang and fi.package:
                parts = fi.package.split('.')
                for i in range(1, len(parts) + 1):
                    pkgs.add('.'.join(parts[:i]))
        for pk in sorted(pkgs):
            wr.writerow(['pkg:' + pk, pk, pk.rsplit('.', 1)[-1]])
            if '.' in pk:
                self.add_rel('CONTAINS', 'pkg:' + pk.rsplit('.', 1)[0], 'pkg:' + pk)
        f.close()
        self.node_files.append(('Package', path))
        for nid, k in self.kind.items():
            if k == 'type' and nid not in self.parent:
                fi = self.files.get(N[nid][3])
                if fi is not None and fi.lang and fi.package:
                    self.add_rel('CONTAINS', 'pkg:' + fi.package, nid)
        # --- artifacts
        f, wr, path = w('artifacts.csv', [':ID', 'name', 'path', 'group'])
        for d, (name, group) in sorted(self.artifacts.items()):
            wr.writerow(['art:' + d, name, d, group])
            pd = os.path.dirname(d)
            while d:
                if pd in self.artifacts:
                    self.add_rel('CONTAINS', 'art:' + pd, 'art:' + d)
                    break
                if not pd:
                    break
                pd = os.path.dirname(pd)
        f.close()
        self.node_files.append(('Artifact', path))
        for fi in self.files.values():
            if fi.artifact is not None:
                self.add_rel('CONTAINS', 'art:' + fi.artifact, fi.id)
        for nid, k in self.kind.items():
            if k == 'type' and nid not in self.parent:
                fi = self.files.get(N[nid][3])
                if fi is not None and fi.artifact is not None:
                    self.add_rel('CONTAINS', 'art:' + fi.artifact, nid)
        # --- everything else the indexer knows (routes, doc sections, decorators ...)
        skip = set(TYPE_LABELS) | MEMBER_LABELS | {'File', 'Folder', 'Module', 'Project', 'Branch'}
        others = defaultdict(list)
        rust_files = self.rust is not None
        for nid, (label, name, qn, fp, sl, el, p) in N.items():
            if rust_files and fp.endswith('.rs'):
                continue        # the Rust nodes come from rust-analyzer (cg_rust)
            if label not in skip:
                others['Annotation' if label == 'Decorator' else label].append(
                    [nid, name, qn[self.plen:] if qn.startswith(self.project + '.') else qn,
                     fp, sl])
        for label, rows in others.items():
            f, wr, path = w(f'other_{label}.csv', [':ID', 'name', 'qualifiedName', 'path',
                                                   'startLine:int'])
            wr.writerows(rows)
            f.close()
            self.node_files.append((label, path))
        if self.bytecode:
            import cg_bytecode
            cg_bytecode.write_nodes(self, w)
        if self.rust is not None:
            import cg_rust
            cg_rust.write_nodes(self, w)
        self._stringify_ids()
        self.exported_ids = set(self.kind) | {fi.id for fi in self.files.values()} | \
            set(dir_ids.values()) | {r[0] for rows in others.values() for r in rows}

    def _stringify_ids(self):
        """relate import infers the id column type per file; make every id a string."""
        for tag, path in self.node_files:
            tmp = path + '.tmp'
            with open(path, newline='', encoding='utf-8') as fin, \
                    open(tmp, 'w', newline='', encoding='utf-8') as fout:
                rd, wr = csv.reader(fin), csv.writer(fout)
                wr.writerow(next(rd))
                for row in rd:
                    if row[0].isdigit():
                        row[0] = 'n' + row[0]
                    wr.writerow(row)
            os.replace(tmp, path)

    def git_log(self):
        """`git log` of HEAD in the format write_git parses. With a cache, only the commits
        that are new since the cached head are read: on neo4j the full log takes about
        13 s, the commits of a pull well under one."""
        args = list(GIT_LOG_ARGS)
        if self.max_commits or not self.git_cache:
            if self.max_commits:
                args.append(f'--max-count={self.max_commits}')
            return git(self.repo, *args)
        head = git(self.repo, 'rev-parse', 'HEAD').strip()
        old_head, cached = None, ''
        try:
            with open(self.git_cache, encoding='utf-8') as f:
                ver, _, old_head = f.readline().strip().partition(' ')
                if ver == GIT_LOG_VERSION:
                    cached = f.read()
                else:
                    old_head = None                 # other format: read from scratch
        except OSError:
            pass
        if old_head == head:
            self.stats['git_log_cached'] = 1
            return cached
        new = None
        if old_head:
            try:
                git(self.repo, 'merge-base', '--is-ancestor', old_head, head)
                new = git(self.repo, *args, f'{old_head}..{head}')
                self.stats['git_log_new_only'] = 1
            except subprocess.CalledProcessError:
                new = None                  # history rewritten or cached head gone
        raw = new + cached if new is not None else git(self.repo, *args)
        tmp = self.git_cache + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            f.write(f'{GIT_LOG_VERSION} {head}\n' + raw)
        os.replace(tmp, self.git_cache)
        return raw

    def current_paths(self, body, alias):
        """Paths a commit touched, each under the name the file has now. The log is read
        newest first: a rename old -> new makes older commits on `old` count for the file
        that `new` became; a file added at `p` ends the aliasing of `p` for older commits
        (whatever was at `p` before is another file)."""
        out, renames = [], []
        for line in body.split('\n'):
            f = line.split('\t')
            if len(f) < 2:
                continue
            st = f[0][:1]
            if st in 'RC' and len(f) == 3:
                p = f[2]
                if st == 'R':
                    renames.append((f[1], p))
            else:
                p = f[1]
            out.append(alias.get(p, p))
            if st == 'A':
                alias.pop(p, None)
        for old_p, new_p in renames:
            alias[old_p] = alias.get(new_p, new_p)
            self.stats['git_renames'] += 1
        return out

    def write_git(self):
        if not self.with_git:
            return
        t0 = time.time()
        try:
            raw = self.git_log()
        except FileNotFoundError:
            log('git history skipped: `git` is not on PATH')
            return
        except subprocess.CalledProcessError as e:
            err = e.stderr.decode('utf-8', 'replace') if isinstance(e.stderr, bytes) else (e.stderr or '')
            why = err.strip().splitlines()[-1:]
            log('git history skipped: ' + (why[0] if why else f'git log exited with {e.returncode}')
                + '. The graph has no commits, and staleness is not tracked.')
            return
        persons = {}
        pairs = Counter()
        touched = []
        fc = open(os.path.join(self.out, 'commits.csv'), 'w', newline='', encoding='utf-8')
        wc = csv.writer(fc)
        wc.writerow([':ID', 'sha', 'subject', 'authored_at:datetime', 'files_changed:int'])
        ncommits = 0
        alias = {}               # path in older commits -> the file's current path
        for rec in raw.split('\x1e')[1:]:
            head, _, body = rec.partition('\n')
            parts = head.split('\x1f')
            if len(parts) < 5:
                continue
            sha, an, ae, ad, subj = parts[0], parts[1], parts[2], parts[3], parts[4]
            paths = self.current_paths(body, alias)
            ae = ae or an or 'unknown'
            if ae not in persons:
                persons[ae] = an   # newest first: keeps the newest name
            wc.writerow(['commit:' + sha, sha, subj, ad, len(paths)])
            self.add_rel('AUTHORED', 'person:' + ae, 'commit:' + sha)
            ncommits += 1
            for p in paths:
                touched.append((sha, p))
            if 1 < len(paths) <= self.max_changeset:
                sp = sorted(set(paths))
                for i in range(len(sp)):
                    for j in range(i + 1, len(sp)):
                        pairs[(sp[i], sp[j])] += 1
        fc.close()
        self.node_files.append(('Commit', fc.name))
        with open(os.path.join(self.out, 'persons.csv'), 'w', newline='', encoding='utf-8') as f:
            wr = csv.writer(f)
            wr.writerow([':ID', 'email', 'name'])
            for e, n in persons.items():
                wr.writerow(['person:' + e, e, n])
            self.node_files.append(('Person', f.name))

        def fid(path):
            row = self.file_rows.get(path)
            if row is None:
                row = ['gitfile:' + path, '', path, os.path.basename(path),
                       os.path.splitext(path)[1].lower(), '', '', '', 'false', 'false']
                self.file_rows[path] = row
            return row[0]
        for sha, p in touched:
            self.add_rel('TOUCHED', 'commit:' + sha, fid(p))
        kept = 0
        for (a, b), c in pairs.items():
            if c >= self.min_cochange:
                self.add_rel('CO_CHANGED', fid(a), fid(b), count=c)
                kept += 1
        self.stats['commits'] = ncommits
        self.stats['co_changed_pairs'] = kept
        log(f'git: {ncommits} commits, {len(touched)} touches, {kept} co-change pairs '
            f'(of {len(pairs)}) in {time.time()-t0:.1f}s')

    def write_files_csv(self):
        path = os.path.join(self.out, 'files.csv')
        with open(path, 'w', newline='', encoding='utf-8') as f:
            wr = csv.writer(f)
            wr.writerow([':ID', ':LABEL', 'path', 'name', 'extension', 'package', 'artifact',
                         'language', 'isTest:boolean', 'present:boolean'])
            for row in self.file_rows.values():
                wr.writerow([('n%d' % row[0]) if isinstance(row[0], int) else row[0]] + row[1:])
        self.node_files.append(('File', path))

    def read_declarations(self):
        """The declarations behind each method node that has several. The indexer
        keeps one Method node per qualified name and records the declarations as
        `variants` (spans). self.decls: node -> [(signature text, parameter types,
        varargs, start line, end line, parameter types as shown)], only when every declaration could be read,
        all are in the node's file and no two take the same parameter types."""
        N, st = self.nodes, self.stats
        self.decls = {}
        self._texts = {}
        for nid, k in self.kind.items():
            if k != 'method':
                continue
            label, name, qn, fp, sl, el, p = N[nid]
            var = p.get('variants')
            ext = os.path.splitext(fp or '')[1]
            if not var or len(var) < 2 or ext not in ('.java', '.kt', '.scala'):
                continue
            src = self.lines_of(fp)
            got = []
            for v in var:
                a, b = v.get('start_line') or 0, v.get('end_line') or 0
                d = (java_decl_params if ext == '.java' else colon_decl_params)(
                    src, a, name, end=b) \
                    if (v.get('file_path') or fp) == fp and 0 < a <= b else None
                if d is None and ext == '.java' and (v.get('file_path') or fp) == fp \
                        and re.search(r'(?<![\w$.])' + re.escape(name) + r'\s*[,)]',
                                      _span(src, a, b)):
                    d = ('()', (), False)       # a record component: its accessor
                if d is not None:
                    got.append(d + (a, b))
            shown = [tuple(norm_type(t) for t in d[1]) for d in got]
            twice = {k for k, n in Counter(shown).items() if n > 1}
            if twice:    # IndexCommand.Create and ConstraintCommand.Create: keep the outer name
                shown = [tuple(norm_type(t, True) for t in d[1]) if k in twice else k
                         for d, k in zip(got, shown)]
            if len(got) == len(var) and len(set(shown)) == len(got):
                self.decls[nid] = sorted((d + (k,) for d, k in zip(got, shown)),
                                         key=lambda d: d[3])
            else:
                st['overload_declarations_unread'] += 1
        st['overloaded_methods'] = len(self.decls)

    def lines_of(self, path):
        texts = self.__dict__.setdefault("_texts", {})
        if path not in texts:
            try:
                with open(os.path.join(self.repo, path), encoding='utf-8',
                          errors='replace') as f:
                    texts[path] = f.read().split('\n')
            except OSError:
                texts[path] = []
        return texts[path]

    def param_types(self, nid):
        """Parameter types of a Java method node as norm_type writes them, None when
        they cannot be read (another language, a node that stands for several
        declarations)."""
        info = getattr(self, 'decl_info', {})
        if nid in info:
            return info[nid][0]
        N = self.nodes
        if not isinstance(nid, int) or nid not in N or not (N[nid][3] or '').endswith('.java') \
                or len(N[nid][6].get('variants') or ()) > 1:
            return None
        sig = N[nid][6].get('signature')
        if not sig or not sig.startswith('('):
            return None
        d = java_decl_params(['x' + sig], 1, 'x')
        return tuple(norm_type(t) for t in d[1]) if d else None

    def split_overloads(self):
        """One Method node per declaration. Everything before this works on the indexer's
        nodes, one per qualified name; here each Java method with several declarations
        (read_declarations) becomes one node per declaration, and its edges move to the
        declaration they belong to:

        - an edge out of it goes to the declaration whose lines hold the call, read or
          write;
        - a call into it goes to the declaration the compiler bound it to (the
          descriptor at that line, from the bytecode merge). A call the compiler does
          not have there (a file edited since the build, code without class files) goes
          to the declarations that take the number of arguments written at the call;
          when several do, each gets the edge, with `candidates` saying how many;
        - OVERRIDES pairs declarations with the same parameter types;
        - anything else (DECLARES, TESTS, REFERENCES) goes to every declaration.

        The declarations share `fqn`; `params` tells them apart."""
        N, st = self.nodes, self.stats
        if not self.decls:
            return
        t0 = time.time()
        bc = self.bytecode or {}
        decl_lines = bc.get('decl_lines', {})
        split, info, owner = {}, {}, {}
        nxt = max(N) + 1
        for old, ds in self.decls.items():
            label, name, qn, fp, sl, el, p = N[old]
            src = self.lines_of(fp)
            java = fp.endswith('.java')
            ids = []
            for sig, types, varargs, a, b, shown in ds:
                q = {k: v for k, v in p.items() if k != 'variants'}
                q['signature'] = sig
                q['lines'] = b - a + 1
                if a != sl:          # the indexer described one declaration only
                    q.pop('complexity', None)
                    q['docstring'] = doc_comment_above(src, a)
                if a != sl or not q.get('return_type'):
                    q['return_type'] = (java_decl_return if java else colon_decl_return)(
                        src, a, name, b)
                N[nxt] = [label, name, qn, fp, a, b, q]
                self.kind[nxt] = 'method'
                self.fqn[nxt] = self.fqn[old]
                if old in self.parent:
                    self.parent[nxt] = self.parent[old]
                plain = tuple(norm_type(t) for t in types)
                # as written, and as the compiler names the types (Kotlin Int is int)
                # parameters without a default value: what a call has to write
                inner = sig[1:_java_balanced(sig, 0) - 1] if sig.startswith('(') \
                    and _java_balanced(sig, 0) > 0 else ''
                req = sum(1 for y in _java_split_top(inner)
                          if y.strip() and not re.search(r'[^=!<>]=[^=>]', y))
                info[nxt] = (shown, varargs, a, b,
                             plain if java else tuple(jvm_type(t) for t in plain),
                             len(shown) if java else min(req, len(shown)))
                ids.append(nxt)
                nxt += 1
            split[old] = ids
            for m in (bc.get('overloads'), getattr(self, 'src_overloads', None)):
                if m and old in m:
                    for i in ids:
                        m[i] = m[old]
            del self.kind[old]
            self.fqn.pop(old, None)
            owner[old] = self.parent.pop(old, None)
        self.split_of = split
        self.decl_info = info

        def decl_at(old, line):
            for i in split[old]:
                if info[i][2] <= line <= info[i][3]:
                    return i
            return None

        def takes(i, n):
            types, varargs = info[i][0], info[i][1]
            return n == len(types) or (varargs and n >= len(types) - 1)

        memo = {}

        def by_desc(old, desc):
            """Declarations of `old` for a compiler signature `name(A, B[])`."""
            k = (old, desc)
            if k in memo:
                return memo[k]
            desc = desc[desc.index('('):]
            at = next((a for a in (decl_at(old, ln) for ln in
                                   decl_lines.get(old, {}).get(desc, ())) if a is not None), None)
            if at is not None:
                r = [at]
            else:
                inner = desc[1:-1]
                types = tuple(norm_type(x) for x in inner.split(', ')) if inner else ()
                cands = [i for i in split[old] if len(info[i][4]) == len(types)]
                if not cands and N[old][3].endswith('.scala'):
                    # Scala: `def f[T: ClassTag](a: A)` compiles to f(A, ClassTag); implicit
                    # parameter lists are not in the source parameter types either
                    cands = [i for i in split[old] if len(info[i][4]) < len(types)]
                # the one that agrees in most positions: a type alias or a type
                # variable reads differently in source than in the descriptor
                agree = {i: sum(x == y or bare_type(x) == bare_type(y)
                                for x, y in zip(info[i][4], types)) for i in cands}
                top = max(agree.values(), default=0)
                same = [i for i in cands if agree[i] == top]
                r = same if len(same) == 1 else cands or list(split[old])
            memo[k] = r
            return r

        def mentions(old, t):
            """Declarations of `old` whose text has the name of `t`: where an edge
            without a line most likely comes from."""
            if isinstance(t, int):
                name = N[t][1] if t in N else ''
            else:
                name = re.split(r'[.:$]', str(t))[-1]
            if not name or not re.fullmatch(r'[\w$]+', name):
                return list(split[old])
            src = self.lines_of(N[old][3])
            pat = re.compile(r'(?<![\w$])' + re.escape(name) + r'(?![\w$])')
            got = [i for i in split[old]
                   if pat.search('\n'.join(src[info[i][2] - 1:info[i][3]]))]
            return got or list(split[old])

        def mention_lines(old, t):
            """{declaration of `old`: first line of its body that calls by the name of `t`}"""
            name = N[t][1] if t in N else ''
            if not name or not re.fullmatch(r'[\w$]+', name):
                return {}
            src = self.lines_of(N[old][3])
            # a caller of the same name: only on a receiver, a bare call is to itself
            pat = re.compile((r'\.\s*' if N[old][1] == name else r'(?<![\w$])')
                             + re.escape(name) + r'\s*[(\[{]')
            got = {}
            for i in split[old]:
                # not the declaration's own head: `def name(` of an overload calling another
                for k in range(info[i][2] - 1, min(info[i][3], len(src))):
                    line = src[k]
                    if k == info[i][2] - 1:
                        line = line.split('=', 1)[1] if N[old][1] == name and '=' in line \
                            else (line if N[old][1] != name else '')
                    if pat.search(line):
                        got[i] = k + 1
                        break
            return got

        def sig_types(nid):
            if nid in info:
                return info[nid][4]
            pt = self.param_types(nid)
            if pt is None and nid in N and not (N[nid][3] or '').endswith('.java') \
                    and len(N[nid][6].get('variants') or ()) <= 1:
                # Kotlin, Scala: `(name: Type, other: Type)` as the indexer has it
                sg = N[nid][6].get('signature') or ''
                end = _java_balanced(sg, 0) if sg.startswith('(') else -1
                if end > 0 and '(' not in sg[end:]:
                    pt = tuple(norm_type(y.split(':', 1)[1].split('=')[0])
                               for y in _java_split_top(sg[1:end - 1]) if ':' in y)
            return pt

        def fits(a, b):
            return len(a) == len(b) and all(
                x == y or RE_TYPEVAR.fullmatch(x.rstrip('[]')) or RE_TYPEVAR.fullmatch(y.rstrip('[]'))
                for x, y in zip(a, b))

        def enc(s):
            return owner[s] if s in owner else self.enclosing_type(s)

        # the compiler puts a Scala closure's calls on the class, not on the method the
        # closure is written in (the merge confirms such an edge "in the type"): the
        # descriptors of every call from a type into an overloaded method
        from_type = defaultdict(set)
        for s, t, p in self.rel_rows['INVOKES']:
            if t in split and p.get('_site_descs') and isinstance(s, int):
                for ds in p['_site_descs'].values():
                    from_type[(enc(s), t)] |= ds

        for typ in list(self.rel_rows):
            rows, out = self.rel_rows[typ], []
            for s, t, p in rows:
                ss, ts = split.get(s), split.get(t)
                if ss is None and ts is None:
                    out.append((s, t, p))
                    continue
                at = p.pop('_at', None) or ()
                sd = p.pop('_site_descs', None) or {}
                in_type = None
                if typ == 'OVERRIDES':
                    pairs = []
                    for a in ss or [s]:
                        ta = sig_types(a)
                        for b in ts or [t]:
                            tb = sig_types(b)
                            if ta is None or tb is None or fits(ta, tb):
                                pairs.append((a, b))
                    if not pairs and p.get('origin') in ('both', 'bytecode'):
                        # the compiler has an override here: by parameter count
                        pairs = [(a, b) for a in ss or [s] for b in ts or [t]
                                 if len(sig_types(a) or ()) == len(sig_types(b) or ())]
                        st['split_overrides_by_count'] += 1
                    if not pairs:        # a name the two types share, not an override
                        st['split_overrides_dropped'] += 1
                    for a, b in pairs:
                        out.append((a, b, dict(p)))
                    continue
                had_lines = 'lines' in p
                lines = set(p.get('lines') or ()) | set(at)
                if p.get('line'):
                    lines.add(p['line'])
                argc_of = dict(zip(p.get('lines') or [p.get('line')], p.get('argcs') or ()))
                groups = defaultdict(set)        # (s', t') -> lines
                cands = 0
                if ts is not None and typ == 'INVOKES':
                    if not sd and p.get('origin') == 'both' and isinstance(s, int):
                        # confirmed in the type: the overloads the type calls
                        ds = from_type.get((enc(s), t))
                        if ds:       # one call, bound to one of them
                            sd = {ln: None for ln in lines} or {0: None}
                            in_type = [sorted({i for d in ds for i in by_desc(t, d)})]
                    if sd:
                        sites = sd
                    else:
                        cpath = N[s][3] if isinstance(s, int) and s in N else ''
                        csrc = self.lines_of(cpath) if cpath.endswith(('.java', '.kt')) else None
                        kt = cpath.endswith('.kt')
                        sites = {ln: None for ln in lines} or {0: None}
                    for ln, ds in sites.items():
                        # `picks`: per call on the line, the declarations it may bind to.
                        # Two calls on one line that each bind to one are not a doubt.
                        if ds is not None:
                            picks = [by_desc(t, d) for d in ds]
                            how = 'compiler'
                        elif in_type:
                            picks, how = in_type, 'compiler_in_type'
                        else:
                            ns = java_call_argcs(csrc, ln, N[t][1], lambdas=kt) \
                                if csrc and ln else ()
                            # Kotlin: default values, and a lambda after the parentheses
                            fit = (lambda i, n: info[i][5] <= n <= len(info[i][0])
                                   or (info[i][1] and n >= info[i][5] - 1)) if kt else takes
                            picks = [x for x in ([i for i in ts if fit(i, n)]
                                                 for n in sorted(ns)) if x]
                            if kt and len(ns) > 1:      # with or without the lambda: one call
                                picks = [sorted({i for x in picks for i in x})] if picks else []
                            how = 'arguments' if picks else 'unknown'
                            picks = picks or [list(ts)]
                        tt = sorted({i for x in picks for i in x})
                        st[f'split_call_sites_{how}'] += 1
                        if max(len(x) for x in picks) > 1:
                            st[f'split_call_sites_{how}_several'] += 1
                            cands = max(cands, max(len(x) for x in picks))
                        if ss is None:
                            froms = [s]
                        else:
                            a = decl_at(s, ln) if ln else None
                            froms = [a] if a is not None else list(ss)
                        for a in froms:
                            for b in tt:
                                groups[(a, b)].add(ln)
                else:
                    tts = ts or [t]
                    if ts and p.get('_odesc'):       # the overload an anonymous class overrides
                        tts = by_desc(t, p['_odesc']) or ts
                    placed = False
                    for ln in lines:
                        a = decl_at(s, ln) if ss is not None else s
                        if a is not None:
                            placed = True
                            for b in tts:
                                groups[(a, b)].add(ln)
                    if not placed:
                        for a in (mentions(s, t) if ss is not None else [s]):
                            for b in tts:
                                groups[(a, b)].update(lines)
                if ss is not None and typ == 'INVOKES' and not at and groups \
                        and p.get('origin') is None and isinstance(t, int):
                        # from source alone the indexer has one line per caller and
                        # callee: the other declarations of the caller that name the
                        # callee call it too
                    have_from = {a for a, _ in groups}
                    tos = {b for _, b in groups}
                    for a2, ln2 in mention_lines(s, t).items():
                        if a2 not in have_from:
                            st['split_calls_from_other_declarations'] += 1
                            for b in tos:
                                groups[(a2, b)].add(ln2)
                for (a, b), ls in groups.items():
                    q = dict(p)
                    ls = sorted(x for x in ls if x)
                    if ls:
                        q['line'] = ls[0]
                        if had_lines or len(ls) > 1:
                            q['lines'] = ls[:200]
                    if ts is not None:
                        q.pop('argcs', None)
                        q.pop('overloads', None)
                        if cands > 1 and typ == 'INVOKES':
                            q['candidates'] = cands
                    elif 'argcs' in q:
                        q['argcs'] = [argc_of.get(x, -1) for x in q.get('lines') or [q.get('line')]]
                    out.append((a, b, q))
            self.rel_rows[typ] = out
        self.source_this_calls(split, info, takes)
        st['split_methods'] = len(split)
        st['split_declarations'] = len(info)
        st['split_ms'] = int((time.time() - t0) * 1000)

    def source_this_calls(self, split, info, takes):
        """`this(...)` from one Java constructor to another, read from the source for
        the constructors the bytecode merge gave no such edge (no class file): an
        edge to each constructor that takes the number of arguments written."""
        N, st = self.nodes, self.stats
        rows = self.rel_rows['INVOKES']
        of = {i: old for old, ids in split.items() for i in ids}
        has = {s for s, t, p in rows if s in of and of.get(t) == of[s]}
        compiled = {s for s, t, p in rows if p.get('origin') in ('both', 'bytecode')}
        for old, ids in split.items():
            fp = N[ids[0]][3]
            par = self.parent.get(ids[0])
            if not fp.endswith('.java') or par is None \
                    or N[par][1] != N[ids[0]][1]:
                continue
            src = self.lines_of(fp)
            for i in ids:
                if i in has:
                    continue
                for ln in range(info[i][2], min(info[i][3], len(src)) + 1):
                    if not re.match(r'\s*(?:\{\s*)?this\s*\(', src[ln - 1]) and not re.search(
                            r'\)\s*\{\s*this\s*\(', src[ln - 1]):
                        continue
                    ns = java_call_argcs(src, ln, 'this')
                    tt = [j for j in ids if j != i and any(takes(j, n) for n in ns)]
                    for j in tt:
                        q = {'line': ln, 'confidence': 0.9, 'strategy': 'this_call'}
                        if i in compiled:     # in the class file, yet not this call
                            q['origin'] = 'source'
                        if len(tt) > 1:
                            q['candidates'] = len(tt)
                        rows.append((i, j, q))
                    st['split_this_calls_source'] += bool(tt)
                    break
        # one overload calling another (`def f(a) = f(a, default)`): caller and callee have
        # one name, and source parsing gives no edge for it. Read from the source where
        # the bytecode merge gave none.
        has = {s for s, t, p in rows if s in of and of.get(t) == of[s]}
        for old, ids in split.items():
            fp = N[ids[0]][3]
            par = self.parent.get(ids[0])
            if not fp.endswith(('.java', '.scala')) or (par is not None
                                                        and N[par][1] == N[ids[0]][1]):
                continue
            name = N[ids[0]][1]
            if not re.fullmatch(r'[\w$]+', name or ''):
                continue
            src = self.lines_of(fp)
            call = re.compile(r'(?<![\w$.])(?:this\s*\.\s*)?' + re.escape(name)
                              + r'\s*(?:\[[^\]()]*\])?\s*\(')
            for i in ids:
                if i in has:
                    continue
                scala = fp.endswith('.scala')
                for ln in range(info[i][2] + (0 if scala else 1),
                                min(info[i][3], len(src)) + 1):
                    # the declaration itself is not a call: `def f(a: A) = f(a, 1)`
                    first = re.sub(r'\bdef\s+' + re.escape(name) + r'(?![\w$])', 'def _',
                                   src[ln - 1])
                    if not call.search(first) or re.match(r'\s*(//|\*|/\*)', first):
                        continue
                    text = re.sub(r'\[[^\]()]*\](?=\s*\()', '',
                                  '\n'.join([first] + src[ln:ln + 60]), 1)
                    ns = java_call_argcs(text.split('\n'), 1, name)
                    tt = [j for j in ids if j != i and any(takes(j, n) for n in ns)]
                    if not tt and fp.endswith('.scala') and not any(takes(i, n) for n in ns):
                        tt = [j for j in ids if j != i]   # several parameter lists, defaults
                    for j in tt:
                        q = {'line': ln, 'confidence': 0.8, 'strategy': 'overload_call'}
                        if i in compiled:     # in the class file, yet not this call
                            q['origin'] = 'source'
                        if len(tt) > 1:
                            q['candidates'] = len(tt)
                        rows.append((i, j, q))
                    st['split_overload_calls_source'] += bool(tt)

    def source_overloads(self):
        """Java overloads from source, for the method nodes that still stand for several
        declarations (split_overloads has not taken them apart) and for the list of
        overloads on every node: Method.overloads/overloadCount, and INVOKES.overloads/
        argcs from the number of arguments at each call line, as the bytecode merge
        gives them for compiled code (it wins where it answered)."""
        N, st = self.nodes, self.stats
        t0 = time.time()
        lines_of = self.lines_of
        sigs = {nid: sorted({d[:3] for d in ds}, key=lambda d: (len(d[1]), d[0]))
                for nid, ds in self.decls.items()}
        if not sigs:
            return
        self.src_overloads = {nid: [d[0] for d in ds] for nid, ds in sigs.items()}
        st['source_overloaded_methods'] = len(sigs)
        for s, t, props in self.rel_rows['INVOKES']:
            ds = sigs.get(t)
            if not ds or props.get('overloads'):
                continue
            path = N[s][3] if s in N else None
            if not path or not path.endswith('.java'):
                continue
            src = lines_of(path)
            sites = props.get('lines') or ([props['line']] if props.get('line') else [])
            argcs, match = [], set()
            for ln in sites:
                ns = java_call_argcs(src, ln, N[t][1])
                argcs.append(min(ns) if len(ns) == 1 else -1)
                for n in ns:
                    for sig, params, varargs in ds:
                        if n == len(params) or (varargs and n >= len(params) - 1):
                            match.add(sig)
            if argcs:
                props['argcs'] = argcs
            if not match and argcs and all(n >= 0 for n in argcs):
                st['source_overload_nomatch_' + str(props.get('origin') or 'none')] += 1
            if match:
                props['overloads'] = ' | '.join(sorted(match))[:500]
                st['source_overload_calls'] += 1
        st['source_overloads_ms'] = int((time.time() - t0) * 1000)

    def write_rels(self):
        self.rel_files = []
        valid = self.exported_ids
        for typ, rows in self.rel_rows.items():
            keys = []
            for _, _, p in rows:
                for k in p:
                    if k not in keys:
                        keys.append(k)
            header = [':START_ID', ':END_ID']
            keys = [k for k in keys if not k.startswith('_')]
            for k in keys:
                sample = next((p[k] for _, _, p in rows if p.get(k) is not None), '')
                if isinstance(sample, list):
                    header.append(k + ':int[]')
                elif isinstance(sample, bool):
                    header.append(k + ':boolean')
                elif isinstance(sample, int):
                    header.append(k + ':int')
                elif isinstance(sample, float):
                    header.append(k + ':float')
                else:
                    header.append(k)
            safe = re.sub(r'\W', '_', typ)
            path = os.path.join(self.out, f'rel_{safe}.csv')
            n = 0
            with open(path, 'w', newline='', encoding='utf-8') as f:
                wr = csv.writer(f)
                wr.writerow(header)
                for s, t, p in rows:
                    if isinstance(s, int) and s not in valid:
                        continue
                    if isinstance(t, int) and t not in valid:
                        continue
                    row = ['n%d' % s if isinstance(s, int) else s,
                           'n%d' % t if isinstance(t, int) else t]
                    for k in keys:
                        v = p.get(k)
                        if v is None:
                            v = ''
                        elif isinstance(v, list):
                            v = ';'.join(str(x) for x in v)
                        elif isinstance(v, bool):
                            v = 'true' if v else 'false'
                        elif isinstance(v, str):
                            if not v.isprintable() or '  ' in v:  # any whitespace but ' '
                                v = RE_WS.sub(' ', v)
                        row.append(v)
                    wr.writerow(row)
                    n += 1
            self.stats['rel_' + typ] = n
            if n:
                self.rel_files.append((typ, path))

    debug = None

    def debug_drop(self, reason, s, t, p):
        if self.debug is not None:
            self.debug.append((reason, s, t, p.get('strategy'), p.get('callee')))

    def run(self):
        self.raw_rel_types = set()
        self.load()
        self.compute_fqns()
        self.scala_method_ends()
        t = time.time()
        self.map_edges()
        self.kotlin_property_twins()
        self.import_edges()
        self.scala_apply_calls()
        self.scala_declared_receiver_calls()
        self.scala_unqualified_calls()
        self.scala_drop_superseded_guesses()
        self.service_providers()
        self.read_declarations()
        self.copies_in_the_same_tree()
        if self.bytecode_paths:
            import cg_bytecode
            classes = cg_bytecode.read(self.bytecode_paths, self.bytecode_cache)
            cg_bytecode.merge(self, classes)
            import cg_wiring
            cg_wiring.wire(self, classes)
            self.bytecode_lookup = None
            # about 1 GB on neo4j that nothing after the merge reads. The merge's nested
            # functions keep it in reference cycles, and with the collector off (see
            # cmd_index) only emptying it frees it.
            classes.clear()
        self.source_overloads()
        self.split_overloads()
        if self.rust_scip:
            import cg_rust
            cg_rust.build(self, self.rust_scip, self.rust_edited, self.rust_ir)
        # the same edge the other way round, so one path pattern can follow a call into
        # whatever implements the called method: -[:INVOKES|OVERRIDDEN_BY]->+
        for sub, sup, _ in list(self.rel_rows['OVERRIDES']):
            self.add_rel('OVERRIDDEN_BY', sup, sub)
        self.depends_on()
        log(f'mapped edges in {time.time()-t:.1f}s')
        self.write_nodes()
        self.write_git()
        self.write_files_csv()
        self.write_rels()
        return self


JAVA_LANG = set('''Object String Integer Long Double Float Boolean Byte Short Character Math
System Thread Runnable Exception RuntimeException Error Throwable Class Enum Iterable Comparable
StringBuilder Number Void Override Deprecated SuppressWarnings FunctionalInterface AutoCloseable
IllegalArgumentException IllegalStateException NullPointerException UnsupportedOperationException
InterruptedException CloneNotSupportedException ArithmeticException IndexOutOfBoundsException
ClassCastException AssertionError StackOverflowError OutOfMemoryError Record Process
ThreadLocal CharSequence Cloneable SafeVarargs Module Package Runtime StackTraceElement
NumberFormatException ArrayIndexOutOfBoundsException ClassNotFoundException SecurityException
NoSuchFieldException NoSuchMethodException ReflectiveOperationException Appendable Readable
StringBuffer ClassLoader InheritableThreadLocal ThreadGroup Character Compiler'''.split())


def _java_balanced(text, i):
    """Index just past the parenthesis that closes the one at text[i], skipping string
    and char literals; -1 when it does not close."""
    depth, n, q = 0, len(text), None
    while i < n:
        c = text[i]
        if q:
            if c == '\\':
                i += 2
                continue
            if c == q:
                q = None
        elif c in '"\'':
            q = c
        elif c in '([{':
            depth += 1
        elif c in ')]}':
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return -1


RE_GENERIC_ARGS = re.compile(r'(?<=[\w>.])\s*<(?=[\w?])[\w\s,.?\[\]&]*>')


def _java_split_top(inner):
    """Top-level comma-separated parts of an argument or parameter list."""
    inner = RE_GENERIC_ARGS.sub('', inner)
    for _ in range(3):  # nested generics
        inner = RE_GENERIC_ARGS.sub('', inner)
    parts, depth, q, cur, i = [], 0, None, [], 0
    while i < len(inner):
        c = inner[i]
        if q:
            cur.append(c)
            if c == '\\' and i + 1 < len(inner):
                cur.append(inner[i + 1])
                i += 2
                continue
            if c == q:
                q = None
        elif c in '"\'':
            q = c
            cur.append(c)
        elif c in '([{':  # not < >: generic arguments are gone, and `->`, `a < b` remain
            depth += 1
            cur.append(c)
        elif c in ')]}':
            depth -= 1
            cur.append(c)
        elif c == ',' and depth == 0:
            parts.append(''.join(cur).strip())
            cur = []
        else:
            cur.append(c)
        i += 1
    last = ''.join(cur).strip()
    if parts or last:
        parts.append(last)
    return parts


RE_JAVA_COMMENT = re.compile(r'"(?:\\.|[^"\\\n])*"|//[^\n]*|/\*.*?\*/', re.S)


def _java_no_comments(text):
    return RE_JAVA_COMMENT.sub(lambda m: m.group(0) if m.group(0)[0] == '"' else ' ', text)


def _span(src, line, end=None):
    """Lines `line`..`end` of `src` without comments; 60 lines when no end is given."""
    return _java_no_comments('\n'.join(src[line - 1:max(end, line) if end else line + 60]))


def java_decl_params(src, line, name, before=r'(?<![\w$.])', end=None):
    """(signature text, parameter types, varargs) of the declaration of `name` that
    starts at 1-based `line` of `src` (a list of lines) and ends at `end`, or None."""
    if not line or line > len(src):
        return None
    text = _span(src, line, end)
    m = re.search(before + re.escape(name) + r'\s*\(', text)
    if not m:
        return None
    end = _java_balanced(text, m.end() - 1)
    if end < 0:
        return None
    inner = re.sub(r'@\w+(?:\([^)]*\))?\s*', '', text[m.end():end - 1])
    inner = re.sub(r'//[^\n]*|/\*.*?\*/', '', inner, flags=re.S)
    params = []
    for prm in _java_split_top(inner):
        prm = RE_WS.sub(' ', re.sub(r'\bfinal\s+', '', prm)).strip()
        if prm:
            params.append(prm)
    types = [prm.rsplit(' ', 1)[0] if ' ' in prm else prm for prm in params]
    varargs = bool(types) and types[-1].endswith('...')
    return '(' + ', '.join(params) + ')', tuple(types), varargs


def doc_comment_above(src, line):
    """Text of the /** ... */ comment that ends right above 1-based `line` (annotations
    may sit in between), '' when there is none."""
    i = line - 2
    while i >= 0 and (not src[i].strip() or src[i].lstrip().startswith('@')):
        i -= 1
    if i < 0 or not src[i].rstrip().endswith('*/'):
        return ''
    j = i
    while j >= 0 and '/**' not in src[j]:
        if '*/' in src[j] and j != i or i - j > 200:
            return ''
        j -= 1
    if j < 0:
        return ''
    body = '\n'.join(src[j:i + 1])
    body = body[body.index('/**') + 3:body.rindex('*/')]
    return ' '.join(x for x in (re.sub(r'^\s*\*+ ?', '', ln).strip()
                                for ln in body.split('\n')) if x)


RE_COLON_PARAM = re.compile(
    r'(?:(?:vararg|val|var|implicit|using|private|protected|override|final|noinline|'
    r'crossinline|inline)\s+)*`?[\w$]+`?\s*:\s*(.+)$', re.S)
JVM_TYPES = {'Int': 'int', 'Long': 'long', 'Boolean': 'boolean', 'Double': 'double',
             'Float': 'float', 'Short': 'short', 'Byte': 'byte', 'Char': 'char',
             'Any': 'Object', 'AnyRef': 'Object', 'Int?': 'Integer', 'Long?': 'Long',
             'Boolean?': 'Boolean', 'Double?': 'Double', 'Char?': 'Character',
             'IntArray': 'int[]', 'LongArray': 'long[]', 'ByteArray': 'byte[]',
             'CharArray': 'char[]', 'BooleanArray': 'boolean[]', 'DoubleArray': 'double[]'}


def jvm_type(t):
    """A Kotlin or Scala parameter type as the compiler names it in a descriptor, as
    far as the name alone says."""
    dims = ''
    while t.endswith('[]'):
        t, dims = t[:-2], dims + '[]'
    t = re.sub(r'\[.*\]$', '', t, flags=re.S)         # Scala type arguments: Seq[A]
    return JVM_TYPES.get(t, t.rstrip('?')) + dims


def _colon_decl(src, line, name, end=None):
    """The Kotlin or Scala declaration of `name` in lines `line`..`end`: (text, the
    inside of each parameter list, index after the last one), or None. Type parameters
    (`name[A](`) are stepped over; a Scala `def name: T` has no parameter list."""
    if not line or line > len(src):
        return None
    text = _span(src, line, end)
    n = len(text)

    def ws(i):
        while i < n and text[i].isspace():
            i += 1
        return i
    for m in re.finditer(r'(?<![\w$])`?' + re.escape(name) + r'`?(?![\w$])', text):
        i = ws(m.end())
        if text[i:i + 1] == '[':
            j = _java_balanced(text, i)
            if j < 0:
                continue
            i = ws(j)
        lists = []
        while text[i:i + 1] == '(':
            j = _java_balanced(text, i)
            if j < 0:
                return None
            lists.append(text[i + 1:j - 1])
            i = j
            k = ws(i)
            if text[k:k + 1] == '(':
                i = k
        if lists or (text[i:i + 1] in (':', '=', '{', '')
                     and re.search(r'\bdef\s+$', text[:m.start()])):
            return text, lists, i
    return None


def colon_decl_params(src, line, name, end=None):
    """java_decl_params for Kotlin and Scala, where a parameter is `name: Type`. All
    parameter lists of a Scala method count, as in the compiled method. None for
    what it does not read: a parameter without a type."""
    d = _colon_decl(src, line, name, end)
    if d is None:
        return None
    types, shown = [], []
    for inner in d[1]:
        inner = re.sub(r'@\w+(?:\([^)]*\))?\s*', '', inner)
        prms = [x for x in (RE_WS.sub(' ', x).strip() for x in _java_split_top(inner)) if x]
        shown.append('(' + ', '.join(prms) + ')')
        for prm in prms:
            pm = RE_COLON_PARAM.match(prm)
            if not pm:
                return None
            t = re.split(r'\s=(?!>)', pm.group(1))[0].strip()
            if prm.startswith('vararg ') or t.endswith('*'):
                t = t.rstrip('*').strip() + '...'
            types.append(t)
    return ''.join(shown) or '()', tuple(types), bool(types) and types[-1].endswith('...')


def colon_decl_return(src, line, name, end=None):
    """Return type a Kotlin or Scala declaration states (`): Type =`), '' when it
    leaves it to the compiler."""
    d = _colon_decl(src, line, name, end)
    if d is None or d[0][d[2]:d[2] + 1] != ':':
        return ''
    text, i, depth, out = d[0], d[2] + 1, 0, []
    while i < len(text):
        c = text[i]
        if c in '([':
            depth += 1
        elif c in ')]':
            depth -= 1
        elif depth == 0 and (c == '{' or (c == '=' and text[i + 1:i + 2] != '>')
                             or (c == '\n' and ''.join(out).strip())):
            break
        out.append(c)
        i += 1
    return re.split(r'\swhere\s', RE_WS.sub(' ', ''.join(out)).strip())[0]


RE_TYPEVAR = re.compile(r'[A-Z][A-Z0-9_]*')    # T, K2, KEY: a type variable by convention
JAVA_MODIFIERS = set('public protected private static final abstract synchronized native '
                     'default strictfp'.split())


def norm_type(t, outer=False):
    """A parameter type as written in source (`final java.util.Map<K, V>... xs`) or by
    the compiler (`Map.Entry[]`) in one comparable form: no generics, no package or
    outer type, varargs as an array."""
    t = RE_GENERIC_ARGS.sub('', t)
    for _ in range(3):
        t = RE_GENERIC_ARGS.sub('', t)
    t = RE_WS.sub('', t).replace('...', '[]')
    dims = ''
    while t.endswith('[]'):
        t, dims = t[:-2], dims + '[]'
    if not outer:
        # the package or outer type of the head only: ServiceKey[a.Command[A]] keeps its
        # brackets whole (Scala writes type arguments in [])
        m = re.search(r'[\[(=]', t)
        cut = m.start() if m else len(t)
        t = t[:cut].rsplit('.', 1)[-1] + t[cut:]
    return t + dims


def java_decl_return(src, line, name, end=None):
    """Return type of the declaration of `name` that starts at 1-based `line`; '' for a
    constructor or when it cannot be read."""
    if not line or line > len(src):
        return ''
    text = _span(src, line, end)
    m = re.search(r'(?<![\w$.])' + re.escape(name) + r'\s*[(,)]', text)
    if not m:
        return ''
    head, i, depth = text[:m.start()].rstrip(), 0, 0
    for i in range(len(head) - 1, -1, -1):
        c = head[i]
        if c == '>':
            depth += 1
        elif c == '<':
            depth -= 1
        elif depth == 0 and c.isspace():
            i += 1
            break
    else:
        i = 0
    t = RE_WS.sub(' ', head[i:]).strip()
    return '' if t in JAVA_MODIFIERS or not re.match(r'[\w$]', t) else t


def bare_type(t):
    """`Seq` for `immutable.Seq[(Class[_], AnyRef)]`, `Function0` for `=>Unit`: a source
    type as a compiler descriptor would name it, as far as the text tells."""
    t = t.strip()
    if t.startswith('=>'):
        return 'Function0'
    prev = None
    while prev != t:
        prev, t = t, re.sub(r'<[^<>]*>|\[[^\[\]]*\]', '', t)
    return t.rsplit('.', 1)[-1].strip()


def java_call_argcs(src, line, name, lambdas=False):
    """Argument counts of the calls to `name` that start on 1-based `line` of `src`.
    `lambdas` (Kotlin): `f(a) { ... }` passes one more than the parentheses hold."""
    if not line or line > len(src):
        return set()
    # Kotlin writes type arguments after the name: adapter<Foo>(x)
    pat = re.compile(r'(?<![\w$])' + re.escape(name)
                     + (r'\s*(?:<[^()=;{}]*>)?' if lambdas else '') + r'\s*\(')
    # a chained call is recorded at the line its statement starts on:
    #     reader
    #         .readValues(json);
    # so with no call on that line, the statement's following lines are read
    for k in range(line, min(line + 8, len(src) + 1)):
        if pat.search(src[k - 1]):
            line = k
            break
        if k > line and re.search(r'[;{}]\s*$', src[k - 2]):
            break
    first = src[line - 1]
    text = '\n'.join(src[line - 1:line + 60])
    out = set()
    for m in pat.finditer(first):
        end = _java_balanced(text, m.end() - 1)
        if end < 0:
            continue
        n = len(_java_split_top(text[m.end():end - 1]))
        out.add(n + 1 if lambdas and text[end:].lstrip(' ').startswith('{') else n)
    return out


def is_java_lang(name):
    return name in JAVA_LANG
