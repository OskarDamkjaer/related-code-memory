"""Dependency injection and reflection, read from class files.

analyse(classes)        what compiled classes ask a container for, what they give it and
                        what they reach by name: facts with class names, no graph
wire(ex, classes, look) the facts as edges: INJECTS, WIRED_TO, PROVIDED_BY, REFLECTS

Best effort. It reads annotations and the constants passed to calls (cg_bytecode keeps
both), so it sees what is written down in code: `@Inject`, `@Component`, `@Bean`,
`bind(A.class).to(B.class)`, `getBean(A.class)`, `Class.forName("a.B")`. It does not see
a name put together at run time, a binding made in XML or by a condition, or a proxy.
Rules go by annotation and method names, so they also catch a repository's own
container when it uses the usual words.
"""
import os
import re
from collections import Counter, defaultdict

from cg_bytecode import split_ref, canon

SPRING = 'org.springframework.'
SPRING_COMPONENT = {'Component', 'Service', 'Repository', 'Controller', 'RestController',
                    'Configuration', 'SpringBootApplication', 'ControllerAdvice',
                    'RestControllerAdvice', 'TestConfiguration', 'TestComponent',
                    'AutoConfiguration'}
SCOPE_PKGS = ('javax.inject.', 'jakarta.inject.', 'javax.enterprise.', 'jakarta.enterprise.',
              'com.google.inject.', 'javax.ejb.', 'jakarta.ejb.', 'io.micronaut.',
              'jakarta.annotation.', 'javax.annotation.')
SCOPE = {'Singleton', 'ApplicationScoped', 'RequestScoped', 'SessionScoped', 'Dependent',
         'Named', 'Stateless', 'Stateful', 'ManagedBean', 'Startup'}
INJECT = {'Inject', 'Autowired', 'Resource', 'Context', 'EJB', 'PersistenceContext',
          'PersistenceUnit'}
FACTORY = {'Bean': 'bean-method', 'Provides': 'provides-method', 'Produces': 'produces-method'}
QUALIFIER = {'Qualifier', 'Named', 'Resource'}
ONE_OF = {'Provider', 'Optional', 'Option', 'Lazy', 'Instance', 'ObjectProvider',
          'ObjectFactory', 'Supplier'}
ALL_OF = {'List', 'Set', 'Collection', 'Iterable', 'Map', 'Seq'}
# calls that ask a container for an instance by class literal
LOCATORS = {'getBean', 'getBeanProvider', 'getBeansOfType', 'getInstance', 'getProvider',
            'resolveDependency', 'resolveTypeDependencies', 'getComponent', 'instanceOf',
            'getExistingBinding', 'containsBean', 'provideDependency'}
SERVICE_LOADERS = {'ServiceLoader', 'Services'}
# calls that start a binding for a class literal, and those that name its target
BIND_KEY = {'bind', 'newSetBinder', 'newMapBinder', 'newOptionalBinder', 'registerBean',
            'registerComponent'}
BIND_TO = {'to': 'bind', 'toProvider': 'bind-provider', 'toConstructor': 'bind',
           'toInstance': 'bind-instance'}
REGISTER = {'satisfyDependency', 'satisfyDependencies', 'registerSingleton', 'bindInstance',
            'registerInstance'}
# A request is answered by providers of its own kind of container: an instance handed
# over by a call answers a lookup call, a component class answers an annotation.
BY_INSTANCE = {'resolveDependency', 'resolveTypeDependencies', 'provideDependency'}
BY_COMPONENT_CALL = {'@Context'}
INSTANCE_VIAS = {'satisfyDependency', 'satisfyDependencies', 'registerSingleton',
                 'bindInstance', 'registerInstance'}
MAKER_SUFFIXES = ('Provider', 'Factory', 'FactoryBean', 'Extension', 'Supplier', 'Producer')
SCALA_TAGS = ('scala/reflect/ClassTag$.apply:', 'scala/reflect/ManifestFactory$.classType:')
# Scala 2 TypeTag (scala-guice): the type is named by a string inside a generated
# `Module$$typecreator1$1` class, built just before this call.
SCALA_TYPETAG = 'scala/reflect/api/TypeTags$TypeTag$.apply:'
SYNTHETIC = ('$$anon', '$anon$', '$typecreator', '$$Lambda')
NOT_INJECTED = {'java.lang.String', 'java.lang.Object', 'java.lang.Class', 'java.lang.Integer',
                'java.lang.Long', 'java.lang.Boolean', 'java.lang.Double'}

R_METHOD, R_FIELD, R_CTOR, R_CLASS = 'method', 'field', 'constructor', 'type'
# JDK reflection: (class, method) -> (what it names, where the class is, where the name is);
# -1 is the receiver
REFLECTION = {}
for _m in ('getMethod', 'getDeclaredMethod'):
    REFLECTION[('java.lang.Class', _m)] = (R_METHOD, -1, 0)
for _m in ('getField', 'getDeclaredField'):
    REFLECTION[('java.lang.Class', _m)] = (R_FIELD, -1, 0)
for _m in ('getConstructor', 'getDeclaredConstructor'):
    REFLECTION[('java.lang.Class', _m)] = (R_CTOR, -1, None)
REFLECTION[('java.lang.Class', 'forName')] = (R_CLASS, None, 0)
REFLECTION[('java.lang.ClassLoader', 'loadClass')] = (R_CLASS, None, 0)
_L = 'java.lang.invoke.MethodHandles$Lookup'
for _m in ('findVirtual', 'findStatic', 'findSpecial'):
    REFLECTION[(_L, _m)] = (R_METHOD, 0, 1)
for _m in ('findGetter', 'findSetter', 'findStaticGetter', 'findStaticSetter', 'findVarHandle',
           'findStaticVarHandle'):
    REFLECTION[(_L, _m)] = (R_FIELD, 0, 1)
REFLECTION[(_L, 'findConstructor')] = (R_CTOR, 0, None)
REFLECTION[(_L, 'findClass')] = (R_CLASS, None, 0)
for _c in ('AtomicIntegerFieldUpdater', 'AtomicLongFieldUpdater'):
    REFLECTION[('java.util.concurrent.atomic.' + _c, 'newUpdater')] = (R_FIELD, 0, 1)
REFLECTION[('java.util.concurrent.atomic.AtomicReferenceFieldUpdater', 'newUpdater')] = \
    (R_FIELD, 0, 2)

# Class methods that hand out members without naming one
LISTS_MEMBERS = {'getMethods', 'getDeclaredMethods', 'getFields', 'getDeclaredFields',
                 'getConstructors', 'getDeclaredConstructors', 'getRecordComponents',
                 'newInstance'}
REFLECTIVE_CALLS = tuple('java/lang/Class.' + m + ':' for m in sorted(
    LISTS_MEMBERS | {'getMethod', 'getDeclaredMethod', 'getField', 'getDeclaredField',
                     'getConstructor', 'getDeclaredConstructor'}))
# Guesses are kept as edges up to this many targets; above it only the count is kept.
GUESS_CAP = 30
SUBTYPE_CAP = 10

PRIM = {'I': 'int', 'J': 'long', 'Z': 'boolean', 'B': 'byte', 'C': 'char', 'S': 'short',
        'F': 'float', 'D': 'double', 'V': 'void'}
# annotations whose string names a method (or field) the framework then calls
NAMES_MEMBER = {'MethodSource': R_METHOD, 'EnabledIf': R_METHOD, 'DisabledIf': R_METHOD,
                'FieldSource': R_FIELD, 'Bean': R_METHOD}
CONFIG_EXT = {'.xml', '.properties', '.yml', '.yaml', '.factories', '.imports', '.json', '.conf',
              '.cfg', '.toml', '.sh', '.bat', '.ps1', '.gradle', '.kts', '.sbt'}
RE_DOTTED = re.compile(r'[A-Za-z_][\w$]*(?:\.[A-Za-z_$][\w$]*)+')
RE_QUOTED = re.compile(r'"([^"]*)"')
RE_CLASS_VALUE = re.compile(r'class L([^;]+);')


def simple(n):
    return n.rsplit('.', 1)[-1].rsplit('$', 1)[-1]


def split_types(s):
    """A run of JVM type signatures -> the top-level ones, as text."""
    out, i = [], 0
    while i < len(s):
        j = i
        while s[j] in '[+-':
            j += 1
        if s[j] in 'LT':
            depth = 0
            while True:
                ch = s[j]
                if ch == '<':
                    depth += 1
                elif ch == '>':
                    depth -= 1
                elif ch == ';' and depth == 0:
                    break
                j += 1
        out.append(s[i:j + 1])
        i = j + 1
    return out


def type_name(sig):
    """Lp/A$B<...>; -> p.A$B; primitives and arrays by their Java names."""
    dims = len(sig) - len(sig.lstrip('['))
    s = sig[dims:].lstrip('+-')
    if s[:1] == 'L':
        n = s[1:].split('<', 1)[0].rstrip(';').replace('/', '.')
    elif s[:1] == 'T':
        n = 'java.lang.Object'
    else:
        n = PRIM.get(s[:1], s)
    return n + '[]' * dims


def params_of(desc, sig=''):
    """Parameters of a method: [(type name, how: '' | 'one' | 'all')]. A Provider<X>,
    Optional<X> or List<X> in the generic signature stands for X."""
    def inside(text):
        text = text[text.index('(') + 1:text.rindex(')')] if '(' in text else text
        return split_types(text)
    raw = inside(desc)
    gen = inside(sig) if sig else []
    if len(gen) != len(raw):            # an inner class's outer instance is not in the signature
        gen = [None] * (len(raw) - len(gen)) + gen if 0 < len(gen) < len(raw) else raw
    return [unwrap(r, g or r) for r, g in zip(raw, gen)]


def unwrap(desc, sig=''):
    n = type_name(desc)
    s = sig or desc
    if '<' in s and simple(n) in ONE_OF | ALL_OF:
        args = [a for a in split_types(s[s.index('<') + 1:s.rindex('>')]) if a != '*']
        if args:
            inner = type_name(args[-1])
            if inner != 'java.lang.Object':
                return inner, 'one' if simple(n) in ONE_OF else 'all'
    return n, ''


def services_in(paths):
    """{interface: [implementation]} from META-INF/services of class directories."""
    out = defaultdict(list)
    for bp in paths:
        d = os.path.join(bp, 'META-INF', 'services')
        if os.path.isdir(d):
            for name in os.listdir(d):
                try:
                    with open(os.path.join(d, name), encoding='utf-8', errors='replace') as f:
                        for line in f:
                            impl = line.split('#', 1)[0].strip()
                            if impl and impl not in out[name]:
                                out[name].append(impl)
                except OSError:
                    pass
    return out


class Facts:
    def __init__(self):
        self.injects = []      # dicts: cls, member, kind, type, via, line, qual, how
        self.providers = []    # dicts: type, target (kind, cls, member), via, name, primary, at
        self.bindings = defaultdict(list)   # requested type -> [provider dict]
        self.reflects = []     # dicts: cls, method, line, kind, what, tcls, member
        self.reflection_sites = Counter()   # (api, 'constant' | 'not constant') -> sites
        self.wrappers = {}     # (class, method, descriptor) -> positions of its Class parameters
        self.stats = Counter()


def analyse(classes, services=None, libs=None):
    """Facts about injection and reflection in `classes` (cg_bytecode.read)."""
    F = Facts()
    libs = libs or {}
    by_dotted = {}
    for n in classes:
        by_dotted.setdefault(n.replace('$', '.'), n)

    def supers_of(n):
        if n in classes:
            return classes[n]['supers']
        return libs.get(n, ('', ()))[1]

    def is_test(n):
        d = classes[n].get('dir') or '' if n in classes else ''
        return d.endswith('test-classes') or os.sep + 'test' in d[-12:]

    anc_memo = {}

    def ancestors(n):
        r = anc_memo.get(n)
        if r is None:
            r, todo = set(), list(supers_of(n))
            while todo:
                s = todo.pop()
                if s not in r:
                    r.add(s)
                    todo += supers_of(s)
            anc_memo[n] = r
        return r

    # ---- what an annotation means, through the project's own composed annotations
    role_memo = {}

    def roles(name, depth=0):
        r = role_memo.get(name)
        if r is not None:
            return r
        s, r = simple(name), set()
        if name.startswith(SPRING) and s in SPRING_COMPONENT:
            r.add('component')
        elif s in SCOPE and name.startswith(SCOPE_PKGS):
            r.add('scope')
        if s in INJECT and not (s == 'Resource' and 'annotation' not in name):
            r.add('inject')
        if s in FACTORY and '.ws.rs.' not in name:
            r.add('factory')
        if s in QUALIFIER:
            r.add('qualifier')
        if s == 'Primary':
            r.add('primary')
        if s == 'Binds':
            r.add('binds')
        role_memo[name] = r
        c = classes.get(name)
        if c is not None and depth < 4:
            for a in c.get('annos') or ():
                if a[0] != name:
                    r |= roles(a[0], depth + 1) - {'qualifier', 'primary', 'binds'}
        return r

    def has(annos, role):
        for a in annos or ():
            if role in roles(a[0]):
                return a
        return None

    def qualifier(annos):
        for a in annos or ():
            if 'qualifier' in roles(a[0]):
                m = RE_QUOTED.search(a[1])
                if m:
                    return m.group(1)
        return ''

    def bean_name(annos, default):
        for a in annos or ():
            if roles(a[0]) & {'component', 'scope', 'factory'}:
                m = RE_QUOTED.search(a[1])
                if m and ('value=' in a[1] or 'name=' in a[1]):
                    return m.group(1)
        return default[:1].lower() + default[1:]

    def annotation_refs(n, holder, annos, ret=None):
        """@ExtendWith(X.class), @Import(X.class), @MethodSource("factory"): a class or a
        method that a framework reaches because an annotation names it."""
        for a in annos or ():
            s = simple(a[0])
            if not a[1] or s in ('ImplementedBy', 'ProvidedBy'):
                continue
            for m in RE_CLASS_VALUE.finditer(a[1]):
                t = m.group(1).replace('/', '.')
                if t in classes and t != n:
                    F.reflects.append({'cls': n, 'method': None, 'holder': holder, 'line': 0,
                                       'kind': 'annotation', 'what': R_CLASS, 'tcls': t,
                                       'member': None, 'through': '@' + s})
            what = NAMES_MEMBER.get(s)
            if what:
                for q in RE_QUOTED.findall(a[1]):
                    owner, _, member = q.rpartition('#')
                    member = member.split('(')[0]
                    owner = owner or (ret if s == 'Bean' else n)
                    if owner in classes and member and member != holder[-1]:
                        F.reflects.append({'cls': n, 'method': None, 'holder': holder, 'line': 0,
                                           'kind': 'annotation', 'what': what, 'tcls': owner,
                                           'member': member, 'through': '@' + s})

    def wanted(t):
        return t not in NOT_INJECTED and not t.endswith('[]') and t not in PRIM.values()

    def inject(cls, member, kind, t, how, via, line, qual=''):
        if wanted(t):
            F.injects.append({'cls': cls, 'member': member, 'kind': kind, 'type': t, 'how': how,
                              'via': via, 'line': line, 'qual': qual})

    def when(annos):
        """@Profile("jdbc"), @ConditionalOnProperty(...): the provider exists only then."""
        return '; '.join(f'@{simple(a[0])}({a[1]})'[:120] for a in annos or ()
                         if simple(a[0]) == 'Profile' or simple(a[0]).startswith('Conditional'))

    def provider(t, target, via, name='', primary=False, at=None, cond=''):
        if wanted(t):
            p = {'type': t, 'target': target, 'via': via, 'name': name, 'primary': primary,
                 'at': at, 'when': cond}
            F.providers.append(p)
            return p

    injectable = set()
    makers = defaultdict(list)
    # A project method that takes a Class and looks members up on something that is not a
    # constant: handing it X.class reaches into X, which member is not known here.
    for n, c in classes.items():
        for name, ms in c['methods'].items():
            for m in ms:
                if 'Ljava/lang/Class;' not in m['desc'].split(')')[0]:
                    continue
                const_recv = {ci for ci, pos, k, _ in m.get('consts') or () if pos == -1 and k == 'c'}
                if any(ref.startswith(REFLECTIVE_CALLS) and ci not in const_recv
                       for ci, (ref, _) in enumerate(m['calls'])):
                    F.wrappers[(n, name, m['desc'])] = [
                        i for i, (t, _) in enumerate(params_of(m['desc']))
                        if t == 'java.lang.Class']
    for n, c in classes.items():
        kind = c['kind']
        cannos = c.get('annos')
        abstract = 'ACC_ABSTRACT' in c['flags'] or kind in ('interface', '@interface')
        comp = has(cannos, 'component') or has(cannos, 'scope')
        if comp and not abstract:
            provider(n, ('type', n, None), 'component', bean_name(cannos, simple(n)),
                     bool(has(cannos, 'primary')), cond=when(cannos))
        elif kind == 'interface' and any(s.startswith(SPRING + 'data.') for s in ancestors(n) | set(c['supers'])):
            provider(n, ('type', n, None), 'spring-data', bean_name((), simple(n)))
        if c.get('sig') and not abstract:
            # class FooProvider implements Provider<Foo>: it makes Foo. Used when nothing
            # else answers a request for Foo.
            for sup in split_types(c['sig']):
                outer = type_name(sup)
                if '<' in sup and simple(outer).endswith(MAKER_SUFFIXES) \
                        and not any(x in n for x in SYNTHETIC):
                    args = split_types(sup[sup.index('<') + 1:sup.rindex('>')])
                    t = type_name(args[-1]) if args and args[-1] != '*' else ''
                    if t in classes or (t and t not in NOT_INJECTED and '.' in t
                                        and not t.startswith('java.')):
                        makers[t].append(_bound(t, ('type', n, None), 'maker', None))
        for a in cannos or ():
            if simple(a[0]) in ('ImplementedBy', 'ProvidedBy'):
                m = RE_CLASS_VALUE.search(a[1])
                if m:
                    t = m.group(1).replace('/', '.')
                    F.bindings[n].append({'type': n, 'target': ('type', t, None),
                                          'via': 'implemented-by', 'name': '', 'primary': False,
                                          'at': None})
        annotation_refs(n, ('type',), cannos)
        for fname, (fdesc, fsig, fannos) in (c.get('fannos') or {}).items():
            annotation_refs(n, ('field', fname), fannos)
            a = has(fannos, 'inject')
            if a:
                t, how = unwrap(fdesc, fsig)
                inject(n, fname, 'field', t, how, '@' + simple(a[0]), 0, qualifier(fannos))
        ctors = [m for m in c['methods'].get('<init>', ()) if 'ACC_SYNTHETIC' not in m['flags']]
        marked = [m for m in ctors if has(m.get('annos'), 'inject')]
        injected_here = bool(marked or any(has(f[2], 'inject')
                                           for f in (c.get('fannos') or {}).values()))
        if not marked and comp and len(ctors) == 1 and has(cannos, 'component'):
            marked = ctors                                  # Spring: the only constructor
        for name, ms in c['methods'].items():
            for m in ms:
                annos, pannos = m.get('annos'), m.get('pannos') or {}
                if annos or pannos:
                    annotation_refs(n, ('method', name), list(annos or ()) + [
                        x for l in pannos.values() for x in l],
                        type_name(m['desc'][m['desc'].rindex(')') + 1:]))
                a = has(annos, 'inject')
                fac = has(annos, 'factory')
                whole = (name == '<init>' and m in marked) or (name != '<init>' and (a or fac))
                if whole or pannos:
                    ps = params_of(m['desc'], m.get('sig') or '')
                    off = len(ps) - max(len(ps), 0)
                    for i, (t, how) in enumerate(ps):
                        pa = pannos.get(i)
                        ia = has(pa, 'inject')
                        if whole or ia:
                            via = ('@' + simple((ia or a or fac)[0])) if (ia or a or fac) \
                                else 'constructor'
                            inject(n, name, 'param', t, how, via, m.get('line') or 0,
                                   qualifier(pa))
                if has(annos, 'binds') and name != '<init>':
                    ps = params_of(m['desc'])
                    ret = type_name(m['desc'][m['desc'].rindex(')') + 1:])
                    if len(ps) == 1 and wanted(ret):
                        F.bindings[ret].append(_bound(ret, ('type', ps[0][0], None), 'binds',
                                                      (n, name, m.get('line') or 0)))
                if fac and name != '<init>':
                    ret = m['desc'][m['desc'].rindex(')') + 1:]
                    sig = m.get('sig') or ''
                    t, _ = unwrap(ret, sig[sig.rindex(')') + 1:] if ')' in sig else '')
                    provider(t, ('method', n, name), FACTORY[simple(fac[0])] if simple(fac[0])
                             in FACTORY else 'factory-method', bean_name(annos, name),
                             bool(has(annos, 'primary')), cond=when(annos) or when(cannos))
                consts = m.get('consts')
                if consts:
                    _calls(F, classes, by_dotted, n, name, m, consts, ancestors)
                for ref, line in m['calls']:
                    rc, rn, _ = split_ref(ref, n)
                    if (rc, rn) in REFLECTION:
                        F.reflection_sites[f'{simple(rc)}.{rn}'] += 1
                    elif rn in REGISTER:
                        F.stats['instance registrations'] += 1
        if injected_here and not comp and not abstract:
            injectable.add(n)

    for iface, impls in (services or {}).items():
        for impl in impls:
            F.bindings[iface].append({'type': iface, 'target': ('type', impl, None),
                                      'via': 'service-loader', 'name': '', 'primary': False,
                                      'at': None})

    # HK2 and Jersey write bind(Impl.class).to(Contract.class), Guice the other way round:
    # the one that is a subtype of the other is the implementation
    for key in list(F.bindings):
        for p in list(F.bindings[key]):
            kind, t, _ = p['target']
            if kind == 'type' and t and t != key and t in ancestors(key) and p['via'] == 'bind':
                F.bindings[key].remove(p)
                F.bindings[t].append(dict(p, type=t, target=('type', key, None)))
        if not F.bindings[key]:
            del F.bindings[key]

    def concrete(x):
        c = classes.get(x)
        return c is not None and 'ACC_ABSTRACT' not in c['flags'] \
            and 'ACC_INTERFACE' not in c['flags'] and not any(y in x for y in SYNTHETIC)
    subs = defaultdict(list)
    for x in classes:
        if concrete(x):
            for a in ancestors(x):
                subs[a].append(x)

    # ---- who provides each requested type
    index = defaultdict(list)
    for p in F.providers:
        index[p['type']].append(p)
        for a in ancestors(p['type']):
            index[a].append(p)
    for i in F.injects:
        t = i['type']
        via = i['via']
        if not t:                        # getBean("name"): the bean of that name, if one is declared
            named = [p for p in F.providers if p['name'] == i['qual']]
            i['providers'], i['where'] = named[:1], 'project'
            i['type'] = named[0]['type'] if named else ''
            continue
        bound = F.bindings.get(t) or by_dotted.get(t) and F.bindings.get(by_dotted[t]) or ()
        declared = index.get(t, ())
        if via in ('ServiceLoader', 'Services'):
            cands = [p for p in bound if p['via'] == 'service-loader']
        elif via in BY_COMPONENT_CALL:
            cands = [p for p in bound if p['via'] == 'registerComponent']
        elif via in BY_INSTANCE:
            cands = [p for p in declared if p['via'] in INSTANCE_VIAS]
        else:
            cands = [p for p in bound if p['via'] not in ('service-loader', 'registerComponent')]
            if not cands:
                cands = [p for p in declared if p['via'] not in INSTANCE_VIAS]
                if i['qual']:
                    cands = [p for p in cands if p['name'] == i['qual']] or cands
                if len(cands) > 1 and i['how'] != 'all':
                    cands = [p for p in cands if p['primary']] or cands
            if not cands and t in injectable:
                # a class with @Inject members that nothing declares: containers that
                # build classes on demand (Guice, Play, HK2) provide it as itself
                cands = [_bound(t, ('type', t, None), 'injectable', None)]
            if not cands:                # an annotation served out of a registry of instances
                cands = [p for p in declared if p['via'] in INSTANCE_VIAS]
            if not cands:
                cands = makers.get(t, [])
        if not cands and via not in ('ServiceLoader', 'Services') and via not in BY_COMPONENT_CALL \
                and not concrete(t):
            # nothing declares a provider: the concrete project subtypes are the guess
            ss = sorted(x for x in subs.get(t, ()) if is_test(i['cls']) or not is_test(x))
            i['guess_fanout'] = len(ss)
            if 0 < len(ss) <= SUBTYPE_CAP:
                i['guesses'] = ss
        if len(cands) > 1 and not is_test(i['cls']):
            # main code is not wired by what tests register
            cands = [p for p in cands
                     if not is_test(p['at'][0] if p.get('at') else p['target'][1])] or cands
        seen, uniq = set(), []
        for p in cands or ():
            if p['target'] not in seen:
                seen.add(p['target'])
                uniq.append(p)
        i['providers'] = uniq
        i['where'] = 'project' if t in classes else 'library'
    return F


def _typecreator(classes, creator):
    """The class a Scala 2 `$typecreator` class names: the string it passes to staticClass.
    Only plain classes; a creator of a generic type names several and is left alone."""
    c = classes.get(creator) if '$typecreator' in creator else None
    if c is None:
        return None
    names = []
    for m in (m for ms in c['methods'].values() for m in ms):
        calls = m.get('calls') or ()
        for ci, pos, kind, v in m.get('consts') or ():
            if kind == 's' and '.staticClass:' in calls[ci][0]:
                names.append(v)
    return names[0] if len(names) == 1 else None


def _calls(F, classes, by_dotted, n, name, m, consts, ancestors):
    """Constant arguments of one method's calls: container lookups, bindings, reflection."""
    by_call, typed_by_call = defaultdict(dict), defaultdict(list)
    for ci, pos, kind, v in consts:
        if kind == 't':
            typed_by_call[ci].append(v)
            by_call[ci].setdefault(pos, ('t', v))
        else:
            by_call[ci][pos] = (kind, v)
    key = tag = None
    open_keys = {}                       # binding key -> has a target
    # `static final boolean fast = flag(X.class, "fast")`: a setting named after the field
    # it is stored in, not a lookup of that field
    stored = {(line, split_ref(ref, n)[1]) for op, ref, line in m['fields'] if op == 'put'}
    calls = m['calls']
    # Scala passes a type argument as a tag built just before the call: bind[A].to[B] is
    # ClassTag(A.class), bind(tag), ClassTag(B.class), to(tag). Then the calls without
    # constants matter too.
    tagged = any(calls[ci][0].startswith(SCALA_TAGS) for ci in by_call) or \
        any(ref.startswith(SCALA_TYPETAG) for ref, _ in calls)
    tag_at = -9
    for ci in (range(len(calls)) if tagged else sorted(by_call)):
        args = by_call.get(ci, {})
        ref, line = calls[ci]
        rc, rn, rd = split_ref(ref, n)
        lits = [v for pos, (k, v) in sorted(args.items()) if k == 'c' and pos >= 0]
        strs = [v for pos, (k, v) in sorted(args.items()) if k == 's' and pos >= 0]
        typed = typed_by_call.get(ci, ())
        if ref.startswith(SCALA_TAGS):
            if lits:
                tag, tag_at = lits[0], ci
            continue
        if ref.startswith(SCALA_TYPETAG):
            t = _typecreator(classes, split_ref(calls[ci - 1][0], n)[0]) if ci else None
            if t:
                tag, tag_at = t, ci
            continue
        if ci - tag_at > 3:
            tag = None                   # a tag belongs to the call it was built for
        if not args and rn not in BIND_KEY and rn not in BIND_TO:
            continue
        spec = REFLECTION.get((rc, rn))
        if spec is None and rn == 'loadClass':
            spec = REFLECTION[('java.lang.ClassLoader', 'loadClass')]
        if spec is not None:
            what, cpos, npos = spec
            cls_arg = args.get(cpos) if cpos is not None else None
            nm = args.get(npos) if npos is not None else None
            if what == R_CLASS:
                ok = nm is not None and nm[0] == 's'
                tcls, member = (nm[1] if ok else None), None
            else:
                ok = cls_arg is not None and cls_arg[0] == 'c' and \
                    (npos is None or (nm is not None and nm[0] == 's'))
                tcls, member = (cls_arg[1] if ok else None), (nm[1] if ok and nm else None)
            api = f'{simple(rc)}.{rn}'
            if ok:
                F.reflection_sites[api + ' constant'] += 1
                F.reflects.append({'cls': n, 'method': name, 'line': line, 'kind': rn,
                                   'what': what, 'tcls': tcls, 'member': member})
            elif what != R_CLASS and npos is not None:
                if cls_arg is not None and cls_arg[0] == 'c':
                    # the class is known, the name is put together at run time
                    F.reflects.append({'cls': n, 'method': name, 'line': line,
                                       'kind': 'some member', 'what': R_CLASS,
                                       'tcls': cls_arg[1], 'member': None, 'through': rn,
                                       'certainty': 'suspected'})
                elif nm is not None and nm[0] == 's':
                    # the name is known, the class is not: resolve_reflection looks for
                    # members of that name, first among the classes this method touches
                    near = {n} | {v for _, _, k, v in consts if k == 'c'}
                    for r2, _ in calls:
                        near.add(split_ref(r2, n)[0])
                    for _, r2, _ in m['fields']:
                        near.add(split_ref(r2, n)[0])
                    F.reflects.append({'cls': n, 'method': name, 'line': line, 'kind': rn,
                                       'what': what, 'tcls': None, 'member': nm[1],
                                       'near': near, 'guess': True})
            continue
        if rc == 'java.lang.Class' and rn in LISTS_MEMBERS:
            recv = args.get(-1)
            if recv is not None and recv[0] == 'c':
                F.reflects.append({'cls': n, 'method': name, 'line': line, 'kind': 'members',
                                   'what': R_CLASS, 'tcls': recv[1], 'member': None,
                                   'through': rn})
            continue
        if rn in LOCATORS and lits and not rc.startswith(('java.', 'javax.', 'org.mockito.')) \
                and (rn != 'instanceOf' or 'nject' in rc):
            F.injects.append({'cls': n, 'member': name, 'kind': 'call', 'type': lits[0],
                              'how': 'all' if rn in ('getBeansOfType', 'resolveTypeDependencies')
                              else '', 'via': rn, 'line': line,
                              'qual': strs[0] if strs else ''})
            continue
        if rn == 'getBean' and strs and not lits and not rc.startswith('java.'):
            F.injects.append({'cls': n, 'member': name, 'kind': 'call', 'type': '', 'how': '',
                              'via': rn, 'line': line, 'qual': strs[0]})
            continue
        if simple(rc) in SERVICE_LOADERS and rn.startswith('load') and lits:
            F.injects.append({'cls': n, 'member': name, 'kind': 'call', 'type': lits[0],
                              'how': 'all', 'via': simple(rc), 'line': line, 'qual': ''})
            continue
        if rn in BIND_KEY and ('Bind' in rd or rn.startswith(('register', 'new'))):
            k = lits[-1] if lits else tag
            tag = None
            if k:
                key = k
                open_keys.setdefault(key, False)
                if rn == 'registerComponent':               # (X.class, how to make one)
                    open_keys[key] = True
                    F.bindings[key].append(_bound(key, ('method', n, name), rn, (n, name, line)))
            continue
        if rn in BIND_TO and key:
            t = lits[0] if lits else tag
            tag = None
            if rn == 'toInstance':
                t = typed[0] if typed and typed[0] not in NOT_INJECTED else None
            open_keys[key] = True
            F.bindings[key].append(_bound(key, ('type', t, None) if t else ('method', n, name),
                                          BIND_TO[rn], (n, name, line)))
            continue
        if rn in REGISTER:
            F.stats['instance registrations, type known'] += bool(typed)
            for t in typed:
                if t not in NOT_INJECTED:
                    F.providers.append({'type': t, 'target': ('type', t, None), 'via': rn,
                                        'name': '', 'primary': False, 'at': (n, name, line)})
            continue
        # a class literal and the name of one of its members in one call: reflection by a
        # helper (a code generator, a test utility, a wrapper around getMethod)
        named = False
        if lits and strs and not rc.startswith(('scala.', 'kotlin.')):
            for s in strs:
                for x in lits:           # the owner comes first: (Owner.class, Result.class, "name")
                    what = _member(classes, x, s, ancestors) if x in classes else None
                    if what and (line, s) not in stored:
                        named = True
                        F.reflects.append({'cls': n, 'method': name, 'line': line,
                                           'kind': 'class and name', 'what': what[0],
                                           'tcls': what[1], 'member': s, 'through': rn})
                        break
        wrap = None if named else F.wrappers.get((rc, rn, rd))
        for pos in wrap or ():
            x = args.get(pos)
            # (a class measuring or registering itself says nothing about who uses it)
            if x is not None and x[0] == 'c' and x[1] in classes \
                    and x[1].split('$')[0] != n.split('$')[0]:
                F.reflects.append({'cls': n, 'method': name, 'line': line,
                                   'kind': 'handed to reflective code', 'what': R_CLASS,
                                   'tcls': x[1], 'member': None, 'through': rn,
                                   'certainty': 'suspected'})
        # the full name of a project class as a string
        for s in strs:
            if '$typecreator' in n:      # a Scala type tag, read where the tag is used
                break
            if '.' in s and (s in classes or s in by_dotted):
                F.reflects.append({'cls': n, 'method': name, 'line': line, 'kind': 'class name',
                                   'what': R_CLASS, 'tcls': s if s in classes else by_dotted[s],
                                   'member': None, 'through': rn})
    for k, done in open_keys.items():
        if not done:                     # bind(X.class) alone: X as itself
            F.bindings[k].append(_bound(k, ('type', k, None), 'bind', (n, name, 0)))


def _bound(key, target, via, at):
    return {'type': key, 'target': target, 'via': via, 'name': '', 'primary': False, 'at': at}


def _member(classes, cls, name, ancestors):
    """(method | field, declaring class) if `name` is a member of project class `cls`."""
    if len(name) < 2 or not (name[0].isalpha() or name[0] in '_$'):
        return None
    for c in [cls] + sorted(a for a in ancestors(cls) if a in classes):
        k = classes[c]
        if name in k['methods']:
            return R_METHOD, c
        if name in k['fields']:
            return R_FIELD, c
    return None


def resolve_reflection(classes, F, ancestors=None):
    """Where each reflection fact points: 'project' with the declaring class, 'outside'
    (JDK or a library), or 'missing' (a project class without that member)."""
    by_dotted = {}
    for n in classes:
        by_dotted.setdefault(n.replace('$', '.'), n)

    def anc(n):
        r, todo = [], list(classes[n]['supers']) if n in classes else []
        while todo:
            s = todo.pop(0)
            if s in classes and s not in r:
                r.append(s)
                todo += classes[s]['supers']
        return r
    declares = None
    out = []

    def is_test(n):
        d = classes[n].get('dir') or ''
        return d.endswith('test-classes') or os.sep + 'test' in d[-12:]
    for r in F.reflects:
        if not r.get('guess'):
            out.append(r)
            continue
        if declares is None:
            declares = {R_METHOD: defaultdict(list), R_FIELD: defaultdict(list)}
            for n, c in classes.items():
                for name in c['methods']:
                    declares[R_METHOD][name].append(n)
                for name in c['fields']:
                    declares[R_FIELD][name].append(n)
        cands = declares.get(r['what'], {}).get(r['member'], ())
        if not is_test(r['cls']):
            cands = [c for c in cands if not is_test(c)]
        near = set(r.pop('near'))
        for x in list(near):
            near.update(anc(x))
        close = [c for c in cands if c in near]
        picked = close or cands
        F.stats['reflection name without class: ' + (
            'near' if close else 'no member of that name' if not cands
            else 'by name' if len(cands) <= GUESS_CAP else 'too many')] += 1
        if not picked or len(picked) > GUESS_CAP:
            continue
        for c in picked:
            # likely: its class is one the calling method touches, or no other member
            # of the project has that name
            out.append(dict(r, tcls=c, fanout=len(picked),
                            certainty='likely' if close or len(picked) == 1 else 'suspected'))
    F.reflects[:] = out
    for r in F.reflects:
        t = r['tcls']
        t = t if t in classes else by_dotted.get(t)
        if t is None:
            r['target'] = 'outside'
            continue
        r['tcls'] = t
        if r['what'] in (R_CLASS, R_CTOR) or r['kind'] in ('class and name', 'class name') \
                or r.get('guess'):
            # (found by looking the member up already)
            r['target'] = 'project'
            continue
        for c in [t] + anc(t):
            k = classes[c]
            if (r['what'] == R_METHOD and r['member'] in k['methods']) or \
                    (r['what'] == R_FIELD and r['member'] in k['fields']):
                r['tcls'], r['target'] = c, 'project'
                break
        else:
            r['target'] = 'missing'
    return F


def wire(ex, classes):
    """The facts as relationship rows. Call after cg_bytecode.merge, which leaves its
    lookups (compiled class and member -> graph node) in ex.bytecode_lookup.

    (:Field|:Method|:Type)-[:INJECTS {via, line, qualifier, all, providers}]->(:Type)
        an injection point, or a call that asks a container, and the type it asks for
    (:Field|:Method|:Type)-[:WIRED_TO {via, candidates, when}]->(:Type|:Method)
        the same source and what the code says would be handed to it
    (:Type)-[:PROVIDED_BY {via, line}]->(:Type|:Method)
        a declared binding: the type bound to, or the method that makes or registers it
    (:Method|:Type)-[:REFLECTS {kind, name, line, sites}]->(:Type|:Method|:Field)
        a class or member reached by name
    """
    look = getattr(ex, 'bytecode_lookup', None)
    if not look:
        return
    node_of, methods_of, fields_of = look['node_of'], look['methods_of'], look['fields_of']
    caller_node, member_node, find_member = look['caller_node'], look['member_node'], look['find_member']
    ext_type, is_stale = look['ext_type'], look['is_stale']
    st = ex.stats
    F = resolve_reflection(classes, analyse(
        classes, services_in(ex.bytecode_paths), getattr(ex, 'bytecode_libs', None)))

    def tnode(name, external=True):
        t = node_of.get(name)
        if t is None and external and name not in classes:
            t = ext_type(name)
        return t

    def field_node(cls, name):
        t = node_of.get(cls)
        if t is None:
            return None
        f = fields_of[t].get(name)
        if f is None:
            f, op = find_member(cls, name)
            if op == 'INVOKES':
                f = None
        return f

    def target_node(tg):
        kind, cls, member = tg
        if cls is None:
            return None
        return tnode(cls) if kind == 'type' else caller_node(cls, member) if cls in classes \
            else None

    seen = set()

    def add(typ, s, t, **props):
        if s is None or t is None or (typ, s, t, props.get('via'), props.get('kind')) in seen:
            return False
        seen.add((typ, s, t, props.get('via'), props.get('kind')))
        ex.add_rel(typ, s, t, **{k: v for k, v in props.items() if v not in ('', None, 0, False)})
        st['wiring_' + typ] += 1
        return True

    for i in F.injects:
        if is_stale(i['cls']) or not i['type']:
            continue
        src = field_node(i['cls'], i['member']) if i['kind'] == 'field' else None
        if src is None:
            src = caller_node(i['cls'], i['member']) if i['kind'] != 'field' \
                else node_of.get(i['cls'])
        t = tnode(i['type'])
        ps = i['providers']
        st['wiring_injection_points'] += 1
        st['wiring_injection_points_' + ('one' if len(ps) == 1 else 'several' if ps
                                         else 'no') + '_provider'] += 1
        add('INJECTS', src, t, via=i['via'], line=i['line'], qualifier=i['qual'],
            all=i['how'] == 'all', providers=len(ps))
        for p in ps:
            tg = p['target']
            if tg[0] == 'type' and tg[1] == i['type'] and p.get('at'):
                tg = ('method', p['at'][0], p['at'][1])      # where the instance is handed over
            w = target_node(tg)
            if w != t:                   # the requested type as its own provider says nothing
                add('WIRED_TO', src, w, via=p['via'], candidates=len(ps),
                    when=p.get('when') or '', line=i['line'])
        gs = i.get('guesses') or ()
        if i.get('guess_fanout'):
            st['wiring_injection_points_guessed_' + (
                'one' if len(gs) == 1 else 'several' if gs else 'too_many')] += 1
        for g in gs:                     # no declared provider: the concrete subtypes
            add('WIRED_TO', src, tnode(g), via='subtype', candidates=len(gs),
                certainty='likely' if len(gs) == 1 else 'suspected', line=i['line'])
    have = {(s, t) for s, t, _ in ex.rel_rows['PROVIDED_BY']}
    for key, ps in F.bindings.items():
        for p in ps:
            if p['via'] == 'service-loader':
                continue                 # Exporter.service_providers has them
            tg = p['target']
            if tg[0] == 'type' and tg[1] == key and p.get('at'):
                tg = ('method', p['at'][0], p['at'][1])
            s, t = tnode(key), target_node(tg)
            if (s, t) not in have and s != t:
                add('PROVIDED_BY', s, t, via=p['via'], line=p['at'][2] if p.get('at') else 0)
    for p in F.providers:
        s = tnode(p['type'])
        if p['target'][0] == 'method':
            add('PROVIDED_BY', s, target_node(p['target']), via=p['via'])
        elif p.get('at'):
            add('PROVIDED_BY', s, caller_node(p['at'][0], p['at'][1]), via=p['via'],
                line=p['at'][2])
    sites = Counter()
    rows = {}
    for r in F.reflects:
        if r['target'] != 'project' or is_stale(r['cls']):
            st['wiring_reflection_' + r['target'].replace(' ', '_')] += 1
            continue
        h = r.get('holder')
        if h is None or h[0] == 'method':
            s = caller_node(r['cls'], h[1] if h else r['method'])
        else:
            s = field_node(r['cls'], h[1]) if h[0] == 'field' else None
            s = s or node_of.get(r['cls'])
        tc = r['tcls']
        if r['what'] == R_CLASS or r['kind'] == 'class name':
            t = tnode(tc, False)
        elif r['what'] == R_CTOR:
            t = member_node(tc, '<init>')
        elif r['what'] == R_FIELD:
            t = field_node(tc, r['member']) or node_of.get(tc)
        else:
            t, _ = find_member(tc, r['member'])
            t = t or node_of.get(tc)
        if s is None or t is None:
            continue
        k = (s, t, r['kind'])
        sites[k] += 1
        rows.setdefault(k, r)
    for (s, t, kind), r in rows.items():
        add('REFLECTS', s, t, kind=kind, name=r['member'] or '', line=r['line'],
            sites=sites[(s, t, kind)], through=r.get('through') or '',
            certainty=r.get('certainty') or '', fanout=r.get('fanout') or 0)
    config_references(ex, add)
    for api, n in F.reflection_sites.items():
        st['wiring_reflection_api_sites' + ('_constant' if api.endswith(' constant') else '')] += n
    for k, v in F.stats.items():
        st['wiring_' + k.replace(' ', '_').replace(',', '')] += v
    from cg_bytecode import log
    log('wiring: ' + ', '.join(f'{k[7:]} {v}' for k, v in sorted(st.items())
                               if k.startswith('wiring_')))


def config_references(ex, add):
    """(:File)-[:REFLECTS {kind:'config', line}]->(:Type): the full name of a project type
    in a configuration file or a script (Spring XML, application.conf, a launcher)."""
    types = ex.type_by_fqn
    for fi in ex.files.values():
        if fi.lang or fi.ext not in CONFIG_EXT or '/target/' in '/' + fi.path \
                or '/build/' in '/' + fi.path or os.path.basename(fi.path).startswith('.'):
            continue
        path = os.path.join(ex.repo, fi.path)
        try:
            if os.path.getsize(path) > 1_000_000:
                continue
            with open(path, encoding='utf-8') as f:
                text = f.read()
        except (OSError, UnicodeDecodeError):
            continue
        found = {}
        for m in RE_DOTTED.finditer(text):
            name = m.group(0).replace('$', '.')
            t = types.get(name) if name.rsplit('.', 1)[1][:1].isupper() else None   # not a package
            if t is not None and t not in found:
                found[t] = text.count('\n', 0, m.start()) + 1
        if len(found) > 50:              # a listing of the code base, not configuration
            continue
        for t, line in found.items():
            add('REFLECTS', fi.id, t, kind='config', line=line)
