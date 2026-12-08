"""MCP server (stdio) for the code graph: full Cypher plus a few shortcuts.

It keeps one `relate serve --read-only --mcp stdio` child process warm and talks
JSON-RPC to it. Read-only opens take no lease, so a person can query the same
store from a shell or Neo4j Browser at the same time. When `codegraph index`
swaps in a new store, the child is restarted on the next call.
"""
import difflib
import json
import os
import re
import subprocess
import sys
import threading
import time
import cg_stale


def arg(a, *names):
    """The first of `names` that the call gives, then the names agents use by habit
    (`query`, `fqn`, `method`, ...): a wrong argument name should not read as an empty one."""
    for k in names + ('symbol', 'name', 'query', 'fqn', 'type', 'method', 'class', 'target'):
        v = a.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return ''


def dots(sym):
    """`Type#member` and Rust's `Type::member` as `Type.member`; parameter types stay."""
    head, par, rest = sym.partition('(')
    return head.replace('#', '.').replace('::', '.') + par + rest


RE_RUST_PARAM = re.compile(r"&|::|'\w|\bdyn\b|\bimpl\b|\bmut\b|^\[|\b[iuf](?:8|16|32|64|128|size)\b"
                           r"|\bstr\b|\bbool\b")


def symbol_params(sym):
    """'(Path, String)' for `Type.name(java.nio.file.Path p, String s)`: the parameter
    types as (:Method).params has them. None when the symbol names no parameters."""
    m = re.search(r'\((.*)\)\s*$', sym, re.S)
    if not m:
        return None
    import cg_export
    types = []
    if RE_RUST_PARAM.search(m.group(1)):
        # Rust: `(&str, name: Vec<T>)`; the types are kept as written
        import cg_rust
        for prm in cg_export._java_split_top(m.group(1)):
            prm = ' '.join(prm.split())
            k = cg_rust._top_colon(prm)
            if prm:
                types.append(prm[k + 1:].strip() if k >= 0 else prm)
        return '(' + ', '.join(types) + ')'
    for prm in cg_export._java_split_top(m.group(1)):
        prm = re.sub(r'\s+', ' ', re.sub(r'\bfinal\s+|@\w+\s*', '', prm)).strip()
        if not prm:
            continue
        # `Type name` -> Type; `Map<K, V>` has no name
        head, _, last = prm.rpartition(' ')
        types.append(cg_export.norm_type(head if head and re.fullmatch(r'[\w$]+', last)
                                         and not head.endswith(',') else prm))
    return '(' + ', '.join(types) + ')'

def erased(params):
    """'(Class, String)' for '(Class[T], String)' or '(Class<T>, String)': a parameter
    list without type arguments and package prefixes, for a loose comparison."""
    prev = None
    while prev != params:
        prev, params = params, re.sub(r'<[^<>]*>|\[[^\[\]]+\]', '', params)
    return re.sub(r'[\w$]+\.', '', params).replace(' ', '')


def fits_type_variables(want, have):
    """Whether the parameter list `want` is `have` with something in place of its type
    variables (T, K, V1): what a caller sees of a generic method."""
    w, h = erased(want).strip('()').split(','), erased(have).strip('()').split(',')
    return len(w) == len(h) and any(re.fullmatch(r'[A-Z]\d?', y) for y in h) \
        and all(x == y or re.fullmatch(r'[A-Z]\d?', y) for x, y in zip(w, h))

SUSPECT_INLINE = 5      # guesses shared by more members than this are counted, not listed

SCHEMA = """\
Code graph schema (Relate, full Cypher; read-only).

Nodes
  (:Type)      + one of :Class :Interface :Enum :TypeAlias, + :Java|:Scala|:Kotlin|:Rust, + :Object (Scala object)
               name, fqn (real JVM name, e.g. org.neo4j.kernel.api.KernelTransaction; nested: Outer.Inner),
               path, startLine, endLine, package, artifact (Maven module), language, isTest, doc, superTypes (as written)
  (:Method)    + :Constructor | :Function.  name, fqn (<type fqn>.<name>), signature, returnType,
               path, startLine, endLine, lines, complexity, isTest, doc
  (:Field)     + :Variable (enum constants, locals at type level).  name, fqn, type, path, startLine
  (:File)      path (repo relative; the join key to git), name, extension, package, artifact, language, isTest,
               present (false = only known from git history, e.g. deleted/renamed)
  (:Directory) path, name      (:Package) fqn, name      (:Artifact) name, path, group   (a Maven/Gradle module)
  (:Commit)    sha, subject, authored_at (datetime), files_changed      (:Person) email, name
  (:Annotation) name   (annotations not defined in this repo, e.g. Override, Test)

Relationships
  (:File)-[:DECLARES]->(:Type)                 every type in the file, nested ones too
  (:Type)-[:DECLARES]->(:Method|:Field|:Type)  members and nested types
  (:Type)-[:EXTENDS]->(:Type)   (:Type)-[:IMPLEMENTS]->(:Type)   (:Method)-[:OVERRIDES]->(:Method)
  (:Method)-[:OVERRIDDEN_BY]->(:Method)        OVERRIDES reversed: from an interface/base method to its
        implementations. A call to an interface method may run any of them, so "can A reach B at
        runtime" is a path over -[:INVOKES|OVERRIDDEN_BY]->
  (:Method|:Field|:Type)-[:OVERRIDES_IN_ANONYMOUS {line}]->(:Method)   an anonymous class
        (`new T() { ... }`, no node) written in the source member overrides the method; its
        code and calls are on that member. `ranges` holds first and last line of each such
        override, flat. From class files only.
  (:Method|:Type)-[:INVOKES {line, confidence, strategy}]->(:Method)
        The caller is a :Type for code outside any method: field initializers, static blocks and the
        whole body of a Scala class or object. Do not write (c:Method)-[:INVOKES]-> unless you mean to
        leave those out; the same goes for CREATES, USES, READS and WRITES.
        confidence >= 0.8: resolved with type information. Lower: matched by name (all Scala calls are).
        strategy starting with lsp_ is right 99% of the time; suffix_match is a name guess.
        receiver: the static type the call is made on, from class files (absent for calls known
        only from source). A call to a library method (Iterable.iterator, Map.forEach) says here
        which project type it was made on: (m)-[r:INVOKES]->(:Method {name:'iterator'})
        WHERE r.receiver = 'org.example.Leases'
  (:Method|:Type)-[:CREATES {line}]->(:Type)   constructor call / instantiation
        strategy 'anonymous': an anonymous subclass of the type is created there (they are not nodes)
  (:Method|:Type)-[:USES]->(:Type)             type mentioned in the body or signature
  (:Method|:Type)-[:READS|WRITES]->(:Field)    (:Method)-[:REFERENCES]->(:Method)  method reference, no call
  (:Method|:Type|:Field)-[:ANNOTATED_BY {text}]->(:Type|:Annotation)
  (:Method)-[:THROWS]->(:Type)                 (:Method)-[:TESTS]->(:Method)
  (:File)-[:IMPORTS]->(:Type)                  from the import statements
  (:Type)-[:DEPENDS_ON {weight}]->(:Type)      any of the above, lifted to the enclosing types
  (:Type)-[:PROVIDED_BY {file}]->(:Type)       interface -> implementation registered for
        java.util.ServiceLoader in META-INF/services (also the files generated at build time)
  Dependency injection and reflection (with bytecode; best effort, from annotations and the
  constants passed to calls):
  (:Field|:Method|:Type)-[:INJECTS {via, line, qualifier, all, providers}]->(:Type)
        an injection point and the type it asks for: an @Inject/@Autowired/@Resource/@Context field
        (source is the :Field), such a constructor or method or the only constructor of a Spring
        component (source is the :Method), or a call like getBean(X.class), getInstance(X.class),
        resolveDependency(X.class), ServiceLoader.load(X.class) (via is the method name).
        providers = how many providers the code declares for it; all = a List/Set of them is asked for
  (:Field|:Method|:Type)-[:WIRED_TO {via, candidates, when, certainty, line}]->(:Type|:Method)
        from the same source to what would be handed to it: a component class, a @Bean/@Provides
        method, the target of bind(X.class).to(Y.class), or the method that registers the instance.
        candidates > 1: the code declares several and does not say which; `when` is the
        provider's @Profile or @Conditional..., if it has one. No WIRED_TO where the provider is
        the requested type itself (see INJECTS.providers). via 'subtype' is a guess: nothing
        declares a provider and the target is a concrete subtype (certainty 'likely' when it is
        the only one, 'suspected' when one of up to 10)
  (:Type)-[:PROVIDED_BY {via, line}]->(:Type|:Method)   also: a declared binding. via = bind,
        implemented-by, bean-method, provides-method, satisfyDependency, registerComponent, ...
        The target is the bound type, or the method that makes or registers the instance
  (:Method|:Type)-[:REFLECTS {kind, name, line, sites, through, certainty, fanout}]->(:Type|:Method|:Field)
        certainty is absent when the code names the target as constants. 'likely' and 'suspected'
        are guesses: a member name looked up on a class not known at the call (target: a member
        of that name; fanout = how many members share the guess; 'likely' when its class is one
        the calling method touches), kind 'some member' (the class is known, the name is not),
        kind 'handed to reflective code' (X.class passed to a project method that looks members
        up). kind 'members' = X.class.getDeclaredFields() and the like, on a constant class
        reached by name: Class.forName("a.B"), X.class.getMethod("m"), MethodHandles lookups, field
        updaters (kind = that method); kind 'class and name' = some other call that passes X.class
        and the name of a member of X (a wrapper or a code generator, named in `through`);
        kind 'class name' = the full name of a project class passed as a string;
        kind 'annotation' = named by an annotation, which a framework acts on: @ExtendWith(X.class),
        @Import(X.class), @MethodSource("factory") (`through` is the annotation)
  (:File)-[:REFLECTS {kind:'config', line}]->(:Type)   the type's full name in a configuration
        file or script (xml, properties, yaml, conf, sh, ...)
  (:Package)-[:CONTAINS]->(:Package|:Type)     (:Artifact)-[:CONTAINS]->(:Artifact|:File|:Type)
  (:Directory)-[:CONTAINS]->(:Directory|:File)
  (:Person)-[:AUTHORED]->(:Commit)-[:TOUCHED]->(:File)
        every non-merge commit; counts can be slightly higher than `git log -- <path>`, which simplifies history
  (:File)-[:CO_CHANGED {count}]-(:File)        changed in the same commit `count` times; stored once per pair, match undirected
  Code in field initializers / static blocks is attributed to the enclosing top-level type (source is a :Type).

  Code in lambdas and anonymous classes is attributed to the enclosing method.

With bytecode (`codegraph index --bytecode`; the 'Indexed' line below says whether it is on)
  (:Type {compiled:true})  a class file was read for this type.
  (:Type:External), (:Method:External)   JDK / library symbols that this repo's compiled code extends,
        implements, calls or instantiates. Only fqn, name (and package); no path. Lets you ask who calls
        java.nio.channels.FileChannel.force or who implements java.lang.AutoCloseable.
  origin on INVOKES, CREATES, READS, WRITES, EXTENDS, IMPLEMENTS:
        'both'     in source and confirmed by the compiler's output: certain
        'bytecode' only in the compiled code: certain (source parsing missed it, or the target is external)
        'source'   the caller was compiled but the compiler has no such edge. Rare. Calls matched by
                   name alone are already removed in this case; what is left was resolved through an
                   import or a type and is often a macro or an inlined call
        null       no class file for the source side (e.g. tests when only main classes were given)
  INVOKES.lines       (bytecode) every call site line of this caller/callee pair; `line` is the first
  INVOKES.overloads   for a callee that is not one node per overload (JDK and library methods):
        which overload(s) the call site binds to, e.g. "map(Path, String)"
  INVOKES.candidates  the call fits this many overloads and has an edge to each; the graph could
        not tell which one it is (no class file for the caller). Absent when the edge is certain.
  INVOKES.receiver    static type(s) the method is called on, " | " separated. The edge points at the
        method's declaration, which may sit in a supertype: `node.id()` and `rel.id()` can both point at
        Entity.id, and receiver tells them apart.

Rust (.rs files, labelled :Rust; from rust-analyzer, which `codegraph index` runs)
  (:Type:Rust)  + :Struct (also :Class) | :Trait (also :Interface) | :Enum | :Union | :TypeAlias | :Impl
        fqn is the Rust path with dots: relate_storage.vfs.Vfs. package = the module, artifact = the
        cargo package. An integration test, example, bench or extra binary is a crate of its own:
        pkg.tests.<file>, pkg.examples.<file>, pkg.benches.<file>, pkg.bin.<file>.
        :Impl = an impl block for something that is not a type of this repository (`impl Tr for
        Box<T>`, `impl<T: A> Tr for T`, `impl Tr for &S`): name is the type as written, fqn is
        module.<Box<T> as Tr>. It declares the block's methods.
  (:Method:Rust) + :Function (a free fn) | :Macro (macro_rules!) | :Derived (written by
        #[derive]: Type.clone, at the type's line)
        fqn = <type fqn>.<name> for a method of any impl block of the type, in whatever file.
        Impls of one trait for a type (From<A>, From<B>) share the fqn and differ in params, as
        overloads do. signature starts at the parameter list; params leaves out self.
  (:Field)      + :Variant (enum variant) | :Constant (const) | :Variable (static)
  (:Type)-[:IMPLEMENTS {via}]->(:Type)   `impl Trait for Type`; via 'derive' = #[derive(Trait)]
  (:Type)-[:EXTENDS]->(:Type)            supertraits: `trait A: B`
  (:Method)-[:OVERRIDES]->(:Method)      a method of an `impl Trait for T` block -> the trait's method.
        A call through a generic bound or `dyn Trait` is an INVOKES edge to the trait's method:
        follow -[:INVOKES|OVERRIDDEN_BY]-> to reach the impls.
  INVOKES, CREATES, USES, READS, WRITES, REFERENCES with origin 'compiler': resolved by rust-analyzer.
        INVOKES: a call of a function, method or macro (also inside a macro's arguments).
          implicit:true = not written as a name (an operator, a deref); kept for targets in the
          repository only. strategy 'macro_body', confidence 0.5: a name in the body of a
          macro_rules! definition, matched by name from the :Macro.
          strategy 'question_mark' | 'into' (-> the From::from the conversion runs) and
          'scope_end' (-> the Drop::drop of a local), 'derive' (a derived method -> the same
          method of a field's type), 'auto_deref' (-> the Deref::deref a method call on a
          wrapper goes through): no call is written; inferred from the
          types rust-analyzer gives locals and the signatures. confidence 0.8, or 0.6 when
          one side's type was not known.
          receiver: the type a method is called on: the impl's type, or for a trait's own
          method the type of the receiver where it could be worked out (absent on a
          generic or `dyn` value).
          confirmed:true = the LLVM IR of a build has this direct call (only when the index
          was given one). strategy 'llvm_ir' = only the build has it (a drop, a conversion,
          a call inside a library generic); no line.
        REFERENCES: a function named without a call (passed as a value).
        CREATES: a struct literal `T { .. }` or `Self { .. }`, a tuple struct `T(..)`.
        READS: a field, const, static or enum variant used (a variant in a pattern too).
        WRITES: a field assigned, or initialised in a struct literal.
        lines = every line of the pair, line = the first.
  (:Type:External), (:Method:External)   std and dependency crates: core.option.Option.map
  No origin on an edge of a .rs file: the file was not in what rust-analyzer read (a cfg that is
        off, another target); its nodes and type-resolved calls come from source parsing.
  Not in the graph: `From::from` reached through `.into()` or `?`, `Drop::drop`, a call a
        procedural macro writes.

Overloads: one (:Method) node per declaration. They share `fqn` and `name`, so a match on
  fqn returns every overload, each with its own callers, callees and lines.
  (:Method).params     parameter types as written, e.g. "(Path, String)", Kotlin and Scala
        "(Int, String)"; arity is their number. Null for a Kotlin or Scala method without overloads.
  (:Method).sig        names one node: the fqn, followed by params when the name has overloads.
  (:Method).overloads, overloadCount   all overloads of this name, " | " separated
  JDK and library methods are one node per name.

Known gaps: reflection and dependency injection are edges of their own (REFLECTS, INJECTS,
WIRED_TO, PROVIDED_BY), only where the code names the class or member as a constant or an
annotation, or as a labelled guess (`certainty`), and never INVOKES: a method a framework calls
has no caller; calls from generated code are missing; without bytecode, types from
libraries/JDK are not nodes and a call may point at several overloads (`candidates`).

Examples
  // who calls a method (type-resolved only), with call sites
  MATCH (c:Method)-[r:INVOKES]->(m:Method {fqn:'org.neo4j.io.pagecache.PageCache.map'})
  WHERE r.confidence >= 0.8 RETURN c.fqn, c.path, r.line
  // all implementations of an interface, across modules
  MATCH (i:Type {name:'StorageEngine'})<-[:IMPLEMENTS|EXTENDS]-+(t:Type) RETURN t.fqn, t.artifact
  // does module A depend on module B, and through which types
  MATCH (a:Type {artifact:'neo4j-kernel'})-[d:DEPENDS_ON]->(b:Type {artifact:'neo4j-bolt'})
  RETURN a.fqn, b.fqn, d.weight ORDER BY d.weight DESC
  // files that change together with a class but have no static dependency on it
  MATCH (f:File)-[:DECLARES]->(t:Type {name:'CheckPointerImpl'}), (f)-[cc:CO_CHANGED]-(o:File)-[:DECLARES]->(ot:Type)
  WHERE NOT (ot)-[:DEPENDS_ON]-(t) RETURN o.path, cc.count ORDER BY cc.count DESC LIMIT 20
  // who knows this file
  MATCH (p:Person)-[:AUTHORED]->(c:Commit)-[:TOUCHED]->(:File {path:$path})
  RETURN p.name, count(c) AS commits, max(c.authored_at) AS last ORDER BY commits DESC
  // can this method reach that one at runtime (calls + dynamic dispatch), and how
  MATCH (a:Method {fqn:$from}), (b:Method {fqn:$to})
  MATCH p = SHORTEST 1 (a)(()-[:INVOKES|OVERRIDDEN_BY]->()){1,15}(b) RETURN [n IN nodes(p) | n.fqn]
  // (bytecode) which of our methods end up in a JDK call, through any chain of calls
  MATCH (m:Method)-[:INVOKES|OVERRIDDEN_BY]->+(:Method {fqn:'java.lang.System.exit'})
  RETURN DISTINCT m.fqn LIMIT 50
  // (bytecode) calls of id() on a VirtualNodeValue or any subtype, wherever id() is declared
  MATCH (t:Type)-[:EXTENDS|IMPLEMENTS]->*(:Type {fqn:'org.neo4j.values.virtual.VirtualNodeValue'})
  WITH collect(t.fqn) AS family
  MATCH (c)-[r:INVOKES]->(:Method {name:'id'})
  WHERE any(x IN split(r.receiver, ' | ') WHERE x IN family) RETURN DISTINCT c.fqn, c.path, r.line
  // callers of one overload, and what that overload calls
  MATCH (c)-[r:INVOKES]->(:Method {sig:'org.neo4j.io.pagecache.PageCache.map(Path, String)'})
  RETURN c.fqn, r.line
  // full-text over names and docs
  CALL db.index.fulltext.queryNodes('code_names', 'checkpoint AND lock') YIELD node, score
  RETURN labels(node), node.fqn, score LIMIT 20
"""

INSTRUCTIONS = (
    "A graph of this repository's code (types, methods, calls, inheritance, dependencies) "
    "joined with its git history, queryable with full Cypher. Use it INSTEAD of grep/file reads "
    "to find where things are and what a change affects: `find` to locate a symbol, `usages` "
    "for callers/implementations/dependents (it shows the source of each call site, so you "
    "can edit the callers from its answer), `cypher` for anything else (call `schema` once "
    "first). Results give path:line so you can open exactly the right place. The graph is a "
    "snapshot from index time: when files changed since, each answer ends with a [stale graph] "
    "note naming them. Read those files directly, or call `refresh`. After editing, `impact` "
    "lists what your diff reaches and which tests cover it. `path` finds a chain of calls "
    "from one method to another. `usages` also lists who gets a class from a container "
    "(injection, a resolver asked for a supertype, in Java and Scala) and who reaches a member "
    "by name; a grep for the class name does not find those.")

TOOLS = [
    {'name': 'schema',
     'description': 'Node labels, properties, relationship types and example Cypher queries for '
                    'the code graph, plus what is indexed. Call once before writing Cypher.',
     'inputSchema': {'type': 'object', 'properties': {}}},
    {'name': 'cypher',
     'description': 'Run one read-only Cypher statement against the code graph (full Cypher: '
                    'variable-length and quantified paths, aggregation, subqueries, full-text). '
                    'Returns columns and rows. Prefer returning properties (n.fqn, n.path, '
                    'n.startLine) over whole nodes.',
     'inputSchema': {'type': 'object', 'properties': {
         'query': {'type': 'string', 'description': 'The Cypher statement.'},
         'params': {'type': 'object', 'description': 'Query parameters ($name).'},
         'max_rows': {'type': 'integer', 'description': 'Row cap (default 200).'}},
         'required': ['query']}},
    {'name': 'find',
     'description': 'Locate types, methods or fields by name. Accepts a simple name '
                    '("PageCache"), Type.member ("PageCache.map"), a fully qualified name, or '
                    'free text (falls back to full-text search over names and docs). Returns '
                    'kind, fqn, path:line, and the source of each declaration; a type also '
                    'with its members and direct subtypes. Several matches: all listed first, '
                    'the likeliest (main code, most used) first. Type.member the type lacks: '
                    'says so, with its members of a similar name.',
     'inputSchema': {'type': 'object', 'properties': {
         'name': {'type': 'string'},
         'context': {'type': ['string', 'integer'],
                     'description': 'Source shown with each declaration (the first 5 '
                                    'matches). `statement` (default): the '
                                    'declaration with its comment and annotations; for a type '
                                    'also one line per member. `line`: only its first line. A '
                                    'number N: N lines around it. `block` or `method`: the whole '
                                    'declaration, body included. `none`: the list only.'},
         'output': {'type': 'string', 'enum': ['table', 'grep'],
                    'description': 'How source lines are printed. `table` (default): '
                                   '`  371 | code`. `grep`: `path:371:code`, as `grep -n` '
                                   'prints it.'},
         'kind': {'type': 'string', 'enum': ['any', 'type', 'method', 'field'],
                  'description': 'Restrict the kind (default any).'},
         'limit': {'type': 'integer', 'description': 'Default 20.'}},
         'required': ['name']}},
    {'name': 'usages',
     'description': 'Everything that uses a symbol, i.e. what is affected if it changes. For a '
                    'method: callers with the source of each call site (including calls made '
                    'through the supertype methods it overrides) and its overriders. For a type: subtypes/'
                    'implementors, and the types that depend on it with how (extends, creates, '
                    'calls into, uses, imports), and the injection points and resolver '
                    'lookups that are handed it when they ask for a supertype. For a field: '
                    'readers and writers. Reflection and injection hits carry a certainty; wide '
                    'guesses are counted, not listed. Give a fqn, '
                    'or Type.member, or a simple name. A name that fits a few declarations '
                    'is answered for each, in separate sections; one that fits many, with '
                    'the list to choose from.',
     'inputSchema': {'type': 'object', 'properties': {
         'symbol': {'type': 'string'},
         'receiver': {'type': 'string',
                      'description': 'For a method: only calls made on this type or its subtypes '
                                     '(static receiver type; needs a graph with bytecode). Use it '
                                     'when the method is declared in a supertype shared by '
                                     'unrelated types.'},
         'include_tests': {'type': 'boolean', 'description': 'Include test code (default true).'},
         'path': {'type': 'string',
                  'description': 'Only callers, readers and other users whose file is under '
                                 'this directory (or is this file), e.g. `core/src/main`. '
                                 'Also how to ask for one of several source trees that '
                                 'declare the same class.'},
         'args': {'type': 'integer',
                  'description': 'For a method with overloads: only the overloads with '
                                 'this many parameters. For exactly one, write the symbol '
                                 'with its parameter types: Type.name(int, String).'},
         'context': {'type': ['string', 'integer'],
                     'description': 'Source shown with each call site, so the answer is enough '
                                    'to edit the callers without opening the files. '
                                    '`statement` (default): the statement the call is in. '
                                    '`line`: only its line. A number N: N lines before and '
                                    'after. `block`: the enclosing { } block. `method`: the '
                                    'whole enclosing method. `none`: a table of file:line '
                                    'only.'},
         'output': {'type': 'string', 'enum': ['table', 'grep'],
                    'description': 'How source lines are printed. `table` (default): the '
                                   'file once per caller, then `  371 | code`, the call line '
                                   'marked `>`. `grep`: every line as `grep -n` prints it, '
                                   '`path:371:code` for a call and `path-370-code` for a line '
                                   'around it, so the answer pipes into grep, cut, sed and '
                                   'xargs.'},
         'lines': {'type': 'string', 'enum': ['numbered', 'grep'],
                   'description': 'Older name of `output` (`numbered` is `table`). '
                                  'How source lines are printed. `numbered` (default): the '
                                  'file once per caller, then `  371 | code`, the call line '
                                  'marked `>` among others. `grep`: every line as `grep -n` '
                                  'prints it, `path:371:code` for a call and '
                                  '`path-370-code` for a line around it, so the answer '
                                  'pipes into grep, cut, sed and xargs. Longer: with '
                                  '`block` and `method` fewer callers fit with their source.'},
         'suspected': {'type': 'boolean',
                       'description': 'Also list the wide guesses (a reflective lookup by name '
                                      'that fits more than 5 members). Default: counted only.'},
         'limit': {'type': 'integer', 'description': 'Max rows per section (default 60).'}},
         'required': ['symbol']}},
    {'name': 'hierarchy',
     'description': 'Type hierarchy of a class/interface: all supertypes (transitive) and all '
                    'subtypes/implementations (transitive), with module and path.',
     'inputSchema': {'type': 'object', 'properties': {
         'type': {'type': 'string', 'description': 'Type fqn or simple name.'},
         'limit': {'type': 'integer', 'description': 'Max subtypes listed (default 100).'}},
         'required': ['type']}},
    {'name': 'impact',
     'description': 'What a change reaches. Takes the lines that differ from the indexed '
                    'commit (uncommitted edits included, or the files you name), finds the '
                    'methods, fields and types they fall in, and lists their direct callers, '
                    'everything that reaches them within `depth` calls (through overridden '
                    'supertype methods too), the tests among those, and the modules touched. '
                    'Use it before finishing a change to see what to re-check and which '
                    'tests to run. With `symbol`: the same for a change you have not made yet. '
                    'With `all`: every transitive caller by name, for "what can end up in X".',
     'inputSchema': {'type': 'object', 'properties': {
         'symbol': {'type': 'string',
                    'description': 'A method (Type.name or Type.name(int, String)), field or '
                                   'type to treat as changed, instead of reading the diff.'},
         'files': {'type': 'array', 'items': {'type': 'string'},
                   'description': 'Repo-relative paths. Default: every changed file.'},
         'depth': {'type': 'integer', 'description': 'Call depth upstream (default 3, max 6).'},
         'all': {'type': 'boolean',
                 'description': 'Follow callers to any depth and list every function that '
                                'reaches the change (the transitive callers), not counts.'},
         'overrides': {'type': 'boolean',
                       'description': 'false: follow calls of the declaration itself only, '
                                      'not calls of a supertype or trait method it overrides '
                                      '(default true).'},
         'limit': {'type': 'integer', 'description': 'Max rows per section (default 40).'}}}},
    {'name': 'path',
     'description': 'A chain of calls from one method (or any method of a type) to another: '
                    'the shortest one, each step with its call site. Follows calls and '
                    'continues into the methods that override a called one (anonymous classes '
                    'included), so a chain that goes through an interface is found. When '
                    'calls give no chain it tries an object handed to a library (a Runnable '
                    'given to an executor) and marks that step as assumed. Use it for "how '
                    'does A end up calling B", "can X reach Y". Says so when there is no '
                    'chain within `max_depth` calls.',
     'inputSchema': {'type': 'object', 'properties': {
         'from': {'type': 'string', 'description': 'Start: a method (Type.method or fqn) or a '
                                                   'type (any of its methods).'},
         'to': {'type': 'string', 'description': 'Target: a method or a type.'},
         'max_depth': {'type': 'integer', 'description': 'Longest chain to look for, '
                                                         'override steps included '
                                                         '(default 20, max 40).'},
         'include_tests': {'type': 'boolean', 'description': 'Let the chain pass through '
                                                             'test code (default false).'}},
         'required': ['from', 'to']}},
    {'name': 'refresh',
     'description': 'Rebuild the graph from the current working tree (uncommitted edits '
                    'included) in the background. Returns at once; answers keep coming from '
                    'the old graph until the new one is swapped in, and say so. Use after '
                    'edits when a [stale graph] note names files you need.',
     'inputSchema': {'type': 'object', 'properties': {}}},
]


def _mem_gb():
    """Address-space cap for the graph process, so that one runaway statement cannot take the
    machine down. Default: half of physical memory, at least 4 GB."""
    try:
        return float(os.environ['CODEGRAPH_QUERY_MEM_GB'])
    except (KeyError, ValueError):
        pass
    try:
        return max(4.0, os.sysconf('SC_PHYS_PAGES') * os.sysconf('SC_PAGE_SIZE') / 2 ** 31)
    except (ValueError, OSError):
        return 4.0


def _limit_memory():
    try:
        import resource
        n = int(_mem_gb() * 2 ** 30)
        if n > 0:
            resource.setrlimit(resource.RLIMIT_AS, (n, n))
    except Exception:  # noqa: BLE001 - not available on this platform: run without the cap
        pass


def trace(statement, t0):
    """CODEGRAPH_TRACE_MS=N: statements that took N ms or more, on stderr."""
    ms = os.environ.get('CODEGRAPH_TRACE_MS')
    if ms and (time.time() - t0) * 1000 >= float(ms):
        print(f'[trace] {time.time() - t0:.2f}s {" ".join(statement.split())[:400]}',
              file=sys.stderr, flush=True)


class Relate:
    """One warm read-only relate process, restarted when the store is replaced."""

    def __init__(self, relate_bin, p):
        self.bin = relate_bin
        self.p = p
        self.proc = None
        self.stamp = None
        self.lock = threading.Lock()
        self.rid = 0

    def _stamp(self):
        try:
            return os.stat(self.p['graph']).st_ino, os.stat(self.p['meta']).st_mtime
        except OSError:
            return None

    def _start(self):
        if self.proc is not None:
            try:
                self.proc.stdin.close()
                self.proc.terminate()
            except OSError:
                pass
        if not os.path.isdir(self.p['graph']):
            raise RuntimeError('no graph yet; run `codegraph index` in the repository')
        self.stamp = self._stamp()
        self.proc = subprocess.Popen(
            [self.bin, 'serve', '-d', self.p['graph'], '--read-only', '--mcp', 'stdio'],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env=dict(os.environ, RELATE_TELEMETRY='0'), text=True, bufsize=1,
            preexec_fn=_limit_memory)
        self._rpc('initialize', {'protocolVersion': '2025-06-18', 'capabilities': {},
                                 'clientInfo': {'name': 'codegraph', 'version': '0'}})
        self.proc.stdin.write('{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
        self.proc.stdin.flush()

    def _rpc(self, method, params):
        self.rid += 1
        self.proc.stdin.write(json.dumps({'jsonrpc': '2.0', 'id': self.rid, 'method': method,
                                          'params': params}) + '\n')
        self.proc.stdin.flush()
        while True:
            line = self.proc.stdout.readline()
            if not line:
                raise RuntimeError(
                    'the graph process died on this statement, most likely out of memory '
                    f'(limit {_mem_gb():g} GB, CODEGRAPH_QUERY_MEM_GB). Variable-length paths '
                    'without a direction or an upper bound explode: write -[:T]->{1,6} or '
                    '<-[:T]-+ instead of -[:T*]-, and filter the start node by fqn.')
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if msg.get('id') == self.rid:
                return msg

    def warm(self):
        with self.lock:
            try:
                self._start()
            except Exception:
                self.proc = None

    def query(self, statement, params=None, timeout=60):
        """Returns (columns, rows as lists, elapsed_ms). Raises RuntimeError on failure."""
        with self.lock:
            for attempt in (0, 1):
                try:
                    if self.proc is None or self.proc.poll() is not None or \
                            self._stamp() != self.stamp:
                        self._start()
                    t0 = time.time()
                    msg = self._rpc('tools/call', {'name': 'read_cypher', 'arguments': {
                        'statement': statement, 'parameters': params or {},
                        'timeout_seconds': timeout}})
                    trace(statement, t0)
                    break
                except (OSError, RuntimeError) as e:
                    self.proc = None
                    if attempt:
                        raise RuntimeError(str(e))
        if 'error' in msg:
            raise RuntimeError(msg['error'].get('message', 'error'))
        res = msg['result']
        text = res['content'][0]['text'] if res.get('content') else ''
        if res.get('isError'):
            if text.startswith('Only MATCH queries are allowed'):
                # relate 1.5.0's MCP classifier rejects some pure reads (CALL {} subqueries);
                # the CLI accepts them, and --read-only still makes writes impossible
                return self._cli_query(statement, params or {}, timeout)
            raise RuntimeError(text)
        env = json.loads(text)
        if env.get('error'):
            raise RuntimeError(json.dumps(env['error']))
        cols = env.get('columns', [])
        rows = [[r.get(c) for c in cols] for r in env.get('rows', [])]
        return cols, rows, env.get('elapsed_ms', 0)


def _cli_query(self, statement, params, timeout):
    import tempfile
    args = [self.bin, '-d', self.p['graph'], '--read-only', '--json', '--max-rows', '0']
    tmp = []
    for k, v in params.items():
        f = tempfile.NamedTemporaryFile('w', suffix='.json', delete=False)
        json.dump(v, f)
        f.close()
        tmp.append(f.name)
        args += ['--fetch-params', f'{k}={f.name}']
    try:
        r = subprocess.run(args + [statement], capture_output=True, text=True,
                           timeout=timeout + 30, env=dict(os.environ, RELATE_TELEMETRY='0'))
    finally:
        for t in tmp:
            os.unlink(t)
    try:
        doc = json.loads(r.stdout)
    except ValueError:
        raise RuntimeError((r.stdout + r.stderr).strip()[:1500] or 'query failed')
    if isinstance(doc, dict) and doc.get('error'):
        raise RuntimeError(doc['error'].get('message', 'query failed'))
    data = doc.get('data', []) if isinstance(doc, dict) else doc
    cols = list(data[0].keys()) if data else []
    return cols, [[row.get(c) for c in cols] for row in data], 0


Relate._cli_query = _cli_query


class SharedRelate:
    """One read-only `relate serve --http` per store, shared by every MCP server of the
    repository (CODEGRAPH_SHARED=1). Each server process holds the whole graph in memory
    (about 1.9 GB for neo4j with bytecode), so N agent sessions cost N times that with
    `Relate`, once with this. The first session to need it starts it detached; whoever
    sees a swapped store restarts it; the last session to exit stops it."""

    def __init__(self, relate_bin, p, client=True):
        self.bin, self.p = relate_bin, p
        self.state_file = os.path.join(p['base'], 'server.json')
        self.lock_file = os.path.join(p['base'], 'server.lock')
        self.clients = os.path.join(p['base'], 'clients')
        self.last_use = os.path.join(p['base'], 'server.used')
        self.state = None
        self.started_s = None    # set when this process had to start the server: how long it took
        if not client:   # a short-lived user (the edit hook): use the server, never stop it
            return
        os.makedirs(self.clients, exist_ok=True)
        open(os.path.join(self.clients, str(os.getpid())), 'w').close()
        import atexit
        atexit.register(self.leave)

    _stamp = Relate._stamp

    @staticmethod
    def _alive(pid):
        try:
            os.kill(pid, 0)
            return True
        except (OSError, TypeError):
            return False

    def _read_state(self):
        try:
            with open(self.state_file) as f:
                return json.load(f)
        except (OSError, ValueError):
            return None

    def _usable(self, st):
        return bool(st) and self._alive(st.get('pid')) and \
            tuple(st.get('stamp') or ()) == tuple(self._stamp() or ())

    def _ensure(self):
        st = self._read_state()
        if self._usable(st):
            self.state = st
            return
        import fcntl
        with open(self.lock_file, 'w') as lk:
            fcntl.flock(lk, fcntl.LOCK_EX)
            st = self._read_state()                  # someone else may have just started it
            if self._usable(st):
                self.state = st
                return
            if st and self._alive(st.get('pid')):
                try:
                    os.kill(st['pid'], 15)            # serving a store that was swapped out
                except OSError:
                    pass
            if not os.path.isdir(self.p['graph']):
                raise RuntimeError('no graph yet; run `codegraph index` in the repository')
            import socket
            t_start = time.time()
            with socket.socket() as so:
                so.bind(('127.0.0.1', 0))
                port = so.getsockname()[1]
            stamp = self._stamp()
            log_path = os.path.join(self.p['base'], 'server.log')
            # relate prints its auth token at startup: keep the log to the owner
            log = os.fdopen(os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), 'w')
            os.chmod(log_path, 0o600)            # a log from before this had 0644
            proc = subprocess.Popen(
                [self.bin, 'serve', '-d', self.p['graph'], '--read-only', '--host', '127.0.0.1',
                 '--http', str(port), '--query-timeout-secs', '60'],
                stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True,
                env=dict(os.environ, RELATE_TELEMETRY='0'), preexec_fn=_limit_memory)
            token_file = self.p['graph'] + '.auth-token'
            for _ in range(600):                     # the store opens in a few seconds
                if proc.poll() is not None:
                    raise RuntimeError('the graph server did not start: see ' + log.name)
                try:
                    import urllib.request
                    urllib.request.urlopen(f'http://127.0.0.1:{port}/', timeout=1).read()
                    if os.path.exists(token_file):
                        break
                except OSError:
                    pass
                time.sleep(0.1)
            st = {'pid': proc.pid, 'port': port, 'stamp': list(stamp or ()),
                  'token_file': token_file}
            with open(self.state_file + '.tmp', 'w') as f:
                json.dump(st, f)
            os.replace(self.state_file + '.tmp', self.state_file)
            self.state = st
            self.started_s = time.time() - t_start
            self._touch()
            self._spawn_reaper(proc.pid)

    def _touch(self):
        try:
            with open(self.last_use, 'w'):
                pass
        except OSError:
            pass

    def _spawn_reaper(self, pid):
        """The CLI and the edit hook use the server without being sessions of it, so nothing
        would stop it after them: a detached watcher does, once it has been idle."""
        try:
            subprocess.Popen(
                [sys.executable, '-c',
                 'import sys; sys.path.insert(0, sys.argv[1]); import cg_mcp; '
                 'cg_mcp.reap(sys.argv[2], int(sys.argv[3]))',
                 os.path.dirname(os.path.realpath(__file__)), self.p['base'], str(pid)],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, start_new_session=True)
        except OSError:
            pass

    def warm(self):
        try:
            self._ensure()
        except Exception:  # noqa: BLE001 - the first query reports it
            pass

    def _post(self, statement, params, timeout):
        import base64
        import urllib.error
        import urllib.request
        with open(self.state['token_file']) as f:
            cred = base64.b64encode(f.read().strip().encode()).decode()
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.state['port']}/db/neo4j/query/v2",
            data=json.dumps({'statement': statement, 'parameters': params}).encode(),
            headers={'Content-Type': 'application/json', 'Authorization': 'Basic ' + cred})
        try:
            with urllib.request.urlopen(req, timeout=timeout + 10) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            return json.loads(e.read() or b'{}')

    def query(self, statement, params=None, timeout=60):
        for attempt in (0, 1):
            try:
                self._ensure()
                self._touch()
                t0 = time.time()
                doc = self._post(statement, params or {}, timeout)
                trace(statement, t0)
                break
            except (OSError, ValueError) as e:
                if attempt:
                    raise RuntimeError(
                        f'the graph server failed on this statement ({e}), most likely out of '
                        f'memory (limit {_mem_gb():g} GB, CODEGRAPH_QUERY_MEM_GB). Bound '
                        'variable-length paths: -[:T]->{1,6}, and filter the start node.')
                self.state = None
        if doc.get('errors'):
            msg = '; '.join(x.get('message', '') for x in doc['errors'])
            if msg.strip() == 'internal error':
                # the server says no more; its log does (seen: no memory left for a
                # worker thread under the address-space cap)
                msg = (f"the graph server failed (see {os.path.join(self.p['base'], 'server.log')}). "
                       f'If it ran out of memory, raise CODEGRAPH_QUERY_MEM_GB (now {_mem_gb():g}).')
            raise RuntimeError(msg)
        data = doc.get('data') or {}
        cols = data.get('fields', [])
        return cols, data.get('values', []), (doc.get('timings') or {}).get('elapsed_ms', 0)

    def leave(self):
        """Stop the server when this was its last live session."""
        try:
            os.remove(os.path.join(self.clients, str(os.getpid())))
            live = [c for c in os.listdir(self.clients) if c.isdigit() and self._alive(int(c))]
            st = self._read_state()
            if not live and st and self._alive(st.get('pid')):
                os.kill(st['pid'], 15)
        except OSError:
            pass


def idle_minutes():
    try:
        return float(os.environ.get('CODEGRAPH_IDLE_MIN', '') or 15)
    except ValueError:
        return 15.0


def reap(base, pid, poll=20):
    """Stop the shared graph server `pid` when no MCP session is alive and nothing has
    queried it for CODEGRAPH_IDLE_MIN minutes (default 15). Ends when the server is gone
    or another one has taken its place."""
    idle = idle_minutes() * 60
    alive = SharedRelate._alive
    while True:
        time.sleep(min(poll, max(idle, 0.2)))
        try:
            with open(os.path.join(base, 'server.json')) as f:
                if json.load(f).get('pid') != pid:
                    return
        except (OSError, ValueError):
            return
        if not alive(pid):
            return
        try:
            if any(c.isdigit() and alive(int(c)) for c in os.listdir(os.path.join(base, 'clients'))):
                continue
        except OSError:
            pass
        try:
            used = os.stat(os.path.join(base, 'server.used')).st_mtime
        except OSError:
            used = 0
        if time.time() - used > idle:
            try:
                os.kill(pid, 15)
            except OSError:
                pass
            return


def compact(v):
    """Shrink whole nodes/relationships to what an agent needs."""
    if isinstance(v, dict):
        if v.get('kind') == 'node' or ('labels' in v and 'properties' in v):
            d = {'labels': v.get('labels')}
            d.update(v.get('properties') or {})
            return d
        if v.get('kind') == 'relationship' or ('type' in v and 'start_node' in v):
            d = {'type': v.get('type')}
            d.update(v.get('properties') or {})
            return d
        return {k: compact(x) for k, x in v.items()}
    if isinstance(v, list):
        return [compact(x) for x in v]
    return v


def table(cols, rows, cap=200, total_note=True):
    out = [' | '.join(cols)]
    for r in rows[:cap]:
        out.append(' | '.join('' if x is None else (x if isinstance(x, str) else
                                                     json.dumps(compact(x), ensure_ascii=False,
                                                                separators=(',', ':')))
                              for x in r))
    if len(rows) > cap:
        out.append(f'... {len(rows) - cap} more rows not shown (raise max_rows/limit or '
                   f'narrow the query)')
    elif total_note:
        out.append(f'({len(rows)} row{"s" if len(rows) != 1 else ""})')
    return '\n'.join(out)


USAGES_CANDIDATES = 4        # `usages` of an ambiguous name answers for up to this many declarations
CONTEXT_CHARS = 24000        # source shown per `usages` answer; sites after that are listed bare
DECLARATION_LINES = 30       # a method's declaration with its comment in a `usages` answer
FIND_SOURCE_MATCHES = 5      # `find` shows the source of this many matches
FIND_BLOCK_LINES = 150       # and at most this many lines of one declaration
FIND_MEMBERS = 80            # and of a type's members
FIND_RANK_ROWS = 500         # `find` ranks at most this many declarations of one name
FIND_SIMILAR = 15            # members with a similar name when Type.member has none
CONTEXT_SNIPPET_LINES = 80   # one block/method snippet; longer ones are cut around the call


def find_indexer():
    here = os.path.dirname(os.path.realpath(__file__))
    for c in (os.environ.get('CODEGRAPH_INDEXER'),
              os.path.join(here, '..', 'build', 'c', 'codebase-memory-mcp')):
        if c and os.path.exists(c):
            return os.path.abspath(c)
    import shutil
    return shutil.which('codebase-memory-mcp')


def source_extents(indexer, requests):
    """requests: [(absolute path, line, callee name, window, is constructor)]. One dict per
    request from the indexer's `extents` command (tree-sitter, parsed now, nothing stored):
    status call|moved|line|none, line, stmt/block/method (first, last) or None, calls.
    None when the indexer is missing or fails."""
    if not indexer or not requests:
        return None
    text = ''.join(f'{p}\t{ln}\t{name}\t{win}\t{1 if ctor else 0}\n'
                   for p, ln, name, win, ctor in requests)
    try:
        r = subprocess.run([indexer, 'extents'], input=text, capture_output=True, text=True,
                           timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    rows = [l.split('\t') for l in r.stdout.splitlines()]
    if r.returncode != 0 or len(rows) != len(requests) or any(len(x) != 9 for x in rows):
        return None
    out = []
    for x in rows:
        n = [int(v) for v in x[1:]]
        pair = lambda a, b: (a, b) if a else None  # noqa: E731
        out.append({'status': x[0], 'line': n[0], 'statement': pair(n[1], n[2]),
                    'block': pair(n[3], n[4]), 'method': pair(n[5], n[6]), 'calls': n[7]})
    return out


def decl_line(text, n):
    """From where the graph has a declaration (its first annotation or comment) to the line
    that declares it."""
    k = n
    while k < len(text) and k - n < 20 and re.match(r'\s*(@|//|/\*|\*)', text[k - 1]):
        k += 1
    return k if k - n < 20 else n


def parse_context(v):
    """-> 'none' | 'line' | 'statement' | 'block' | 'method' | int (lines around)."""
    if v is None or v == '':
        return 'statement'
    if isinstance(v, bool):
        return 'statement' if v else 'none'
    if isinstance(v, int) or str(v).strip().lstrip('+').isdigit():
        return max(0, min(int(str(v).strip().lstrip('+')), 50)) or 'line'
    v = str(v).strip().lower()
    if v in ('none', 'line', 'statement', 'block', 'method'):
        return v
    raise ValueError(f'context: {v!r} is not one of statement, line, a number of lines, '
                     'block, method, none')


class Tools:
    def __init__(self, repo, p, db):
        self.repo, self.p, self.db = repo, p, db
        self.copies = self.also = None
        self.candidates = None      # the rows of the last `pick` that was ambiguous
        self._st = (0, None)
        self._last_auto = 0
        # off | commit (default: rebuild when the checkout moved to another commit) | always
        self.auto = os.environ.get('CODEGRAPH_AUTO_REFRESH', 'commit').lower()
        self.cli = False     # answers go to a shell: name commands, not MCP tools
        # source lines as `grep -n` prints them (path:line:text, context lines path-line-text),
        # so that an answer pipes into grep, cut, sed and xargs: `lines` of `usages`, and
        # CODEGRAPH_LINES for the default
        self.grep_default = os.environ.get('CODEGRAPH_LINES', '').lower() == 'grep'
        self.grep_lines = self.grep_default

    # -- staleness
    def meta(self):
        try:
            with open(self.p['meta']) as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def running(self):
        try:
            with open(self.p['lock']) as f:
                lk = json.load(f)
            os.kill(lk['pid'], 0)
            return lk
        except (OSError, ValueError, KeyError):
            return None

    def stale_state(self):
        t, st = self._st
        if st is None or time.time() - t > 3:
            st = cg_stale.state(self.repo, self.meta())
            self._st = (time.time(), st)
        return st

    def start_refresh(self):
        if self.running():
            return False
        me = os.path.join(os.path.dirname(os.path.realpath(__file__)), 'codegraph')
        os.makedirs(self.p['base'], exist_ok=True)
        with open(self.p['refresh_log'], 'w') as lg:
            subprocess.Popen([me, 'refresh', self.repo], stdin=subprocess.DEVNULL, stdout=lg,
                             stderr=lg, start_new_session=True)
        return True

    def took(self):
        s = ((self.meta().get('timings') or {}).get('total_s'))
        return f'about {s:.0f}s last time' if s else 'duration unknown'

    def stale_note(self, text):
        """The [stale graph] paragraph for an answer, starting a rebuild if configured."""
        try:
            st = self.stale_state()
        except Exception:  # noqa: BLE001 - never fail an answer over the staleness check
            return ''
        src_only = cg_stale.source_only_note(
            self.meta(), [f for f in ((self.meta().get('bytecode_stale_files') or [])
                                      + (self.meta().get('bytecode_uncompiled_files') or [])
                                      + (self.meta().get('rust_uncovered_files') or []))
                          if f in text])
        failed = ''
        try:
            with open(os.path.join(self.p['base'], 'last_index.json')) as f:
                last = json.load(f)
            if not last['ok'] and not self.running():
                failed = (f"[rebuild failed] The last rebuild failed: {last['error']}. Answers "
                          f"come from the graph before it; `refresh` may fail the same way "
                          f"until that is fixed. Log: {self.p['refresh_log']}")
        except (OSError, ValueError, KeyError):
            pass
        if not st['stale']:
            return '\n\n'.join(x for x in (src_only, failed) if x)
        run = self.running()
        # a command is a new process each time: it must not start the same failing
        # rebuild on every call
        if not run and not (self.cli and failed) and (
                self.auto == 'always' or (self.auto == 'commit' and st['head'] != st['commit'])):
            last = (self.meta().get('timings') or {}).get('total_s') or 60
            if time.time() - self._last_auto > max(60, 3 * last):
                self._last_auto = time.time()
                if self.start_refresh():
                    run = {'started': time.time()}
        if run:
            hint = (f'A rebuild is running ({time.time() - run["started"]:.0f}s so far, '
                    f'{self.took()}); this note disappears when it is in.')
        else:
            hint = (f'Run `codegraph refresh` to rebuild ({self.took()}).' if self.cli else
                    f'Call `refresh` to rebuild in the background ({self.took()}).')
        mentioned = [f for f in st['files'] if f in text]
        if st['files'] and self.meta().get('bytecode_inputs'):
            hint += (' A rebuild re-reads the class files as they are: build first if the '
                     'compiled edges of the changed files matter.')
        return '\n\n'.join(x for x in (cg_stale.describe(st, mentioned, hint), src_only, failed)
                           if x)

    def impact(self, a):
        limit = int(a.get('limit') or 40)
        depth = max(1, min(int(a.get('depth') or 3), 6))
        every = bool(a.get('all'))
        if every:
            depth = 200                 # until nothing new is reached
        follow = a.get('overrides') is not False
        commit = self.meta().get('commit')
        if not commit:
            return 'The graph has no indexed commit (not a git repository): cannot diff.'
        sym = arg(a)
        picked = None
        if sym:
            # "what would a change to X reach", before the edit: the same answer as for a
            # diff that touches X
            row, err = self.pick(sym, ('Method', 'Field', 'Type'))
            if err:
                return err
            _, picked, _ = self.db.query(
                'MATCH (n {fqn:$f}) WHERE (n:Method OR n:Field OR n:Type) '
                'AND ($p IS NULL OR n.params = $p) '
                # a library method has no source here, but its callers do
                'AND (n.startLine IS NOT NULL OR n:Method) '
                'RETURN labels(n), coalesce(n.sig, n.fqn), n.path, n.startLine, '
                'coalesce(n.endLine, n.startLine)', {'f': row[1], 'p': row[6]})
            if not picked:
                return f'{row[1]} has no source in this repository.'
        hunks = {} if picked else cg_stale.changed_lines(self.repo, commit)
        st = self.stale_state()
        want = [f.lstrip('./') for f in a.get('files') or []]
        new = [] if picked else [f for f in st['files']
                                 if f not in hunks and (not want or f in want)]
        if want:
            hunks = {f: h for f, h in hunks.items() if f in want}
        if not hunks and not new and not picked:
            return (f'Nothing differs from the indexed commit {commit[:10]}. For what a change '
                    'to one method, field or type would reach, give `symbol`.')
        _, rows, _ = self.db.query(
            'MATCH (n) WHERE n.path IN $p AND (n:Method OR n:Field OR n:Type) '
            'AND n.startLine IS NOT NULL '
            # a method by its sig: a change to one overload is not a change to the others
            'RETURN labels(n), coalesce(n.sig, n.fqn), n.path, n.startLine, '
            'coalesce(n.endLine, n.startLine)',
            {'p': sorted(hunks)}, )
        members, types, loose = {}, {}, []
        for path, hs in sorted(hunks.items()):
            here = [r for r in rows if r[2] == path]
            for lo, hi in hs:
                hit = [r for r in here if r[3] <= hi and r[4] >= lo]
                inner = [r for r in hit if 'Type' not in r[0]]
                for r in inner:
                    members[r[1]] = r
                if not inner:
                    outer = sorted((r for r in hit if 'Type' in r[0]), key=lambda r: r[4] - r[3])
                    if outer:
                        types[outer[0][1]] = outer[0]
                    else:
                        loose.append(f'{path}:{lo}')
        for r in picked or ():
            (types if 'Type' in r[0] else members)[r[1]] = r
        out = [f'Change against the indexed commit {commit[:10]}: {len(hunks)} file(s) in the '
               f'graph, {sum(len(h) for h in hunks.values())} hunk(s).'] if not picked else [
               f'If {sym} changed (nothing is read from the working tree):']
        if new:
            out.append(f'Not in the graph (new or not indexed), so nothing known about them: '
                       f'{", ".join(new[:15])}{" ..." if len(new) > 15 else ""}')
        if members:
            out.append(f'\nChanged members ({len(members)}):')
            out.append(table(['kind', 'member', 'at'],
                             [[self.kind_of(r[0]), r[1], self.at(r[2], r[3])]
                              for r in sorted(members.values(), key=lambda r: r[1])], limit))
        if types:
            out.append(f'\nChanged outside any member (declaration, imports of the type body, '
                       f'initialisers) ({len(types)}):')
            out.append(table(['type', 'at'], [[r[1], self.at(r[2], r[3])]
                                              for r in sorted(types.values(), key=lambda r: r[1])], limit))
        if loose:
            out.append(f'\nLines outside any indexed declaration: {", ".join(loose[:10])}')
        ms = sorted(members)
        if ms:
            sup = []
            ret = '''RETURN DISTINCT coalesce(c.sig, c.fqn), c.path,
                       coalesce(c.isTest, false) OR c.path CONTAINS '/test/',
                       type(r), coalesce(m.sig, m.fqn), min(r.line)'''
            step = 'MATCH (c)-[r:INVOKES|OVERRIDDEN_BY]->(m:Method) WHERE m.sig IN $m ' + ret
            if not follow:
                step = step.replace('|OVERRIDDEN_BY', '')
            fields = 'MATCH (c)-[r:READS|WRITES]->(m:Field) WHERE m.fqn IN $m ' + ret
            seen, frontier, direct, reach = set(ms), ms, [], {}
            for d in range(1, depth + 1):
                if not frontier or len(reach) >= 20000:
                    break
                _, rows, _ = self.db.query(step, {'m': frontier}, timeout=60)
                if d == 1:                 # only the changed members can be fields
                    rows = rows + self.db.query(fields, {'m': frontier}, timeout=60)[1]
                nxt = []
                for fqn, path, is_test, typ, of, line in rows:
                    if d == 1 and typ != 'OVERRIDDEN_BY' and fqn not in members:
                        direct.append([fqn, f'{path}:{line}', of])
                    if fqn in seen or not fqn:
                        continue
                    seen.add(fqn)
                    nxt.append(fqn)
                    if typ == 'OVERRIDDEN_BY':
                        if d == 1:
                            sup.append(fqn)
                    else:
                        reach[fqn] = (path or '', is_test)
                frontier = nxt
            if sup:        # calls bound to the supertype declaration land here at run time
                _, rows, _ = self.db.query(step.replace('|OVERRIDDEN_BY', ''), {'m': sup})
                direct += [[fqn, f'{path}:{line}', 'via ' + of]
                           for fqn, path, _, _, of, line in rows if fqn not in members]
            direct.sort(key=lambda r: ('/test/' in r[1], r[0]))
            out.append(f'\nDirect callers / readers / writers ({len(direct)}):')
            if direct:
                out.append(table(['user', 'site', 'of'], direct, limit))
            mods, tests = {}, {}
            for fqn, (path, is_test) in reach.items():
                if is_test:
                    tests[path] = tests.get(path, 0) + 1
                else:
                    mod = path.split('/src/')[0] if '/src/' in path else os.path.dirname(path)
                    mods[mod] = mods.get(mod, 0) + 1
            how = 'calls through overridden supertype methods included' if follow else \
                'calls of this declaration only, not of a supertype method it overrides'
            out.append(f'\nReached {"at any depth" if every else f"within {depth} calls"} '
                       f'upstream ({how}): {sum(mods.values())} non-test callers in '
                       f'{len(mods)} module(s), {sum(tests.values())} test methods in '
                       f'{len(tests)} test file(s){" (stopped at 20000)" if len(reach) >= 20000 else ""}.')
            if mods:
                out.append(table(['module', 'callers'],
                                 sorted(mods.items(), key=lambda kv: -kv[1]), limit, total_note=False))
            if every:
                rows = sorted([f, pth] for f, (pth, t) in reach.items() if not t)
                out.append(f'\nEvery non-test function that reaches the change ({len(rows)}):')
                out.append(table(['function', 'file'], rows, max(limit, 5000)))
            if tests:
                out.append(f'\nTest files that reach the change ({len(tests)}):')
                out.append(table(['test file', 'methods'],
                                 sorted(tests.items(), key=lambda kv: -kv[1]), limit))
        if types:
            cols, rows, _ = self.db.query('''
                MATCH (c:Type)-[d:DEPENDS_ON]->(t:Type) WHERE t.fqn IN $t
                RETURN t.fqn AS type, count(c) AS dependents,
                       count(DISTINCT c.artifact) AS modules ORDER BY dependents DESC''',
                                          {'t': sorted(types)})
            if rows:
                out.append('\nTypes depending on the changed types (use `usages` for the list):')
                out.append(table(cols, rows, limit, total_note=False))
        out.append('\n[Line numbers are those of the indexed commit. Reflection, DI and calls '
                   'the graph does not have are not counted.]')
        return '\n'.join(out)

    def refresh(self, a):
        run = self.running()
        if run:
            return (f'A rebuild is already running ({time.time() - run["started"]:.0f}s so '
                    f'far, {self.took()}). Answers come from the old graph until it is in.')
        self._st = (0, None)
        st = self.stale_state()
        self.start_refresh()
        what = 'The graph was already current; rebuilding anyway. ' if not st['stale'] else ''
        return (f'{what}Rebuild started in the background ({self.took()}). Answers keep '
                'coming from the old graph, with a [stale graph] note, until it is swapped in.')

    # -- helpers
    def resolve(self, sym, kinds=('Type', 'Method', 'Field'), limit=25):
        """Find candidate nodes for a user-given symbol. Returns rows
        [labels, fqn, path, startLine, signature, isTest]."""
        sym = dots(sym.strip())
        want = symbol_params(sym)
        sym = sym.split('(')[0]
        lab = '|'.join(kinds)
        ret = ('RETURN labels(n) AS labels, n.fqn AS fqn, n.path AS path, n.startLine AS line, '
               'coalesce(n.signature, "") AS signature, coalesce(n.isTest, false) AS isTest, '
               'n.params AS params ')
        # the repository's own code before JDK and library members of the same name
        order = 'ORDER BY isTest, path IS NULL, size(fqn), size(coalesce(path, "")), path, line LIMIT $limit'
        steps = ['n.fqn = $s']
        if '.' not in sym:
            steps.append('n.name = $s')
        else:
            steps.append('n.name = $last AND n.fqn ENDS WITH $dots')
            # Scala: Foo.bar written for a member of object Foo, Foo$.bar in the graph
            steps.append("n.name = $last AND ('.' + replace(n.fqn, '$', '')) ENDS WITH $dots")
            # Kotlin: Foo.bar written for a companion member, Foo.Companion.bar in the graph
            steps.append('n.name = $last AND n.fqn ENDS WITH $comp')
        P = {'s': sym, 'last': sym.rsplit('.', 1)[-1], 'dots': '.' + sym, 'limit': limit,
             'comp': '.' + '.Companion.'.join(sym.rsplit('.', 1)), 'want': want}
        for cond in steps:
            # `name(Type, ...)`: that overload, when the graph has it. Asked for in the
            # statement: filtered afterwards, the row limit would cut the matches off.
            for w in (('AND n.params = $want ',) if want is not None else ()) + ('',):
                cols, rows, _ = self.db.query(f'MATCH (n:{lab}) WHERE {cond} {w}{ret}{order}', P)
                if rows and not w and want is not None:
                    # `(Class, String)` for `(Class[T], String)`: without type arguments
                    P2 = dict(P, limit=500)
                    _, more, _ = self.db.query(f'MATCH (n:{lab}) WHERE {cond} {ret}{order}', P2)
                    loose = [r for r in more if r[6] and erased(r[6]) == erased(want)]
                    if loose:
                        return loose[:limit]
                if rows:
                    return rows
        return []

    @staticmethod
    def kind_of(labels):
        for k in ('Constructor', 'Macro', 'Method', 'Variant', 'Field', 'Trait', 'Struct',
                  'Union', 'Impl', 'Interface', 'Enum', 'Class', 'TypeAlias', 'Type'):
            if k in labels:
                return k.lower()
        return (labels or ['?'])[0].lower()

    @staticmethod
    def at(path, line):
        return f'{path}:{line}' if path else '(external: JDK/library, no source in this repo)'

    def fmt_candidates(self, rows):
        return '\n'.join(f'{self.kind_of(r[0])} {r[1]}{(r[6] or r[4]) if "Method" in r[0] else ""}  '
                         f'{self.at(r[2], r[3])}' for r in rows)

    def pick(self, sym, kinds):
        self.candidates = None
        rows = self.resolve(sym, kinds)
        if not rows:
            return None, f'No symbol matches {sym!r}. Try `find` with part of the name.'
        want = symbol_params(sym)
        if want is not None and any(r[6] is not None for r in rows) \
                and not any(r[6] == want or erased(r[6] or '') == erased(want) for r in rows):
            # (SerializerProvider, Object) for a declared (SerializerProvider, T)
            loose = [r for r in rows if r[6] is not None and fits_type_variables(want, r[6])]
            if loose:
                rows, want = loose, loose[0][6]
                sym = sym.split('(')[0] + want
        if want is not None and any(r[6] is not None for r in rows) \
                and not any(r[6] == want or erased(r[6] or '') == erased(want) for r in rows):
            return None, (f'No overload of {sym.split("(")[0]} takes {want}. The graph has:\n'
                          + self.fmt_candidates(rows))
        if len(rows) > 1:
            name = dots(sym).split('(')[0]
            groups = {}                    # overloads of one method are one answer
            for r in rows:
                groups.setdefault((r[1], 'Method' in r[0]), []).append(r)
            exact = [k for k in groups if k[0] == name]
            nontest = [k for k, g in groups.items() if not g[0][5]]
            if len(groups) == 2 and len({k[0] for k in groups}) == 1:
                # a field and a method of one name (`size` and `size()`): the method is
                # asked for with parentheses, the field without
                meth = '(' in sym
                key = next(k for k in groups if k[1] == meth)
                o = next(iter(groups[next(k for k in groups if k[1] != meth)]))
                self.also = (f'[also] {key[0]} is also a '
                             + ('field' if meth else f'method: ask for `{key[0]}()`')
                             + f' ({self.at(o[2], o[3])}).')
                groups = {key: groups[key]}
            if len(groups) == 2 and not any(k[1] for k in groups):
                # Scala: a trait or class and its companion object, Foo and Foo$
                a, b = sorted(groups, key=lambda k: len(k[0]))
                if b[0] == a[0] + '$':
                    groups = {a: groups[a]}
            if len(groups) > 1 and len(exact) == 1:
                groups = {exact[0]: groups[exact[0]]}
            elif len(groups) > 1 and len(nontest) == 1:
                groups = {nontest[0]: groups[nontest[0]]}
            if len(groups) > 1:
                self.candidates = rows     # `usages` answers for each when they are few
                return None, (f'{sym!r} is ambiguous ({len(rows)} matches). Call again with '
                              f'one of these fqns:\n' + self.fmt_candidates(rows))
            rows = next(iter(groups.values()))
            # one declaration in several source trees (a platform flavour, a cross-built
            # module, a copied sample): edges are kept by name, so the answer is for all
            where = sorted({r[2] for r in rows if r[2]
                            and (r[6] == rows[0][6] or 'Method' not in r[0])})
            if len(where) > 1 and len({(r[6], r[2]) for r in rows}) == len(rows):
                self.copies = (f'[copies] {rows[0][1]} is declared in {len(where)} files with '
                               'the same qualified name: ' + ', '.join(where[:6])
                               + (' ...' if len(where) > 6 else '')
                               + '. The graph tells them apart by path only; the answer '
                                 'above covers all of them. Give `usages` a `path` for '
                                 'the users in one tree, or filter on `path` in `cypher`.')
            if want is not None and all(r[6] == rows[0][6] for r in rows):
                return rows[0], None       # one overload, declared more than once
            if len(rows) > 1:              # every overload: no single signature or params
                r = list(rows[0])
                r[4], r[6] = '', None
                return r, None
        return rows[0], None

    # -- tools
    def schema(self, a):
        out = [SCHEMA]
        try:
            with open(self.p['meta']) as f:
                meta = json.load(f)
            out.append(f"Indexed: {meta.get('repo')} at commit {str(meta.get('commit'))[:12]} "
                       f"({meta.get('indexed_at')}); {meta.get('nodes')} nodes, "
                       f"{meta.get('relationships')} relationships.")
            nl = meta.get('nodes_by_label') or {}
            out.append('Node counts: ' + ', '.join(f'{k} {v}' for k, v in sorted(
                nl.items(), key=lambda kv: -kv[1])[:18]))
            rl = meta.get('relationships_by_type') or {}
            out.append('Relationship counts: ' + ', '.join(f'{k} {v}' for k, v in sorted(
                rl.items(), key=lambda kv: -kv[1])[:22]))
        except (OSError, ValueError):
            pass
        return '\n'.join(out)

    def cypher(self, a):
        q = a.get('query') or a.get('statement') or ''
        cols, rows, ms = self.db.query(q, a.get('params') or a.get('parameters') or {})
        out = table(cols, rows, int(a.get('max_rows') or 200))
        if not rows:
            # a relationship type the graph does not have matches nothing, silently
            used = {t for m in re.finditer(r'\[\s*\w*\s*:\s*([A-Za-z_|:\s]+?)\s*[\]*{]', q)
                    for t in re.split(r'[|:\s]+', m.group(1)) if t}
            if used:
                if getattr(self, 'rel_types', None) is None:
                    try:
                        _, tr, _ = self.db.query('MATCH ()-[r]->() RETURN DISTINCT type(r)')
                        self.rel_types = {r[0] for r in tr}
                    except RuntimeError:
                        self.rel_types = set()
                unknown = sorted(used - self.rel_types) if self.rel_types else []
                if unknown:
                    out += ('\n\n[no such relationship type] ' + ', '.join(unknown)
                            + '. Calls are INVOKES; the graph has: '
                            + ', '.join(sorted(self.rel_types)) + '.')
        return out

    def find(self, a):
        name = arg(a, 'name')
        if not name:
            return 'Give `name`: a simple name, Type.member, fully qualified name or free text.'
        if '::' in name and re.fullmatch(r'[\w:]+(\(.*\))?', name):
            name = dots(name)               # Rust: Type::member
        try:
            mode = parse_context(a.get('context'))
        except ValueError as e:
            return str(e)
        err = self.set_output(a)
        if err:
            return err
        kind = a.get('kind') or 'any'
        limit = int(a.get('limit') or 20)
        kinds = {'type': ('Type',), 'method': ('Method',), 'field': ('Field',)}.get(
            kind, ('Type', 'Method', 'Field'))
        words = ' ' in name.split('(')[0]          # free text; `a.B.c(int, String)` is a symbol
        rows = self.resolve(name, kinds, FIND_RANK_ROWS) if not words else []
        total = len(rows)
        rows = self.rank_matches(rows)[:limit]
        how = 'exact'
        if not rows and not words and '.' in name.split('(')[0] and kinds != ('Type',):
            # Type.member where the type exists: its member, an inherited one, or none
            ans = self.find_member(name, kinds, mode)
            if ans:
                return ans
        if not rows and not words:
            lab = '|'.join(kinds)
            cols, rows, _ = self.db.query(
                f'MATCH (n:{lab}) WHERE toLower(n.name) CONTAINS toLower($s) '
                'RETURN labels(n), n.fqn, n.path, n.startLine, coalesce(n.signature, ""), '
                'coalesce(n.isTest, false) AS t, n.params ORDER BY t, n.path IS NULL, size(n.name), n.fqn '
                'LIMIT $limit',
                {'s': name.split('(')[0].rsplit('.', 1)[-1], 'limit': limit})
            how = 'name contains'
        if not rows:
            # words only: the full-text syntax gives meaning to ( ) : " * and the like
            q = ' '.join(re.findall(r'[\w$]+', name))
            if not q:
                return f'Nothing found for {name!r}.'
            cols, rows, _ = self.db.query(
                "CALL db.index.fulltext.queryNodes('code_names', $q) YIELD node, score "
                'WHERE any(l IN labels(node) WHERE l IN $kinds) '
                'RETURN labels(node), node.fqn, node.path, node.startLine, '
                'coalesce(node.signature, ""), coalesce(node.isTest, false), node.params '
                'LIMIT $limit',
                {'q': q, 'kinds': list(kinds), 'limit': limit})
            how = 'full-text'
        if not rows:
            return f'Nothing found for {name!r}.'
        if len(rows) == 1:
            out = f'1 match ({how}):'
        else:
            many = (f'{len(rows)} of {total}{"+" if total >= FIND_RANK_ROWS else ""}'
                    if how == 'exact' and total > len(rows) else str(len(rows)))
            out = (f'{many} matches ({how}'
                   + ('; main code and the most used first' if how == 'exact' else '') + '):')
            # every candidate first, so that the start of the answer names them all
            out += '\n' + self.fmt_candidates(rows)
        if mode == 'none':
            return out if len(rows) > 1 else out + '\n' + self.fmt_candidates(rows)
        budget = [12000]
        for r in rows[:FIND_SOURCE_MATCHES]:
            src = self.find_source(r, mode, budget)
            out += f'\n\n{self.fmt_candidates([r])}' + (f'\n{src}' if src else '')
        if len(rows) > FIND_SOURCE_MATCHES:
            out += (f'\n\nSource of the first {FIND_SOURCE_MATCHES} only; ask for one of the '
                    'others by its full name.')
        return out

    @staticmethod
    def test_like(path):
        """A path in test code or a test-support module (src/test, cypher-testing,
        test-utils, testFixtures), where isTest is often not set."""
        return bool(path) and any(re.search(r'(^|[-_.])test', d.lower()) or d in ('it', 'jmh')
                                  for d in path.split('/')[:-1])

    def rank_matches(self, rows):
        """Several declarations of one name, the likeliest first: the repository's main code,
        then its test code, then libraries; within each, the most used (incoming calls, uses,
        subtypes, reads, overrides, and its members). One query."""
        if len(rows) < 2:
            return rows
        keys = [[r[1], r[2] or '', r[3] or 0] for r in rows]
        try:
            _, sc, _ = self.db.query(
                'UNWIND $ks AS k MATCH (n:Type|Method|Field) WHERE n.fqn = k[0] '
                'AND coalesce(n.path, "") = k[1] AND coalesce(n.startLine, 0) = k[2] '
                'RETURN k[0], k[1], k[2], max(COUNT { ()-[:INVOKES|USES|EXTENDS|IMPLEMENTS|'
                'CREATES|READS|WRITES|OVERRIDES]->(n) } + COUNT { (n)-[:DECLARES]->() })',
                {'ks': keys})
        except RuntimeError:
            sc = []
        score = {(f, p, ln): c or 0 for f, p, ln, c in sc}
        order = sorted(range(len(rows)), key=lambda i: (
            not rows[i][2], bool(rows[i][5]) or self.test_like(rows[i][2]),
            -score.get(tuple(keys[i]), 0), i))
        return [rows[i] for i in order]

    def find_member(self, name, kinds, mode):
        """`find Type.member` with no declaration of that name: the member a supertype
        declares, or, when there is none, that the type has no such member and which of its
        members have a similar name. None when the type does not resolve either."""
        owner, member = dots(name).split('(')[0].rsplit('.', 1)
        if not owner or not member:
            return None
        types = self.rank_matches(self.resolve(owner, ('Type',), 50))
        if not types:
            return None
        t = types[0]
        short = owner.rsplit('.', 1)[-1]
        others = sorted({r[1] for r in types[1:] if r[1] != t[1] and r[1] != t[1] + '$'})
        lab = '|'.join(k for k in kinds if k != 'Type')
        # what the type and its supertypes declare (the Scala companion object too)
        _, ms, _ = self.db.query(
            'MATCH (t:Type) WHERE t.fqn IN [$t, $t + "$"] '
            'MATCH p = (t)-[:EXTENDS|IMPLEMENTS]->*(s:Type)-[:DECLARES]->(m) '
            f'WHERE (m:{lab}) '
            'RETURN DISTINCT labels(m), m.fqn, m.path, m.startLine, coalesce(m.signature, ""), '
            'coalesce(m.isTest, false), m.params, m.name, min(length(p)) AS d '
            'ORDER BY d, m.path IS NULL, m.startLine LIMIT 3000', {'t': t[1]})
        note = (f'\n[also] {len(others)} other type(s) named {short}: '
                + ', '.join(others[:6]) + (' ...' if len(others) > 6 else '')
                + '; ask for one by its full name.') if others else ''
        hit = [r for r in ms if r[7] == member]
        if hit:
            d = hit[0][8]
            hit = [r for r in hit if r[8] == d]
            out = (f'{short} ({t[1]}) does not declare {member}; it inherits it from '
                   f'{hit[0][1].rsplit(".", 1)[0]}:{note}\n'
                   + self.fmt_candidates([r[:7] for r in hit]))
            if mode != 'none':
                budget = [12000]
                for r in hit[:FIND_SOURCE_MATCHES]:
                    src = self.find_source(r[:7], mode, budget)
                    out += f'\n\n{self.fmt_candidates([r[:7]])}' + (f'\n{src}' if src else '')
            return out
        parts = [w.lower() for w in re.findall(r'[A-Z]?[a-z0-9]+|[A-Z]+(?![a-z])', member)
                 if len(w) >= 3] or [member.lower()]
        low = member.lower()

        fit = {}
        for n in {(r[7] or '').lower() for r in ms}:
            # a part of the name in common, one name inside the other, or a close spelling
            fit[n] = (sum(1 for w in parts if w in n)
                      + (2 if len(n) >= 3 and (n in low or low in n) else 0)
                      + (2 if difflib.SequenceMatcher(None, n, low).ratio() >= 0.8 else 0))
        seen, near = set(), []
        for r in sorted(ms, key=lambda r: (-fit[(r[7] or '').lower()], r[8], r[7] or '')):
            if fit[(r[7] or '').lower()] and (r[1], r[6]) not in seen:
                seen.add((r[1], r[6]))
                near.append(r)
        out = f'{short} ({t[1]}) has no member {member}, declared or inherited.'
        if not near:
            return out + f' No member has a similar name; its members: `find {t[1]}`.' + note
        out += note + '\nMembers with a similar name:'
        for r in near[:FIND_SIMILAR]:
            out += f'\n{self.fmt_candidates([r[:7]])}'
            text, ln = self.read_source(r[2], r[3])
            if text is not None:
                k = decl_line(text, ln)
                out += '\n' + self.src_line(r[2], k, text[k - 1].strip(), True, False)
        if len(near) > FIND_SIMILAR:
            out += f'\n... {len(near) - FIND_SIMILAR} more'
        return out

    def set_output(self, a):
        """`output` (table|grep), or its older name `lines` (numbered|grep)."""
        style = str(a.get('output') or a.get('lines') or '').strip().lower()
        if style not in ('', 'table', 'numbered', 'grep'):
            return f'output: {style!r} is not one of table, grep'
        self.grep_lines = style == 'grep' if style else self.grep_default
        return None

    def read_source(self, path, line):
        """(lines of the file as indexed, the line now) or (None, None): a file edited since
        indexing is read where its lines still map to the indexed ones."""
        if not path or not line:
            return None, None
        try:
            if path in self.stale_state()['files']:
                h = cg_stale.line_hunks(self.repo, self.meta().get('commit'), [path]).get(path)
                if h is None:
                    return None, None
                line, exact, _ = cg_stale.map_line(h, line)
                if not exact:
                    return None, None
            with open(os.path.join(self.repo, path), errors='replace') as f:
                text = f.read().split('\n')
        except Exception:  # noqa: BLE001 - the answer does not depend on it
            return None, None
        return (text, line) if line <= len(text) else (None, None)

    def find_source(self, r, mode, budget):
        """The source of one `find` match at the level `mode`."""
        labels, fqn, path, line = r[0], r[1], r[2], r[3]
        if mode == 'statement':
            out = [self.declaration_source(path, line, budget)]
            if 'Type' in labels:
                out.append(self.type_outline(fqn, path, budget))
            return '\n'.join(x for x in out if x)
        text, line = self.read_source(path, line)
        if text is None:
            return ''
        line = decl_line(text, line)
        if mode == 'line':
            a = b = line
        elif isinstance(mode, int):
            a, b = max(1, line - mode), min(len(text), line + mode)
        else:                      # block, method: the whole declaration
            _, rows, _ = self.db.query(
                'MATCH (n {fqn:$f}) WHERE n.path = $p AND n.startLine = $l '
                'RETURN max(n.endLine)', {'f': fqn, 'p': path, 'l': r[3]})
            end = rows[0][0] if rows and rows[0][0] else None
            if end is None:        # a field: to the end of its statement
                end = r[3]
                while end < len(text) and not re.search(r';\s*(//.*)?$', text[end - 1]):
                    end += 1
            a, b = min(r[3], line), min(len(text), max(end, line))
        more = b - a + 1 - FIND_BLOCK_LINES
        if more > 0:
            b = a + FIND_BLOCK_LINES - 1
        out = [self.src_line(path, n, text[n - 1], n == line, b > a) for n in range(a, b + 1)]
        if more > 0:
            out.append(f'       ... {more} more lines, to {b + more}')
        size = sum(len(x) + 1 for x in out)
        if size > budget[0]:
            return ''
        budget[0] -= size
        return '\n'.join(out)

    def type_outline(self, fqn, path, budget):
        """A type's members, one source line each, and its direct subtypes."""
        _, rows, _ = self.db.query(
            'MATCH (t:Type {fqn:$f})-[:DECLARES]->(m) WHERE (m:Method OR m:Field) '
            'AND m.path = $p AND m.startLine IS NOT NULL '
            'RETURN DISTINCT m.startLine ORDER BY m.startLine', {'f': fqn, 'p': path})
        out = []
        text, _ = self.read_source(path, 1)
        if rows and text is not None:
            out.append(f'Members ({len(rows)}):')
            for (n,) in rows[:FIND_MEMBERS]:
                if n is None or n > len(text):
                    continue
                k = decl_line(text, n)
                out.append(self.src_line(path, k, text[k - 1].rstrip(), True, False))
            if len(rows) > FIND_MEMBERS:
                out.append(f'       ... {len(rows) - FIND_MEMBERS} more members')
        _, subs, _ = self.db.query(
            'MATCH (s:Type)-[:EXTENDS|IMPLEMENTS]->(t:Type {fqn:$f}) '
            'RETURN s.fqn ORDER BY coalesce(s.isTest, false), s.fqn', {'f': fqn})
        if subs:
            names = ', '.join(x[0] for x in subs[:10])
            out.append(f'Direct subtypes ({len(subs)}): {names}'
                       + (', ...' if len(subs) > 10 else '')
                       + (' (all: codegraph hierarchy)' if self.cli else ' (all: `hierarchy`)'))
        size = sum(len(x) + 1 for x in out)
        if size > budget[0]:
            return ''
        budget[0] -= size
        return '\n'.join(out)

    def _endpoints(self, sym):
        """A method (each of its overloads, or the one the symbol names), or every method
        of a type: ({sig: (path, line)}, description, error)."""
        row, err = self.pick(sym, ('Type',))       # a type name also names its constructor
        if err:
            row, err = self.pick(sym, ('Method',))
        if err and err.startswith('No symbol') and '.' in sym:
            # Type.member where a supertype of Type declares the member
            owner, member = dots(sym).split('(')[0].rsplit('.', 1)
            trow, _ = self.pick(owner, ('Type',))
            if trow:
                _, rows, _ = self.db.query(
                    'MATCH p = (t:Type)-[:EXTENDS|IMPLEMENTS]->+(s:Type)'
                    '-[:DECLARES]->(m:Method {name:$n}) WHERE t.fqn IN [$t, $t + "$"] '
                    'RETURN m.fqn ORDER BY length(p) LIMIT 1',   # the Scala object too
                    {'t': trow[1], 'n': member})
                if rows:
                    row, err = self.pick(rows[0][0], ('Method',))
        if err:
            return None, None, err
        labels, fqn, path, line, sig, _ = row[:6]
        if 'Method' in labels:
            _, rows, _ = self.db.query(
                'MATCH (m:Method {fqn:$f}) WHERE $p IS NULL OR m.params = $p '
                'RETURN m.sig, m.path, m.startLine', {'f': fqn, 'p': row[6]})
            return ({r[0]: (r[1], r[2]) for r in rows if r[0]},
                    rows[0][0] if len(rows) == 1 and rows[0][0] else fqn, None)
        _, rows, _ = self.db.query(
            'MATCH (t:Type {fqn:$t})-[:DECLARES]->(m:Method) RETURN m.sig, m.path, m.startLine',
            {'t': fqn})
        if not rows:
            return None, None, f'{fqn} declares no methods in the graph.'
        return {r[0]: (r[1], r[2]) for r in rows}, f'any method of {fqn}', None

    def path(self, a):
        depth = max(1, min(int(a.get('max_depth') or 20), 40))
        tests = bool(a.get('include_tests'))
        if not (a.get('from') or a.get('source') or a.get('start')) or \
                not (a.get('to') or a.get('target') or a.get('end')):
            return 'Give `from` and `to`: methods (Type.method or fqn) or types.'
        src, src_desc, err = self._endpoints(a.get('from') or a.get('source') or a.get('start'))
        if err:
            return 'from: ' + err
        dst, dst_desc, err = self._endpoints(a.get('to') or a.get('target') or a.get('end'))
        if err:
            return 'to: ' + err
        tf = '' if tests else ('AND NOT coalesce(b.isTest, false) '
                               'AND NOT coalesce(b.path, "") CONTAINS "/test/" ')
        # by sig, not fqn: a chain may not enter one overload and leave by another
        step = ('MATCH (a:Method)-[r:INVOKES|OVERRIDDEN_BY]->(b:Method) WHERE a.sig IN $f ' + tf +
                'RETURN a.sig, type(r), b.sig, a.path, min(r.line), b.path, b.startLine')
        head = f'From {src_desc}\nto   {dst_desc}'
        # a type as the target: a method that creates it has reached it (`new T(...)` is a
        # CREATES edge; a Scala primary constructor is not a method in the graph)
        made = {}
        if dst_desc.startswith('any method of '):
            _, rows, _ = self.db.query(
                'MATCH (c:Method)-[r:CREATES]->(:Type {fqn:$t}) RETURN c.sig, c.path, min(r.line)',
                {'t': dst_desc[len('any method of '):]})
            made = {r[0]: (r[1], r[2]) for r in rows if r[0]}
            head += ', or where it is created'
            dst = dict(dst, **{k: None for k in made})
        # an anonymous class is no node; its code is in the member it is written in
        anon = ('MATCH (a:Method)<-[r:OVERRIDES_IN_ANONYMOUS]-(b:Method) WHERE a.sig IN $f ' + tf +
                'RETURN a.sig, "ANON", b.sig, b.path AS at, min(r.line), b.path, b.startLine')
        # written at type level (a Scala `implicit val x = new Foldable { }` belongs to the
        # type or the field): go on with what that type or field calls
        anon_t = ('MATCH (a:Method)<-[r:OVERRIDES_IN_ANONYMOUS]-(c) WHERE a.sig IN $f '
                  'AND NOT c:Method MATCH (c)-[i:INVOKES]->(b:Method) '
                  'WHERE any(l IN coalesce(i.lines, [i.line]) WHERE any(k IN '
                  'range(0, size(r.ranges) / 2 - 1) WHERE l >= r.ranges[2 * k] '
                  'AND l <= r.ranges[2 * k + 1])) ' + tf +
                  'RETURN a.sig, "ANONT " + c.fqn, b.sig, c.path AS at, min(r.line), b.path, '
                  'b.startLine')
        # a hand-off: the method creates an object of a class that extends a library type,
        # and a method of that class that nothing in the repository calls (Runnable.run
        # given to an executor). An assumption, tried only when calls alone find no chain.
        handoff = ('MATCH (a:Method)-[r:CREATES]->(t:Type)-[:DECLARES]->(b:Method) '
                   'WHERE a.sig IN $f AND b.name <> t.name ' + tf +
                   'AND EXISTS { (t)-[:EXTENDS|IMPLEMENTS]->(:External) } '
                   'AND NOT EXISTS { ()-[:INVOKES]->(b) } AND NOT EXISTS { (b)-[:OVERRIDES]->() } '
                   'RETURN a.sig, "HANDOFF", b.sig, a.path, min(r.line), b.path, b.startLine')

        # Rust: a function named without a call is handed to whoever calls it later
        # (`.map(parse)`, a table of fn pointers in a const that the method reads)
        passes = ('MATCH (a:Method)-[r:REFERENCES]->(b:Method:Rust) WHERE a.sig IN $f ' + tf +
                  'RETURN a.sig, "PASSES", b.sig, a.path, min(r.line), b.path, b.startLine')
        passes_f = ('MATCH (a:Method)-[:READS]->(c:Field)-[r:REFERENCES]->(b:Method:Rust) '
                    'WHERE a.sig IN $f ' + tf +
                    'RETURN a.sig, "PASSES " + c.fqn, b.sig, c.path, min(r.line), b.path, '
                    'b.startLine')

        # the methods some anonymous class overrides: few, read once per graph
        key = self.meta().get('indexed_at')
        if getattr(self, '_anon_targets', (0,))[0] != key:
            _, rows, _ = self.db.query(
                'MATCH ()-[:OVERRIDES_IN_ANONYMOUS]->(a:Method) RETURN DISTINCT a.sig')
            self._anon_targets = (key, {r[0] for r in rows})
        anon_targets = self._anon_targets[1]
        hit = next((f for f in src if f in dst), None)
        prev, where, frontier, d = {f: None for f in src}, dict(src), list(src), 0

        def expand(q, sigs):
            nonlocal hit
            nxt = []
            for i in range(0, len(sigs), 2000):
                _, rows, _ = self.db.query(q, {'f': sigs[i:i + 2000]}, timeout=60)
                for afqn, typ, bfqn, apath, line, bpath, bline in rows:
                    if not bfqn or bfqn in prev:
                        continue
                    prev[bfqn] = (afqn, typ, apath, line)
                    where[bfqn] = (bpath, bline)
                    nxt.append(bfqn)
                    if bfqn in dst and (hit is None or (bfqn in made and hit not in made)):
                        hit = bfqn
            return nxt

        def search():
            nonlocal frontier, d
            while hit is None and frontier and d < depth and len(prev) < 200000:
                d += 1
                over = [f for f in frontier if f in anon_targets]
                frontier = expand(step, frontier)
                if over:
                    frontier += expand(anon, over) + expand(anon_t, over)

        search()
        for _ in range(3):
            if hit is not None or len(prev) >= 200000:
                break
            # no chain of calls: go on from the objects handed off by anything reached
            handed = expand(handoff, list(prev)) + expand(passes, list(prev)) \
                + expand(passes_f, list(prev))
            if not handed:
                break
            frontier, d = handed, max(0, d - 5)
            search()
        if hit is None:
            why = (f'within {depth} steps' if frontier else 'at any depth: the search ran out '
                   f'of callees after {d} calls')
            # callers of the target, and of what it overrides (a call through the interface)
            _, sups, _ = self.db.query(
                'MATCH (m:Method)-[:OVERRIDES]->+(s:Method) WHERE m.sig IN $t '
                'RETURN DISTINCT s.sig', {'t': list(dst)[:500]})
            _, callers, _ = self.db.query(
                'MATCH (c:Method)-[r:INVOKES]->(m:Method) WHERE m.sig IN $t '
                'WITH c, m, min(r.line) AS line, '
                '     coalesce(c.isTest, false) OR c.path CONTAINS "/test/" AS test '
                'RETURN c.sig, c.path + ":" + toString(line), m.sig ORDER BY test, c.sig LIMIT 15',
                {'t': (list(dst) + [r[0] for r in sups])[:500]})
            bc = self.meta().get('options', {}).get('bytecode')
            rust = any((v[0] or '').endswith('.rs') for v in list(where.values())[:50] if v)
            if rust:
                msg = (f'{head}\n\nNo chain of calls {why} ({len(prev)} methods reached'
                       f'{"" if tests else ", test code excluded"}). Not in the graph: a '
                       'conversion or drop whose types could not be worked out, a derived '
                       'method reached through a collection, and what '
                       'a procedural macro writes. One missing call is enough to break a '
                       'chain: try `path` to one of the callers of the target, then read the '
                       'code in between.')
            else:
              msg = (f'{head}\n\nNo chain of calls {why} ({len(prev)} methods reached'
                   f'{"" if tests else ", test code excluded"}). Reflection and dependency '
                   'injection are not calls in the graph (see REFLECTS, INJECTS and WIRED_TO in '
                   '`schema`)'
                   + ('' if bc else ', and without class files it lacks some calls (often '
                                    'those inside lambdas or on the result of another call)')
                   + '. One missing call is enough to break a chain: try `path` to one of '
                     'the callers of the target, then read the code in between.')
            if callers:
                msg += '\n\nCallers of the target or of a method it overrides:\n' + table(
                    ['caller', 'site', 'calls'], callers, 15)
            else:
                msg += '\n\nThe target has no callers in the graph.'
            return msg
        chain = []
        cur = hit
        while prev[cur] is not None:
            afqn, typ, apath, line = prev[cur]
            chain.append((afqn, typ, apath, line, cur))
            cur = afqn
        chain.reverse()
        calls = sum(1 for c in chain if c[1] == 'INVOKES' or c[1].startswith('ANONT '))
        hands = sum(1 for c in chain if c[1] == 'HANDOFF' or c[1].startswith('PASSES'))
        over = len(chain) - calls - hands
        out = [head, '', f'Shortest chain: {calls} call(s)'
               + (f', {over} step(s) into an overriding method' if over else '')
               + (f', {hands} hand-off(s)' if hands else '')
               + f' ({len(prev)} methods looked at).', '']
        if hands:
            out[3:3] = ['No chain of calls alone. This one assumes a hand-off: an object is '
                        'created and a library calls it later (an executor, a listener), or '
                        'a function is passed as a value and called by what receives it. '
                        'Check that step in the code.']
        first = chain[0][0] if chain else hit
        out.append(f'{first}  {self.at(*where.get(first, (None, None)))}')
        for afqn, typ, apath, line, bfqn in chain:
            if typ == 'INVOKES':
                out.append(f'  calls {bfqn}  at {apath}:{line}' if apath and line
                           else f'  calls {bfqn}')
            elif typ.startswith('PASSES'):
                via = f' (in {typ[7:]})' if typ[7:] else ''
                out.append(f'  passes {bfqn} as a value{via}'
                           + (f'  at {apath}:{line}' if apath and line else '')
                           + '  (hand-off, assumed: whatever receives it calls it)')
            elif typ == 'HANDOFF':
                out.append(f'  creates the object whose {bfqn} a library calls later'
                           + (f'  at {apath}:{line}' if apath and line else '')
                           + '  (hand-off, assumed: nothing in the repository calls it)')
            elif typ == 'ANON':
                out.append(f'  is overridden in an anonymous class written in {bfqn}'
                           + (f'  at {apath}:{line}' if apath and line else '')
                           + '  (the call above may land there at run time)')
            elif typ.startswith('ANONT '):
                out.append(f'  is overridden in an anonymous class written in {typ[6:]}'
                           + (f'  at {apath}:{line}' if apath and line else '')
                           + '  (the call above may land there at run time)')
                out.append(f'  which calls {bfqn}')
            else:
                out.append(f'  is overridden by {bfqn}  {self.at(*where.get(bfqn, (None, None)))}'
                           '  (the call above may land here at run time)')
        if hit in made:
            mp, ml = made[hit]
            out.append(f'  creates {dst_desc[len("any method of "):]}'
                       + (f'  at {mp}:{ml}' if mp and ml else ''))
        return '\n'.join(out)


    def src_line(self, path, n, text, hit, mark=True):
        """One line of source in an answer. `hit`: the line the answer is about (a call, a
        signature); `mark`: there are other lines around it to tell it from."""
        if self.grep_lines:
            return f'{path}:{n}:{text}' if hit else f'{path}-{n}-{text}'
        return f'{">" if hit and mark else " "}{n:5} | {text}'

    def declaration_source(self, path, line, budget):
        """The lines that declare a method, with the comment above it: what an agent has to
        see to change the signature, so that it does not have to open the file for it.
        `line` is where the graph has the declaration (its first annotation, if any)."""
        if not path or not line:
            return ''
        try:
            if path in self.stale_state()['files']:
                h = cg_stale.line_hunks(self.repo, self.meta().get('commit'), [path]).get(path)
                if h is None:
                    return ''
                line, exact, _ = cg_stale.map_line(h, line)
                if not exact:
                    return ''          # edited since indexing: the stale note names the file
            with open(os.path.join(self.repo, path), errors='replace') as f:
                text = f.read().split('\n')
        except Exception:  # noqa: BLE001 - the answer does not depend on it
            return ''
        if line > len(text):
            return ''
        a = b = line
        while b < len(text) and b - line < DECLARATION_LINES and not re.search(
                r'[{;=]\s*(//.*)?$', text[b - 1]):         # to the end of the signature
            b += 1
        up = a - 1
        while up >= 1 and text[up - 1].strip().startswith('@'):    # annotations above it
            up -= 1
        a = up + 1
        if up >= 1 and text[up - 1].rstrip().endswith('*/'):       # the comment above those
            top = up
            while top > 1 and '/*' not in text[top - 1] and up - top < 200:
                top -= 1
            if '/*' in text[top - 1]:
                a = top
        keep = list(range(a, b + 1))
        cut = len(keep) - DECLARATION_LINES
        if cut > 0:                    # a long comment: its start and the signature
            keep = keep[:8] + keep[8 + cut:]
        out, prev = [], None
        for n in keep:
            if prev is not None and n != prev + 1:
                out.append(f'       ... lines {prev + 1}-{n - 1} not shown')
            out.append(self.src_line(path, n, text[n - 1], n >= line,
                                     len(keep) > b - line + 1))
            prev = n
        size = sum(len(x) + 1 for x in out)
        if size > budget[0]:
            return ''
        budget[0] -= size
        return '\n'.join(out)

    def site_context(self, rows, name, ctor, mode, budget):
        """Source for call sites. rows: [(head, path, [lines])], one per caller, in the order
        to show. Returns text; `budget` is a one-element list of characters left, shared by
        the sections of one answer."""
        meta = self.meta()
        try:
            stale = set(self.stale_state()['files'])
        except Exception:  # noqa: BLE001 - context must not fail over the staleness check
            stale = set()
        paths = sorted({p for _, p, _ in rows if p})
        hunks = {}
        if meta.get('commit') and stale & set(paths):
            hunks = cg_stale.line_hunks(self.repo, meta['commit'], sorted(stale & set(paths)))
        reqs, where = [], []
        for i, (_, path, lines) in enumerate(rows):
            for ln in lines:
                now, exact, win = ln, True, 0
                if path in stale:
                    h = hunks.get(path, [])
                    if h is None:
                        continue                      # file deleted since indexing
                    now, exact, span = cg_stale.map_line(h, ln)
                    # an unchanged line is where the diff says; a changed one: look for the
                    # call in the lines that replaced it, not further
                    win = 0 if exact else max(span - 1, 0)
                    if not exact and span == 0:
                        now = 0                       # removed: nothing to show
                reqs.append((os.path.join(self.repo, path), now, name, win, ctor))
                where.append((i, ln, exact))
        ext = source_extents(getattr(self, 'indexer', None) or find_indexer(), reqs)
        files = {}

        def src(path):
            if path not in files:
                try:
                    with open(os.path.join(self.repo, path), errors='replace') as f:
                        files[path] = f.read().split('\n')
                except OSError:
                    files[path] = None
            return files[path]

        # per caller: ranges to print, the call lines in them, notes
        per = {i: {'ranges': [], 'marks': set(), 'notes': []} for i in range(len(rows))}
        for k, (i, ln, exact) in enumerate(where):
            path, d = rows[i][1], per[i]
            e = ext[k] if ext else None
            text = src(path)
            if text is None:
                continue
            if e is None:                             # no indexer: the stored line as it is
                at = reqs[k][1]
                rng = (at, at) if mode in ('line', 'statement', 'block', 'method') \
                    else (at - mode, at + mode)
            elif e['status'] == 'none' or (not exact and e['status'] != 'moved'
                                           and e['status'] != 'call'):
                if exact and path not in stale:
                    # the file is as indexed: the compiler put the call there itself
                    d['notes'].append(
                        f'line {ln} is past the end of the file: the call comes with the '
                        'body of an inline function this one calls' if ln > len(text) else
                        f'not written on line {ln}: the call comes from an inline function '
                        'or generated code')
                else:
                    d['notes'].append(f'line {ln} of the indexed version: edited since, the '
                                      'call was not found near it')
                continue
            else:
                at = e['line']
                if mode == 'line':
                    rng = (at, at)
                elif isinstance(mode, int):
                    rng = (at - mode, at + mode)
                else:
                    # a field initializer has no method, a field no block: the next smaller
                    order = ('method', 'block', 'statement')
                    rng = next((e[m] for m in order[order.index(mode):] if e.get(m)), (at, at))
                if not exact:
                    d['notes'].append(f'line {ln} when indexed was edited since; the call '
                                      f'is on line {at} now')
                elif at != ln and path in stale:
                    d['notes'].append(f'line {ln} when indexed is line {at} now')
                if e['status'] == 'line' and name:
                    # Scala: `f(a) { block }` is compiled as a call after the block, so the
                    # stored line is inside the block and the name a few lines above it
                    pat = re.compile(r'(?<![\w$])' + re.escape(name) + r'(?![\w$])')
                    here = path.endswith('.rs')
                    up = None if here else next(
                        (j for j in range(at - 1, max(at - 15, 0), -1)
                         if j <= len(text) and pat.search(text[j - 1])), None)
                    if here:
                        pass        # Rust: the line is rust-analyzer's: a call written in a
                        #             macro's arguments, `Self { }`, a name that is no call
                    elif up:
                        rng, at = (min(up, rng[0]), max(at, rng[1])), up
                    else:
                        d['notes'].append(f'no call of {name} parsed on line {at}; showing '
                                          'what is there')
                if e['calls'] > 1 and mode in ('statement', 'line'):
                    d['notes'].append(f'{e["calls"]} calls of {name} in the statement at '
                                      f'line {e["statement"][0]}')
            rng = (max(1, rng[0]), min(len(text), rng[1]))
            d['marks'].add(at)
            d['ranges'].append(rng)
        out, bare = [], 0
        for i, (head, path, lines) in enumerate(rows):
            d = per[i]
            merged = []
            for a, b in sorted(d['ranges']):
                if merged and a <= merged[-1][1] + 1:
                    merged[-1][1] = max(merged[-1][1], b)
                else:
                    merged.append([a, b])
            text = src(path) if path else None
            block = []
            for j, (a, b) in enumerate(merged):
                if j and a > merged[j - 1][1] + 1 and mode not in ('line', 'statement'):
                    block.append('       ...')
                keep = range(a, b + 1)
                marked = any(n not in d['marks'] for n in keep)   # else every line is a call
                if b - a + 1 > CONTEXT_SNIPPET_LINES:  # long method: the lines around each call
                    near = set()
                    for m in d['marks']:
                        if a <= m <= b:
                            near.update(range(max(a, m - 15), min(b, m + 15) + 1))
                    near.update(range(a, min(b, a + 2) + 1))
                    keep = sorted(near)
                prev = None
                for n in keep:
                    if prev is not None and n != prev + 1:
                        block.append(f'       ... lines {prev + 1}-{n - 1} not shown')
                    block.append(self.src_line(path, n, text[n - 1], n in d['marks'], marked))
                    prev = n
                if keep and prev != b:
                    block.append(f'       ... lines {prev + 1}-{b} not shown')
            notes = [f'  ({x})' for x in dict.fromkeys(d['notes'])]
            size = sum(len(x) + 1 for x in block)
            if block and size > budget[0]:
                bare += 1
                at = ','.join(str(x) for x in lines)
                out.append(f'{head}  {path}:{at}  [source not shown]')
                continue
            budget[0] -= size
            if not block:
                at = ','.join(str(x) for x in lines)
                out.append(f'{head}  {self.at(path, at) if path else ""}'.rstrip())
            else:
                out.append(head if self.grep_lines else f'{head}  {path}')
                out.extend(block)
            out.extend(notes)
        if bare:
            out.append(f'[{bare} caller(s) listed without source: the answer was getting long. '
                       'Ask again with a narrower `context` (statement or line), with '
                       '`include_tests: false`, or read those lines.]')
        if ext is None and reqs and mode not in ('line',) and not isinstance(mode, int):
            out.append('[the indexer binary was not found, so the statement around a call '
                       'could not be looked up: the stored line is shown as it is]')
        return '\n'.join(out)

    def usages(self, a):
        sym = arg(a, 'symbol')
        if not sym:
            return 'Give `symbol`: a fqn, Type.member, or a simple name.'
        try:
            mode = parse_context(a.get('context'))
        except ValueError as e:
            return str(e)
        err = self.set_output(a)
        if err:
            return err
        row, err = self.pick(sym, ('Type', 'Method', 'Field'))
        recv, inherited = (a.get('receiver') or '').strip(), ''
        if err and err.startswith('No symbol') and '.' in dots(sym) \
                and not sym.rstrip(')').endswith('('):
            # Type.member where the member is declared in a supertype of Type
            owner, member = dots(sym).split('(')[0].rsplit('.', 1)
            trow, _ = self.pick(owner, ('Type',))
            if trow:
                _, rows, _ = self.db.query(
                    'MATCH p = (t:Type)-[:EXTENDS|IMPLEMENTS]->+(s:Type)'
                    '-[:DECLARES]->(m:Method {name:$n}) WHERE t.fqn IN [$t, $t + "$"] '
                    'RETURN m.fqn ORDER BY length(p) LIMIT 1',   # the Scala object too
                    {'t': trow[1], 'n': member})
                if rows:
                    row, err = self.pick(rows[0][0], ('Method',))
                    recv = recv or trow[1]
                    inherited = (f'{trow[1]} does not declare {member} itself; it comes from '
                                 f'{rows[0][0]}.')
        if err and self.candidates:
            return self.usages_each(sym, a, self.candidates, recv, inherited, mode) or err
        if err:
            return err
        return self.usages_of(a, row, recv, inherited, mode, [CONTEXT_CHARS])

    def usages_each(self, sym, a, rows, recv, inherited, mode):
        """`usages` for a name that fits a few declarations: one section for each, in one
        answer. None when there are too many, so that the caller answers with the list."""
        decls = {}                 # one declaration in several source trees is one section
        for r in rows:
            decls.setdefault((r[1], 'Method' in r[0], r[6]), []).append(r)
        # a simple type name also fits the constructors: the types are what was asked for,
        # and their answer lists the constructor calls under "Instantiated in"
        types = {k[0] for k, v in decls.items() if 'Type' in v[0][0]}
        ctors = [k for k, v in decls.items()
                 if 'Constructor' in v[0][0] and k[0].rsplit('.', 1)[0] in types]
        if types and len(ctors) == len(decls) - len(types):
            for k in ctors:
                del decls[k]
        else:
            ctors = []
        skipped = 0
        if a.get('args') is not None:
            # `args`: only the overloads with this many parameters, where the graph knows
            import cg_export

            def fits(k):
                return not k[1] or k[2] is None or \
                    len(cg_export._java_split_top(k[2].strip()[1:-1])) == int(a['args'])
            keep = {k: v for k, v in decls.items() if fits(k)}
            if keep:
                skipped, decls = len(decls) - len(keep), keep
        n = len(decls)
        if n > USAGES_CANDIDATES:
            return None
        kinds = {self.kind_of(v[0][0]) for v in decls.values()}
        what = 'constructors' if kinds == {'constructor'} else \
            'methods' if kinds <= {'method', 'constructor'} else \
            'fields' if kinds == {'field'} else \
            'types' if not kinds & {'method', 'constructor', 'field'} else 'declarations'
        users = {'methods': 'a caller listed in one section does not call the others',
                 'constructors': 'a caller listed in one section does not call the others',
                 'fields': 'a reader or writer listed in one section does not touch the others',
                 }.get(what, 'what uses one does not use the others')

        def name(k):
            return k[0] + ((k[2] or '') if k[1] else '')
        first = next(iter(decls))
        if n == 1 and not skipped:
            # one type and its constructors: the type is the answer
            text = self.usages_of(a, decls[first][0], recv, inherited, mode, [CONTEXT_CHARS])
            if ctors and not text.startswith('receiver: '):
                text += (f'\n\nThis is the type. For the calls of one constructor ask for '
                         f'`{name(ctors[0])}`.')
            return text
        out = [f'{sym!r} matches {n} different {what}'
               + (f' with {a["args"]} parameter(s) ({skipped} more with another number are '
                  'left out)' if skipped else '')
               + f'. This is {n} answers in one: a section for each, headed "=== 1 of {n}" to '
                 f'"=== {n} of {n}". They are not one result: {users}. For one of them only, '
                 f'call again with its fqn as in the section header, e.g. `{name(first)}`.'
               if n > 1 else
               f'{sym!r} matches several methods; one has {a["args"]} parameter(s) '
               f'({skipped} with another number left out).']
        if ctors:
            out[0] += (f' The {len(ctors)} constructor(s) of these types have no section: their '
                       'calls are under "Instantiated in"; for one constructor ask for '
                       f'`{name(ctors[0])}`.')
        if n > 1:      # all of them up front: agents cut long answers (`| head -50`)
            out += [f'  {i + 1} of {n}: {self.kind_of(rs[0][0])} {name(k)}  '
                    f'{self.at(rs[0][2], rs[0][3])}' for i, (k, rs) in enumerate(decls.items())]
        left = CONTEXT_CHARS       # the source budget of one answer, shared by the sections
        for i, (k, rs) in enumerate(decls.items()):
            r = rs[0]
            more = len({x[2] for x in rs if x[2]}) - 1
            head = (f'=== {i + 1} of {n}: {self.kind_of(r[0])} {name(k)}  {self.at(r[2], r[3])}'
                    + (f' (and {more} more file(s) with the same qualified name)'
                       if more > 0 else '') + ' ===')
            budget = [left // (n - i)]
            given = budget[0]
            text = self.usages_of(a, r, recv, inherited, mode, budget, head)
            if text.startswith('receiver: '):      # the receiver type was not found
                return text
            out.append('\n' + text)
            left -= given - budget[0]
        if n > 1:
            out.append(f'\n=== end of the {n} sections for {sym!r} ===')
        return '\n'.join(out)

    def usages_of(self, a, row, recv, inherited, mode, budget, head=None):
        """The `usages` answer for one resolved declaration. `head` replaces the first line
        (one section of several); `budget` is the source characters left, see site_context."""
        limit = int(a.get('limit') or 60)
        tests = a.get('include_tests', True)
        labels, fqn, path, line, sig, _ = row[:6]
        params = row[6] if len(row) > 6 else None
        tf = '' if tests else 'AND NOT coalesce(c.isTest, false) AND NOT c.path CONTAINS "/test/" '
        under = (a.get('path') or '').strip().lstrip('./')
        if under:       # only what uses it from this directory or file
            tf += f'AND coalesce(c.path, "") STARTS WITH {json.dumps(under)} '
        # the overloads with this many parameters; where overloads still share a node
        # (not Java, or not readable), the call lines with this many arguments
        af = ('AND (m.arity = $args OR m.arity IS NULL AND (r.argcs IS NULL OR $args IN r.argcs)) '
              if a.get('args') is not None else '')
        # one overload when the symbol named its parameter types, else all of them
        M = '(m:Method {fqn:$f, params:$params})' if params is not None else '(m:Method {fqn:$f})'
        out = [head or
               f'{self.kind_of(labels)} {fqn}{sig if "Method" in labels else ""}  {self.at(path, line)}']
        if under:
            out.append(f'Only users under {under} are listed (subtypes and overriders: all).')
        P = {'f': fqn, 'limit': limit + 1, 'params': params,
             'args': int(a['args']) if a.get('args') is not None else -1}
        over = False
        rf = ''
        if recv and 'Method' in labels:
            rrow, rerr = self.pick(recv, ('Type',))
            if rerr:
                return 'receiver: ' + rerr
            _, fam, _ = self.db.query(
                'MATCH (t:Type)-[:EXTENDS|IMPLEMENTS]->*(:Type {fqn:$t}) RETURN collect(DISTINCT t.fqn)',
                {'t': rrow[1]})
            P['family'] = fam[0][0] if fam else [rrow[1]]
            _, has, _ = self.db.query('MATCH ()-[r:INVOKES]->(:Method {fqn:$f}) '
                                      'WHERE r.receiver IS NOT NULL RETURN count(r)', {'f': fqn})
            if has and has[0][0]:
                rf = ("AND (any(x IN split(r.receiver, ' | ') WHERE x IN $family) "
                      "OR r.receiver IS NULL AND r.origin IS NULL) ")
                if 'Rust' in labels:
                    rf = ("AND (any(x IN split(r.receiver, ' | ') WHERE x IN $family) "
                          "OR r.receiver IS NULL AND tm.fqn = $f) ")
                    out.append(f'{inherited} Callers below are only the calls made on a '
                               f'{rrow[1]} or one of its {len(P["family"]) - 1} implementors, '
                               'including calls of its own impl of the method. Calls on a '
                               'generic or `dyn` value have no receiver type and are all '
                               'listed.'.strip())
                else:
                  out.append(f'{inherited} Callers below are only the calls made on a '
                           f'{rrow[1]} or one of its {len(P["family"]) - 1} subtypes (static '
                           'receiver type from bytecode), including calls that bind to an '
                           'override in a subtype. Calls from code without class files have '
                           'no receiver type and are all listed, labelled resolved or '
                           'name-match.'.strip())
            else:
                bc = self.meta().get('options', {}).get('bytecode')
                out.append((f'{inherited} ' + (
                    'No compiled call names it as the receiver type'
                    if bc else 'No receiver types in this graph (index with bytecode for that)')
                    + '; all callers of the declaration are listed.').strip())
        if 'Method' in labels:
            _, orow, _ = self.db.query(
                'MATCH (m:Method {fqn:$f}) RETURN m.params, m.signature, m.path, m.startLine, '
                'm.overloadCount, m.overloads ORDER BY m.startLine', {'f': fqn})
            if len(orow) > 1 and params is None:
                over = True                # one node per overload
                out[0] = (head + '\n' if head else '') + \
                    f'{self.kind_of(labels)} {fqn}: {len(orow)} overloads'
                out += [f'  {fqn}{r[0] or r[1] or ""}  {self.at(r[2], r[3])}' for r in orow]
                out.append('Everything below is for all of them; `overload` says which one a '
                           'caller binds to. For one, give the symbol with its parameter types: '
                           f'{fqn}{orow[0][0] or "(...)"}.')
            elif len(orow) == 1 and (orow[0][4] or 0) > 1:
                over = True                # one node for several declarations
                out.append(f'{orow[0][4]} overloads share this node: {orow[0][5]}')
            if mode != 'none':
                # the declaration itself: changing a signature starts there
                decls = [(r[2], r[3]) for r in orow] if len(orow) > 1 and params is None \
                    else [(path, line)]
                shown = [d for d in (self.declaration_source(p_, l_, budget)
                                     for p_, l_ in decls[:USAGES_CANDIDATES]) if d]
                if shown:
                    # with grep lines the place is on every line, and a heading that ends in
                    # path:line: would pass for one of them in a pipe
                    out.append('\nDeclared' + (f' at {self.at(path, line)}' if len(shown) == 1
                                               and not self.grep_lines else '') + ':')
                    out.append('\n\n'.join(shown))

        simple = fqn.rsplit('.', 1)[-1]
        ctor = 'Method' in labels and fqn.rsplit('.', 2)[-2:-1] == [simple]

        def section(title, q, cols_note=''):
            cols, rows, _ = self.db.query(q, P)
            if rows:
                out.append(f'\n{title} ({len(rows) if len(rows) <= limit else str(limit) + "+"})'
                           f'{cols_note}:')
                if mode != 'none' and 'site' in cols:
                    # the call sites with their source: one entry per caller
                    si, sites = cols.index('site'), []
                    for r in rows[:limit]:
                        path, _, ls = (r[si] or '').rpartition(':')
                        rest = [f'{c}: {v}' if c not in ('how', 'via') else
                                (f'via {v}' if c == 'via' else str(v))
                                for c, v in zip(cols, r)
                                # `calls` is left out: the sites are shown below
                                if c not in ('caller', 'by', 'site', 'calls')
                                and v not in (None, '')]
                        head = str(r[0]) + (f'  [{", ".join(rest)}]' if rest else '')
                        sites.append((head, path, [int(x) for x in ls.split(',') if x.isdigit()]))
                    out.append(self.site_context(sites, simple, ctor, mode, budget))
                else:
                    out.append(table(cols, rows[:limit], limit, total_note=False))
                if len(rows) > limit:      # the query asks for limit + 1 rows, not for all
                    out.append(f'... more rows not shown (raise limit, now {limit})')
            return len(rows)

        # Progressive disclosure: a guess shared by more than a handful of members is
        # counted, not listed, unless asked for.
        show_all = str(a.get('suspected') or '').lower() in ('true', '1', 'yes', 'all')
        wide = '' if show_all else f'AND coalesce(r.fanout, 0) <= {SUSPECT_INLINE}'
        CERT = ('  [certainty: named = the code names it as a constant; likely = one fitting '
                'candidate; suspected = a guess from part of the name or type]')

        def hidden(label):
            if show_all:
                return 0
            _, rows, _ = self.db.query(
                f'MATCH (c)-[r:REFLECTS]->(x:{label} {{fqn:$f}}) WHERE r.fanout > {SUSPECT_INLINE} '
                "RETURN c.fqn, c.path + ':' + toString(r.line), r.fanout ORDER BY r.fanout", P)
            if rows:
                out.append(f'\nSuspected, not listed ({len(rows)}): a reflective lookup of this '
                           'name on a class not known at the call; it could mean any of several '
                           'members of that name. ' + '; '.join(
                               f'{r[1]} (1 of {r[2]})' for r in rows[:5])
                           + ('; ...' if len(rows) > 5 else '')
                           + '. Pass suspected=true to list them.')
            return len(rows)

        def owner_reflected():
            _, rows, _ = self.db.query('''
                MATCH (t:Type)-[:DECLARES]->(x {fqn:$f}) MATCH (c)-[r:REFLECTS]->(t)
                WHERE r.kind IN ['some member', 'members', 'handed to reflective code']
                RETURN t.fqn, c.fqn, c.path + ':' + toString(r.line), coalesce(r.through, r.kind)
                ORDER BY c.fqn LIMIT 6''', P)
            if rows:
                out.append(f'\nSuspected: the declaring type {rows[0][0]} is handed to code that '
                           'looks its members up at run time (which member is not known): '
                           + '; '.join(f'{r[1]} at {r[2]} ({r[3]})' for r in rows[:5])
                           + ('; ...' if len(rows) > 5 else '')
                           + f'. See usages of {rows[0][0]}.')
            return len(rows)

        if 'Method' in labels:
            n = section('Callers', f'''
                MATCH {M}{'<-[:OVERRIDES]-*(tm:Method)' if rf else ''}<-[r:INVOKES]-(c) WHERE true {tf}{af}{rf}
                WITH c, min(r.line) AS line, count(r) AS calls, max(r.confidence) AS conf,
                     collect(DISTINCT r.origin) AS origins,
                     collect(DISTINCT coalesce(r.strategy, '')) AS strs,
                     collect(DISTINCT coalesce(m.params, r.overloads)) AS ov,
                     reduce(acc = [], x IN collect(coalesce(r.lines, [])) | acc + x) AS ls
                RETURN coalesce(c.sig, c.fqn) AS caller, c.path + ':' + CASE WHEN size(ls) > 1
                         THEN reduce(t = '', x IN ls | t + CASE WHEN t = '' THEN '' ELSE ',' END
                                                         + toString(x))
                         ELSE toString(line) END AS site,
                       CASE WHEN size(ls) > calls THEN size(ls) ELSE calls END AS calls,
                       CASE WHEN any(x IN strs WHERE x IN ['question_mark', 'into', 'scope_end',
                                                           'derive', 'auto_deref'])
                            THEN 'inferred'
                            WHEN 'both' IN origins OR 'bytecode' IN origins
                                 OR 'compiler' IN origins THEN 'compiled'
                            WHEN 'source' IN origins THEN 'unconfirmed'
                            WHEN conf >= 0.8 THEN 'resolved' ELSE 'name-match' END AS how
                       {", reduce(s = '', o IN ov | s + CASE WHEN s = '' THEN '' ELSE ' | ' END + o) AS overload" if over else ''}
                ORDER BY how = 'unconfirmed', how = 'name-match', caller LIMIT $limit''',
                        '  [how: compiled = resolved by rust-analyzer; inferred = no call is '
                        'written there: the conversion behind a `?` or an `.into()`, or the '
                        'drop of a local at the end of its scope, a derived method calling '
                        'the same method of a field\'s type, or a `Deref` the method call '
                        'goes through, worked out from the types; '
                        'resolved, name-match = from source parsing, in a file rust-analyzer '
                        'did not cover]'
                        if 'Rust' in labels else
                        '  [how: compiled = in the bytecode, certain; resolved = type-resolved '
                        'from source; name-match = guess; unconfirmed = compiled caller without '
                        'this call: a macro, an inlined call, or wrong]')
            n += section('Callers through an overridden supertype method (dynamic dispatch may land here)',
                    f'''MATCH {M}-[:OVERRIDES]->+(s:Method) MATCH (s)<-[r:INVOKES]-(c)
                WHERE r.confidence >= 0.8 {tf}{af}
                WITH c, s, min(r.line) AS line
                RETURN coalesce(c.sig, c.fqn) AS caller, c.path + ':' + toString(line) AS site,
                       s.sig AS via
                ORDER BY caller LIMIT $limit''')
            section('Overridden by', f'''MATCH (o:Method)-[:OVERRIDES]->+{M}
                RETURN DISTINCT o.sig AS method, o.path + ':' + toString(o.startLine) AS at
                ORDER BY method LIMIT $limit''')
            section('Overridden in anonymous classes (not nodes: listed by the member they '
                    'are written in; from class files)', f'''
                MATCH (s:Method)-[:OVERRIDES]->*{M}
                MATCH (c)-[r:OVERRIDES_IN_ANONYMOUS]->(s)
                RETURN DISTINCT coalesce(c.sig, c.fqn) AS `written in`,
                       c.path + ':' + toString(r.line) AS at, s.sig AS overrides
                ORDER BY at LIMIT $limit''')
            if not rf:
                n += section('Callers of the overriding methods (they break too if the signature '
                        'changes)', f'''
                    MATCH (o:Method)-[:OVERRIDES]->+{M}
                    MATCH (c)-[r:INVOKES]->(o) WHERE r.confidence >= 0.8 {tf}{af}
                    WITH c, o, min(r.line) AS line,
                         reduce(acc = [], x IN collect(coalesce(r.lines, [])) | acc + x) AS ls
                    RETURN DISTINCT coalesce(c.sig, c.fqn) AS caller, c.path + ':' + CASE WHEN size(ls) > 1
                             THEN reduce(t = '', x IN ls | t + CASE WHEN t = '' THEN '' ELSE ',' END
                                                             + toString(x))
                             ELSE toString(line) END AS site, o.sig AS calls
                    ORDER BY caller LIMIT $limit''')
            section('Overrides', f'''MATCH {M}-[:OVERRIDES]->(s:Method)
                RETURN DISTINCT s.sig AS method, s.path + ':' + toString(s.startLine) AS at LIMIT $limit''')
            section('Referenced (method reference / not a direct call) by', f'''
                MATCH (c)-[:REFERENCES]->{M} WHERE true {tf}
                RETURN coalesce(c.sig, c.fqn) AS by, c.path + ':' + toString(c.startLine) AS at LIMIT $limit''')
            section('Tested by', f'''MATCH (t:Method)-[:TESTS]->{M}
                RETURN DISTINCT t.fqn AS test, t.path + ':' + toString(t.startLine) AS at LIMIT $limit''')
            w = section('Reached by name (reflection, or a call passing the class and this name)', f'''
                MATCH (c)-[r:REFLECTS]->{M} WHERE true {tf} {wide}
                RETURN coalesce(c.sig, c.fqn) AS by, c.path + ':' + toString(r.line) AS site,
                       coalesce(r.through, r.kind) AS how,
                       coalesce(r.certainty, 'named') AS certainty
                ORDER BY certainty = 'suspected', certainty = 'likely', by LIMIT $limit''', CERT)
            w += hidden('Method') + owner_reflected()
            w += section('Makes or registers what a container hands out', f'''
                MATCH (t:Type)-[r:PROVIDED_BY]->{M}
                RETURN t.fqn AS type, r.via AS via ORDER BY type LIMIT $limit''')
            w += section('Wired into (injection points that would get this method\'s result)', f'''
                MATCH (c)-[r:WIRED_TO]->{M} WHERE true {tf}
                RETURN coalesce(c.sig, c.fqn) AS into, c.path + ':' + toString(coalesce(r.line, c.startLine)) AS at, r.via AS via,
                       r.candidates AS candidates ORDER BY into LIMIT $limit''')
            asks = section('Asks a container for', f'''
                MATCH {M}-[r:INJECTS]->(t:Type)
                RETURN t.fqn AS type, r.via AS via, r.providers AS declared_providers
                ORDER BY type LIMIT $limit''')
            if n == 0:
                _, annos, _ = self.db.query(
                    'MATCH (m:Method {fqn:$f})-[:ANNOTATED_BY]->(a) RETURN collect(DISTINCT a.name)',
                    {'f': fqn})
                annos = annos[0][0] if annos and annos[0][0] else []
                if 'Rust' in labels:
                    out.append(
                        '\nNo callers found in the graph.'
                        + (' See the sections above for how it is reached.' if w else '')
                        + ' Calls nobody writes are in the graph only where the types '
                          'could be worked out: a `From::from` behind `.into()` or `?`, a '
                          '`Drop::drop` of a local. Not in it: the drop of a field or a '
                          'temporary, a derived method reached through a collection '
                          '(`Vec<T>::clone`), and a call written by a macro that builds '
                          'the name.')
                else:
                  out.append('\nNo callers found in the graph.'
                           + (f' It is annotated {", ".join("@" + x for x in annos[:6])}: a '
                              'framework may call it.' if annos else '')
                           + (' A container calls it: its arguments are injected.'
                              if asks and labels and 'Constructor' in self.kind_of(labels).title()
                              else '')
                           + (' See the sections above for how it is reached.' if w else '')
                           + ' Calls through reflection or a container are not INVOKES edges; '
                             'they show as REFLECTS, INJECTS and WIRED_TO only where the code '
                             'names the class or member as a constant.')
        elif 'Type' in labels:
            section('Subtypes / implementations (transitive)', '''
                MATCH (t:Type {fqn:$f})<-[:EXTENDS|IMPLEMENTS]-+(s:Type)
                RETURN DISTINCT s.fqn AS type, s.artifact AS module,
                       s.path + ':' + toString(s.startLine) AS at ORDER BY type LIMIT $limit''')
            rust = 'Rust' in labels
            if not rust:
                out += self.anonymous_subclasses(fqn, limit)
            section('Dependent types', f'''
                MATCH (c:Type)-[d:DEPENDS_ON]->(t:Type {{fqn:$f}}) WHERE true {tf}
                RETURN c.fqn AS type, c.artifact AS module, d.weight AS refs, c.path AS path
                ORDER BY refs DESC, type LIMIT $limit''',
                    '  [refs = number of references; ask `cypher` for the exact members]')
            section('Instantiated in', f'''
                MATCH (c)-[r:CREATES]->(t:Type {{fqn:$f}}) WHERE true {tf}
                RETURN coalesce(c.sig, c.fqn) AS by, c.path + ':' + toString(r.line) AS site
                ORDER BY by LIMIT $limit''')
            section('Named in (a signature, a field, a bound, a path or a pattern)' if rust else
                    'Used as a value (an object passed, matched on or compared) in', f'''
                MATCH (c)-[r:USES]->(t:Type {{fqn:$f}}) WHERE r.line IS NOT NULL {tf}
                RETURN coalesce(c.sig, c.fqn) AS by, c.path + ':' + CASE WHEN size(coalesce(r.lines, [])) > 1
                         THEN reduce(t = '', x IN r.lines | t + CASE WHEN t = '' THEN '' ELSE ',' END + toString(x))
                         ELSE toString(r.line) END AS site
                ORDER BY by LIMIT $limit''')
            section('Injected into (asked for from a container)', f'''
                MATCH (c)-[r:INJECTS]->(t:Type {{fqn:$f}}) WHERE true {tf}
                RETURN coalesce(c.sig, c.fqn) AS into, c.path + ':' + toString(coalesce(r.line, c.startLine)) AS at,
                       r.via AS via, r.providers AS declared_providers ORDER BY into LIMIT $limit''')
            section('Wired in where a supertype is asked for', f'''
                MATCH (c)-[r:WIRED_TO]->(t:Type {{fqn:$f}}) WHERE true {tf}
                RETURN coalesce(c.sig, c.fqn) AS into, c.path + ':' + toString(coalesce(r.line, c.startLine)) AS at, r.via AS via,
                       r.candidates AS candidates, r.when AS when,
                       coalesce(r.certainty, CASE WHEN r.candidates = 1 THEN 'wired'
                                                  ELSE 'candidate' END) AS certainty
                ORDER BY certainty = 'suspected', certainty = 'likely', into LIMIT $limit''',
                    '  [certainty: wired = the only declared provider; candidate = one of '
                    'several declared; likely = nothing is declared and this is the only '
                    'concrete subtype; suspected = one of a few subtypes]')
            section('Provided by (declared bindings)', '''
                MATCH (t:Type {fqn:$f})-[r:PROVIDED_BY]->(p)
                RETURN p.fqn AS provider, coalesce(r.via, 'service-loader') AS via,
                       p.path + ':' + toString(coalesce(r.line, p.startLine)) AS at
                ORDER BY provider LIMIT $limit''')
            section('Bound as the provider of', '''
                MATCH (x:Type)-[r:PROVIDED_BY]->(t:Type {fqn:$f})
                RETURN x.fqn AS type, coalesce(r.via, 'service-loader') AS via
                ORDER BY type LIMIT $limit''')
            section('Named in reflection', f'''
                MATCH (c)-[r:REFLECTS]->(t:Type {{fqn:$f}}) WHERE true {tf}
                RETURN coalesce(c.sig, c.fqn) AS by, c.path + ':' + toString(r.line) AS site,
                       coalesce(r.through, r.kind) AS how,
                       coalesce(r.certainty, 'named') AS certainty
                ORDER BY certainty = 'suspected', certainty = 'likely', by LIMIT $limit''', CERT)
            section('Dependent modules', '''
                MATCH (c:Type)-[:DEPENDS_ON]->(t:Type {fqn:$f}) WHERE c.artifact <> t.artifact
                RETURN c.artifact AS module, count(c) AS types ORDER BY types DESC LIMIT $limit''')
        else:
            section('Read by', f'''MATCH (c)-[r:READS]->(x:Field {{fqn:$f}}) WHERE true {tf}
                RETURN coalesce(c.sig, c.fqn) AS by, c.path + ':' + CASE WHEN size(coalesce(r.lines, [])) > 1
                         THEN reduce(t = '', x IN r.lines | t + CASE WHEN t = '' THEN '' ELSE ',' END + toString(x))
                         ELSE toString(coalesce(r.line, c.startLine)) END AS at
                ORDER BY by LIMIT $limit''')
            section('Written by', f'''MATCH (c)-[r:WRITES]->(x:Field {{fqn:$f}}) WHERE true {tf}
                RETURN coalesce(c.sig, c.fqn) AS by, c.path + ':' + CASE WHEN size(coalesce(r.lines, [])) > 1
                         THEN reduce(t = '', x IN r.lines | t + CASE WHEN t = '' THEN '' ELSE ',' END + toString(x))
                         ELSE toString(coalesce(r.line, c.startLine)) END AS at
                ORDER BY by LIMIT $limit''')
            section('Reached by name (reflection, or a call passing the class and this name)', f'''
                MATCH (c)-[r:REFLECTS]->(x:Field {{fqn:$f}}) WHERE true {tf} {wide}
                RETURN coalesce(c.sig, c.fqn) AS by, c.path + ':' + toString(r.line) AS site,
                       coalesce(r.through, r.kind) AS how,
                       coalesce(r.certainty, 'named') AS certainty
                ORDER BY certainty = 'suspected', certainty = 'likely', by LIMIT $limit''', CERT)
            hidden('Field')
            owner_reflected()
            section('Set by a container', '''
                MATCH (x:Field {fqn:$f})-[r:INJECTS]->(t:Type)
                OPTIONAL MATCH (x)-[:WIRED_TO]->(p)
                RETURN t.fqn AS type, r.via AS via, r.providers AS declared_providers,
                       collect(DISTINCT p.fqn)[..5] AS wired_to LIMIT $limit''')
        return '\n'.join(out)

    def anonymous_subclasses(self, fqn, limit):
        """Places that create an anonymous subclass of the type or of one of its subtypes
        (`new T() { }`, `object : T`, `new C with T`): they are not nodes."""
        _, subs, _ = self.db.query(
            'MATCH (t:Type {fqn:$f})<-[:EXTENDS|IMPLEMENTS]-*(s:Type) RETURN DISTINCT s.fqn',
            {'f': fqn})
        cols, rows, _ = self.db.query('''
            MATCH (c)-[r:CREATES {strategy:'anonymous'}]->(s:Type) WHERE s.fqn IN $subs
            RETURN DISTINCT s.fqn AS `of`, c.fqn AS `in`, c.path + ':' + toString(r.line) AS at
            ORDER BY at LIMIT $limit''', {'subs': [r[0] for r in subs], 'limit': limit + 1})
        if not rows:
            _, c, _ = self.db.query('MATCH (t:Type {fqn:$f}) RETURN t.compiled', {'f': fqn})
            return ['\nAnonymous subclasses: none in the class files.'] \
                if c and c[0][0] else []
        return [f'\nAnonymous subclasses, written where they are created (not nodes; from '
                f'class files) ({len(rows) if len(rows) <= limit else str(limit) + "+"}):',
                table(cols, rows, limit, total_note=False)]

    def hierarchy(self, a):
        limit = int(a.get('limit') or 100)
        row, err = self.pick(arg(a, 'type'), ('Type',))
        if err:
            return err
        labels, fqn, path, line, _, _ = row[:6]
        rust = 'Rust' in labels
        out = [f'{self.kind_of(labels)} {fqn}  {self.at(path, line)}']
        cols, rows, _ = self.db.query('MATCH (t:Type {fqn:$f}) RETURN t.superTypes', {'f': fqn})
        if rows and rows[0][0]:
            out.append(f'declared supertypes (as written, includes library types): {rows[0][0]}')
        cols, rows, _ = self.db.query('''
            MATCH p = (t:Type {fqn:$f})-[:EXTENDS|IMPLEMENTS]->+(s:Type)
            RETURN DISTINCT s.fqn AS supertype, min(length(p)) AS depth, s.artifact AS module,
                   s.path + ':' + toString(s.startLine) AS at ORDER BY depth, supertype''',
                                      {'f': fqn})
        out.append(f'\nSupertypes ({len(rows)}):')
        if rows:
            out.append(table(cols, rows, 200, total_note=False))
        cols, rows, _ = self.db.query('''
            MATCH p = (t:Type {fqn:$f})<-[:EXTENDS|IMPLEMENTS]-+(s:Type)
            RETURN DISTINCT s.fqn AS subtype, min(length(p)) AS depth, s.artifact AS module,
                   s.path + ':' + toString(s.startLine) AS at
            ORDER BY depth, subtype LIMIT $limit''', {'f': fqn, 'limit': limit + 1})
        out.append(f'\nSubtypes / implementations ({len(rows) if len(rows) <= limit else str(limit) + "+"}):')
        if rows:
            out.append(table(cols, rows, limit, total_note=False))
        if not rust:
            out += self.anonymous_subclasses(fqn, limit)
        return '\n'.join(out)


def call_tool(tools, p, name, args, via=None):
    """One tool call as the agent sees it: the answer, the notes that go with it (ignored
    arguments, stale graph), a line in the usage log. Used by the MCP server and the CLI."""
    fn = getattr(tools, name)
    t0 = time.time()
    try:
        tools.copies = tools.also = None
        text, is_err = fn(args), False
        known = next(t for t in TOOLS if t['name'] == name)['inputSchema']['properties']
        unknown = sorted(k for k in args if k not in known and k not in
                         ('symbol', 'name', 'query', 'fqn', 'type', 'method', 'class',
                          'target'))
        ignored = (f'[ignored] {name} has no argument ' + ', '.join(f'`{k}`' for k in
                   unknown) + '; it takes ' + ', '.join(known) + '.') if unknown else None
        for extra in (tools.also, tools.copies, ignored):
            if extra:
                text += '\n\n' + extra
    except Exception as e:  # noqa: BLE001 - report every failure to the agent
        text, is_err = f'Error: {e}', True
        if not isinstance(e, RuntimeError):     # not a query error: a bug here
            try:        # where to look when an answer says "Error": the arguments stay local
                import traceback
                with open(os.path.join(p['base'], 'errors.log'), 'a') as f:
                    f.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')} {name} "
                            f"{json.dumps(args, ensure_ascii=False)[:500]}\n"
                            f"{traceback.format_exc()}\n")
            except (OSError, KeyError):
                pass
    note = ''
    if name not in ('refresh', 'impact'):
        note = tools.stale_note(text)
        if note:
            text += '\n\n' + note
    try:        # local usage log, read by `codegraph stats`; no arguments, no answers
        row = {'ts': time.strftime('%Y-%m-%dT%H:%M:%S'), 'tool': name,
               'ms': round((time.time() - t0) * 1000), 'chars': len(text), 'error': is_err,
               'stale': bool(note)}
        if via:
            row['via'] = via
        with open(p['usage'], 'a') as f:
            f.write(json.dumps(row) + '\n')
    except (OSError, KeyError):
        pass
    return text, is_err


def serve(repo, p, relate_bin):
    db = (Relate if os.environ.get('CODEGRAPH_SHARED') == '0' else SharedRelate)(relate_bin, p)
    tools = Tools(repo, p, db)
    threading.Thread(target=db.warm, daemon=True).start()
    out = sys.stdout

    def send(obj):
        out.write(json.dumps(obj, ensure_ascii=False) + '\n')
        out.flush()

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        mid, method = msg.get('id'), msg.get('method')
        if method == 'initialize':
            send({'jsonrpc': '2.0', 'id': mid, 'result': {
                'protocolVersion': (msg.get('params') or {}).get('protocolVersion',
                                                                '2024-11-05'),
                'capabilities': {'tools': {}},
                'serverInfo': {'name': 'codegraph', 'version': '0.1'},
                'instructions': INSTRUCTIONS}})
        elif method == 'ping':
            send({'jsonrpc': '2.0', 'id': mid, 'result': {}})
        elif method == 'tools/list':
            send({'jsonrpc': '2.0', 'id': mid, 'result': {'tools': TOOLS}})
        elif method == 'tools/call':
            params = msg.get('params') or {}
            name, args = params.get('name'), params.get('arguments') or {}
            if name not in {t['name'] for t in TOOLS}:
                send({'jsonrpc': '2.0', 'id': mid,
                      'error': {'code': -32602, 'message': f'unknown tool {name}'}})
                continue
            text, is_err = call_tool(tools, p, name, args)
            send({'jsonrpc': '2.0', 'id': mid,
                  'result': {'content': [{'type': 'text', 'text': text}], 'isError': is_err}})
        elif mid is not None:
            send({'jsonrpc': '2.0', 'id': mid,
                  'error': {'code': -32601, 'message': f'method not found: {method}'}})
