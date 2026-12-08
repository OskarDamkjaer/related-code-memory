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
import marshal
import os
import re
import subprocess
import sys
import time
import zipfile
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache

RE_HDR = re.compile(r'^(?:[a-z\- ]+ )?(class|interface|enum|@interface) (\S+?)'
                    r'(?= extends | implements |$)(.*)$')
RE_INVOKE = re.compile(r'^\s+(\d+): invoke(?:virtual|special|static|interface)\s+#\d+(?:,\s*\d+)?'
                       r'\s+// (?:Interface)?Method (\S+)')
RE_FIELD = re.compile(r'^\s+(\d+): (get|put)(?:field|static)\s+#\d+\s+// Field (\S+)')
RE_POOL = re.compile(r'= (?:Interface)?Methodref\s+\S+\s+// (\S+)')
RE_LINE = re.compile(r'^\s+line (\d+): (\d+)$')
RE_ENCL = re.compile(r'^EnclosingMethod: \S+\s+// (\S+)$')
RE_ANON = re.compile(r'\$\d')
RE_INLINED = re.compile(r'^\s+\d+\s+\d+\s+\d+\s+\$i\$f\$(\S+)\s')
PARSER_VERSION = 8

# annotations and constant call arguments (for dependency injection and reflection)
RE_INSN = re.compile(r'^\s+(\d+): ([a-z]\w*)(?:\s+(.*))?$')
RE_LOCAL = re.compile(r'^\s+(\d+)\s+(\d+)\s+(\d+)\s+\S+\s+L([^;<]+);$')
RE_ANNO_ENTRY = re.compile(r'^\d+: #\d+\(.*\)$')
RE_ANNO_PARAM = re.compile(r'^parameter (\d+):$')
RE_NAMELIKE = re.compile(r'^[\w$.\-/:]{1,200}$')
ANNO_SECTIONS = {'RuntimeVisibleAnnotations:': 0, 'RuntimeInvisibleAnnotations:': 0,
                 'RuntimeVisibleParameterAnnotations:': 1,
                 'RuntimeInvisibleParameterAnnotations:': 1}
ANNO_NOISE = ('kotlin.Metadata', 'scala.reflect.ScalaSignature', 'scala.reflect.ScalaLongSignature',
              'kotlin.jvm.internal.SourceDebugExtension', 'kotlin.coroutines.jvm.internal.DebugMetadata')
# calls that hand an object to a container: the argument's static type is kept
TYPED_ARG_CALLS = {'satisfyDependency', 'satisfyDependencies', 'toInstance', 'registerSingleton',
                   'bindInstance', 'registerInstance', 'registerComponent'}
PRIM_BOX = {'Void': 'void', 'Integer': 'int', 'Long': 'long', 'Boolean': 'boolean',
            'Byte': 'byte', 'Character': 'char', 'Short': 'short', 'Float': 'float',
            'Double': 'double'}


NOT_JVM_DIRS = {'js', 'native', 'js-native', 'scala-js', 'scala-native', 'jsMain', 'nativeMain',
                'wasmJsMain', 'appleMain', 'iosMain', 'linuxMain', 'macosMain', 'mingwMain'}

# members the Scala compiler writes for a case class: nothing in the source to point at
SCALA_GENERATED = re.compile(r'unapply(Seq)?$|_\d+$|copy(\$default\$\d+)?$|'
                             r'\$lessinit\$greater\$default\$\d+$|apply\$default\$\d+$|'
                             r'product(Prefix|Arity|Element|Iterator|ElementNames?)$|'
                             r'canEqual$|(equals|hashCode|toString|getClass)$')

def _stack_ops():
    """mnemonic -> (values popped, values pushed) for the instructions that need no
    special handling. Values, not words: a long is one value."""
    t = {}
    for op in ('aconst_null bipush sipush jsr').split():
        t[op] = (0, 1)
    for p in 'ilfda':
        for op in [p + 'load'] + [f'{p}load_{i}' for i in range(4)]:
            if p != 'a':                       # aload: see const_args
                t[op] = (0, 1)
        for op in [p + 'store'] + [f'{p}store_{i}' for i in range(4)]:
            t[op] = (1, 0)
    for op in ('iconst_m1 iconst_0 iconst_1 iconst_2 iconst_3 iconst_4 iconst_5 lconst_0 '
               'lconst_1 fconst_0 fconst_1 fconst_2 dconst_0 dconst_1').split():
        t[op] = (0, 1)
    for p in 'ilfdabcs':
        t[p + 'aload'] = (2, 1)
        t[p + 'astore'] = (3, 0)
    for p in 'ilfd':
        for op in ('add', 'sub', 'mul', 'div', 'rem'):
            t[p + op] = (2, 1)
        t[p + 'neg'] = (1, 1)
    for p in 'il':
        for op in ('and', 'or', 'xor', 'shl', 'shr', 'ushr'):
            t[p + op] = (2, 1)
    for op in 'lcmp fcmpl fcmpg dcmpl dcmpg'.split():
        t[op] = (2, 1)
    for a in 'ilfd':
        for b in 'ilfdbcs':
            t[f'{a}2{b}'] = (1, 1)
    for op in 'instanceof arraylength newarray'.split():
        t[op] = (1, 1)
    for op in ('ifeq ifne iflt ifge ifgt ifle ifnull ifnonnull tableswitch lookupswitch '
               'monitorenter monitorexit pop pop2 putstatic').split():
        t[op] = (1, 0)
    for op in ('if_icmpeq if_icmpne if_icmplt if_icmpge if_icmpgt if_icmple if_acmpeq '
               'if_acmpne putfield').split():
        t[op] = (2, 0)
    for op in 'nop iinc ret wide'.split():
        t[op] = (0, 0)
    del t['aastore']                   # handled where arrays are tracked
    return t


STACK_OPS = _stack_ops()
STACK_RESET = {'goto', 'goto_w', 'return', 'ireturn', 'lreturn', 'freturn', 'dreturn',
               'areturn', 'athrow', 'dup_x2', 'dup2', 'dup2_x1', 'dup2_x2'}


@lru_cache(maxsize=1 << 16)
def arg_count(desc):
    """(number of parameters, returns a value) of a method descriptor."""
    n, i = 0, 1
    while i < len(desc) and desc[i] != ')':
        while desc[i] == '[':
            i += 1
        i = desc.index(';', i) + 1 if desc[i] == 'L' else i + 1
        n += 1
    return n, not desc.endswith(')V')


def const_args(insns, ncalls, lvt=()):
    """Class literals and name-like string constants that reach a call as receiver or
    argument: [[index into the method's calls, position, kind, value]]. Position -1 is
    the receiver. Kind 'c' is a class literal, 's' a string, 'a' an array built in place
    (value: its class literals, None for other elements; what a varargs call passes).
    For the calls in TYPED_ARG_CALLS, which hand an object to a container, also kind 't':
    the static type of the argument where the code shows it (a `new`, a field, a call's
    return type, a cast, a local variable when the class file has their table).
    One linear pass with a stack of values; the stack is forgotten at jumps, so a
    constant chosen by a conditional is not seen."""
    out, stack, call_i = [], [], -1
    pop = lambda: stack.pop() if stack else None

    def static_type(a):
        if a[0] == 't':
            return a[1]
        for start, length, slot, t in lvt:
            if slot == a[1] and start <= a[2] < start + length:
                return t
        return None
    for pc, op, rest in insns:
        eff = STACK_OPS.get(op)
        if op[0] == 'a' and op.startswith('aload'):
            stack.append(('v', int(op[6:] if op[5:6] == '_' else rest or 0), pc) if lvt else None)
        elif eff is not None:
            for _ in range(eff[0]):
                pop()
            if eff[1]:
                stack.append(None)
        elif op.startswith('ldc'):
            v, _, c = (rest or '').partition('// ')
            if c.startswith('String '):
                c = c[7:]
                stack.append(('s', c) if RE_NAMELIKE.match(c) else None)
            elif c.startswith('class '):
                c = c[6:].strip('"')
                stack.append(('c', c.replace('/', '.')) if not c.startswith('[') else None)
            else:
                stack.append(None)
        elif op.startswith('invoke'):
            c = (rest or '').partition('// ')[2]
            dyn = op == 'invokedynamic'
            if not dyn:
                call_i += 1
            n, ret = arg_count(c[c.rfind(':(') + 1:])
            args = [pop() for _ in range(n)][::-1]
            if op not in ('invokestatic', 'invokedynamic'):
                args.insert(0, pop())
                first = -1
            else:
                first = 0
            if not dyn and call_i < ncalls:
                typed = None
                for k, a in enumerate(args):
                    if a is None:
                        continue
                    if a[0] in 'atv' and typed is None:
                        typed = c[:c.rfind(':(')].rpartition('.')[2].strip('"') in TYPED_ARG_CALLS
                    if a[0] == 'a':
                        lits = [e[1] if e is not None and e[0] == 'c' else None for e in a[1]]
                        if any(lits):
                            out.append([call_i, first + k, 'a', lits])
                        for e in a[1] if typed else ():
                            t = static_type(e) if e is not None and e[0] in 'tv' else None
                            if t:
                                out.append([call_i, first + k, 't', t])
                    elif a[0] in 'tv':
                        t = static_type(a) if typed and k + first >= 0 else None
                        if t:
                            out.append([call_i, first + k, 't', t])
                    else:
                        out.append([call_i, first + k, a[0], a[1]])
            if ret:
                stack.append(('t', c[c.rfind(')L') + 2:-1].replace('/', '.'))
                             if c.endswith(';') and ')L' in c else None)
        elif op == 'dup':
            stack.append(stack[-1] if stack else None)
        elif op == 'new' or op == 'checkcast':
            if op[0] == 'c':
                pop()
            c = (rest or '').partition('// class ')[2].strip('"')
            stack.append(('t', c.replace('/', '.')) if c and c[0] != '[' else None)
        elif op == 'getfield':
            pop()
            c = (rest or '').rpartition(':L')[2]
            stack.append(('t', c[:-1].replace('/', '.')) if c.endswith(';') and ':L' in rest
                         else None)
        elif op == 'anewarray':
            pop()
            stack.append(('a', []))
        elif op == 'aastore':
            v, _, arr = pop(), pop(), pop()
            if arr is not None and arr[0] == 'a':
                arr[1].append(v)
        elif op == 'getstatic':
            c = (rest or '').partition('// Field ')[2]
            if c.startswith('java/lang/') and c.endswith('.TYPE:Ljava/lang/Class;'):
                stack.append(('c', PRIM_BOX.get(c[10:c.index('.')], 'void')))
            elif c.endswith(';') and ':L' in c:
                stack.append(('t', c.rpartition(':L')[2][:-1].replace('/', '.')))
            else:
                stack.append(None)
        elif op == 'swap':
            if len(stack) > 1:
                stack[-1], stack[-2] = stack[-2], stack[-1]
            else:
                del stack[:]
        elif op == 'dup_x1':
            if len(stack) > 1:
                stack.insert(-2, stack[-1])
            else:
                del stack[:]
        elif op == 'multianewarray':
            for _ in range(int((rest or '1').split(',')[1].split()[0]) if ',' in (rest or '') else 1):
                pop()
            stack.append(None)
        elif op in STACK_RESET:
            del stack[:]
    return out

# compiler plumbing nobody asks about
NOISE = ('kotlin.jvm.internal.', 'scala.runtime.', 'kotlin.coroutines.jvm.internal.',
         'kotlin.coroutines.intrinsics.', 'java.lang.invoke.')
OBJECT_METHODS = {'toString', 'hashCode', 'equals', 'getClass', 'wait', 'notify', 'notifyAll',
                  'clone', 'finalize'}
NOISE_SUPERS = ('scala.Product', 'scala.Equals', 'scala.Serializable', 'kotlin.jvm.internal.',
                'kotlin.coroutines.jvm.internal.', 'scala.runtime.')
SCALA_OPS = {'$plus': '+', '$minus': '-', '$times': '*', '$div': '/', '$bang': '!',
             '$eq': '=', '$less': '<', '$greater': '>', '$colon': ':', '$amp': '&',
             '$bar': '|', '$percent': '%', '$up': '^', '$tilde': '~', '$qmark': '?',
             '$at': '@', '$hash': '#', '$bslash': '\\'}
RE_SCALA_OP = re.compile('|'.join(re.escape(k) for k in sorted(SCALA_OPS, key=len, reverse=True)))
RE_ANONFUN = re.compile(r'^\$anonfun\$(.+?)\$\d+(?:\$adapted)?$')
RE_SPECIALIZED = re.compile(r'\$mc[A-Z]+\$sp$')
RE_KT_LAMBDA = re.compile(r'^(.+?)\$lambda\$\d+.*$')


def lang_of(c):
    src = c.get('src') or ''
    return 'kotlin' if src.endswith('.kt') else 'scala' if src.endswith('.scala') else 'java'


def canon(n):
    """One key for a.Outer$Inner (bytecode), a.Outer.Inner and a.Outer$.Inner (graph)."""
    n = n.replace('$', '.')
    while '..' in n:
        n = n.replace('..', '.')
    n = n.strip('.').replace('.package.', '.')         # Scala package object members
    return n[:-8] if n.endswith('.package') else n     # and the package object itself


@lru_cache(maxsize=None)
def source_names(name):
    """Names a compiled method can have in source: default-argument stubs, trait
    forwarders, value-class mangling, encoded operators."""
    out = [name]
    n = name
    if '$$' in n:                                      # Scala private member: a$b$C$$name
        n = n.rsplit('$$', 1)[1] or n
        if n.startswith('inline$'):                    # Scala 3 accessor for an inline method
            n = n[7:] or n
    if '-' in n:                                       # Kotlin value classes: foo-WZ4Q5Ns
        n = n.split('-')[0]
    if '$' in n:
        n = re.sub(r'\$default(\$\d+)?$', '', n)       # Kotlin foo$default, Scala foo$default$2
        n = re.sub(r'\$(extension|suspendImpl|annotations)$', '', n)
        if n.endswith('$') and len(n) > 1:             # Scala trait forwarder foo$
            n = n[:-1]
        n = RE_SCALA_OP.sub(lambda m: SCALA_OPS[m.group(0)], n)
    if n != name and n:
        out.append(n)
    if '$' in n and not n.startswith('$') and n.split('$')[0] not in out:
        out.append(n.split('$')[0])                    # Kotlin internal: foo$module_name
    return out


SYNTHETIC = re.compile(r'^(copy|.+\$default\$\d+|unapply|unapplySeq|canEqual|productArity|'
                       r'productElement|productPrefix|productIterator|productElementName|'
                       r'productElementNames|component\d+|_\d+|\$init\$|invokeSuspend|'
                       r'\$values|values|valueOf|readResolve|writeReplace|andThen|compose|'
                       r'curried|tupled|\$deserializeLambda\$|hashCode|equals|toString|'
                       r'.+\$proxy\d+(\$\d+)?)$')        # Scala 3 inline proxies


@lru_cache(maxsize=None)
def accessor_of(name):
    """(property name candidates, 'READS' | 'WRITES') for an accessor-looking method."""
    if name.endswith('_$eq'):
        return [name[:-4]], 'WRITES'
    for pre, op in (('get', 'READS'), ('set', 'WRITES')):
        if name.startswith(pre) and len(name) > 3 and name[3].isupper():
            return [name[3].lower() + name[4:], name[3:]], op
    return [name], 'READS'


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


@lru_cache(maxsize=1 << 20)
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


RE_DESC_PARAM = re.compile(r'\[*(?:[BCDFIJSZ]|L[^;]+;)')


def erases_to(sub, sup):
    """Whether descriptor `sub` is `sup` with some Object parameters made specific."""
    a = RE_DESC_PARAM.findall(sub[1:sub.index(')')])
    b = RE_DESC_PARAM.findall(sup[1:sup.index(')')])
    return len(a) == len(b) and a != b and all(
        x == y or (y == 'Ljava/lang/Object;' and x[0] in 'L[') for x, y in zip(a, b))


@lru_cache(maxsize=1 << 20)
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
    insns, lvt = meth.pop('_insns', None), meth.pop('_lvt', ())
    hasconst, typed = meth.pop('_hasconst', False), meth.pop('_typed', False)
    if insns and (hasconst or typed):
        consts = const_args(insns, len(meth['calls']), lvt)
        if consts:
            meth['consts'] = consts
    if 'sig' in meth and not (meth['name'] == '<init>' or 'annos' in meth or 'pannos' in meth):
        del meth['sig']


def _anno(actx, text):
    """One annotation read: store [name, members as text] on its class, field or method."""
    per_param, tgt, name = actx[0], actx[1], actx[3]
    actx[2], actx[5] = 0, []
    if name in ANNO_NOISE:
        return
    a = [name, text[:400]]
    if '_field' in tgt:
        f = tgt['_cls'].setdefault('fannos', {}).setdefault(
            tgt['_field'], [tgt['desc'], tgt.get('sig', ''), []])
        if not f[1] and tgt.get('sig'):
            f[1] = tgt['sig']
        f[2].append(a)
    elif per_param:
        tgt.setdefault('pannos', {}).setdefault(actx[6], []).append(a)
    else:
        tgt.setdefault('annos', []).append(a)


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
        member = None      # what an annotation section belongs to: the class, a field, a method
        actx = None        # inside an annotation section: [per parameter, list or dict, state, text]
        for line in p.stdout:
            line = line.rstrip('\n')
            if actx is not None:
                s = line.strip()
                if actx[2] == 2:                       # members of name( ... )
                    if s == ')' and len(line) - len(s) == actx[4]:
                        _anno(actx, ' '.join(actx[5]))
                    elif len(actx[5]) < 20:
                        actx[5].append(s[:200])
                    continue
                if actx[2] == 1:                       # the line after "0: #12(...)": the name
                    if s.endswith('('):
                        actx[2:6] = [2, s[:-1], len(line) - len(s), []]
                    else:
                        actx[3] = s
                        _anno(actx, '')
                    continue
                if RE_ANNO_ENTRY.match(s):
                    actx[2] = 1
                    continue
                m = RE_ANNO_PARAM.match(s) if actx[0] else None
                if m:
                    actx[6] = int(m.group(1))
                    continue
                actx = None
            if cur is not None and line.endswith('Annotations:'):
                per_param = ANNO_SECTIONS.get(line.strip())
                if per_param is not None:
                    tgt = cur if line[0] != ' ' else member
                    if tgt is not None:
                        actx = [per_param, tgt, 0, '', 0, [], 0]
                    continue
            if line.startswith('  Compiled from "'):
                src = line.split('"')[1]
                continue
            if line and line[0] not in ' {}':
                if cur is not None and line.startswith('Signature: #'):
                    # generic supertypes, kept when one has a type argument (Provider<Foo>)
                    sig = line.partition('// ')[2]
                    if sig.startswith('<'):
                        depth = 0
                        for k, ch in enumerate(sig):
                            depth += (ch == '<') - (ch == '>')
                            if depth == 0:
                                sig = sig[k + 1:]
                                break
                    if '<' in sig:
                        cur['sig'] = sig
                    continue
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
                    member = None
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
                            '_lines': [], '_insns': []}
                    cur['methods'].setdefault(name, []).append(meth)
                    member = meth
                else:
                    fname = d.rstrip(';').split('=')[0].split()[-1]
                    cur['fields'].append(fname)
                    # kept only if an annotation follows: [descriptor, generic signature, annotations]
                    member = {'_field': fname, 'desc': desc, '_cls': cur}
                continue
            if line.startswith('    Signature: #') and member is not None:
                member['sig'] = line.partition('// ')[2]
                continue
            if line.startswith('    ConstantValue: ') and meth is None and cur['fields']:
                # a compile-time constant: javac copies its value into every reader, so
                # the class files have no read of it
                cur.setdefault('constants', []).append(cur['fields'][-1])
                continue
            if meth is not None:
                if line.startswith('    flags: '):
                    if not meth['flags']:
                        meth['flags'] = line[11:]
                    continue
                m = RE_INSN.match(line)
                if m:
                    op = m.group(2)
                    meth['_insns'].append((int(m.group(1)), op, m.group(3)))
                    if op[0] == 'l' and op.startswith('ldc'):
                        meth['_hasconst'] = True
                    elif op[0] == 'i' and op.startswith('invoke'):
                        m = RE_INVOKE.match(line)
                        if m:
                            ref = m.group(2)
                            meth['calls'].append((int(m.group(1)), ref))
                            if ref[:ref.find(':')].rpartition('.')[2] in TYPED_ARG_CALLS:
                                meth['_typed'] = True
                    elif op in ('getfield', 'putfield', 'getstatic', 'putstatic'):
                        m = RE_FIELD.match(line)
                        if m:
                            meth['fields'].append((int(m.group(1)), m.group(2), m.group(3)))
                    continue
                m = RE_LINE.match(line)
                if m:
                    meth['_lines'].append((int(m.group(2)), int(m.group(1))))
                    continue
                if meth.get('_typed') and line.endswith(';'):
                    m = RE_LOCAL.match(line)           # a row of the LocalVariableTable
                    if m:
                        meth.setdefault('_lvt', []).append(
                            (int(m.group(1)), int(m.group(2)), int(m.group(3)),
                             m.group(4).replace('/', '.')))
                        continue
                if '$i$f$' in line:
                    m = RE_INLINED.match(line)
                    if m:
                        meth.setdefault('inlined', []).append(m.group(1))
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


RE_CACHE_ENTRY = re.compile(r'[0-9a-f]{20}\.(?:json|marshal)')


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


def _share_strings(res):
    """One copy of each member reference, descriptor and flag string: on neo4j the
    2.6 million call references are 177,000 distinct strings (387 MB as copies)."""
    it = sys.intern
    for c in res.values():
        c['supers'] = [it(x) for x in c['supers']]
        if c.get('pool'):
            c['pool'] = [it(x) for x in c['pool']]
        for ms in c['methods'].values():
            for m in ms:
                m['desc'] = it(m['desc'])
                m['flags'] = it(m['flags'])
                for e in m.get('calls') or ():
                    e[0] = it(e[0])
                for e in m.get('fields') or ():
                    e[0] = it(e[0])
                    e[1] = it(e[1])
    return res


def read(paths, cache_dir=None, threads=int(os.environ.get('CODEGRAPH_JAVAP_THREADS', '2'))):
    """javap every jar / class directory; results are cached per input."""
    used = set()

    def one(path):
        key = hashlib.sha1(f'{PARSER_VERSION}|{sys.version_info[:2]}|{os.path.abspath(path)}|'
                           f'{_stamp(path)}'.encode()).hexdigest()[:20]
        cf = os.path.join(cache_dir, key + '.marshal') if cache_dir else None
        if cf:
            used.add(os.path.basename(cf))
        if cf and os.path.exists(cf):
            with open(cf, 'rb') as f:
                return _share_strings(marshal.loads(f.read()))   # load(f): 3x slower
        res = javap(path, _class_names(path))
        jar_mtime = None if os.path.isdir(path) else os.stat(path).st_mtime
        for n, c in res.items():
            c['from'] = os.path.basename(path.rstrip('/'))
            if jar_mtime is not None:
                c['mtime'] = jar_mtime
            else:
                try:
                    c['mtime'] = os.stat(os.path.join(
                        path, n.replace('.', os.sep) + '.class')).st_mtime
                except OSError:
                    c['mtime'] = None
        if cf:
            os.makedirs(cache_dir, exist_ok=True)
            with open(cf + '.tmp', 'wb') as f:
                marshal.dump(res, f)
            os.replace(cf + '.tmp', cf)
        return _share_strings(res)
    t = time.time()
    classes = {}
    with ThreadPoolExecutor(threads) as ex:
        for path, res in zip(paths, ex.map(one, paths)):
            for n, c in res.items():
                if n not in classes:
                    c['dir'] = os.path.abspath(path)   # which module: picks among same-FQN types
                    classes[n] = c
    log(f'{len(classes)} classes from {len(paths)} jars/directories in {time.time()-t:.0f}s')
    if cache_dir and os.path.isdir(cache_dir):
        # entries of jars and class directories that have since changed (or of an older
        # cache format) are never read again: drop them, or the cache grows every build
        for f in os.listdir(cache_dir):
            if RE_CACHE_ENTRY.fullmatch(f) and f not in used:
                try:
                    os.remove(os.path.join(cache_dir, f))
                except OSError:
                    pass
    return classes


def lib_types(paths, cache_dir=None):
    """{type: [kind, supertypes]} of library jars: headers only (plain javap, no
    bytecode), cached per jar. They never join the project's classes, so a library
    that bundles a copy of the project (commons-text bundles commons-lang) cannot
    shadow it, and calls into the library stay calls to external methods."""
    env = {k: v for k, v in os.environ.items() if k not in ('JAVA_TOOL_OPTIONS', '_JAVA_OPTIONS')}
    out, t = {}, time.time()
    for path in paths:
        if not path.endswith('.jar') or not os.path.isfile(path):
            continue
        key = hashlib.sha1(f'{PARSER_VERSION}|lib|{os.path.abspath(path)}|'
                           f'{_stamp(path)}'.encode()).hexdigest()[:20]
        cf = os.path.join(cache_dir, key + '.json') if cache_dir else None
        if cf and os.path.exists(cf):
            with open(cf) as f:
                res = json.load(f)
        else:
            res = {}
            try:
                names = [n for n in _class_names(path) if not RE_ANON.search(n)]
            except (OSError, zipfile.BadZipFile):
                names = []
            for i in range(0, len(names), 500):
                try:
                    o = subprocess.run(['javap', '-cp', path] + names[i:i + 500],
                                       capture_output=True, text=True, env=env,
                                       errors='replace').stdout
                except OSError:
                    return out
                for line in o.splitlines():
                    if not line or line[0] in ' }':
                        continue
                    m = RE_HDR.match(strip_generics(line.rstrip(' {')))
                    if m:
                        sups = []
                        for part in re.split(r' extends | implements ', m.group(3)):
                            sups += [x.strip() for x in part.split(',') if x.strip()]
                        res[m.group(2)] = [m.group(1), sups]
            if cf:
                os.makedirs(cache_dir, exist_ok=True)
                with open(cf + '.tmp', 'w') as f:
                    json.dump(res, f)
                os.replace(cf + '.tmp', cf)
        for n, v in res.items():
            out.setdefault(n, v)
    log(f'{len(out)} library types from {len(paths)} jars in {time.time()-t:.0f}s')
    return out


def jdk_supers(names, cache_dir=None):
    """{type: [kind, supertypes]} for JDK types and, transitively, their supertypes, so
    that "implements AutoCloseable" also finds what implements Closeable or Channel."""
    cf = os.path.join(cache_dir, 'jdk-supers.json') if cache_dir else None
    known = {}
    if cf and os.path.exists(cf):
        with open(cf) as f:
            known = json.load(f)
    env = {k: v for k, v in os.environ.items() if k not in ('JAVA_TOOL_OPTIONS', '_JAVA_OPTIONS')}
    todo = {n for n in names if n.startswith(('java.', 'javax.', 'jdk.')) and n not in known}
    asked = False
    while todo:
        asked = True
        batch = sorted(todo)
        for n in batch:
            known[n] = ['', []]
        for i in range(0, len(batch), 400):
            try:
                out = subprocess.run(['javap'] + batch[i:i + 400], capture_output=True,
                                     text=True, env=env, errors='replace').stdout
            except OSError:
                return known
            for line in out.splitlines():
                if not line or line[0] in ' }':
                    continue
                m = RE_HDR.match(strip_generics(line.rstrip(' {')))
                if m:
                    sups = []
                    for part in re.split(r' extends | implements ', m.group(3)):
                        sups += [x.strip() for x in part.split(',') if x.strip()]
                    known[m.group(2)] = [m.group(1), sups]
        todo = {s for n in batch for s in known[n][1]
                if s not in known and s != 'java.lang.Object'}
    if asked and cf:
        os.makedirs(cache_dir, exist_ok=True)
        with open(cf, 'w') as f:
            json.dump(known, f)
    return known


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


GROUPS = (('calls', ('INVOKES',)), ('reads', ('READS',)), ('writes', ('WRITES',)),
          ('supertypes', ('EXTENDS', 'IMPLEMENTS')))
SRC_LANG = {'.java': 'java', '.scala': 'scala', '.kt': 'kotlin'}


GUESS_STRATEGIES = {'suffix_match', 'unique_name', 'qualified_suffix', 'field_type_hint',
                    'same_module', 'ctor_of_new:suffix_match'}


def source_accuracy(idx, dropped, lang_of_node):
    """How the source graph compares with the compiler, per language, for edges between
    source nodes out of compiled code. found: share of the compiler's edges the source
    graph had. confirmed: share of the source graph's edges the compiler has (dropped
    name guesses and edges labelled 'source' count against it)."""
    cnt = defaultdict(lambda: [0, 0, 0])          # (lang, group) -> [both, bytecode, wrong]
    gof = {t: g for g, ts in GROUPS for t in ts}
    for typ, g in gof.items():
        for (s, t), p in idx[typ].items():
            if not (isinstance(s, int) and isinstance(t, int)):
                continue
            o = p.get('origin')
            k = {'both': 0, 'bytecode': 1, 'source': 2}.get(o)
            if k is not None:
                cnt[(lang_of_node(s), g)][k] += 1
    for s, t in dropped:
        if isinstance(s, int) and isinstance(t, int):
            cnt[(lang_of_node(s), 'calls')][2] += 1
    out = {}
    for (lang, g), (both, added, wrong) in sorted(cnt.items()):
        if lang and both + added and both + wrong:
            out.setdefault(lang, {})[g] = {'found': round(both / (both + added), 4),
                                           'confirmed': round(both / (both + wrong), 4),
                                           'compiler': both + added}
    return out


def merge(ex, classes):
    """Fold bytecode facts into the exporter's relationship rows (call before depends_on)."""
    N, kind, parent, fqn = ex.nodes, ex.kind, ex.parent, ex.fqn
    st = ex.stats
    t0 = time.time()
    def jvm_rank(nid):
        """Kotlin multiplatform declares the same name once per platform: class files
        come from the JVM source set, then from the shared ones."""
        path = '/' + (N[nid][3] or '')
        if '/jvm/' in path or '/jvmMain/' in path:
            return 0
        if re.search(r'/(js|native|posix|nix|darwin|windows|linux|apple|wasm\w*|ios)(Main)?/',
                     path):
            return 2
        return 1

    ordered = sorted(kind, key=lambda nid: (jvm_rank(nid), nid if isinstance(nid, int) else 0))
    cls_by, obj_by = {}, {}              # canonical name -> type node (class / Scala object)
    dups = defaultdict(list)             # (is object, canonical name) -> all type nodes
    for nid in ordered:
        if kind[nid] == 'type':
            o = fqn[nid].endswith('$')
            (obj_by if o else cls_by).setdefault(canon(fqn[nid]), nid)
            dups[(o, canon(fqn[nid]))].append(nid)
    dups = {k: v for k, v in dups.items() if len(v) > 1}
    repo_abs = os.path.abspath(ex.repo) + os.sep

    def by_module(cands, cdir, c=None):
        """Two types with one name (the same test class in two modules, a platform
        flavour of a library): take the one whose source path shares the most leading
        directories with the class file's output directory; for a class from a jar
        outside the repository, the one in the source tree that fits the jar best
        (`tree_fit`); then the shorter and smaller path, so the choice does not follow
        node ids."""
        rel = cdir[len(repo_abs):] if cdir and cdir.startswith(repo_abs) else ''
        rp = rel.split(os.sep)
        def score(nid):
            path = N[nid][3] or ''
            sp = path.split('/')
            k = 0
            while k < min(len(rp), len(sp)) and rp[k] == sp[k]:
                k += 1
            fit = 0 if rel else tree_fit.get((cdir, src_root(nid)), 0)
            # class files are JVM code: not the js or native flavour of a cross-built module
            other = any(x in NOT_JVM_DIRS for x in sp)
            return (-k, -fit, other, len(sp), path, nid if isinstance(nid, int) else 0)
        return min(cands, key=score)

    def src_root(nid):
        """`guava/src` for guava/src/com/google/common/base/Joiner.java."""
        path = N[nid][3] or ''
        fi = ex.files.get(path)
        d = os.path.dirname(path)
        pk = (getattr(fi, 'package', '') or '').replace('.', '/')
        return d[:-len(pk)].rstrip('/') if pk and d.endswith(pk) else d

    # A jar is built from one source tree. Where a class of a jar has several source
    # types of its name (guava and android/guava), each tree gets a score over all such
    # classes: member names the class file and the source type share, minus those only
    # the source has. Line numbers do not tell near-identical copies apart.
    members_of = defaultdict(set)
    for nid in ordered:
        if kind[nid] in ('method', 'field') and parent.get(nid) is not None:
            members_of[parent[nid]].add(N[nid][1])
    tree_fit = Counter()
    for n, c in classes.items():
        cdir = c.get('dir')
        if not dups or (cdir and cdir.startswith(repo_abs)) or '$' in n:
            continue
        cands = dups.get((False, canon(n)))
        if not cands:
            continue
        have = set(c['methods']) | {f if isinstance(f, str) else (f[0] if f else '')
                                    for f in c.get('fields') or ()}
        for nid in cands:
            own = members_of.get(nid, set()) - {N[nid][1]}
            tree_fit[(cdir, src_root(nid))] += len(own & have) - len(own - have)
    methods_of, fields_of = defaultdict(dict), defaultdict(dict)
    top_methods, top_fields = {}, {}     # package-level functions and properties, by fqn
    for nid in ordered:
        k = kind[nid]
        p = parent.get(nid)
        if k == 'method':
            if p is not None and kind.get(p) == 'type':
                methods_of[p].setdefault(N[nid][1], nid)
            else:
                top_methods.setdefault(fqn[nid], nid)
        elif k == 'field':
            if p is not None and kind.get(p) == 'type':
                fields_of[p].setdefault(N[nid][1], nid)
            else:
                top_fields.setdefault(fqn[nid], nid)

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
            base = RE_SPECIALIZED.sub('', s)                # Scala: Order$mcZ$sp is Order
            if base != s and base in classes:
                s = base
            if s not in fixed:
                fixed.append(s)
        c['supers'] = fixed

    def tnode(n):
        """Graph type of a compiled class. Scala: Foo$ is the object, Foo the class, and
        either stands in when the other does not exist in source. Kotlin: members of a
        companion or of an interface's DefaultImpls belong to the outer type when the
        indexer has no node for them."""
        c = canon(n)
        o = n.endswith('$')
        a, b = (obj_by, cls_by) if o else (cls_by, obj_by)
        t = a.get(c)
        if t is None:
            t = b.get(c)
            o = not o
        if t is not None and (o, c) in dups:
            t = by_module(dups[(o, c)], classes.get(n, {}).get('dir'), classes.get(n))
        if t is None and c.endswith(('.Companion', '.DefaultImpls')):
            t = cls_by.get(c.rsplit('.', 1)[0])
        return t

    # Class files older than the source file they were compiled from describe code that
    # is no longer there. Leave every class of such a file out, so the file falls back
    # to its source edges, and record it for `status` and the answers' notes.
    stale_files, stale_outer, newer_than_jar = set(), set(), set()
    repo_abs = os.path.abspath(ex.repo) + os.sep
    for n, c in classes.items():
        mt = c.get('mtime')
        t = None if mt is None or RE_ANON.search(n) or '$$anon' in n else tnode(n)
        path = N[t][3] if t is not None else None
        if not path:
            continue
        try:
            src_mt = os.stat(os.path.join(ex.repo, path)).st_mtime
        except OSError:
            continue
        if src_mt > mt + 1:
            d = c.get('dir') or ''
            if d.endswith('.jar') and not os.path.abspath(d).startswith(repo_abs):
                # a released jar from elsewhere: a checkout after the download makes
                # every source file newer. It is taken to match the source as given
                newer_than_jar.add(path)
                continue
            stale_files.add(path)
            stale_outer.add(n.split('$', 1)[0])
    if newer_than_jar:
        log(f'{len(newer_than_jar)} source file(s) are newer than a jar from outside the '
            'repository; such a jar is taken to match the checked-out source')
    if stale_outer:
        log(f'{len(stale_files)} source file(s) are newer than their class files; their '
            'compiled edges are left out (build, then refresh)')
    st['bytecode_stale_files'] = len(stale_files)
    ex.bytecode_stale_files = sorted(stale_files)

    def is_stale(n):
        return n.split('$', 1)[0] in stale_outer

    # A jar none of whose classes is a source type is a library: keep its types
    # and supertypes (as lib_types does) and leave its code out. Read as project
    # code, calls into it would count as compiler-generated and be dropped.
    lib_dirs = {c.get('dir') for c in classes.values()
                if (c.get('dir') or '').endswith('.jar')}
    lib_dirs -= {c.get('dir') for n, c in classes.items() if tnode(n) is not None}
    if lib_dirs:
        libs = getattr(ex, 'bytecode_libs', None)
        if libs is None:
            libs = ex.bytecode_libs = {}
        for n in [n for n, c in classes.items() if c.get('dir') in lib_dirs]:
            libs.setdefault(n, [classes[n]['kind'], list(classes[n]['supers'])])
            del classes[n]
        st['bytecode_library_jars'] = len(lib_dirs)
        log(f'{len(lib_dirs)} jar(s) without project classes read as libraries '
            '(types only)')

    node_of, facade = {}, {}
    for n, c in classes.items():
        if RE_ANON.search(n) or '$$anon' in n:
            continue
        t = tnode(n)
        if t is not None:
            node_of[n] = t
            if c['kind'] == 'interface' and N[t][0] == 'Class' and not n.endswith('$') \
                    and '$' not in n.rsplit('.', 1)[-1][-1:]:
                # the parser has no interface for Kotlin (`interface`, `fun interface`)
                N[t] = ('Interface',) + tuple(N[t][1:])
                st['bytecode_relabelled_interface'] += 1
        elif c['src'].endswith('.kt') and '$' not in n.rsplit('.', 1)[-1]:
            facade[n] = n.rsplit('.', 1)[0] if '.' in n else ''   # FooKt: top-level code
        elif n.endswith(('.package', '.package$')):
            facade[n] = n.rsplit('.', 1)[0]                       # Scala package object
    st['bytecode_classes'] = len(classes)
    st['bytecode_classes_matched_to_types'] = len(node_of)
    st['bytecode_kotlin_file_facades'] = len(facade)
    for n, c in classes.items():
        st[f'bytecode_{lang_of(c)}_classes'] += 1
        if n in node_of or n in facade:
            st[f'bytecode_{lang_of(c)}_classes_mapped'] += 1
        elif RE_ANON.search(n) or '$$anon' in n:
            st[f'bytecode_{lang_of(c)}_classes_anonymous'] += 1
    if not node_of:
        log('no compiled class matches a type in the graph; nothing merged')
        return

    # Properties the source graph has no node for (Kotlin `val x` in a class or
    # constructor, Scala vals and case class parameters): take them from the class file.
    supers = {n: [s for s in c['supers'] if s in classes] for n, c in classes.items()}

    def inherited_member(n, name):
        """Scala: does a supertype of compiled class `n` declare `name`? A class that
        mixes in a trait gets a field for each of the trait's vals; the val belongs to
        the trait."""
        seen, todo = {n}, list(supers[n])
        while todo:
            sc = todo.pop()
            if sc in seen:
                continue
            seen.add(sc)
            t_sc = node_of.get(sc)
            if name in classes[sc]['fields'] or (t_sc is not None and (
                    name in fields_of[t_sc] or name in methods_of[t_sc])):
                return True
            todo += supers[sc]
        return False

    props = {}                           # id -> (type node, name, jvm type, line)
    for n, c in classes.items():
        t = node_of.get(n)
        lang = lang_of(c)
        if t is None or lang == 'java' or is_stale(n):
            continue
        names = {}
        for f in c['fields']:
            if '$' not in f and f not in ('INSTANCE', 'Companion', 'MODULE'):
                names[f] = 0
        if lang == 'kotlin':
            for mname, ms in c['methods'].items():
                base = mname.split('-')[0].split('$')[0]
                if re.match(r'^get[A-Z]', base) and ms[0]['desc'].startswith('()'):
                    names.setdefault(base[3].lower() + base[4:], ms[0].get('line') or 0)
                elif re.match(r'^is[A-Z]', base) and ms[0]['desc'] == '()Z' \
                        and base not in methods_of[t]:
                    names.setdefault(base, ms[0].get('line') or 0)
        for name, line in names.items():
            if name in fields_of[t] or (lang == 'scala' and name in methods_of[t]):
                continue
            if lang == 'scala' and inherited_member(n, name):
                st['bytecode_scala_fields_of_supertype'] += 1
                continue
            if lang == 'scala' and (canon(n + '.' + name) in obj_by
                                    or canon(n + '.' + name) in cls_by):
                continue                # the module field of a nested object
            for mname in (name, 'get' + name[:1].upper() + name[1:]):
                for m in c['methods'].get(mname, ()):
                    line = line or m.get('line') or 0
            key = f'bf:{t}:{name}'
            props[key] = (t, name, line)
            fields_of[t][name] = key
            ex.add_rel('DECLARES', t, key)
    st['bytecode_properties_added'] = len(props)


    declaring_memo = {}

    def declaring(cls, name, desc):
        k = (cls, name, desc)
        if k not in declaring_memo:
            declaring_memo[k] = declaring_uncached(cls, name, desc)
        return declaring_memo[k]

    def declaring_uncached(cls, name, desc):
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

    lib_super_memo = {}

    def library_super(cls):
        """The nearest supertype of compiled class `cls` that is not in the class
        files given (a library type), None when there is only Object."""
        if cls not in lib_super_memo:
            got, seen, todo = None, set(), [cls]
            while todo and got is None:
                c = todo.pop(0)
                if c in seen or c not in classes:
                    continue
                seen.add(c)
                for s_ in classes[c]['supers']:
                    if s_ in classes:
                        todo.append(s_)
                    elif got is None and s_ not in ('java.lang.Object', 'java.lang.Record') \
                            and not s_.startswith('java.lang.Enum') \
                            and not s_.startswith(NOISE_SUPERS):
                        got = s_
            lib_super_memo[cls] = got
        return lib_super_memo[cls]

    field_memo = {}

    def declaring_field(cls, name):
        k = (cls, name)
        if k not in field_memo:
            field_memo[k] = declaring_field_uncached(cls, name)
        return field_memo[k]

    def declaring_field_uncached(cls, name):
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

    nested_memo, kind_of_nested = {}, {}

    def nested_type(cls, name):
        """The class or object `name` nested in compiled class `cls` or in a supertype:
        Scala reaches an implicit class (a conversion method) and a nested object (a
        module accessor) through a method of the outer instance with the same name."""
        k = (cls, name)
        if k not in nested_memo:
            r, seen, todo = None, set(), [cls]
            while todo and r is None:
                c = todo.pop(0)
                if c in seen:
                    continue
                seen.add(c)
                q = canon(c + '.' + name)
                for table, what in ((cls_by, 'class'), (obj_by, 'object')):
                    if r is None and table.get(q) is not None:
                        r = table[q]
                        kind_of_nested[r] = what
                todo += supers.get(c, ())
            nested_memo[k] = r
        return nested_memo[k]

    member_memo = {}

    def find_member(cls, name):
        """(source node, 'INVOKES' | 'READS' | 'WRITES') for method `name` of compiled
        class `cls`; (None, None) when the source has no such member."""
        k = (cls, name)
        r = member_memo.get(k)
        if r is None:
            r = member_memo[k] = find_member_uncached(cls, name)
        return r

    def find_member_uncached(cls, name):
        if cls in facade:
            pre = facade[cls] + '.' if facade[cls] else ''
            for cand in source_names(name):
                m = top_methods.get(pre + cand)
                if m is not None:
                    return m, 'INVOKES'
            for nm in source_names(name):
                props, op = accessor_of(nm)
                for cand in props:
                    f = top_fields.get(pre + cand)
                    if f is not None:
                        return f, op
            if cls not in node_of:          # a Scala package object is both
                return None, None
        t = node_of.get(cls)
        if t is None:
            return None, None
        # Scala: a class and its companion object share members as far as the JVM is
        # concerned (value class methods and static forwarders sit in the other one)
        c = canon(cls)
        for tt in (t, cls_by.get(c), obj_by.get(c)):
            if tt is None or (tt == t and tt is not t):
                continue
            for cand in source_names(name):
                m = methods_of[tt].get(cand)
                if m is not None:
                    return m, 'INVOKES'
            for nm in source_names(name):
                props, op = accessor_of(nm)
                for cand in props:
                    f = fields_of[tt].get(cand)
                    if f is not None:
                        return f, op
        return None, None

    def member_node(cls, name):
        """Source node for the code of method `name` of compiled class `cls` (the type
        for code without a source method: initializers, implicit members)."""
        t = node_of.get(cls)
        if name == '<init>' and t is not None:
            return methods_of[t].get(simple(cls).rstrip('$')) or t
        m, op = find_member(cls, name)
        # a lambda in the initializer of a top-level Kotlin property has no type to
        # belong to: it belongs to the property
        if t is None and m is None and cls in facade:
            m = top_fields.get((facade[cls] + '.' if facade[cls] else '') + name)
        return m if op == 'INVOKES' else (t if t is not None else m)

    def caller_node(cls, name, depth=0):
        """Where code of method `name` in class `cls` lives in the source graph. Lambdas
        belong to the method they are written in; anonymous and local classes to the
        method (or type) that encloses them."""
        if name.startswith('lambda$'):
            parts = name.split('$')
            name = {'new': '<init>', 'static': '<clinit>'}.get(parts[1], parts[1]) \
                if len(parts) > 1 else name
        elif name.startswith('$anonfun$'):                 # Scala lambda body
            m = RE_ANONFUN.match(name)
            if m:
                name = '<init>' if m.group(1) == 'new' else m.group(1)
        elif '$lambda$' in name:                           # Kotlin 2 lambda body
            name = RE_KT_LAMBDA.sub(r'\1', name)
        if cls in node_of or cls in facade:
            if name == '<clinit>' or name.startswith('access$'):
                return node_of.get(cls)
            return member_node(cls, name)
        if depth > 6:
            return None
        if '$$anon' in cls:                                # Scala: Foo$$anon$1, Foo$$anonfun$bar$1
            outer, _, rest = cls.partition('$$anon')
            m = re.match(r'^fun\$(.+?)\$\d+$', rest)
            # Scala 3 names every anonymous class Foo$$anon$N; the method it is written
            # in is in its EnclosingMethod attribute (below)
            if m or not classes.get(cls, {}).get('enclosing'):
                for o in (outer, outer + '$'):
                    if o in classes:
                        return caller_node(o, m.group(1) if m else '<clinit>', depth + 1)
        enc = classes[cls].get('enclosing') if cls in classes else None
        if enc:
            ec, _, em = enc.rpartition('.') if '.' in enc and enc not in classes else (enc, '', '')
            if enc.replace('/', '.') in classes:
                ec, em = enc.replace('/', '.'), ''
            ec = ec.replace('/', '.')
            if ec in classes:
                return caller_node(ec, em.replace('"', '') or '<clinit>', depth + 1)
        # no EnclosingMethod: Kotlin names lambda classes Outer$method$1
        parts = cls.split('$')
        for k in range(len(parts) - 1, 0, -1):
            outer = '$'.join(parts[:k])
            if outer in classes:
                nxt = parts[k]
                return caller_node(outer, '<clinit>' if nxt.isdigit() or not nxt else nxt,
                                   depth + 1)
        return None

    # index the rows the indexer produced
    idx = {}
    type_access = set()                  # (READS | WRITES, type, field) outside a source method
    for typ in ('INVOKES', 'CREATES', 'READS', 'WRITES', 'EXTENDS', 'IMPLEMENTS', 'OVERRIDES'):
        idx[typ] = {(s, t): p for s, t, p in ex.rel_rows[typ]}
    idx['USES'] = {(s, t): p for s, t, p in ex.rel_rows['USES']}
    compiled_nodes = {t for n, t in node_of.items() if not is_stale(n)}
    # source files with types but no class file at all (a module that was not built)
    have = {N[t][3] for t in node_of.values()}
    ex.bytecode_uncompiled_files = sorted({
        N[nid][3] for nid in kind if kind[nid] == 'type' and N[nid][3]
        and N[nid][3].endswith(('.java', '.kt', '.scala')) and N[nid][3] not in have})
    st['bytecode_uncompiled_files'] = len(ex.bytecode_uncompiled_files)
    ext_types, ext_methods = {}, {}
    anon_over = {}

    def forwarder(ref, name):
        return ref[1] == name + '$' or (ref[1] == name and ref[0].endswith('$DefaultImpls'))

    def unbuilt(n):
        """The source type of a class that has no class file here: a module that was not
        built, or whose classes are somewhere else. Without this, compiled code calling
        into it would point at an external twin of a type the graph has."""
        if n in classes or RE_ANON.search(n) or '$$anon' in n:
            return None
        r = unbuilt_memo.get(n, 0)
        if r == 0:
            r = unbuilt_memo[n] = tnode(n)
        return r
    unbuilt_memo = {}
    src_supers = {}

    def source_member(tt, name):
        """(node, 'INVOKES' | 'READS' | 'WRITES') for `name` in source type `tt` or the
        source types it extends; (None, None) when the source has no such member."""
        if not src_supers:
            src_supers[None] = ()
            for typ in ('EXTENDS', 'IMPLEMENTS'):
                for a, b in idx[typ]:
                    src_supers.setdefault(a, []).append(b)
        seen, todo = set(), [tt]
        while todo:
            x = todo.pop(0)
            if x in seen:
                continue
            seen.add(x)
            for cand in source_names(name):
                m = methods_of[x].get(cand) if x in methods_of else None
                if m is not None:
                    return m, 'INVOKES'
            for nm in source_names(name):
                props, op = accessor_of(nm)
                for cand in props:
                    f = fields_of[x].get(cand) if x in fields_of else None
                    if f is not None:
                        return f, op
            todo += src_supers.get(x, ())
        return None, None

    def ext_type(n):
        t = unbuilt(n)
        if t is not None:
            return t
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

    multi = getattr(ex, 'decls', None) or {}     # methods with several declarations

    def put(typ, s, t, line=0, desc=None, recv=None, loop=False):
        if s is None or t is None or (s == t and not loop):
            return
        p = idx[typ].get((s, t))
        if p is None:
            p = {'origin': 'bytecode'}
            if typ in ('INVOKES', 'CREATES'):
                p.update(line=line or None, confidence=1.0, strategy='bytecode')
            elif typ in ('USES', 'READS', 'WRITES') and line:
                p['line'] = line
            idx[typ][(s, t)] = p
            ex.rel_rows[typ].append((s, t, p))
            st[f'bytecode_added_{typ}'] += 1
        elif p.get('origin') is None:
            p['origin'] = 'both'
            st[f'bytecode_confirmed_{typ}'] += 1
        if line and typ in ('INVOKES', 'CREATES', 'USES', 'READS', 'WRITES'):
            p.setdefault('_lines', set()).add(line)
        if line and s in multi:
            # every line the compiler has for this edge, for Exporter.split_overloads:
            # which declaration of an overloaded caller the code is in
            p.setdefault('_at', set()).add(line)
        if desc is not None:
            p.setdefault('_descs', set()).add(desc)
            if t in multi:   # which declaration of the callee each call line binds to
                p.setdefault('_site_descs', {}).setdefault(line or 0, set()).add(desc)
        if recv is not None:
            p.setdefault('_recv', set()).add(recv.replace('$', '.'))

    out_calls = defaultdict(list)        # caller -> [(callee, props)] from the indexer
    if any(c['src'].endswith('.kt') for c in classes.values()):
        for (s0, t0_), p0 in idx['INVOKES'].items():
            if isinstance(t0_, int):
                out_calls[s0].append((t0_, p0))
    overloads = defaultdict(set)         # method node -> readable signatures
    decl_lines = defaultdict(dict)       # method node -> "(A, B)" -> first code lines
    for n, c in classes.items():
        if is_stale(n):
            continue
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
                        and not s.startswith('java.lang.Enum') \
                        and not s.startswith(NOISE_SUPERS):
                    put('IMPLEMENTS' if c['kind'] != 'interface' else 'EXTENDS', t, ext_type(s))
            # a Kotlin interface's default bodies are static copies in Foo$DefaultImpls
            # that take the receiver first: the same method, not another overload
            for name, ms in ({} if n.endswith('$DefaultImpls') else c['methods']).items():
                mn = methods_of[t].get(simple(n).rstrip('$')) if name == '<init>' \
                    else find_member(n, name)[0]
                if mn is not None and kind.get(mn) == 'method':
                    for m in ms:
                        if 'ACC_SYNTHETIC' not in m['flags'] and 'ACC_BRIDGE' not in m['flags']:
                            overloads[mn].add(readable(m['desc'], N[mn][1]))
        if multi and (t is not None or n in facade):
            # where the code of each compiled method starts, for split_overloads: the
            # declaration a descriptor belongs to. Also the compiler's own variants of a
            # declaration (Kotlin foo$default, a Scala trait's foo$): they have its lines.
            for name, ms in c['methods'].items():
                mn = methods_of[t].get(simple(n).rstrip('$')) if name == '<init>' \
                    and t is not None else find_member(n, name)[0]
                if mn in multi:
                    for m in ms:
                        if m.get('line') and 'ACC_BRIDGE' not in m['flags']:
                            decl_lines[mn].setdefault(readable(m['desc'], ''), set()).add(m['line'])
        lang = lang_of(c)
        anon = t is None and (RE_ANON.search(n) or '$$anon' in n)
        if t is not None or anon:
            # what each method overrides: the nearest supertype declaring the same
            # name and descriptor (bridge methods carry the erased descriptor)
            for name, ms in c['methods'].items():
                if name in ('<init>', '<clinit>') or not supers[n] or '$anonfun$' in name \
                        or name.startswith('lambda$'):
                    continue
                own = [m for m in ms if 'ACC_STATIC' not in m['flags']
                       and 'ACC_PRIVATE' not in m['flags']]
                if anon:
                    # not written there: a Scala class gets a forwarder to Trait.name$ for
                    # every method of a trait it mixes in, a Kotlin one to DefaultImpls
                    own = [m for m in own if 'ACC_BRIDGE' in m['flags'] or not (
                        len(m['calls']) == 1 and forwarder(split_ref(m['calls'][0][0], n), name))]
                    if all('ACC_BRIDGE' in m['flags'] for m in own):
                        continue
                descs = {m['desc'] for m in own}
                if not descs:
                    continue
                if anon:
                    # an anonymous class is no node: its code is in the member it is
                    # written in, and that member gets the edge
                    mine, op = caller_node(n, name), 'INVOKES'
                else:
                    mine, op = find_member(n, name)
                if op != 'INVOKES' or mine is None:
                    continue
                seen, todo = {n}, list(supers[n])
                while todo:
                    sc = todo.pop(0)
                    if sc in seen:
                        continue
                    seen.add(sc)
                    theirs_ms = [x for x in classes[sc]['methods'].get(name, ())
                                 if 'ACC_STATIC' not in x['flags']
                                 and 'ACC_PRIVATE' not in x['flags']]
                    hit = [x for x in theirs_ms if x['desc'] in descs]
                    if not hit and lang in ('scala', 'kotlin'):
                        # a trait that narrows a type parameter (`trait A extends
                        # Foldable[EitherK]`) has foldLeft(EitherK, ..) against
                        # foldLeft(Object, ..), and the bridge is in the classes that mix
                        # it in, not here
                        hit = [x for x in theirs_ms if any(erases_to(d, x['desc']) for d in descs)]
                        if len(hit) != 1:
                            hit = []
                        elif not anon:
                            st['bytecode_overrides_by_erasure'] += 1
                    if hit:
                        theirs, op2 = find_member(sc, name)
                        if op2 == 'INVOKES' and theirs is not None and theirs != mine:
                            if anon:
                                ln = min((m['line'] for m in own if m.get('line')
                                          and 'ACC_BRIDGE' not in m['flags']), default=0)
                                k = (mine, theirs)
                                q = anon_over.get(k)
                                if q is None:
                                    q = anon_over[k] = {'origin': 'bytecode', 'line': ln or None,
                                                        '_odesc': readable(hit[0]['desc'], name)}
                                    ex.rel_rows['OVERRIDES_IN_ANONYMOUS'].append((mine, theirs, q))
                                    st['bytecode_overrides_in_anonymous'] += 1
                                if ln:
                                    q.setdefault('_lines', set()).add(ln)
                                    # the lines of the override, its lambdas included: which
                                    # of the member's calls are made from it
                                    body = [m for m in own if 'ACC_BRIDGE' not in m['flags']] + [
                                        m for k2, ms2 in c['methods'].items() for m in ms2
                                        if k2.startswith((f'$anonfun${name}$', f'lambda${name}$'))]
                                    ls_ = [l for m in body for l in
                                           [m.get('line')] + [x[1] for x in m['calls']]
                                           + [x[2] for x in m['fields']] if l]
                                    q.setdefault('_ranges', {})[ln] = max(
                                        q.get('_ranges', {}).get(ln, 0), max(ls_))
                            else:
                                put('OVERRIDES', mine, theirs)
                        continue
                    todo += supers[sc]
        for name, ms in c['methods'].items():
            src = caller_node(n, name)
            if src is None:
                st[f'bytecode_{lang}_methods_without_source_node'] += len(ms)
                continue
            for m in ms:
                if 'ACC_BRIDGE' in m['flags']:
                    continue
                for inl in m.get('inlined', ()):                  # Kotlin inline fun bodies
                    for t2, p2 in out_calls.get(src, ()):
                        if p2.get('origin') is None and N[t2][1] == inl:
                            p2['origin'] = 'both'
                            p2['inlined'] = True
                            st['bytecode_confirmed_INVOKES_inlined'] += 1
                for ref, line in m['calls']:
                    rc, rn, rd = split_ref(ref, n)
                    if rn.startswith(('lambda$', 'access$', '$anonfun$')) or '$lambda$' in rn:
                        continue
                    if rn == name + '$' or (rn == name and rc != n and rc.endswith(
                            ('$', '$DefaultImpls')) and rc.rstrip('$').startswith(n)):
                        continue        # forwarders the compiler wrote: trait mixin, static
                    if rc not in classes:                         # library / JDK
                        if rc.startswith(NOISE):
                            continue
                        tt = unbuilt(rc)
                        if tt is not None:        # a repository type without class files
                            st['bytecode_calls_into_unbuilt_types'] += 1
                            if rn == '<init>':
                                if not (name == '<init>' and rc in c['supers']):
                                    put('CREATES', src, tt, line)
                                    ctor = methods_of[tt].get(simple(rc).rstrip('$')) \
                                        if tt in methods_of else None
                                    if ctor is not None:
                                        put('INVOKES', src, ctor, line,
                                            readable(rd, simple(rc)))
                                continue
                            callee, op = source_member(tt, rn)
                            if op == 'INVOKES':
                                put('INVOKES', src, callee, line, readable(rd, rn), rc)
                            elif op is not None:
                                if kind.get(src) == 'method':
                                    put(op, src, callee, line)
                                else:
                                    type_access.add((op, src, callee))
                            elif rn == 'apply' and rc.endswith('$'):
                                # the apply the compiler writes for a case class
                                put('CREATES', src, tt, line)
                                st['bytecode_calls_into_unbuilt_types_case_apply'] += 1
                            elif SCALA_GENERATED.match(rn):
                                st['bytecode_calls_into_unbuilt_types_generated_member'] += 1
                            else:
                                st['bytecode_calls_into_unbuilt_types_no_member'] += 1
                            continue
                        if rn == '<init>':
                            if rc != 'java.lang.Object':
                                put('CREATES', src, ext_type(rc), line)
                        else:
                            put('INVOKES', src, ext_method(rc, rn), line, readable(rd, rn), rc)
                        continue
                    if rn == '<init>':
                        if name == '<init>' and rc == n:
                            # this(...): one constructor delegating to another, a
                            # self-call until split_overloads gives each its node
                            ctor = methods_of[node_of[n]].get(simple(n).rstrip('$')) \
                                if n in node_of else None
                            if ctor is not None and ctor == src:
                                put('INVOKES', src, ctor, line, readable(rd, simple(n)),
                                    loop=True)
                            continue
                        if name == '<init>' and rc in c['supers']:
                            continue                              # super(...)
                        tt = node_of.get(rc)
                        if tt is not None:
                            put('CREATES', src, tt, line)
                            ctor = methods_of[tt].get(simple(rc).rstrip('$'))
                            if ctor is not None:
                                put('INVOKES', src, ctor, line, readable(rd, simple(rc)))
                        elif RE_ANON.search(rc):
                            # new Runnable() {...}: creates whatever the anonymous class is
                            # and calls the superclass constructor (from its own
                            # <init>, written here as `new Printer(...) {`)
                            for s in classes[rc]['supers']:
                                if s in node_of:
                                    put('CREATES', src, node_of[s], line)
                                    if src is not None and src != node_of[s]:
                                        # an anonymous subclass is no node: `hierarchy`
                                        # lists these places instead
                                        idx['CREATES'][(src, node_of[s])]['strategy'] = 'anonymous'
                                    ctor = methods_of[node_of[s]].get(simple(s).rstrip('$'))
                                    if ctor is not None:
                                        put('INVOKES', src, ctor, line, readable(rd, simple(s)))
                        continue
                    d = declaring(rc, rn, rd)
                    if d is None:
                        # declared by a library supertype of a repo class
                        # (`owners.save(x)` on a Spring Data repository): a call to
                        # that library method, with the repository type as receiver
                        lib = library_super(rc)
                        if lib is not None and rn not in OBJECT_METHODS \
                                and not SYNTHETIC.match(rn):
                            put('INVOKES', src, ext_method(lib, rn), line, readable(rd, rn), rc)
                            st['bytecode_calls_to_inherited_library_methods'] += 1
                        continue
                    st[f'bytecode_{lang}_calls'] += 1
                    callee, op = find_member(d, rn)
                    if op is None:                                # mixin forwarder: look up
                        seen, todo = {d}, list(supers.get(d, ()))
                        while todo and op is None:
                            sc = todo.pop(0)
                            if sc not in seen:
                                seen.add(sc)
                                callee, op = find_member(sc, rn)
                                todo += supers.get(sc, ())
                    if op == 'INVOKES':
                        # one overload delegating to another, or recursion: a call
                        # the single Method node would otherwise hide
                        put('INVOKES', src, callee, line, readable(rd, rn), rc,
                            loop=True)    # recursion too; `name` may be a lambda's
                    elif op is not None:                          # property accessor
                        if kind.get(src) in ('method', 'field') or lang == 'kotlin':
                            # a Kotlin initializer (of a top-level property, or in a
                            # class body) reads through accessors like any method
                            put(op, src, callee, line)
                        else:                     # class-body code and its closures
                            type_access.add((op, src, callee))
                    elif rn == 'apply' and d.endswith('$') and cls_by.get(canon(d)) is not None:
                        put('CREATES', src, cls_by[canon(d)], line)   # Scala case class Foo(...)
                    elif nested_type(d, rn) is not None:
                        nt = nested_type(d, rn)
                        if kind_of_nested[nt] == 'class':
                            put('CREATES', src, nt, line)         # implicit class
                        else:                                     # accessor of a nested object
                            st[f'bytecode_{lang}_calls_compiler_generated'] += 1
                            continue
                    elif SYNTHETIC.match(rn) or d not in node_of and d not in facade:
                        st[f'bytecode_{lang}_calls_compiler_generated'] += 1
                        continue
                    else:
                        st[f'bytecode_{lang}_calls_without_source_node'] += 1
                        continue
                    st[f'bytecode_{lang}_calls_mapped'] += 1
                called = None
                for op, ref, line in m['fields']:
                    rc, rn, _ = split_ref(ref, n)
                    if rn in ('MODULE$', 'INSTANCE') and op == 'get' and rc != n:
                        # a Scala or Kotlin object used as a value (a case object in a
                        # match, an argument); as the receiver of a call it has that edge
                        if called is None:
                            called = {(split_ref(r_, n)[0], l_) for r_, l_ in m['calls']}
                        ot = node_of.get(rc) or unbuilt(rc)
                        if ot is not None and (rc, line) not in called \
                                and kind.get(src) == 'method' and ot != ex.enclosing_type(src):
                            put('USES', src, ot, line)
                            st['bytecode_object_values'] += 1
                        continue
                    d = declaring_field(rc, rn) if rc in classes else None
                    dt = node_of.get(d) if d else unbuilt(rc)
                    f = fields_of[dt].get(rn) if dt is not None else None
                    if f is None and d in facade:
                        f = top_fields.get((facade[d] + '.' if facade[d] else '') + rn)
                    if f is None and dt is not None and d:        # Kotlin: companion state
                        ct = cls_by.get(canon(d) + '.Companion')  # lives in the outer class
                        f = fields_of[ct].get(rn) if ct is not None else None
                    if f is not None and (kind.get(src) in ('method', 'field')
                                          or name == '<clinit>'
                                          or (name == '<init>' and op != 'get')):
                        # a default constructor (no source node: the type) writes the
                        # fields whose declarations initialise them; a static
                        # initializer reads and writes for the type
                        put('READS' if op == 'get' else 'WRITES', src, f, line)

    # indexer edges out of compiled code that the compiler did not confirm
    def enc_of(s):
        return ex.enclosing_type(s) if isinstance(s, int) else None

    # the compiler puts a Scala closure's calls on the class, not on the method the
    # closure is written in: (type, callee) pairs it has seen anywhere in that type
    in_type = {(enc_of(s), t) for (s, t), p in idx['INVOKES'].items() if p.get('origin')}
    # the same for Scala accessors: a val read in a class body or in a closure there
    # (a ScalaTest `test("...") { }`) is an accessor call outside any source method
    for typ in ('READS', 'WRITES'):
        type_access |= {(typ, enc_of(s), t) for (s, t), p in idx[typ].items()
                        if p.get('origin')}
    constants = set()                    # field nodes javac inlines: reads leave no trace
    for n, c in classes.items():
        dt = node_of.get(n)
        if dt is not None:
            for name in c.get('constants') or ():
                f = fields_of[dt].get(name)
                if f is not None:
                    constants.add(f)
    for q in anon_over.values():
        ls = sorted(q.pop('_lines', ()))
        if ls:
            q['lines'] = ls[:200]
        rg = q.pop('_ranges', None)
        if rg:
            q['ranges'] = [x for a_ in sorted(rg)[:200] for x in (min(a_, rg[a_]), rg[a_])]
    # (caller, line) -> the methods the compiler calls there, and their receiver types
    called_at = defaultdict(set)
    for (s, t), p in idx['INVOKES'].items():
        if p.get('origin') in ('bytecode', 'both') and isinstance(t, int):
            rs = frozenset(r for r in (cls_by.get(canon(x)) for x in p.get('_recv') or ())
                           if r is not None)
            for l_ in p.get('_lines') or ():
                called_at[(s, l_)].add((t, rs))

    def related(c, rs, t):
        tc, tt = enc_of(c), enc_of(t)
        # copies of one class in two modules (same name): which one is meant is not ours to say
        return tc == tt or fqn.get(tc) == fqn.get(tt) \
            or tc in ex.super_closure(tt) or tt in ex.super_closure(tc) \
            or any(tt == r or tt in ex.super_closure(r) for r in rs)

    def contradicted(s, t, p):
        """The compiler calls a method of this name at this line, of a type unrelated to
        this one and to the receiver: the parser guessed the receiver (from the declared
        type of the assignment target, `NodeCommand c = mutation.node.serialize(...)`)."""
        if not p.get('line') or not isinstance(t, int):
            return False
        same = [(c, rs) for c, rs in called_at.get((s, p['line']), ()) if N[c][1] == N[t][1]]
        return bool(same) and not any(related(c, rs, t) for c, rs in same)

    dropped = set()
    wrong_supers = set()
    dropped_access = set()
    for typ in ('INVOKES', 'CREATES', 'READS', 'WRITES', 'EXTENDS', 'IMPLEMENTS', 'OVERRIDES'):
        for (s, t), p in idx[typ].items():
            if p.get('origin') is None:
                enc = enc_of(s)
                if enc in compiled_nodes:
                    if typ == 'INVOKES' and (enc, t) in in_type:
                        p['origin'] = 'both'
                        st['bytecode_confirmed_INVOKES_in_type'] += 1
                    elif typ == 'INVOKES' and contradicted(s, t, p):
                        dropped.add((s, t))
                        st['bytecode_dropped_INVOKES'] += 1
                        st['bytecode_contradicted_INVOKES'] += 1
                        ex.debug_drop('bytecode_contradicted', s, t, p)
                        continue
                    elif typ == 'INVOKES' and p.get('strategy') in ('suffix_match', 'unique_name'):
                        # matched by method name alone and the compiler has no such call:
                        # no edge beats a wrong one. Import- and type-resolved edges stay,
                        # labelled 'source' (macros and inlined calls are real but not compiled)
                        dropped.add((s, t))
                        st['bytecode_dropped_INVOKES'] += 1
                        continue
                    elif typ in ('READS', 'WRITES') and kind.get(s) == 'type' \
                            and (typ, s, t) in type_access \
                            and (N[s][3] or '').endswith('.scala'):
                        p['origin'] = 'both'
                        st[f'bytecode_confirmed_{typ}_in_type'] += 1
                    elif typ == 'READS' and t in constants:
                        p['origin'] = 'inlined'
                        st['bytecode_inlined_READS'] += 1
                    elif typ in ('READS', 'WRITES') and not p.get('line') \
                            and (N[s][3] or '').endswith(('.kt', '.kts')):
                        # Kotlin: the parser matches a property by its simple name and
                        # gives no line; the compiler has field and accessor uses alike
                        dropped_access.add((typ, s, t))
                        st[f'bytecode_dropped_{typ}'] += 1
                        continue
                    elif typ in ('EXTENDS', 'IMPLEMENTS') and t in compiled_nodes \
                            and kind.get(s) == 'type':
                        # the class file lists every supertype: one it does not have is a
                        # wrong guess of the parser (`extends Outer.Inner` read as Outer)
                        wrong_supers.add((typ, s, t))
                        st[f'bytecode_dropped_{typ}'] += 1
                        continue
                    else:
                        p['origin'] = 'source'
                        st[f'bytecode_unconfirmed_{typ}'] += 1
            ds = p.pop('_descs', None)
            if ds and typ == 'INVOKES':
                p['overloads'] = ' | '.join(sorted(ds))[:500]
            rv = p.pop('_recv', None)
            if rv and typ == 'INVOKES':
                p['receiver'] = ' | '.join(sorted(rv))[:500]
            ls = p.pop('_lines', None)
            if ls:
                # every call site the compiler saw; `line` stays the first one
                ls = sorted(ls)
                p['lines'] = ls[:200]
                if p.get('origin') == 'bytecode' or not p.get('line'):
                    p['line'] = ls[0]

    for p in idx['USES'].values():
        ls = p.pop('_lines', None)
        if ls:
            ls = sorted(ls)
            p['lines'] = ls[:200]
            p['line'] = ls[0]

    lang_of_node = lambda nid: SRC_LANG.get(os.path.splitext(N[nid][3] or '')[1].lower())
    ex.source_accuracy = source_accuracy(idx, dropped, lang_of_node)
    # how often each resolution strategy of the source graph is right, per language
    by_strat = defaultdict(lambda: [0, 0])
    # name guesses, also by the indexer's confidence (tenths)
    by_conf = defaultdict(lambda: [0, 0])

    def conf_bucket(p):
        try:
            return f"{min(int(float(p.get('confidence')) * 10), 9) / 10:.1f}"
        except (TypeError, ValueError):
            return None

    def count(s_, p, ok):
        key = (lang_of_node(s_), p.get('strategy'))
        by_strat[key][0 if ok else 1] += 1
        if key[1] in GUESS_STRATEGIES and conf_bucket(p):
            by_conf[key + (conf_bucket(p),)][0 if ok else 1] += 1

    for (s_, t_), p in idx['INVOKES'].items():
        o = p.get('origin')
        if isinstance(s_, int) and isinstance(t_, int) and o in ('both', 'source') \
                and p.get('strategy') != 'bytecode':
            count(s_, p, o == 'both')
    for (s_, t_) in dropped:
        if isinstance(s_, int) and isinstance(t_, int):
            count(s_, idx['INVOKES'][(s_, t_)], False)
    ex.strategy_accuracy = {}
    for (lang, strat), (ok, bad) in sorted(by_strat.items(), key=lambda kv: str(kv[0])):
        if lang and strat:
            ex.strategy_accuracy.setdefault(lang, {})[strat] = {
                'edges': ok + bad, 'confirmed': round(ok / (ok + bad), 3)}
    for (lang, strat, b), (ok, bad) in sorted(by_conf.items(), key=lambda kv: str(kv[0])):
        if lang and strat in ex.strategy_accuracy.get(lang, {}):
            ex.strategy_accuracy[lang][strat].setdefault('by_confidence', {})[b] = {
                'edges': ok + bad, 'confirmed': round(ok / (ok + bad), 3)}
    for lang, gs in ex.source_accuracy.items():
        log(f'source graph against the compiler, {lang}: ' + ', '.join(
            f"{g} {v['found']:.0%} found, {v['confirmed']:.0%} confirmed" for g, v in gs.items()))

    dump = os.environ.get('CODEGRAPH_DUMP_DROPPED')
    if dump:                             # for reading the wrong guesses: caller, callee, line
        with open(dump, 'w') as f:
            for s_, t_ in sorted(dropped, key=str):
                p_ = idx['INVOKES'][(s_, t_)]
                f.write('\t'.join(str(x) for x in (
                    p_.get('strategy'), p_.get('confidence'),
                    N[s_][3] if isinstance(s_, int) else s_, p_.get('line'),
                    fqn.get(s_, s_), fqn.get(t_, t_))) + '\n')
    for typ in ('EXTENDS', 'IMPLEMENTS'):
        gone = {(a_, b_) for t_, a_, b_ in wrong_supers if t_ == typ}
        if gone:
            ex.rel_rows[typ] = [r for r in ex.rel_rows[typ] if (r[0], r[1]) not in gone]
            for k in gone:
                idx[typ].pop(k, None)
    for typ in ('READS', 'WRITES'):
        gone = {(a_, b_) for t_, a_, b_ in dropped_access if t_ == typ}
        if gone:
            ex.rel_rows[typ] = [r for r in ex.rel_rows[typ] if (r[0], r[1]) not in gone]
            for k in gone:
                idx[typ].pop(k, None)
    if dropped:
        ex.rel_rows['INVOKES'] = [r for r in ex.rel_rows['INVOKES'] if (r[0], r[1]) not in dropped]
        for k in dropped:
            del idx['INVOKES'][k]


    # supertypes of the JDK types the code touches (libraries: only if their jars were given)
    libs = {n: v for n, v in (getattr(ex, 'bytecode_libs', None) or {}).items()
            if n not in classes}
    names, todo, seen = set(), list(ext_types.values()), set()
    while todo:                          # library supertypes reach JDK types too
        n = todo.pop()
        if n in seen:
            continue
        seen.add(n)
        names.add(n)
        todo += libs.get(n, ['', []])[1]
    jdk = jdk_supers(sorted(names), getattr(ex, 'bytecode_cache', None))
    for n, v in libs.items():
        jdk.setdefault(n, v)
    todo = list(ext_types.values())
    seen = set()
    while todo:
        n = todo.pop()
        if n in seen or n not in jdk:
            continue
        seen.add(n)
        kind_n, sups = jdk[n]
        for s in sups:
            if s == 'java.lang.Object' or s.startswith('java.lang.Enum'):
                continue
            is_if = jdk.get(s, ['', []])[0] == 'interface'
            ex.add_rel('IMPLEMENTS' if is_if and kind_n != 'interface' else 'EXTENDS',
                       ext_type(n), ext_type(s), origin='bytecode')
            st['bytecode_jdk_supertype_edges' if n.startswith(('java.', 'javax.', 'jdk.'))
               else 'bytecode_library_supertype_edges'] += 1
            todo.append(s)
    # for cg_wiring, which adds edges for injection and reflection out of the same classes
    ex.bytecode_lookup = {'node_of': node_of, 'methods_of': methods_of, 'fields_of': fields_of,
                          'caller_node': caller_node, 'member_node': member_node,
                          'find_member': find_member, 'ext_type': ext_type, 'is_stale': is_stale}
    ex.bytecode = {'overloads': {k: sorted(v) for k, v in overloads.items()},
                   'decl_lines': dict(decl_lines),
                   'props': props,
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
    f, wr, path = w('bc_fields.csv', [':ID', ':LABEL', 'name', 'fqn', 'path', 'startLine:int',
                                      'compiled:boolean'])
    for key, (t, name, line) in bc['props'].items():
        wr.writerow([key, '', name, f'{ex.fqn[t]}.{name}', ex.nodes[t][3], line or ex.nodes[t][4],
                     'true'])
    f.close()
    ex.node_files.append(('Field', path))
    f, wr, path = w('ext_methods.csv', [':ID', ':LABEL', 'name', 'fqn', 'external:boolean', 'sig'])
    for key, (cls, name) in bc['ext_methods'].items():
        fq = f'{cls.replace("$", ".")}.{name}'
        wr.writerow([key, 'External', name, fq, 'true', fq])
    f.close()
    ex.node_files.append(('Method', path))
