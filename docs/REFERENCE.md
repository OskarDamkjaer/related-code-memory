# codegraph reference

How to use it day to day. For a first install see
[ONBOARDING.md](../ONBOARDING.md) or the [README](../README.md). This page
describes behaviour and leaves out measurements; those are in
[FINDINGS.md](FINDINGS.md), with dates.

## Indexing

```bash
codegraph index --build "mvn -q -DskipTests test-compile"   # build, then index; refresh does both
codegraph index                     # you built already: finds the class files by itself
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
  method.

A source file that is newer than its class files, or has none, keeps its
edges from source parsing. `index` and `status` count those files, and
answers that use one end with `[source only]`. Build and refresh to get
the compiler's edges back.

`--no-bytecode` gives a graph from source parsing alone. For Java that is
close to complete; for Kotlin and Scala it has roughly half the calls.

## Staleness and refresh

The graph is a snapshot of the working tree at index time, uncommitted
edits included. codegraph records the commit and a hash of every dirty
file, so it knows which source files differ now.

- An MCP answer ends with `[stale graph]` when files it used have changed
  since indexing, and names them. No note means the answer is current.
- `refresh` (MCP tool) or `codegraph refresh` rebuilds in the background
  with the options of the last index, `--build` included. Readers keep the
  old graph until the new one is swapped in.
- The MCP server starts a rebuild by itself when the checkout moves to
  another commit. `CODEGRAPH_AUTO_REFRESH` changes that.
- A rebuild is a full rebuild. With `--no-compact` the indexer step reads
  only changed files, at the cost of a large cache in `.codegraph/`.

## Sharing the graph

Everything opens the store read-only, so the agent's MCP server, a shell
and Neo4j Browser do not block each other. `index` builds a new store next
to the old one and swaps it in; a running MCP server reopens it on its
next call. All MCP servers of one repository share one graph process,
which holds the whole graph in memory. It is capped
(`CODEGRAPH_QUERY_MEM_GB`) and restarted when a query hits the cap.

## Installing into a repository

`codegraph install` writes `.mcp.json` and a "Code graph" section in
CLAUDE.md (and AGENTS.md if there is one). Both show up in `git status`;
commit them or not.

- `--no-instructions` leaves CLAUDE.md alone, `--print-instructions` shows
  the section.
- `--hook` adds a Claude Code hook that, after an edit changes a method's
  declaration, shows the agent that method's callers and overrides. Off by
  default.
- With `codegraph` on the PATH, `.mcp.json` holds no paths of your machine,
  so it works for anyone who has codegraph installed.

To remove codegraph from a repository, delete `.codegraph/`, the
`codegraph` entry in `.mcp.json`, and the block between
`<!-- codegraph:begin -->` and `<!-- codegraph:end -->` in CLAUDE.md.

## The graph

```
(:Artifact)-[:CONTAINS]->(:File {path})-[:DECLARES]->(:Type:Class|Interface|Enum)-[:DECLARES]->(:Method|:Field)
(:Package)-[:CONTAINS]->(:Type)
(:Type)-[:EXTENDS|IMPLEMENTS]->(:Type)        (:Method)-[:OVERRIDES|OVERRIDDEN_BY]->(:Method)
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
for "what if this changed". A tool error that is not a wrong argument is
written with its traceback to `.codegraph/errors.log`.

`codegraph query "..."` runs any read-only statement.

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

It applies to the sections that have a call-site line: callers, callers
through an overridden supertype method, callers of overriding methods, and
"Instantiated in" for a type. Overriders, readers and writers of a field
and method references are still listed with the line of the declaration.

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
| `CODEGRAPH_AUTO_REFRESH` | `commit` | when the MCP server rebuilds by itself: `commit` (checkout moved), `always` (also uncommitted edits), `off` |
| `CODEGRAPH_QUERY_MEM_GB` | half of physical memory, at least 4 | memory cap of the graph process behind the MCP server |
| `CODEGRAPH_JAVAP_THREADS` | `2` | parallel `javap` processes when reading class files |
| `CODEGRAPH_HOOK_BUDGET_S` | `10` | seconds the post-edit hook (`install --hook`) may take before it names the files it did not check |
| `CODEGRAPH_SHARED` | `1` | `0`: each MCP server keeps its own graph process instead of sharing one per repository |
| `CODEGRAPH_TRACE_MS` | unset | `N`: the MCP server prints each graph statement that took N ms or more on stderr |

## Limits

- Tested on Java with Maven. Gradle builds work, including `--libs` and
  `build/generated`, but that is checked on a small fixture only. Kotlin
  and Scala rely on class files.
- Overloads of one method share `fqn`; `params` and `sig` tell them
  apart, and tools take `Type.name(int, String)`, with or without type
  arguments. A call the compiler does not have, from code without class
  files or edited since the build, has an edge to every overload it fits
  (`INVOKES.candidates`): by argument count in Java, every overload in
  Scala. JDK and
  library methods are one node per name, with `INVOKES.overloads` on the
  call.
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
