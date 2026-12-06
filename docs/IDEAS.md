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

Done on neo4j's Cypher modules (Maven compiles them, no sbt needed), see
FINDINGS "Scala supertypes", "Scala calls from source" and "Scala: guard
workaround, package objects, vals with an owner". State on 2026-12-06, one
run: from source, supertypes 68% found (97% of declared ones), calls 38%
found / 72% confirmed, reads 56% / 76%, writes 76% / 89%. With class files,
compiler calls without a callee node went from 137,828 to 67,869, and what
is left is ScalaTest and Mockito members that tests inherit (31k),
ScalaTest inline accessors (25k) and a long tail (12k): nothing worth more
work.

Nothing left here that a text rule or a small fix reaches:

- **Blocked: a newer tree-sitter-scala.** 41 neo4j files still have ERROR
  nodes (15,153 lines, 1.5% of Scala lines), from grammar bugs other than
  the guard one that is now worked around. Upstream 0.26.15 compiles
  against the vendored runtime, but running a downloaded grammar was
  refused by the permission check here. Needs the user to allow it or to
  run it (NEW_IDEAS, "A newer tree-sitter-scala", has the steps).
- **Calls from source stay at 38%: dropped.** The missing calls depend on
  the receiver's type. SemanticDB was tried as the way to get types and
  not adopted (FINDINGS, "SemanticDB against class files"): it needs the
  same build as class files and finds 70% of what they have. For Scala
  the answer stays: build first. A compiler front end is its own idea
  (NEW_IDEAS, "A JVM-based front end"). The same holds for the 44% of
  reads that are missing: `x.name` where the type of `x` is not written.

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
