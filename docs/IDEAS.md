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

### Indexer output differs between runs

Three re-indexes of neo4j with the same class files and changes only in the
Java resolver: the compiler call count in the merge was 250,771, 251,592,
250,751, and strategies the changes do not touch moved too
(`lsp_static_import` 10,651 / 10,697 / 10,650, `try_with_resources` 5,138 /
5,197 / 5,138). So some edges depend on scheduling. It makes small accuracy
changes hard to read and a refresh can change answers with no code change.

First step: index neo4j twice with the same binary, diff the INVOKES edges
(caller, callee, strategy), and look at what differs.

## Completeness and accuracy

### Java from source: the last 6% of calls, field access

Calls from source are now 90.2% found / 97.8% confirmed by the merge
counters (FINDINGS, "Return types of a file's own methods"); field reads
83%, writes 78%. The misses are bucketed; the largest groups are receivers
whose type comes from generics, lambda parameters and pattern variables.
Next step in NEW_IDEAS ("Java calls on the result of another call").

### The bytecode merge as a free accuracy measure

Done: every index with class files logs, per language, how the source graph
compares with the compiler (calls, reads, writes, supertypes: found and
confirmed) and stores it in `meta.json: source_accuracy`. On neo4j (HEAD of
2026-10-20) Java comes out at calls 89% found / 96% confirmed, reads 83 / 83,
writes 78 / 98, supertypes 100 / 100, close to the javap evaluation in
FINDINGS (calls 94 / 96-98; scope differs: that one left out generated and
shaded classes). Scala: calls 36 / 55, reads and writes 0; supertypes were
1 / 99 and are now 68 / 97 (see FINDINGS, "Scala supertypes from source").

### Dependency injection

Service loading is done (`PROVIDED_BY`, see FINDINGS). Spring/Guice
bindings only if a test repository uses them.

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

## Usefulness

### Getting the graph used at all

Two real multi-file commits, light run (FINDINGS, "Harder tasks, light"):
zero graph calls with the CLAUDE.md section in place, the same as on small
tasks. The graph cannot help on changes before an agent reaches for it.
A post-edit hook (`codegraph install --hook`) does get its answers read and
acted on (FINDINGS, "Post-edit hook"); next steps in NEW_IDEAS.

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
