# codegraph: a code graph of your repository in Relate

codegraph turns a JVM repository (Java, Kotlin, Scala) into a graph of types,
methods, calls, inheritance and field access, joined with its git history, and
stores it in [Relate](https://github.com/relatedb/relate). Your coding agent
queries that graph over MCP, and you can query the same graph with Cypher.
It answers questions that grep cannot answer in one step: call chains through
overrides, type hierarchies, what reaches a JDK method, what changes together.

It is a prototype with one user so far. Where it stands and what was learned:
[docs/OVERVIEW.md](docs/OVERVIEW.md). The measurements behind that:
[docs/FINDINGS.md](docs/FINDINGS.md). What could come next:
[docs/TODO.md](docs/TODO.md). The original goals:
[docs/VISION.md](docs/VISION.md).

The source parser is a fork of
[codebase-memory-mcp](https://github.com/DeusData/codebase-memory-mcp)
(MIT, © DeusData) at commit `809b60f7`, with a few patches for JVM code. We do
not merge from upstream. What differs is listed in
[docs/INDEXER_PATCHES.md](docs/INDEXER_PATCHES.md).

| Where | What |
| --- | --- |
| `codegraph/` | the tool: CLI, graph export, bytecode reader, MCP server, unit tests |
| `codegraph/eval/` | the evaluation harness and its results (see its README) |
| `docs/` | overview, findings, ideas, goals, indexer patches |
| `Makefile.cbm`, `src/`, `internal/`, `vendored/`, `tests/` | the indexer (C), built into `build/c/`; `.clang-format`, `.clang-tidy` and `.cppcheck` are its lint configs from upstream |
| `LICENSE`, `THIRD_PARTY.md` | upstream's licence and the vendored components' licences |

Four names, one tool: this repository is `related-code-memory`, the tool is
`codegraph`, the database is Relate, and the indexer binary it builds is
`codebase-memory-mcp` (upstream's name).

## Install (about ten minutes, most of it the indexer build)

To have a coding agent take you through install, indexing and a first
trial, point it at [ONBOARDING.md](ONBOARDING.md).

The time does not include indexing your repository and building it for
bytecode (see [Use](#use)); on a codebase the size of neo4j those take longer
than the install.

Needs `python3` (3.9+, standard library only), `git`, a C and C++ compiler
with `make` for the build, and two binaries (below). Also a JDK (`javap`)
and the build tool of the repository you index (Maven, Gradle or sbt): the
graph is built from class files. Linux and macOS; tested on Linux only.

```bash
# 1. Relate 1.5.0 or later, a single binary downloaded into ~/.local/bin
curl -sSfL https://relatedb.ai/install.sh | bash
~/.local/bin/relate --version   # it worked if this prints a version
```

```bash
# 2. The indexer, built from this repository. Run it in the repository root.
#    About 7 minutes on four cores, longer on fewer.
make -f Makefile.cbm cbm -j"$(getconf _NPROCESSORS_ONLN)"
ls -l build/c/codebase-memory-mcp   # the build worked if this exists
```

Build it here even if you already have codebase-memory-mcp installed: this
copy has fixes the graph depends on (Kotlin declarations, Java nested types,
calls into packages named like `gql` or `config`). The binary stays in
`build/c/` of this checkout and codegraph finds it there. It uses its own
cache directory, so the indexes of an installed codebase-memory-mcp are not
touched. To use another binary, set `CODEGRAPH_INDEXER` to its path.

```bash
# 3. Put codegraph on your PATH (or call it by its full path). Run it in the
#    repository root.
mkdir -p ~/.local/bin
ln -s "$PWD/codegraph/codegraph" ~/.local/bin/codegraph
codegraph --help   # it worked if this prints the commands
```

`~/.local/bin` must be on your `PATH`. Keep the checkout where it is: the
symlink points into it.

## Use

```bash
cd /path/to/your/repo   # e.g. a clone of neo4j/neo4j
codegraph index --build "mvn -q -DskipTests test-compile"
                       # builds, then indexes; ~3 min for neo4j/neo4j once built
                       # (13k files, 71k commits). refresh builds again.
codegraph install      # writes .mcp.json so Claude Code starts the MCP server,
                       # and a "Code graph" section in CLAUDE.md
```

The graph needs a build. `codegraph index` picks up `target/classes`,
`build/classes` and sbt's `target/scala-*` by itself, and with them every call
in the graph is one the compiler emitted, and JDK and library types become
nodes. Without class files it stops and names the build command;
`--build CMD` runs that command before every index and refresh. A graph from
source parsing only (`--no-bytecode`) has about 96% of Java calls, half of
Kotlin's and Scala's. See [Bytecode](#bytecode).

Other MCP clients: command `codegraph`, arguments `["mcp", "/path/to/repo"]`.

Optional: `codegraph install --hook` also adds a Claude Code hook that, after
an edit changes a method's declaration, shows the agent that method's callers
and overrides. Off by default; see FINDINGS, "Post-edit hook".

`install` writes two files into the repository you run it in, `.mcp.json`
and `CLAUDE.md` (created if missing). Both show up as untracked files; commit
them or not as you prefer. With codegraph on your `PATH`, `.mcp.json` holds no
paths of your machine (command `codegraph`, arguments `["mcp"]`; Claude Code
tells the server the project directory), so it works for colleagues who have
codegraph installed too. The graph itself is in `.codegraph/`, which ignores
itself. To remove codegraph from a repository, delete `.codegraph/`,
`.mcp.json` (or its `codegraph` entry) and the block between
`<!-- codegraph:begin -->` and `<!-- codegraph:end -->` in CLAUDE.md (and
AGENTS.md, if it was written there).

The CLAUDE.md section is there because an agent keeps to grep and file reads
unless the project tells it otherwise. It says when to use which tool (also
written to AGENTS.md if the repository has one; `--no-instructions` skips it,
`--print-instructions` shows it). Measured once, with the one-line form
"Prefer using codegraph over grep, awk, etc for code exploration", three
runs per arm on two change tasks: the agent used the graph on one task in
every run and on the other in none, at the same correctness and about the
same cost. The instruction has to reach the agent: check by asking a new
session what its instructions say about codegraph. See FINDINGS, "Trial:
prefer codegraph".

### Try it

Start Claude Code in the repository and ask questions like these (neo4j names;
use your own):

- "Which classes implement `StorageEngine`, directly or through a superclass,
  and in which modules?" (a hierarchy)
- "Can `forceCheckPoint` reach `FileChannel.force`? Show the call chain."
  (a call chain into the JDK; needs bytecode)
- "Which files change together with the file I am working on, without a code
  dependency between them?" (git history joined with the code)

In the evaluation, questions like these took the agent one or two graph calls
when the graph had bytecode. Ask it which tools it used, or run
`codegraph stats` afterwards.

The agent gets eight tools:

| Tool | For |
| --- | --- |
| `schema` | labels, relationships, example queries (call once) |
| `cypher` | any read-only Cypher statement |
| `find` | locate a type/method/field by name, `Type.member`, fqn or free text |
| `usages` | callers / implementors / dependents / readers+writers of a symbol |
| `hierarchy` | all supertypes and subtypes of a type |
| `path` | the shortest call chain from one method or type to another, following overrides |
| `impact` | what the current diff reaches: changed members, callers, tests to run, modules |
| `refresh` | rebuild the graph in the background after edits |

You can use the same graph yourself, at the same time as the agent:

```bash
codegraph query "MATCH (t:Type {name:'StorageEngine'})<-[:IMPLEMENTS|EXTENDS]-+(i) RETURN i.fqn, i.artifact"
codegraph shell        # interactive Cypher
codegraph serve        # Bolt on 7687 + HTTP on 7474: open Neo4j Browser against it
codegraph status       # which commit is indexed, which files changed since
codegraph refresh      # rebuild with the options used last time
codegraph stats        # what agents called: calls, errors, time, answer size per tool
```

Everything opens the store read-only (Relate takes no lease for read-only
opens), so the agent's MCP server, your shell and Neo4j Browser do not block
each other. `codegraph index` builds a new store next to the old one and swaps
it in; a running MCP server notices and reopens it on its next call. All MCP
servers of a repository share one graph process (about 2 GB for neo4j/neo4j with
bytecode), started by the first and stopped when the last one exits; your
shell and Neo4j Browser open their own.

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

`codegraph query "..."` or the `schema` tool prints the full description. The
git part has the same shape Relate's own `git-to-graph` importer writes
(`Person.email`, `Commit.sha`, `File.path`, `CO_CHANGED.count`).

## Bytecode

```bash
codegraph index --build "mvn -q -DskipTests test-compile"   # build, then index; refresh does both
mvn -q -DskipTests test-compile && codegraph index          # or build yourself
codegraph index --bytecode ~/jars   # or point it at jars / class directories
codegraph index --libs              # Maven: also the dependency jars' types (runs mvn)
codegraph index --no-bytecode       # source only, even if class files are there
```

When class files are there, `javap` (from the JDK) reads them and the graph
gets what source parsing cannot give and grep cannot find:

- **Certainty.** Every call, instantiation, field access and supertype edge
  carries `origin`: `both` (source and compiler agree), `bytecode` (only the
  compiler saw it), `source` (the compiler does not have it; rare, often a
  macro or an inlined call), `inlined` (a read of a compile-time constant,
  which the compiler copies into the reader). Calls that were matched by method name alone and
  that the compiler does not have are left out of the graph. On neo4j, calls
  from compiled Java go from 96% to 100% of what the compiler emitted.
- **The JDK and libraries.** `(:Type:External)` and `(:Method:External)` nodes
  for what your code extends, implements, calls or instantiates. "Which of our
  methods can reach `FileChannel.force`", "who implements
  `java.lang.AutoCloseable`", "where do we call `System.exit`".
- **Overloads and receivers.** `INVOKES.overloads` says which overload a call
  site binds to and `INVOKES.receiver` the static type it is called on;
  `Method.overloads` lists the overloads behind a node.
- **Reachability.** `OVERRIDDEN_BY` (also without bytecode) plus exact
  overrides from the class files: "can `forceCheckPoint` reach
  `FileChannel.force`" is one path over `INVOKES|OVERRIDDEN_BY`.
- **What the compiler added.** Calls in lambdas and anonymous classes are
  attributed to the enclosing method; Scala and Kotlin calls are resolved by
  the compiler instead of by name.

When a source file is newer than its class files (edited or pulled since the
last build), codegraph leaves that file's compiled edges out and uses its
source edges. The same holds for a file with no class files at all (a module
that was not built). `index` and `status` count both, and answers that use
such a file end with a `[source only]` note. With `--build`, `refresh` builds
first, so they come back; without it, build, then refresh.

## Staleness

The graph is a snapshot of the working tree at index time, uncommitted edits
included. `meta.json` records the commit and a content hash of every file that
was dirty, so codegraph knows exactly which source files differ now.

- Every MCP answer ends with a `[stale graph]` note when something changed:
  the indexed commit against the checkout, the changed files, and which of
  them this particular answer uses. No note means the answer is current.
- `refresh` (MCP tool) or `codegraph refresh` rebuilds in the background.
  Readers keep the old graph until the new one is swapped in.
- The MCP server starts a rebuild by itself when the checkout moves to another
  commit (pull, checkout, commit). `CODEGRAPH_AUTO_REFRESH=always` also
  rebuilds after uncommitted edits, `off` never does.
- A rebuild is a full rebuild and takes as long as the first index (about 3 minutes
  on neo4j, plus the build when `--build` is set; javap output is cached per jar
  or class directory). The indexer's own database is deleted after each index
  (1.1 GB on neo4j); `--no-compact` keeps it, so a refresh re-indexes only
  changed files (indexer step 19 s instead of 46 s on neo4j). Delta refresh is
  parked.

A runaway query cannot take the machine down: the graph process is capped at
half of physical memory (`CODEGRAPH_QUERY_MEM_GB` to change it) and restarted
when a statement hits the cap.

## Architecture rules

A rule is a Cypher file that returns the violations. Put rules in
`.codegraph/rules/*.cypher` (examples in [`codegraph/rules-examples/`](codegraph/rules-examples/)), then:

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

## Known limits

- From source alone, checked against the class files (one run each):
  on neo4j's Java, inheritance is essentially exact, `INVOKES` has 96.1% of
  the calls at 99.5% precision, reads 95% at 98%, writes 97% at 99%; on
  commons-lang, calls 98.6% at 97.0%. With class files the graph has the
  compiler's calls. Details in FINDINGS.md.
- `INVOKES.strategy` says how a call was resolved: `lsp_*` is type-resolved
  (99% right), `suffix_match` is a name guess (30 to 60% right).
- Overloaded methods are one `:Method` node; calls to any overload point at it
  (with bytecode, `overloads` tells them apart).
- Kotlin and Scala need class files (`index` requires them). From source alone the graph has about half
  of the Kotlin calls (ktor: 52% found, 71% right) and about 53% of the Scala
  calls (neo4j's Cypher code; matched by name or a declared receiver type,
  plus `apply`/`unapply` for `Foo(...)`); Scala supertypes are 68% found, the rest mostly traits the
  compiler adds. With class files, 94 to 99% of the compiler's
  calls land on a source node.
- A file's history follows renames, like `git log --follow`; commits are
  every non-merge commit, so counts can be slightly higher than plain
  `git log -- <path>`, which simplifies history per path.
- No reflection or dependency injection. Without bytecode also no generated
  code, and library/JDK types are not nodes.
- `INVOKES.line` is the first call site per caller/callee pair;
  `INVOKES.lines` has all of them (from source, 91% of the sites the
  compiler records on neo4j; with bytecode, the compiler's).
- The indexer keeps a socket under `~/.cache/codegraph/rt/`, or under
  `/tmp/codegraph-<uid>/` when your home directory path is too long for a
  socket path. That directory must belong to you and be private (mode 700);
  if it is not, `codegraph index` stops and says so.
