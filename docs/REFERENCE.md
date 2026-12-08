# codegraph reference

How to use it day to day. For a first install see
[ONBOARDING.md](../ONBOARDING.md) or the [README](../README.md). This page
describes behaviour and leaves out measurements; those are in
[FINDINGS.md](FINDINGS.md), with dates.

## Indexing

```bash
codegraph index                     # after your own build: finds the class files by itself
codegraph index --bytecode ~/jars   # or point it at jars or class directories
codegraph index --libs              # also the types of the dependency jars (runs mvn or gradle)
codegraph index --no-bytecode       # source parsing only, on purpose
codegraph index --no-compact        # keep the indexer's database for faster refreshes
```

`index` looks for `target/classes`, `build/classes` and sbt's
`target/scala-*`. Without class files it stops and names the usual build
command for the repository's build tool.

What the class files give, read with `javap`:

- **The compiler's edges.** Every call, instantiation, field access and
  supertype edge carries `origin`: `both` (source and compiler agree),
  `bytecode` (only the compiler has it), `source` (only the source parser
  has it; rare), `inlined` (a read of a compile-time constant). Calls that
  the source parser matched by name alone and the compiler does not have
  are left out.
- **The JDK and libraries.** `(:Type:External)` and `(:Method:External)`
  nodes for what the code extends, implements, calls or instantiates.
- **Overloads and receivers.** A method with overloads is one
  `:Method` node per declaration, each with its own callers and callees,
  so a call edge points at the overload the compiler bound it to.
  `INVOKES.receiver` is the static type it is called on.
- **Lambdas and anonymous classes.** Their calls belong to the enclosing
  method, or to the type or field for one written outside a method. They
  are not nodes.

A source file that is newer than its class files, or has none, keeps its
edges from source parsing. `index` and `status` count those files, and
answers that use one end with `[source only]`. Build and refresh to get
the compiler's edges back.

Released jars work as class files when the checkout is at their tag:
`--bytecode` with a directory of jars. A jar from outside the repository
is taken to match the source and is not judged by its file time (a
checkout after the download would make every file look edited). Tests and
modules without a jar stay source-only.

`--no-bytecode` gives a graph from source parsing alone. For Java that is
close to complete; for Kotlin and Scala it has roughly half the calls.

## Rust

```bash
codegraph index                     # runs rust-analyzer over each cargo workspace by itself
codegraph index --scip a.scip       # or use the output of `rust-analyzer scip` you already have
codegraph index --no-scip           # leave Rust to source parsing, on purpose
```

For Rust, rust-analyzer plays the part the class files play for JVM code.
`index` finds every tracked `Cargo.toml` that no other workspace claims,
runs `rust-analyzer scip` there and builds the Rust part of the graph from
its output. Nothing is compiled, but rust-analyzer reads the whole
workspace and its dependencies, which takes minutes and several gigabytes
on a large one (FINDINGS, "Rust on Relate"). The output is kept in
`.codegraph/scip/` and used again while no `.rs` or Cargo file has
changed. It needs the `rust-analyzer` and `rust-src` components of the
toolchain the repository pins; `CODEGRAPH_RUST_ANALYZER` names another
binary. A repository with both Rust and JVM code gets both.

How Rust maps onto the graph:

- **Names** are dotted like everything else: `relate_storage.vfs.Vfs`,
  `relate_storage.vfs.Vfs.rename`. Tools also take `Vfs::rename`. An
  integration test, example, bench or extra binary is
  `crate.tests.<file>`, `crate.examples.<file>` and so on, so their `main`
  functions stay apart.
- **Types.** A struct is `:Type:Class:Struct`, a trait
  `:Type:Interface:Trait`, an enum `:Type:Enum`, plus `:TypeAlias` and
  `:Union`. All carry `:Rust`. A module is a `:Package`, a cargo package
  an `:Artifact`.
- **Functions and methods** are `:Method:Rust`; a free function also has
  `:Function`, a `macro_rules!` macro `:Macro`. Methods of an impl belong
  to the type the impl is for. An impl for a type outside the repository
  (`impl<T: Shape> Shape for Box<T>`) gets a type of its own, labelled
  `:Impl`, named `module.<Box<T> as Shape>`.
- **Fields, enum variants, consts and statics** are `:Field`, with
  `:Variant`, `:Constant` or `:Variable`.
- **Traits.** `impl Trait for Type` is `IMPLEMENTS`, a supertrait
  `EXTENDS`, an impl method `OVERRIDES` the trait method, also for traits
  of std and of dependencies. A derive is `IMPLEMENTS {via: 'derive'}`,
  and a derived method that the code calls is a `:Method:Derived` on the
  type.
- **Calls.** `INVOKES` for a call or a macro invocation, `REFERENCES` for
  a function named without calling it (`.map(parse)`, a table of
  functions). `CREATES` for a struct literal, `READS` and `WRITES` for
  fields, `USES` for a type named in a signature or body, `IMPORTS` for
  `use`. All have `origin: 'compiler'`, which the tools print as
  `compiled`. A call inside the body of a `macro_rules!` macro is found by
  name in the macro's text and marked `strategy: 'macro_body'` with a
  lower confidence.
- **`path`** follows calls and overrides, and as a last resort a function
  passed as a value, which it prints as an assumed hand-off.
- **Std and dependencies** are `:External` types and methods, as for the
  JDK.

Files rust-analyzer did not read (behind a feature or `cfg` that is off,
a crate outside every workspace) keep declarations and calls from source
parsing, without the calls matched by name alone. `index` and `status`
count them and answers that use one end with `[source only]`.

Calls nobody writes. rust-analyzer gives the inferred type of every local
variable, and with the signatures of the functions called that is enough to
add five kinds of call that have no name at the site. They are `INVOKES`
edges with `implicit: true` and a `strategy`, and `usages` labels them
`inferred`:

- `question_mark`: a `?` where the error of the expression is not the error
  the function returns, to the `From::from` that converts it.
- `into`: an `.into()` whose source and target types are known, to that
  `From::from`.
- `scope_end`: a local of a type with `impl Drop` that the function does
  not pass on, to that `drop`.
- `derive`: a derived method (`clone`, `eq`, `fmt`) to the same method of
  the types the fields hold.
- `auto_deref`: a method call on a value whose type does not have the
  method but has `impl Deref`, to that `deref`.

How often these are right and how many the compiler has that they miss is
in FINDINGS, "Rust: conversions, drops, receivers and a compiler view".
Drops are the weakest: fields, temporaries and values inside collections
are not found.

The compiler's own calls, when there is a build. rust-analyzer is not the
compiler. If the LLVM IR of a debug build is there, `index` reads it the
way it reads class files for JVM code:

```bash
RUSTFLAGS="--emit=llvm-ir -C symbol-mangling-version=v0" cargo build    # the whole workspace
cargo rustc -p CRATE --lib -- --emit=llvm-ir -C symbol-mangling-version=v0   # or one crate
codegraph index --rust-build        # or let index run that build, into .codegraph/rust-ir
codegraph index                     # finds target/debug/deps/*.ll of each workspace
codegraph index --rust-ir DIR...    # or name the .ll files or their directories
codegraph index --no-rust-ir        # leave them out
```

Every function in the IR names the functions it calls directly. A call the
graph already has gets `confirmed: true`; a call only the compiler has (a
drop, a conversion, a derived method reached through a collection, a call
made inside a library generic) is added with `strategy: 'llvm_ir'`, without
a line. `index` prints how many were confirmed, added, and in the graph
but not in the IR. The last group is not wrong by that: a call through a
trait object is not a direct call in the IR, and rust-analyzer reads code
under features the build may not have on. It covers the crates that were
built that way and nothing else; a `.rs` file newer than the IR, or edited
since rust-analyzer ran, is left as it is. It needs `c++filt`. Unlike class
files it is optional; without it `index` says so and names `--rust-build`.
That flag runs `cargo build` with the flags above into its own target
directory under `.codegraph/rust-ir`, so the normal build is left alone,
and later runs of `index` and `refresh` use its output again.

`INVOKES.receiver` is the type a method is called on: the type of the impl,
and for a trait's own (default) method the type of the receiver expression
where it could be worked out. So `usages Circle::name`, where `name` is a
default method of a trait `Circle` implements, lists the calls made on a
`Circle`, and `receiver` narrows `usages` of a trait method to one
implementor. A call on a generic or `dyn` value has no receiver and is
always listed.

Not in the graph for Rust:

- What a procedural macro writes, a method reached through a collection
  or an iterator adapter (`Vec<T>::clone` calling `T::clone`, a closure a
  library calls), and the drops named above. `path` says so when it finds
  no chain.
- A call on `T: Trait` or `dyn Trait` ends at the trait method; `usages`
  and `path` continue through `OVERRIDDEN_BY` to the impls, as for an
  interface call.
- `WRITES` and `CREATES` are told apart from reads and uses by the text
  at the site (an assignment, a struct literal), since rust-analyzer does
  not say.
- Code under a `cfg` that is off for the host, for example another
  operating system.

## Staleness and refresh

The graph is a snapshot of the working tree at index time, uncommitted
edits included. codegraph records the commit and a hash of every dirty
file, so it knows which source files differ now.

- An MCP answer ends with `[stale graph]` when files it used have changed
  since indexing, and names them. No note means the answer is current.
- `refresh` (MCP tool) or `codegraph refresh` rebuilds in the background
  with the options of the last index. It does not build: files edited
  since the last build are reported and get source-only edges. Readers keep the
  old graph until the new one is swapped in.
- The MCP server starts a rebuild by itself when the checkout moves to
  another commit. `CODEGRAPH_AUTO_REFRESH` changes that.
- For Rust a refresh does not run rust-analyzer again, as a JVM refresh
  does not build. The `.rs` files edited since rust-analyzer last ran are
  taken from source parsing and answers that use them end with
  `[source only]`; the other files keep rust-analyzer's edges, including
  their calls into the edited files where the function is still there.
  `codegraph index` runs rust-analyzer again. A changed manifest or lock
  file, or many edited files at once, makes the refresh run it too.
- A rebuild is a full rebuild. With `--no-compact` the indexer step reads
  only changed files, at the cost of a large cache in `.codegraph/`.

## Sharing the graph

Everything opens the store read-only, so the agent's MCP server, a shell
and Neo4j Browser do not block each other. `index` builds a new store next
to the old one and swaps it in; a running MCP server reopens it on its
next call. All MCP servers of one repository share one graph process,
which holds the whole graph in memory. It is capped
(`CODEGRAPH_QUERY_MEM_GB`) and restarted when a query hits the cap. The
shell commands and the edit hook use the same process. It stops when the
last MCP session exits, or, when none is running, after a while without a
call (`CODEGRAPH_IDLE_MIN`).

## Installing into a repository

`codegraph install` writes a "Code graph" section into CLAUDE.md (and
AGENTS.md if there is one): one line that says to prefer `codegraph` for
exploring code and to run `codegraph --usage` once. That prints a dozen
lines: the main commands with their options, defaults in bold, and one
query to adapt. The agent runs the commands in its shell, so `codegraph`
has to be on the PATH. The section shows up in `git status`; commit it or
not. Until 2026-12-08 the section was a longer list of which command to
run when (`STEER_CLI_SECTION` in the script; FINDINGS, "Bug fixes that
need exploring").

- `--no-instructions` leaves CLAUDE.md alone, `--print-instructions` shows
  the section.
- `--hook` adds a Claude Code hook that, after an edit changes a method's
  declaration, shows the agent that method's callers and overrides. Off by
  default.
- `--mcp` registers the MCP server instead: it writes `.mcp.json`, and the
  section names the MCP tools. For an agent without a shell. With
  `codegraph` on the PATH, `.mcp.json` holds no paths of your machine.
  Another MCP client: command `codegraph`, arguments
  `["mcp", "/path/to/repo"]`.

Why the shell commands are the default: FINDINGS, "The tools as shell
commands, against MCP".

To remove codegraph from a repository, delete `.codegraph/`, the block
between `<!-- codegraph:begin -->` and `<!-- codegraph:end -->` in
CLAUDE.md, and the `codegraph` entry in `.mcp.json` if there is one.

## The graph

```
(:Artifact)-[:CONTAINS]->(:File {path})-[:DECLARES]->(:Type:Class|Interface|Enum)-[:DECLARES]->(:Method|:Field)
(:Package)-[:CONTAINS]->(:Type)
(:Type)-[:EXTENDS|IMPLEMENTS]->(:Type)        (:Method)-[:OVERRIDES|OVERRIDDEN_BY]->(:Method)
(:Method|:Field|:Type)-[:OVERRIDES_IN_ANONYMOUS {line, ranges}]->(:Method)   (an anonymous class written there overrides it)
(:Method)-[:INVOKES {line, confidence}]->(:Method)   (:Method)-[:CREATES|USES]->(:Type)
(:Method)-[:READS|WRITES]->(:Field)           (:File)-[:IMPORTS]->(:Type)
(:Method)-[:REFERENCES]->(:Method)            (a method reference such as Foo::bar, no call)
(:Type)-[:DEPENDS_ON {weight}]->(:Type)       (:Type)-[:PROVIDED_BY]->(:Type)   (ServiceLoader)
(:Person)-[:AUTHORED]->(:Commit)-[:TOUCHED]->(:File)-[:CO_CHANGED {count}]-(:File)

(:Field|:Method)-[:INJECTS {via, providers}]->(:Type)          an injection point and what it asks for
(:Field|:Method)-[:WIRED_TO {via, candidates, when, certainty, line}]->(:Type|:Method)   what it would be given
(:Type)-[:PROVIDED_BY {via}]->(:Type|:Method)                  a declared binding, also ServiceLoader
(:Method|:Type|:File)-[:REFLECTS {kind, name, line, certainty, fanout}]->(:Type|:Method|:Field)   reached by name
```

The last four are best effort, from annotations and from the constants
passed to calls in the class files: `@Inject` and `@Autowired`, Spring
components and `@Bean` methods, `bind(A.class).to(B.class)`,
`getBean(A.class)`, `Class.forName("a.B")`, `@MethodSource("factory")`, a
class name in a configuration file. They are never `INVOKES`, so `path`
does not cross them; `usages` lists them.

Where the code says only half, the edge is a guess and carries a
`certainty`. `REFLECTS`: `likely` or `suspected` for a member name looked
up on a class that is not a constant (`fanout` is how many members share
the guess), for a constant class with a name made at run time, and for a
class handed to a project method that looks members up. `WIRED_TO` with
`via: 'subtype'`: nothing declares a provider and the target is a concrete
subtype of the requested type. `usages` shows a certainty column (`named`,
`wired`, `candidate`, `likely`, `suspected`), lists a guess shared by up to
five members and prints a count for wider ones; `suspected: true` lists
them. Numbers are in FINDINGS, "Guesses, and a comparison with grep".

The `schema` tool prints the full description. The git part has the shape
of Relate's own `git-to-graph` importer.

`path` takes methods or types. A type as the target is reached at any of
its methods or where it is created. `impact` takes a diff, or a `symbol`
for "what if this changed". By default it counts what reaches the change
within a few calls; `--all` follows callers to any depth and lists every
function that reaches it, also for a JDK or library method, and
`--no-overrides` leaves out callers of the supertype or trait method a
method overrides. A tool error that is not a wrong argument is
written with its traceback to `.codegraph/errors.log`.

Naming a symbol:

- `Type.member` also finds a member that a supertype declares, a library
  supertype included (`OwnerRepository.save` is Spring Data's `save`, with
  the calls made on an `OwnerRepository`), and a member that a Scala
  companion object inherits.
- A field and a method of one name: `Type.size` is the field, `Type.size()`
  the method, and the answer says the other exists.
- Parameter types select an overload. Type arguments and packages may be
  left out, and a caller's view of a type variable is accepted:
  `(SerializerProvider, Object)` finds `(SerializerProvider, T)`.
- A declaration that exists in several source trees with one qualified
  name (a platform flavour, a cross-built Scala module, Kotlin `expect` and
  `actual`) is answered for all of them, with a `[copies]` note. Edges are
  bound within a tree: a caller in `android/guava/src` calls the copy
  there.

`hierarchy`, and `usages` on a type, list anonymous subclasses where they
are created (`new T() { }`, `object : T`, `new C with T`). They are not
nodes; the list comes from the class files (`CREATES` with
`strategy: 'anonymous'`). A method that an anonymous class overrides has
an `OVERRIDES_IN_ANONYMOUS` edge from the member the class is written in;
`usages` on the method lists those places after the named overriders, and
`path` steps from a call to the method into that member. Where the member
is a type or a field, it goes on with the calls on the lines of the
override only.

`path` follows calls and overrides. When they give no chain it tries once
more with hand-offs: a method creates an object of a class that extends a
library type, and that class has a method nothing in the repository calls
(`Runnable.run` given to an executor, a listener). Such a step is an
assumption and the answer says so. A lambda needs none of this where it is
written, since its code belongs to the enclosing method; a chain that
starts inside a framework and ends in a lambda registered with it is still
not found.

An argument a tool does not have is named in an `[ignored]` line, and an
empty `cypher` answer names relationship types that do not exist.

## From the shell

The same tools are commands, for an agent that has a shell and for people.
Run them inside the repository, or give `-C REPO`:

```
codegraph usages SYMBOL [statement|line|block|method|none|N]
codegraph find NAME [statement|line|block|method|none|N]
codegraph hierarchy TYPE
codegraph path FROM TO
codegraph impact [SYMBOL] [--all] [--no-overrides]
codegraph query ["MATCH ..."]
codegraph help [COMMAND]
codegraph --usage
```

`codegraph` alone, or `codegraph --usage`, prints the short version meant
for an agent; `codegraph --help` the full list, management commands
included.

`find` shows the source of each declaration it finds (the first five), at
the same levels as `usages`: `statement` (default) is the declaration with
its comment and annotations, and for a type also one line per member and
its direct subtypes; `line` the declaring line; `block` and `method` the
whole declaration, body included, up to 150 lines; `none` the list only.
`--output grep` prints the lines as `grep -n` does.

When several declarations have the name, `find` lists them all first, one
line each, and then the sources. The likeliest comes first: the
repository's main code, then its test code (`isTest`, or a path with a
test or testing directory, such as `src/test` or `cypher-testing`), then
libraries; within each, the most used (incoming calls, uses, subtypes,
field reads and writes, overrides, plus its own members).

`find Type.member` for a member the type does not declare answers for the
likeliest type of that name and names the others in one `[also]` line. A
member that a supertype declares is shown from there. When neither has it,
the answer says so and lists the members of the type and its supertypes
with a similar name (a part of the camel-case name in common, or a close
spelling), each with its declaring line. The name search and the full-text
search are used only when the type does not resolve either.

The answers are the text the MCP tools give, with the same notes (stale
graph, source only, ignored arguments), and are counted by `codegraph
stats`. The tools' options are flags: `--receiver`, `--path`, `--args`,
`--no-tests`, `--limit` and so on; `codegraph help usages` lists them.

- `query` without a statement prints the schema. With one it answers from
  the graph server as a table, capped at 200 rows (`--max-rows`). With
  `--raw`, or a flag of `relate` such as `--json` or `--param n=v`, it runs
  in `relate` itself: every row, Relate's output format, and it opens the
  store first, which takes seconds on a large graph. Scripts that parse the
  output want `--raw`.
- The commands answer from the graph server that the MCP servers share. If
  it is not running, the first command starts it and waits. When that took
  noticeably long the answer ends with a `[cold start]` note that says so.
  `codegraph start` starts it ahead of time, `codegraph stop` ends it.
  Without an MCP session it stops by itself after `CODEGRAPH_IDLE_MIN`
  minutes without a call.
- Without an index the commands print a `[no index]` line that says how to
  build one, and exit with status 3. They do not start an index run.
- Like the MCP server, a command starts a rebuild in the background when
  the checkout has moved to another commit (`CODEGRAPH_AUTO_REFRESH`), and
  answers from the old graph with a note until it is in. It does not start
  one again after a rebuild that failed; the note then says why it failed.
- Exit status: 0 for an answer (also "no callers" or "ambiguous, pick one
  of these"), 1 when no symbol matched or the tool failed, 2 for wrong
  arguments, 3 for no index.

## `usages`: call sites with their source

`usages` shows the source of each call site, so the callers can be edited
from its answer. The `context` parameter says how much:

| `context` | what is shown per call site |
| --- | --- |
| `statement` (default) | the statement the call is in. For `if (call()) { ... }` and other statements with a body, the header only |
| `line` | the line of the call |
| a number N | N lines before and after |
| `block` | the enclosing `{ }` block |
| `method` | the enclosing method or constructor. A call in a field initializer has none: the block or statement is shown |
| `none` | no source: a table of caller and `file:line` |

`output` (`--output` on the command; `lines` is its older name, with
`numbered` for `table`) sets how those source lines are printed:

| `output` | a call site looks like |
| --- | --- |
| `table` (default) | the caller with its file on one line, then `   371 \|     foo.bar(x);` under it; among several lines the call is marked `>` |
| `grep` | the caller on one line, then `src/main/java/p/A.java:371:    foo.bar(x);`, as `grep -n` prints a match; lines around the call as `path-370-...`, as `grep -n -C` does |

`grep` is for piping the answer into `grep`, `cut`, `sed` or `xargs`. It
repeats the path on every line, so the answer is longer, and with `block`
or `method` fewer callers fit with their source before the size limit. A
pipe that keeps only the `path:line:` lines drops the caller lines, which
carry the certainty (`compiled`, `name-match`). `CODEGRAPH_LINES=grep`
makes it the default. It was tried on agents and changed nothing they
did (FINDINGS, "Source lines shaped like `grep -n` output"), which is why
`table` is the default.

For a method the answer starts with its declaration under "Declared": the
comment above it, its annotations and the signature to its end, so that a
signature can be changed from the answer as well. Up to four overloads are
shown that way. Not with `context: none`, and not for a declaration that
was edited since indexing.

It applies to the sections that have a call-site line: callers, callers
through an overridden supertype method, callers of overriding methods, and
"Instantiated in" for a type. Overriders and method references are listed
with the line of the declaration; readers and writers of a field with the
lines of the accesses. A Scala or Kotlin object passed, matched on or
compared is listed under "Used as a value" with its line.

`path` on `usages` keeps only the users whose file is under a directory:
`path: "core/src/main"`, or one of several source trees that declare the
same class. Subtypes and overriders are not filtered.

A symbol that fits a few different declarations (`Util.isEmpty` with a
`Util` in two packages, or a method of that name with overloads in one of
them) is answered for each of them in one answer. The first line says how
many declarations the name fits and that they are not one result. Then
comes one section per declaration, headed `=== 1 of 3: method
fqn(parameter types)  path:line ===`, with the normal `usages` answer for
that declaration only: an overload is its own section, so a caller is
listed under the overload it binds to. The options (`receiver`, `path`,
`args`, `include_tests`, `context`, `limit`) hold for every section, and
the source shown is limited for the answer as a whole, not per section.
With `args`, overloads with another number of parameters are left out.
When a simple type name fits several types, the sections are the types;
their constructors get no section, because a type's answer lists them
under "Instantiated in". A name that fits more declarations than that
(`USAGES_CANDIDATES` in `cg_mcp.py`) is answered with the list of
candidates to choose from, as the other tools do for any ambiguous name.
A fully qualified method name with overloads was never ambiguous: it is
one answer for all overloads, with an `overload` column.

A compiled call whose line is not in the caller's file came with the body
of an inline function (Kotlin); the answer says so instead of showing a
line.

Extents are not in the graph. When `usages` answers, the files with call
sites are parsed with tree-sitter by the indexer binary
(`codebase-memory-mcp extents`) and each site's statement, block and method
are looked up by line and callee name. So nothing has to be re-indexed, it
works for call edges that come from class files only, and for a method with
overloads the method shown is the one the call is really in. Java, Kotlin
and Scala. Without the indexer binary the stored line is shown as it is.

- Several call sites of one caller are shown under one heading; overlapping
  extents are merged. In a snippet of several lines the call lines are
  marked with `>`.
- When one statement holds several calls of the method, a note says how
  many.
- A file edited since indexing: the stored line is moved through the diff
  against the indexed commit, and a note gives the old and the new line.
  When the line itself was changed, the call is looked for in the lines
  that replaced it; when it is not there, the answer says so and shows no
  source for that site.
- Size: a `block` or `method` snippet longer than 80 lines is cut to the
  lines around the calls. One answer shows about 24,000 characters of
  source; callers after that are listed with `file:line` and a note.

## Architecture rules

A rule is a Cypher file that returns the violations. Put rules in
`.codegraph/rules/*.cypher` (examples in
[`codegraph/rules-examples/`](../codegraph/rules-examples/)), then:

```bash
codegraph check        # exit code 1 if any rule returns rows
```

## Environment variables

All optional.

| Variable | Default | Effect |
| --- | --- | --- |
| `CODEGRAPH_RELATE` | `relate` on PATH, then `~/.local/bin/relate` | the Relate binary |
| `CODEGRAPH_INDEXER` | `build/c/codebase-memory-mcp` in this checkout, then PATH | the indexer binary |
| `CODEGRAPH_HOME` | `<repo>/.codegraph` | where the graph and its metadata live |
| `CODEGRAPH_AUTO_REFRESH` | `commit` | when a command or the MCP server starts a rebuild by itself: `commit` (checkout moved), `always` (also uncommitted edits), `off` |
| `CODEGRAPH_QUERY_MEM_GB` | half of physical memory, at least 4 | memory cap of the graph process behind the MCP server |
| `CODEGRAPH_RUST_ANALYZER` | `rust-analyzer` on PATH (through rustup, the repository's pinned toolchain) | the rust-analyzer binary `index` runs for Rust |
| `CODEGRAPH_JAVAP_THREADS` | `2` | parallel `javap` processes when reading class files |
| `CODEGRAPH_HOOK_BUDGET_S` | `10` | seconds the post-edit hook (`install --hook`) may take before it names the files it did not check |
| `CODEGRAPH_SHARED` | `1` | `0`: each MCP server keeps its own graph process instead of sharing one per repository, and each shell command opens the graph itself |
| `CODEGRAPH_LINES` | `numbered` | `grep`: `usages` prints source lines as `grep -n` does unless `lines` says otherwise |
| `CODEGRAPH_IDLE_MIN` | `15` | minutes without a call after which the shared graph process stops, when no MCP session is running |
| `CODEGRAPH_TRACE_MS` | unset | `N`: the MCP server prints each graph statement that took N ms or more on stderr |

## What leaves the machine

Nothing from `codegraph` itself: indexing, queries, the MCP server and the
edit hook talk only to a Relate server on loopback and to `git`, `javap` and
the indexer. Two things can reach the network:

- Relate has usage telemetry (an install id, OS, version, the kind of
  command; no query text or paths). `codegraph` sets `RELATE_TELEMETRY=0` on
  every call it makes. Running `relate` by hand does not, unless you set it.
- `index --libs`, which is off unless asked for, runs `mvn` or `./gradlew` in
  the repository to read the classpath, offline first and online if that
  fails. That executes the repository's build files. Once asked for, it is
  kept for `refresh`, which runs it again when a build file changed.

`codegraph` never runs the project's build. `index` stops when there are no
class files and names a build command to run.

## Limits

- Tested on Java with Maven. Gradle builds work, including `--libs` and
  `build/generated`, but that is checked on a small fixture only. Kotlin
  and Scala rely on class files; they were tried on libraries with their
  released jars, not from a Gradle or sbt build of their own.
- Anonymous subclasses, what they override, and the hand-off step in
  `path` come from class files only.
- Overloads of one method share `fqn`; `params` and `sig` tell them
  apart, and tools take `Type.name(int, String)`, with or without type
  arguments. A call the compiler does not have, from code without class
  files or edited since the build, has an edge to every overload it fits
  (`INVOKES.candidates`): by argument count in Java and Kotlin, every
  overload in Scala. JDK and
  library methods are one node per name, with `INVOKES.overloads` on the
  call.
- Scala from source is text rules on top of the parser (receivers with a
  written type, members of objects, vals of the enclosing types, class
  bodies). A call the released jar has inlined stays as `unconfirmed`.
  Numbers per repository are in FINDINGS, "Hardening on larger
  repositories".
- Rust was tried on two repositories, with no agent task. What it
  leaves out is listed under "Rust" above.
- Reflection and dependency injection are edges only where the code names
  the class or member in an annotation or as a constant. Not seen: names
  built at run time, providers inside libraries, which candidate a profile
  or condition picks, proxies. See FINDINGS, "Dependency injection and
  reflection".
- `INVOKES.line` is the first call site per caller and callee;
  `INVOKES.lines` has all of them.
- `INVOKES.strategy` says how the source parser resolved a call: `lsp_*`
  is type-resolved, `suffix_match` is a guess by name.
- A file's history follows renames, and commits are every non-merge
  commit, so counts can differ slightly from `git log -- <path>`.
  `CO_CHANGED` leaves out very large changesets.
- Class files are assumed to belong to the checked-out source. A file
  newer than its class files is handled (see above); a build from another
  commit is not detected.
- The indexer keeps a socket under `~/.cache/codegraph/rt/`, or under
  `/tmp/codegraph-<uid>/` when the home directory path is too long. That
  directory must be yours and private (mode 700).
