# codegraph: a code graph of your repository in Relate

> **Status: an idea-stage prototype.** One person has used it. It is not a
> product, has no releases and no support, and installs by building from
> source. It is tested on a handful of open-source Java, Kotlin and Scala
> repositories and two Rust ones on Linux. Expect rough edges, and expect things to change or stop. If you
> try it, treat its answers as a strong hint and check what matters.

codegraph turns a JVM repository (Java, with Kotlin and Scala as far as
they compile) into a graph of types, methods, calls, inheritance and field
access, joined with its git history, and stores it in
[Relate](https://github.com/relatedb/relate). A coding agent asks that
graph from its shell (`codegraph usages Type.member`), and a person can
query the same graph with Cypher.

A Rust repository works the same way, with rust-analyzer in the place of
the class files; see [docs/REFERENCE.md](docs/REFERENCE.md), "Rust". To
try it, have your coding agent follow [ONBOARDING.md](ONBOARDING.md).

It is for questions that take grep several steps: call chains through
overrides, type hierarchies, what reaches a JDK method, what a diff
affects, what changes together.

## What to expect

- **It needs a build.** Calls, field accesses and supertypes come from the
  class files the compiler wrote, so the graph is as right as the compiler
  for everything that was built. Without class files `index` stops. Rust
  needs no build: `index` runs rust-analyzer itself, which takes minutes
  on a large workspace. Where a build has written LLVM IR, the compiler's
  calls are taken from it as well.
- **It is a snapshot.** Edits since indexing are not in it. Every answer
  says which of the files it used have changed (`[stale graph]`) or had no
  current class files (`[source only]`), so the agent knows where to check
  for itself. A refresh is a full rebuild and takes minutes on a large
  repository.
- **It helps on exploration, not on routine edits.** Where one grep
  answers the question, agents do as well without it.
- **Agents do not use it unless told to.** A sentence in the agent's
  instructions that says when to run which command is needed; see
  [ONBOARDING.md](ONBOARDING.md), step 5. Told so, they run it, usually
  next to a grep.
- **Partly covered:** dependency injection and reflection, where the code
  names the class or member in an annotation or as a constant; what it
  half-names is listed as a guess. Maven is the tested build tool; Gradle
  and sbt are much less so. Released jars of the checked-out tag work as
  class files without a build.

Where it stands and what was learned: [docs/OVERVIEW.md](docs/OVERVIEW.md).
Every measurement, with date and number of runs:
[docs/FINDINGS.md](docs/FINDINGS.md).

## Try it

The easiest way is to let your coding agent do it:

> Read ONBOARDING.md in the codegraph checkout and take me through it.

[ONBOARDING.md](ONBOARDING.md) covers installing, indexing, a
with-and-without comparison on a task of yours, and how to judge
afterwards whether it was useful. By hand, the same steps are:

**Install.** Needs `python3` (3.9 or later), `git`, a C and C++ compiler
with `make`, a JDK, and the build tool of the repository you index. Linux
and macOS; tested on Linux only.

```bash
# 1. Relate 1.5.0 or later, a single binary downloaded into ~/.local/bin
curl -sSfL https://relatedb.ai/install.sh | bash
```

```bash
# 2. The indexer, built in the root of this checkout. Takes several minutes.
make -f Makefile.cbm cbm -j"$(getconf _NPROCESSORS_ONLN)"
```

```bash
# 3. codegraph on your PATH. Keep the checkout where it is: the link points into it.
mkdir -p ~/.local/bin && ln -sf "$PWD/codegraph/codegraph" ~/.local/bin/codegraph
```

**Index and connect**, in the repository you want a graph of:

```bash
mvn -q -DskipTests test-compile   # your own build; codegraph never runs it
codegraph index
```

```bash
codegraph install
```

`index` reads the class files your build left and stops, naming a build
command, when there are none. After later edits: build, then
`codegraph refresh`. `install` writes a one-line "Code graph" section into CLAUDE.md that
tells the agent to prefer `codegraph` and to run `codegraph --usage` once. Any agent with a
shell can use it; nothing has to be restarted. The graph is in
`.codegraph/`, which ignores itself in git.

**Ask.** In the repository, ask the agent something like:

- "Which classes implement `StorageEngine`, directly or through a
  superclass, and in which modules?"
- "Can `forceCheckPoint` reach `FileChannel.force`? Show the call chain."
- "Which files change together with the one I am working on?"

## What the agent gets

Shell commands, run inside the repository:

| Command | For |
| --- | --- |
| `codegraph usages SYMBOL [line\|statement\|block\|method]` | callers / implementors / dependents / readers+writers of a symbol; the declaration and each call site with its source |
| `codegraph find NAME [line\|statement\|block\|method]` | locate a type/method/field by name, `Type.member`, fqn or free text, with its source; a type with its members |
| `codegraph hierarchy TYPE` | all supertypes and subtypes of a type |
| `codegraph path FROM TO` | the shortest call chain from one method or type to another, following overrides, also those in anonymous classes; an object handed to a library is an assumed step |
| `codegraph impact [SYMBOL]` | what the current diff, or a symbol you name, reaches: changed members, callers, tests to run, modules |
| `codegraph query ["MATCH ..."]` | any read-only Cypher statement; without one, the schema |
| `codegraph refresh` | rebuild the graph after edits |
| `codegraph help [COMMAND]` | the commands, or the options of one |
| `codegraph --usage` (or `codegraph`) | the short version, for an agent |

The first command starts a graph server in the background and later ones
answer from it; it stops by itself when idle. The same tools are also an
MCP server (`codegraph install --mcp`), for an agent without a shell.

## What you get

The same graph, at the same time as the agent. Everything opens it
read-only.

```bash
codegraph usages StorageEngine
codegraph query "MATCH (t:Type {name:'StorageEngine'})<-[:IMPLEMENTS|EXTENDS]-+(i) RETURN i.fqn, i.artifact"
codegraph shell        # interactive Cypher
codegraph serve        # Bolt and HTTP, for Neo4j Browser
codegraph status       # which commit is indexed, which files changed since
codegraph refresh      # rebuild with the options used last time
codegraph stats        # what agents called: calls, errors, time per tool
codegraph check        # architecture rules: Cypher files that return violations
```

The schema, index options, staleness, rules, environment variables and
limits are in [docs/REFERENCE.md](docs/REFERENCE.md).

## This repository

| Where | What |
| --- | --- |
| `codegraph/` | the tool: CLI, graph export, bytecode reader, the tools (also as an MCP server), unit tests |
| `codegraph/eval/` | the evaluation harness and its results |
| `docs/` | [overview](docs/OVERVIEW.md), [reference](docs/REFERENCE.md), [findings](docs/FINDINGS.md), [open work](docs/TODO.md), [parked ideas](docs/PARKED.md), [original goals](docs/VISION.md), [indexer patches](docs/INDEXER_PATCHES.md), [work log](docs/LOG.md) |
| `Makefile.cbm`, `src/`, `internal/`, `vendored/`, `tests/` | the indexer (C), built into `build/c/` |
| `LICENSE`, `THIRD_PARTY.md` | licences of the indexer and its vendored components |

Four names, one tool: this repository is `related-code-memory`, the tool is
`codegraph`, the database is Relate, and the indexer binary is
`codebase-memory-mcp`. The indexer is a hard fork of
[codebase-memory-mcp](https://github.com/DeusData/codebase-memory-mcp)
(MIT, © DeusData) with patches for JVM code; we do not merge from upstream.
Build it here even if you have the original installed: the graph depends on
the patches, and the two do not share data.

## Make it yours

You have the source, so change it as you see fit: the tools and what they
answer, their descriptions, the text `install` writes into CLAUDE.md, the
schema. The tool side is plain Python in `codegraph/` with no dependencies,
and `python3 codegraph/test_units.py` checks it. Improvements are welcome
back here, as a pull request or just a note about what you changed and why.
