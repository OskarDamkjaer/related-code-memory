# codegraph: where it stands

An idea-stage prototype with one user. This page says what it is, what we
believe after trying it, and where it is weak. It has no measurements on
purpose: every number, with its date and how often it was run, is in
[FINDINGS.md](FINDINGS.md).

Open work: [TODO.md](TODO.md). Ideas set aside: [PARKED.md](PARKED.md).
Original goals: [VISION.md](VISION.md). How to use it:
[REFERENCE.md](REFERENCE.md). First trial with an agent:
[ONBOARDING.md](../ONBOARDING.md).

## What it is

One command builds a JVM repository and indexes it into a Relate store:
types, methods, calls, inheritance, field access and module dependencies,
parsed from source and then replaced by what the compiler wrote into the
class files, joined with git history. A coding agent asks that graph
from its shell: a few commands (`codegraph usages` and others) and
read-only Cypher. The same tools are an MCP server for an agent without a
shell. A person can use the same graph at the same time, through a shell
or Neo4j Browser.

## The stance for trials

- **A long index is fine.** It runs once per checkout, before work starts.
  Speed is not what blocks use.
- **Reuse the index while people work.** The graph is a snapshot. Edits do
  not invalidate it; what changed since is known per file.
- **Say where the graph is unsure, and let the agent fall back there.**
  Grep and reading files are a strong fallback. Every answer names the
  files that changed since indexing (`[stale graph]`) and the files whose
  edges come from source parsing only (`[source only]`). Everything else
  is what the compiler emitted.
- **So a build is required.** Without class files `index` stops and names
  the build command. A source-only graph exists, on request.

## What we believe so far

Each of these rests on a small number of runs on one or two repositories.
FINDINGS says how many.

- **It helps on questions grep cannot answer in one step:** call chains
  through overrides, hierarchies, what reaches a JDK method, what changes
  together. With class files these take one or two queries.
- **It does not help on routine changes.** On the change tasks tried,
  agents got there with grep as fast and as correctly, with or without the
  graph. Whether it helps on changes where the agent has to explore first
  is untested, because we have not found such a task.
- **Agents do not reach for it by themselves.** With one line in their
  instructions they use it on some tasks, at about the same cost. The line
  has to actually reach the agent, which has failed once.
- **With class files the graph is the compiler's.** From source alone,
  Java is close to complete and Kotlin and Scala have about half of their
  calls. That gap is why a build is required.
- **Rust works with rust-analyzer as the compiler.** Types, traits, impls,
  calls and field access come from what rust-analyzer resolved, and every
  tool answers on it. Tried on ripgrep and on Relate's own source, where
  the call lines grep finds for uniquely named functions are all in the
  graph (FINDINGS, "Rust on Relate"). Measured the same way as Java on a
  Java repository, it has about as many of the compiler's calls as Java
  from source, and agents answer the same questions equally well on both
  (FINDINGS, "Rust and Java measured the same way"). Where a debug build
  has written its LLVM IR, the index takes the compiler's calls from it,
  as it takes them from class files for JVM code (FINDINGS, "Rust: the
  build's calls merged into the graph"). One change task was done on it
  by agents, with and without the graph, with the same result.

## Where it is weak

- **Onboarding.** The install builds the indexer from C and has not been
  done by anyone else. See TODO.
- **Refresh** is a full rebuild, build included. Answers come from the old
  graph, with a note, until the new one is swapped in.
- **Memory.** The graph process holds the whole graph.
- **Coverage.** Dependency injection and reflection are edges of their
  own, where the code names the class or member in an annotation or as a
  constant, plus a few labelled guesses. One agent question so far. Gradle
  support is checked on a small fixture only. Kotlin and Scala were tried
  with released jars as class files, not from their own builds.
- **Rust** is as right as rust-analyzer, checked against the calls in the
  compiler's own output for nine crates (FINDINGS, "Rust: conversions,
  drops, receivers and a compiler view"). Conversions behind `?` and
  `.into()` and receiver types are inferred from types written as text,
  which works well where tried; drops are found for locals only unless a
  build's LLVM IR is there. A first index of a large workspace takes
  minutes. Six question shapes put to agents, most of them twice, all
  answered as well with grep (FINDINGS, "Rust and Java measured the same
  way").
- **Evidence.** Usefulness is shown on questions, on one large repository,
  by one user. Separately, the answers were checked for correctness with
  agent questions on a set of Java, Kotlin and Scala repositories
  (FINDINGS, "Hardening on larger repositories"); that says the graph is
  right more often, not that it helps.

## Housekeeping

- **Patched indexer.** A hard fork of codebase-memory-mcp with patches for
  JVM code, listed in [INDEXER_PATCHES.md](INDEXER_PATCHES.md). No merges
  from upstream are planned.
- **Tests.** `python3 codegraph/test_units.py` for the tool. The indexer's
  own suite has known failures, attributed in INDEXER_PATCHES.md.
