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

Partly done (FINDINGS, "Return types of a file's own methods"). Source only
against bytecode on neo4j, the 25,519 compiler call pairs source still
misses (10.2%): `var.call` 34%, call on a call's result 20%, constructor 16%,
callee name not on the line 12%, unqualified 12%. Samples of the first two:
Mockito and AssertJ generics that return their argument (`verify(dumper).dump`,
`inOrder.verify(locks).releaseExclusive`, `assertThat(x).hasStatus`), lambda
parameters (`tx -> tx.traversalDescription()`), pattern variables
(`instanceof RelationshipValue rel && rel.id()`), test builder chains.

Identity generics (Mockito, `Objects.requireNonNull`) are done: calls found
90.2%. Next: lambda parameters typed from the functional interface of the
called method's parameter, then pattern variables (`instanceof X x`,
`case X x ->`). Count with the bucket comparison of LOG item 15 first.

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
