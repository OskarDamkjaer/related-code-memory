# New ideas

Ideas that came up while working through IDEAS.md. Same shape: what we know, a
first step.

## Scala from SemanticDB instead of the parser

Scala calls from source stall at about 38% because the missing ones need
types (parameterless members, receiver-dependent names). scalac can write
SemanticDB files (`-Xsemanticdb`, a compiler plugin in Scala 2, built into
Scala 3) with every symbol occurrence resolved, including in code that is
not run. That needs a compile, like bytecode, but it keeps source positions
and covers what bytecode loses (inlined code, macros' call sites, exact
source ranges for each reference).

Checked on 2026-12-06, one module: neo4j's Cypher code is Scala 3, and its
pom passes the property `scala.wunused.conf` (empty by default) to scalac,
so no pom change is needed:
`mvn -o compile -pl community/cypher/front-end/util -Dscala.wunused.conf=-Xsemanticdb`
(after touching one source file, or nothing is recompiled) takes 16 s and
writes 102 files for 102 sources, 2.8 MB, under
`target/classes/META-INF/semanticdb/`. A 30-line protobuf reader
(TextDocuments, field 6 = occurrences with range, symbol and role) counts
1,492 references to project methods, 2,113 to project vals and objects
and 1,841 to project types, each with its line. The graph with class files
has 1,020 call edges (1,378 call sites) to project methods out of that
module, 347 of them also from source.

First step now: map each reference to its enclosing definition (the
definition occurrences of the same file give the ranges), turn method
references into CALLS rows and val references into READS, and compare
them edge by edge with the bytecode merge for this module. Then decide
whether SemanticDB replaces the Scala resolver when a build exists, or
only adds what bytecode loses (inlined calls, exact positions).

## Scala field access

Partly done (FINDINGS, "Scala: guard workaround, package objects, vals with
an owner"): vals and constructor parameters have a source node with an
owner, and a use is kept when the owner is in scope. neo4j, one run: reads
50% found / 72% confirmed, writes 76% / 89%. Left: `x.name` on a value of
another type (dropped, about 1 in 5 was right), which is half of the
compiler's reads; it needs the receiver's type, so it follows from the
SemanticDB idea. Also left: 7,744 fields that still come from class files
only (not looked at), and class-body vals keep a file-level name in the
indexer, so two classes in one file with a val of the same name share one
node (not counted).

## Java calls on the result of another call: what is left

Done this round (FINDINGS, "More missed calls"): supertype BFS, project
functional interfaces for lambdas, `X.class` generics, enum constants and
nested types, own field types, records, Mockito `inOrder`. Low-confidence
`suffix_match` guesses (conf < 0.2, 32-48% confirmed) are now dropped.
neo4j Java, one run: calls 95.8% found / 99.4% confirmed, reads 94.8 / 98.1,
writes 97.4 / 99.4. Left, each a first step:

- Generic method inference: `Iterables.forEach(nodes, n -> n.getId())`
  binds `T` from the first argument; inherited JDK type variables
  (`ResourceIterator<Node>.forEachRemaining(n -> ...)`). First step: count
  the lambda misses whose called method's parameter is a type variable.
- `var x = expr` locals for field reads: the export regex sees no type.
  The resolver knows it; let it emit the field reference (or write a
  `var -> type` side table) instead of a text scan.
- JDK seed gaps: `java.net.http.HttpResponse` is missing (`body()`, 132
  misses). First step: list callee classes of misses that are JDK types
  and not in the seed.
- Logger overloads: calls resolve to `InternalLog` where the compiler says
  `Log` (or the reverse); declaring-class choice for inherited overloads.
- `unique_name` is 89% confirmed (196 wrong on neo4j). Look at the wrong
  ones before trusting it further.
- Cross-validation: every number above is neo4j only. Cloning a second
  project was refused in this environment; needs one before more tuning.

## Put graph answers in front of the agent instead of waiting

Post-edit hook built and tried (FINDINGS, "Post-edit hook"): it is read and
changes the agent's design, but on cba485c223 every run compiles with or
without it, because grep finds all callers there. Open:

- A task where grep misses callers: found (0507e6778c8, FINDINGS "Post-edit
  hook"). Agents asked `usages` unprompted; its gaps caused every miss, and
  fixing them took compile errors from 3/0/26/3 to 1/0/0/0. More tasks of
  this shape are the best test bench we have: scratchpad scan.py and
  hard.py find them (signature change, callers that never name the type).
  Next: two or three more such commits, to see whether the fixed tools
  hold and to find the next gap.
- Real commits of that shape run out: a scan of 12,000 neo4j commits
  (find_tasks_*.py, parameter count must change, callers that never name
  the type) gives a handful, most from 2020-2022 (old JDK) or large
  refactors. Synthetic tasks at one recent commit instead: pick interface
  methods with common names whose callers mostly never name the type
  (from the graph), ask to add a parameter, score by compiling. One build,
  any number of tasks. First step: one such task at neo4j HEAD.
- Wording: say what the callers are for ("update them, or keep the old
  signature on purpose").
- A Stop hook that runs `impact` on the diff.

## Disk footprint of the indexer cache

On neo4j `.codegraph/indexer` is 1.1 GB against 76 MB for the graph and 0.6
GB for the bytecode cache. It is only needed to re-index incrementally (19 s
instead of 46 s after a one-file change). Largest tables: nodes 187 MB,
edges 152 MB, lsp_surface 150 MB, node_vectors 94 MB, then about 300 MB of
edge indexes. `--mode moderate` gives the same size and contents (checked
once). Eval worktrees filled a 250 GB disk with these (30 GB in 24
checkouts).

First step: an `index --compact` option that deletes the indexer database
after the export (next refresh is a full index), and check whether
node_vectors, token_vectors and nodes_fts can be skipped by the indexer for
codegraph, which uses none of them.

## A newer tree-sitter-scala

Blocked on a permission, not on work. 41 neo4j Scala files have ERROR nodes
(15,153 lines) after the guard workaround (FINDINGS). Each remaining cause
is a different grammar bug; two shapes are named in FINDINGS. Upstream
tree-sitter-scala is at 0.26.15 (`5bcbc36`), ABI 15 like the vendored
runtime, with `src/parser.c` and `src/scanner.c` checked in, so no
tree-sitter CLI is needed. On 2026-12-06 both files compiled against
`internal/cbm/vendored/ts_runtime`; running the binary was refused by the
permission check.

First step, for whoever may run it: build a small program that parses a
list of files and counts lines under ERROR nodes, once with
`internal/cbm/vendored/grammars/scala/{parser,scanner}.c` and once with
upstream's, and run both on neo4j's 3,335 Scala files (vendored: 42 files,
17,249 lines without the workaround). If upstream is lower, vendor it,
check that the node types in `scala_*_types` (lang_specs.c) and the Scala
extractor still exist, drop `cbm_scala_mask_guard_arrows` if its test
passes without it, and compare `source_accuracy` for Scala.

## Rewrite the export and merge in Rust

The rebuild on neo4j is 85 s after the Python tuning (FINDINGS, "Rebuild
speed"): 19 s indexer, about 60 s export (mapping pass, bytecode merge,
CSV writing), 24 s import. Peak memory of the export is 3.6 GB, mostly
Python objects for the bytecode data and the node maps. Further Python
tuning gives little: the remaining time is spread over dict lookups and
string handling. A Rust (or C, next to the indexer) export would read the
indexer's SQLite and the javap cache directly, keep strings interned and
write the import CSVs in one pass.

First step: port only the bytecode merge (cg_bytecode.py), the largest and
most self-contained part, behind the same input and output (the export's
node and edge rows in, rows plus stats out), and check the merge counters
match the Python ones exactly on neo4j. Delta refresh (IDEAS, "Refresh")
would be easier to build into the new code than into the Python.

## A JVM-based front end

Tree-sitter plus a hand-written resolver is near its ceiling for Java
(95.9% of calls found) and far below it for Scala (38%), and every gap
left needs types: generic inference, implicits, parameterless members,
overload choice. The compilers already compute all of this. A front end
on the JVM could use javac's Tree API / `JavacTask` with attribution for
Java, the Scala 3 compiler (or SemanticDB, see above) for Scala and the
Kotlin compiler's analysis API for Kotlin, and emit the same node and edge
rows the export writes today. Cost: it needs the build's classpath (Maven
or Gradle resolution) and a JVM, and is slower than tree-sitter on a
cold run; tree-sitter stays as the fallback for projects that do not build.

First step: a javac plugin or `JavacTask` program that attributes one neo4j
module and writes CALLS rows with declaring class and descriptor, and
compare it with the bytecode merge for that module (it should be close to
100% confirmed and also cover lambdas and code that is inlined away).
