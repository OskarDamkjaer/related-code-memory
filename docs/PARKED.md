# Parked

Ideas that are large, or that nothing asks for yet. Parked on 2026-12-07.
Each says what we know, a first step and what would bring it back. Open
work is in [TODO.md](TODO.md).

Speed comes later. For trials a long index is fine: it runs once, the index
is reused while people work, and answers name the files where the graph is
unsure so agents grep there (OVERVIEW, "The stance for trials"). Faster
indexing, cheaper rebuilds and delta refresh (the first two sections) come
back when trial users say rebuilds are in the way.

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

## Injection and reflection: what is left

Annotations, bindings in code, container lookups and reflection with
constant arguments are edges now (FINDINGS, "Dependency injection and
reflection"). Left out, each for a reason:

- Providers inside libraries, such as Spring Boot's auto-configuration.
  It needs annotations out of the library jars, which are read for type
  headers only; a full read of a Spring classpath is hundreds of jars.
- Which candidate wins under a profile or a condition. The edge carries
  the `@Profile` text; evaluating it needs the active configuration.
- Reflection with names built at run time. A run under a tracing agent
  (the tests, with GraalVM's agent) would record them; that is a different
  kind of tool.
- Spring XML bean definitions beyond the class name, and Play's routes
  file (its generated router is not in the source graph).
- Scala bindings of a generic type (`bind[Repo[User]]`): the type tag names
  several classes and is skipped. Compile-time wiring (macwire, the cake
  pattern) is plain calls and needs nothing.

Back when: an agent is seen to miss one of these on real work.

## A bench task where grep is not enough

`codegraph/eval/bench.py` runs a signature change per setup in a built
neo4j checkout and scores it by compiling (FINDINGS, "Bench: add a
parameter"). Two tasks, one Sonnet run each: grep solved both in under 90 s,
with or without the graph. Real commits of the shape run out (a scan of
12,000 neo4j commits found a handful), and noise of 6 to 1 in grep hits was
not enough.

First step: a task with far more noise or no name to grep for: a method
called through method references and lambdas only, an overload where the
argument type decides, or a rename in a hierarchy with a common method name
(`close`, `next`). Ten minutes per candidate to check that grep alone gets it
wrong. With one in hand, the hook wording and a Stop hook that runs
`impact` on the diff can be measured. Comes back when such a task is found,
or when agents are seen missing callers on real work.

## Java: inherited type variables and `var` field reads

Two gaps in Java from source, each about 0.1 point of calls or reads on
neo4j, each one to two sessions in the indexer's C:

- An inherited method's type variable is not replaced by the subclass's
  type argument: with `Sub extends Base<L>` and `T getLog()` in `Base`,
  `sub.getLog().warn()` misses `warn` (the call to `getLog` resolves).
  The extractor drops supertype type arguments (`collect_bases_from_field`
  in `extract_defs.c`, shared by all languages), and the short names in
  them need the declaring file's imports, which the cross-file pass does
  not have. On neo4j, 83 `Log.warn/debug/error/info` calls are missed,
  part of them this shape.
- `var x = expr` locals for field reads: the export regex sees no type.
  The resolver knows it; let it emit the field reference.

First step: for the first, carry the superclass's type argument text next
to `embedded_types` and resolve it in `java_lsp.c` against the subclass's
file scope at registration. Comes back if an agent task is seen to need
those edges.

## Semantic entry points (graph RAG)

What we know (FINDINGS, "Semantic entry points, first try", one run on
commons-lang, 18 vague questions): jina-embeddings-v2-base-code over names
and doc comments puts the answer in the top 10 for 16, BGE-small for 12,
full-text for 8. One hop of graph expansion from the top 5 adds a little.
Embedding took 253 s for 3,474 symbols on 4 cores, so hours on neo4j.

Where it could matter most: a very large repository, where grep and name
search drown and an agent cannot read its way around. That only works if
embeddings are computed once and shared: cached by text hash, refreshed for
changed symbols only, and served to every agent from one Relate vector
index.

First step: embed neo4j once (overnight, or on a GPU), store the vectors in
a Relate vector index, and run a few eval tasks whose prompts describe
behaviour rather than names, with and without a `search` that returns the
top 10 with one hop of context.

Code: `codegraph/eval/graphrag.py` (on main; how to run it is in
`codegraph/eval/README.md`), first made on branch
`claude/jolly-goldberg-hzqocw`. The model download needs Hugging Face hosts
allowed (done in the cloud environment) and `HF_HUB_DISABLE_XET=1`.

What would bring it back: a large-repository trial, or agents that miss
code because they search for the wrong names.

