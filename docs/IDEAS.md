# Ideas: what could make codegraph more accurate, faster or more useful

Open directions, not a plan. Each idea says what we already know and a small
first step, so it can be picked up without redoing the analysis. Rigor is
light on purpose: one run, reading the transcripts and a few numbers where
they are cheap are enough to decide whether an idea is worth more.

Add new ideas at the end of the section they belong to, in the same shape.
When one is done or dropped, move its conclusion to [FINDINGS.md](FINDINGS.md)
and delete it here.

Test repositories for now: neo4j/neo4j (Java, the existing baseline) and
Scala projects (a few small ones, one larger one for harder tasks).

## Bugs

None open.

## Completeness and accuracy

### Java from source: the last 6% of calls, field access

Calls from source are 94% of what the compiler emitted at 96 to 98% right;
field reads 83%, writes 78%. A quarter of the missing calls sit in lambdas
whose parameter type comes from a project interface; the rest has no single
cause (see FINDINGS, "What is still missing from Java calls").

First step: rerun the source-against-bytecode comparison on neo4j
(`codegraph/eval/truth*.py`, or the bytecode merge counters below), bucket
the misses by construct and pick the largest bucket that the export step
can repair without touching the indexer.

### The bytecode merge as a free accuracy measure

Done: every index with class files logs, per language, how the source graph
compares with the compiler (calls, reads, writes, supertypes: found and
confirmed) and stores it in `meta.json: source_accuracy`. On neo4j (HEAD of
2026-10-20) Java comes out at calls 89% found / 96% confirmed, reads 83 / 83,
writes 78 / 98, supertypes 100 / 100, close to the javap evaluation in
FINDINGS (calls 94 / 96-98; scope differs: that one left out generated and
shaded classes). Scala: calls 36 / 55, reads and writes 0; supertypes were
1 / 99 and are now 68 / 97 (see FINDINGS, "Scala supertypes from source").

### Name guesses without bytecode

README limit: `suffix_match` calls are 30 to 60% right. With class files the
unconfirmed ones are dropped; without them every guess stays in the graph
with the same `INVOKES` label as a type-resolved call. In a round-two sample
10 of 10 `unique_name` edges were wrong (`a && b` linked to an unrelated
`&&` method).

First step: on neo4j without bytecode, count how many answers of `usages`
and `path` rest on a name guess. Then try either leaving `unique_name` out
by default, or keeping the guesses but having the tools list them apart
("possibly also: ...") so an agent knows which callers to check.

### Every call site, not only the first

README limit: `INVOKES.line` is the first call site per caller/callee pair.
`impact`, `path` and an agent about to change a signature want all of them;
today they have to read the caller to find the others.

First step: keep the sorted list of lines (`INVOKES.lines`), from source
and from the bytecode line tables, and show them in `usages` and `path`.
Check the size cost on neo4j (relationship count stays the same).

### Dependency injection and service loading

README limit: no reflection or dependency injection, so a call through an
interface that is wired at runtime ends at the interface. `OVERRIDDEN_BY`
covers the "any implementation" case; what is missing is which
implementation is actually bound.

First step: the cheap, declarative part. `META-INF/services/<interface>`
files (neo4j uses ServiceLoader widely) give `(:Type)-[:PROVIDES]->(:Type)`
edges directly. Count them on neo4j and see whether `path` can use them.
Spring/Guice bindings only if a test repository uses them.

### Library types without bytecode

README limit: without class files, JDK and library types are not nodes, and
code generated at build time is missing. `--bytecode` already accepts jars.

First step: when the repository is a Maven or Gradle build, ask it for the
dependency classpath (`mvn dependency:build-classpath`, a Gradle init
script) and read those jars for types only (no call edges), so `hierarchy`
and `usages` of a library type work without building the project. Index
`target/generated-sources` when it exists.

### One node per overload

Overloaded methods are one `:Method` node. With bytecode, `overloads` on the
node and on each call tells them apart; without it, calls to any overload land
on the same node. Splitting changes method identity throughout the indexer.

First step: count how often it matters on neo4j and on a Scala project
(methods with overloads that are called, share of calls to them).

## Scala and Kotlin from source

### Scala from source

Done on neo4j's Cypher modules (Maven compiles them, no sbt needed):
supertypes 1% -> 68% found (97% of declared ones), `apply`/`unapply` calls
added; calls overall 38% found. See FINDINGS. What remains needs types; a
small project would not change that. Not worth more without a new angle (see
NEW_IDEAS: SemanticDB).

### Kotlin from source

About half of the calls (ktor: 52% found, 71% right). Needs real type
resolution in the indexer's Kotlin resolver. Lower priority than Scala until
a Kotlin user shows up.

## Git history

### File history across renames

README limit: commit counts per file can differ from `git log -- <path>`.
The bigger gap behind it: `TOUCHED` is per path, so a file that was moved
(neo4j moves packages often) has its history split between two `File`
nodes, and "who changed this" or "what changes with this" stops at the
move.

First step: read the log with `--name-status -M` and add
`(:File)-[:RENAMED_FROM]->(:File)` or merge the old path's commits into the
current file. Check on neo4j how many current files have history under
another path.

## Usefulness

### Harder tasks on neo4j and a Scala project

The agent evaluation used tasks small enough to build and test, and on those
an agent with a shell did as well without the graph; on code changes it never
called the graph. Whether the graph helps on changes where the agent has to
explore first is untested.

First step: pick a handful of real commits that touch many files across
modules (an API change with all call sites, a type moved between modules, a
behaviour change that runs through overrides), on neo4j and on a larger Scala
project. Run each once with and without the graph (with bytecode), read the
transcripts: did the agent reach for the graph, where did it get lost, which
files of the real commit did it miss.

### Does the CLAUDE.md section help on exploring work

Smoke-tested only on small edits (no effect) and one call-chain question
(more calls, slower). The harder tasks above are the natural place to try it
with and without the section.

## Refresh

Every refresh is a full rebuild: about 1 min 44 s on neo4j with bytecode, of
which 5 s indexer, 75 s export (22 s git history, 8 s bytecode merge) and
22 s import. Uncommitted edits are reported per answer, not rebuilt.

### Delta refresh, in various shapes

Shapes worth comparing, from cheap to hard:

- **Incremental git history.** Only new commits are read; the 22 s of git
  history in every export drops to near zero after a pull. Independent of
  the rest.
- **Profile the full rebuild.** 75 s of export may have easy wins before any
  delta logic is needed.
- **Overlay for dirty files.** Keep the indexed store, index only the changed
  files into a small side graph, and let the MCP server answer from both,
  with the side graph winning for those files. No store mutation.
- **Per-file replace.** Delete what a changed file owns and import its new
  nodes and edges in place. The hard part: edges from unchanged files into
  the changed one are resolved globally in the export today. Relate's import
  only creates new stores, so this needs Cypher writes or a store feature.
- **Watch mode.** A file watcher that keeps the overlay current while the
  agent edits.

First step: read how FalkorDB's code-graph tooling (Auryn, which `impact`
and `stats` borrow from) updates its graph, write down which of the shapes
it is, then try incremental git history as the cheap win.

## Performance

### Memory: one graph process per session

Each MCP server keeps its own warm `relate serve` with the whole graph,
1.2 GB for neo4j, 1.5 GB with bytecode. Three agent sessions and a shell on
one repository is 5 to 6 GB.

First step: one shared server per repository, started by the first session
and reached by the others over a local socket; measure memory with three
sessions.

### `path` speed

13 s on neo4j with bytecode for a 7-call chain. Fine for an agent, slow for
a person.

First step: time it per phase; try a search from both ends, or a bounded
Cypher path query, and compare.
