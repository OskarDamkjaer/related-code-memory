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

First step: check whether neo4j's scala-maven-plugin setup can add the
option to one module, read the `.semanticdb` protobufs with a small decoder
and compare its call sites with the bytecode merge on that module.

## Scala field access

Scala reads/writes are 0% from source: `x.foo` on a `val` is an accessor
call in the class file and the merge turns it into READS when the callee is
an accessor. The source graph has neither. Probably follows from the
SemanticDB idea; not worth a text heuristic.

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

43 neo4j Scala files have ERROR nodes (1.7% of Scala lines; FINDINGS,
"Scala calls from source"). The one cause minimized so far (case guard
plus a body starting with `(` on the next line, in an anonymous class) is a
grammar bug and covers 2 files, but one of them is a 2,096-line test
builder that becomes a single ERROR node: about 7,900 compiler calls into
it have no callee node, even with bytecode. The other 41 look like other shapes: the
first error lines are `implicit val`, `case class` lines, `test("...") {`,
`Seq(...).foreach { x =>`, self types. Upstream tree-sitter-scala is at
0.26.15 with many parse fixes (colon lambdas, case clauses as expressions,
typed lambdas); the vendored one is `14c5cfd2b8e0`. Building the indexer
with the upstream `src/parser.c` and `src/scanner.c` was not tried:
compiling a downloaded grammar needs the user's OK.

The repository already keeps patched grammar forks (MANIFEST.md:
`tools/tree-sitter-<lang>/patches/`, regenerated with `npx
tree-sitter-cli@0.25.10 generate`). A one-rule scala fork that keeps a
lambda out of `guard` is the narrow fix; the newer upstream is the broad
one. Both need a downloaded tool or grammar compiled here.

First step: with that OK, parse the 43 files with the upstream grammar
(scratchpad tsh/main2.c prints ERROR ranges) and count error lines; if
lower, vendor it, check node types the Scala extractor uses still exist,
and compare `source_accuracy` for Scala.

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
