# Parked

Ideas that are large, or that nothing asks for yet. Parked on 2026-12-07.
Each says what we know, a first step and what would bring it back. Open
work is in [TODO.md](TODO.md).

## Delta refresh

Every refresh is a full rebuild: 85 s on neo4j from an unchanged index,
107 s with one source file changed (19 s indexer, 58 s export, 23 s
import; FINDINGS, "Rebuild speed"). Uncommitted edits are reported per
answer, not rebuilt. Done already: only new git commits are read, and the
full rebuild was profiled and cut from 126 s to 85 s.

Shapes, from cheap to hard:

- **Overlay for dirty files.** Keep the indexed store, index only the
  changed files into a small side graph, and let the MCP server answer
  from both, with the side graph winning for those files. No store
  mutation.
- **Per-file replace.** Delete what a changed file owns and import its new
  nodes and edges in place. The hard part: edges from unchanged files into
  the changed one are resolved globally in the export today. Relate's
  import only creates new stores, so this needs Cypher writes or a store
  feature.
- **Watch mode.** A file watcher that keeps the overlay current while the
  agent edits.

First step: read how FalkorDB's code-graph tooling (Auryn, which `impact`
and `stats` borrow from) updates its graph and write down which of the
shapes it is.

Back when: a stale graph is seen to cost an agent on a real task.

## Rewrite the export and merge in Rust

The rebuild on neo4j is 85 s after the Python tuning: 19 s indexer, about
60 s export (mapping pass, bytecode merge, CSV writing), 24 s import. Peak
memory of the export is 3.6 GB, mostly Python objects for the bytecode
data and the node maps. Further Python tuning gives little: the remaining
time is spread over dict lookups and string handling. A Rust (or C, next
to the indexer) export would read the indexer's SQLite and the javap cache
directly, keep strings interned and write the import CSVs in one pass.

First step: port only the bytecode merge (`cg_bytecode.py`), the largest
and most self-contained part, behind the same input and output, and check
the merge counters match the Python ones exactly on neo4j. Three sessions
or more.

Back when: delta refresh comes back (it would be easier to build into new
code than into the Python), or rebuild time or memory blocks a user.

## One node per overload

Overloads share one `Method` node, but source graphs carry which overload
each call takes (FINDINGS, "Overloads from source"). Left: calls whose
argument count fits several overloads (same count, different types), and
Scala and Kotlin. Splitting the node changes node identity across the
export, the merge, the queries and the MCP tools: two to three sessions.

Back when: a task gives a wrong answer because two overloads are one node.

## A JVM-based front end

Tree-sitter plus a hand-written resolver is near its ceiling for Java
(95.8% of calls found) and at about half for Scala (53.5% on neo4j, 65% on
scala-xml) and Kotlin (52% on ktor). Every gap left needs types: generic
inference, implicits, parameterless members, overload choice. The
compilers compute all of this. A front end on the JVM could use javac's
Tree API / `JavacTask` with attribution for Java, the Scala 3 compiler or
TASTy files for Scala (FINDINGS, "TASTy: a first look") and the Kotlin
analysis API for Kotlin, and emit the same node and edge rows the export
writes today. Cost: it needs the build's classpath and a JVM, and is
slower than tree-sitter on a cold run; tree-sitter stays as the fallback
for projects that do not build. A project that is built already gets the
complete graph from its class files, so what this adds is accuracy for
code edited since the last build.

First step: a javac plugin or `JavacTask` program that attributes one
neo4j module and writes CALLS rows with declaring class and descriptor,
compared with the bytecode merge for that module. Two to three sessions
for Java, more per language.

Back when: from-source accuracy is seen to cost an agent on a real task.

## Dependency injection beyond service loading

Service loading is done (`PROVIDED_BY`, see FINDINGS). Spring and Guice
bindings are not read.

Back when: a test repository uses them.
