# codegraph: where it stands

Short status, written 2026-12-07. Open work: [TODO.md](TODO.md). Ideas set
aside: [PARKED.md](PARKED.md). Details and numbers: [FINDINGS.md](FINDINGS.md).
Goals: [VISION.md](VISION.md). How to install and use: the
[README](../README.md). What differs from the upstream indexer:
[INDEXER_PATCHES.md](INDEXER_PATCHES.md).

## What it is

One command builds a JVM repository and indexes it into a Relate store:
types, methods, calls, inheritance, field access and module dependencies,
taken from source and checked against the class files the compiler wrote,
joined with git history. A second command gives a coding agent an MCP server
on that graph: full read-only Cypher plus shortcut tools (`find`, `usages`,
`hierarchy`, `path`, `impact`, `schema`, `cypher`, `refresh`), and, off by
default (`install --hook`), a post-edit hook that shows the callers of a
changed declaration. The same
graph is open to a person at the same time, through a shell or Neo4j Browser.

## The stance for trials

- **A long index is fine.** It runs once per checkout, before work starts:
  the build, then about 3 minutes on neo4j. Speed is not what blocks use.
- **Reuse the index while people work.** The graph is a snapshot; edits do
  not invalidate it. What changed since is known per file.
- **Say where the graph is unsure, and let the agent fall back there.** Its
  usual tools (grep, reading files) are a strong fallback. Every answer names the files that changed
  since indexing (`[stale graph]`) and the files whose calls come from source
  parsing only, because their class files were older or missing
  (`[source only]`, which tells the agent to verify those the way it
  normally would). Everything else
  is what the compiler emitted.
- **So a build is required.** Without class files `index` stops and names
  the build command; `--build CMD` makes every index and refresh build first.
  `--no-bytecode` gives a source-only graph on purpose.

Faster indexing, cheaper rebuilds and delta refresh come later (PARKED.md).
The next step is onboarding and installation (TODO.md).

## What we learned

- **It helps on questions grep cannot answer in one step.** Call chains
  through overrides, type hierarchies, "what reaches this JDK method", what
  changes together. With class files these take one query.
- **It does not help on routine changes.** On real commits and on two
  synthetic "add a parameter" tasks at neo4j HEAD (callers that never name
  the type, 3 to 6 times more grep hits than real calls), agents solved them
  with grep in under 90 s, with or without the graph. One run each.
- **Agents do not reach for it by themselves.** The MCP tools are rarely
  called unprompted. The post-edit hook gets its answers read, but on the
  tasks tried agents already had them from grep, so it is off by default. With "Prefer
  using codegraph over grep, awk, etc for code exploration." in the
  instructions they used it on one of two tasks every time, at about the
  same time, cost and correctness (three runs per arm).
- **With class files the graph is the compiler's.** Java from source alone
  is 96.1% of calls found and 99.5% right on neo4j, 98.6% and 97.0% on
  commons-lang. Kotlin and Scala from source have about half the calls
  (Scala 54% found, 78% right), which is why a build is required.
- **Library types come from the build too.** With `--libs` on a Maven
  build, the dependency jars' types and supertypes are in the graph.

## Where it is weak

- **Refresh** is a full rebuild: the build, then about 3 minutes on neo4j.
  Answers come from the old graph, with a note, until it is swapped in.
- **Memory:** the graph process holds the whole graph, about 2 GB for neo4j;
  agent sessions share one.
- **Overloads** share one node. **Gradle** gets neither library types nor
  `build/generated`.
- **Usefulness** is shown on questions, not on code changes.

## Housekeeping

- **Patched indexer:** about 400 changed lines in the upstream indexer, listed
  in [INDEXER_PATCHES.md](INDEXER_PATCHES.md), plus the 2026-12-07 changes
  (generated sources, inherited overloads, generic method inference, the
  `java.net.http` seed), described in FINDINGS. Hard fork at upstream commit
  809b60f7, no further merges planned.
- **Indexer test suite:** the Java and discovery suites pass (612 tests,
  2026-12-07); the full suite was last run before the cut (11,026 passed,
  16 failed, all attributed in INDEXER_PATCHES.md).
