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

### Two classes with the same FQN

neo4j has two `org.neo4j.importer.ImportCommandTest` classes (import-it and
import-tool). The merge maps the bytecode class to one of them, and which
one changed between two full indexes: Java calls without a callee node
141 in one run, 663 in the next, all in that class. First step: key
`node_of` by (FQN, module or source path from the class file's
`SourceFile` and output directory) instead of FQN alone.

## Completeness and accuracy

### Java from source: the last 6% of calls, field access

Calls from source are now 95.8% found / 99.4% confirmed by the merge
counters on neo4j (one run; FINDINGS, "More missed calls" and earlier);
field reads 94.8% / 98.1%, writes 97.4% / 99.4%. The rest is spread thin
over generic inference, `var` locals, JDK seed gaps and overload choice.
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

Overloads still share one `Method` node, but source graphs now carry which
overload each call takes (FINDINGS, "Overloads from source"). Left: calls
whose argument count fits several overloads (same count, different types),
and Scala/Kotlin. Splitting the node remains a large change; no task has
needed it yet.

## Scala and Kotlin from source

### Scala from source

Done on neo4j's Cypher modules (Maven compiles them, no sbt needed):
supertypes 1% -> 68% found (97% of declared ones), `apply`/`unapply` calls
added; calls overall 38% found, 70% confirmed after dropping name guesses
at operators and library methods. See FINDINGS. What remains needs types
(NEW_IDEAS: SemanticDB).

State on 2026-12-05 (FINDINGS, "Scala calls from source"): the gaps that
cost edges even with bytecode are callees without a source node, 137,828
compiler calls. Done: Scala 3 inline accessors (4,321 calls). Open, in
order of size:

- A grammar bug (case guard plus a body starting with `(` on the next
  line, in an anonymous class) turns a 2,096-line file into one ERROR
  node: about 7,900 calls. Fix: a patched scala grammar fork or a newer
  upstream (NEW_IDEAS, "A newer tree-sitter-scala"). Needs the user's OK
  to run the tree-sitter CLI or compile a downloaded grammar.
- Package objects: their vals have no node, and their defs are top-level
  Functions. Work in progress on branch `claude/scala-package-objects-wip`
  (package_object as a type, fqn = the package, merge lookup): Scala
  calls without a callee node 133,507 -> 127,084, one run. Before landing:
  find out why Java supertypes confirmed fell 99.88 -> 98.94% in the same
  run (this change, or the duplicate-FQN bug above); rerun a full index
  with and without the change and compare `unconfirmed_EXTENDS`.
- ScalaTest matchers (`should`, `equal`, about 30k) and nested-object
  accessors: library calls and module accessors, little value.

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

Every refresh is a full rebuild: 85 s on neo4j from an unchanged index,
107 s with one source file changed (19 s indexer, 58 s export, 23 s import;
FINDINGS, "Rebuild speed"). Uncommitted edits are reported per answer, not
rebuilt.

### Delta refresh, in various shapes

Shapes worth comparing, from cheap to hard:

- **Incremental git history.** Done: only new commits are read. Parsing the
  whole cached log into edges still takes about 5 s.
- **Profile the full rebuild.** Done (FINDINGS, "Rebuild speed"): 126 s to
  85 s. What is left is spread over the mapping pass, CSV writing and the
  import.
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
