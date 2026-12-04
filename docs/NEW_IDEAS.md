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

The post-edit hook works and is read (FINDINGS, "Post-edit hook"): with it
the agent changed its design in 3 of 3 runs. Open:

- A task where the outcome can be judged: allow test edits, or a change that
  must break callers (rename, removed parameter), and score by compiling
  the touched modules (neo4j builds in about 5 min) instead of by files.
- Wording: say what the callers are for ("update them, or keep the old
  signature on purpose"), so the hook informs rather than steers.
- A pre-answer hook (Stop) that runs `impact` on the diff and lists callers
  of changed methods the diff does not touch.
- Sharper tool descriptions that name the moment.

First step: same commit, prompt allows test edits, hook vs no hook, score by
`mvn -pl <touched modules> -am compile` plus test-compile.
