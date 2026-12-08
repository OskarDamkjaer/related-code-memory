# codegraph: a code graph of your repository in Relate

> **Status: an idea-stage prototype.** One person has used it. It is not a
> product, has no releases and no support, and installs by building from
> source. It is tested on a handful of open-source Java, Kotlin and Scala
> repositories on Linux. Expect rough edges, and expect things to change or stop. If you
> try it, treat its answers as a strong hint and check what matters.

codegraph turns a JVM repository (Java, with Kotlin and Scala as far as
they compile) into a graph of types, methods, calls, inheritance and field
access, joined with its git history, and stores it in
[Relate](https://github.com/relatedb/relate). A coding agent queries that
graph over MCP, and a person can query the same graph with Cypher.

It is for questions that take grep several steps: call chains through
overrides, type hierarchies, what reaches a JDK method, what a diff
affects, what changes together.

## What to expect

- **It needs a build.** Calls, field accesses and supertypes come from the
  class files the compiler wrote, so the graph is as right as the compiler
  for everything that was built. Without class files `index` stops.
- **It is a snapshot.** Edits since indexing are not in it. Every answer
  says which of the files it used have changed (`[stale graph]`) or had no
  current class files (`[source only]`), so the agent knows where to check
  for itself. A refresh is a full rebuild and takes minutes on a large
  repository.
- **It helps on exploration, not on routine edits.** Where one grep
  answers the question, agents do as well without it.
- **Agents do not use it unless told to.** One line in the agent's
  instructions is needed; see [ONBOARDING.md](ONBOARDING.md), step 7.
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
codegraph index --build "mvn -q -DskipTests test-compile"
```

```bash
codegraph install
```

`index --build CMD` runs your build, then indexes; later refreshes build
first too. `install` writes `.mcp.json`, so that Claude Code starts the MCP
server, and a "Code graph" section into CLAUDE.md. For another agent,
register an MCP server with command `codegraph` and arguments
`["mcp", "/path/to/repo"]`. The graph is in `.codegraph/`, which ignores
itself in git.

**Ask.** Restart the agent in the repository and ask something like:

- "Which classes implement `StorageEngine`, directly or through a
  superclass, and in which modules?"
- "Can `forceCheckPoint` reach `FileChannel.force`? Show the call chain."
- "Which files change together with the one I am working on?"

## What the agent gets

| Tool | For |
| --- | --- |
| `schema` | labels, relationships, example queries (call once) |
| `cypher` | any read-only Cypher statement |
| `find` | locate a type/method/field by name, `Type.member`, fqn or free text |
| `usages` | callers / implementors / dependents / readers+writers of a symbol; call sites with their source (`context`) |
| `hierarchy` | all supertypes and subtypes of a type |
| `path` | the shortest call chain from one method or type to another, following overrides, also those in anonymous classes; an object handed to a library is an assumed step |
| `impact` | what the current diff, or a symbol you name, reaches: changed members, callers, tests to run, modules |
| `refresh` | rebuild the graph in the background after edits |

## What you get

The same graph, at the same time as the agent. Everything opens it
read-only.

```bash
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
| `codegraph/` | the tool: CLI, graph export, bytecode reader, MCP server, unit tests |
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
