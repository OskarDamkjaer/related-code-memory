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
- **Overloads and receivers.** Overloads share one `:Method` node;
  `INVOKES.overloads` says which overload a call binds to,
  `INVOKES.receiver` the static type it is called on.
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
```

The `schema` tool prints the full description. The git part has the shape
of Relate's own `git-to-graph` importer.

`codegraph query "..."` runs any read-only statement.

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

## Limits

- Tested on Java with Maven. Gradle builds work, including `--libs` and
  `build/generated`, but that is checked on a small fixture only. Kotlin
  and Scala rely on class files.
- Overloaded methods are one `:Method` node.
- No reflection and no dependency injection, apart from `ServiceLoader`
  (`PROVIDED_BY`).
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
