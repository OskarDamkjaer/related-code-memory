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

## Java calls on the result of another call

Of 3,000 sampled Java calls only the compiler has (neo4j), 81% have the
callee's name followed by `(` on the call line, so the parser saw the call
and could not resolve it. Samples: `getDependencyResolver().resolveDependency(...)`,
AssertJ chains (`assertThat(x).hasStatus(...)`), `code().serialize()`,
Mockito's generic `when(reader).readMap()`, and unqualified calls to
inherited helpers (`next(current++)`). 12% are on lines with a lambda or a
method reference.

The export cannot fix this: unresolved calls never reach the indexer DB.
First step: in the indexer's Java resolver (`internal/cbm`), resolve a call
whose receiver is another call by taking that call's resolved method's
return type (the `Method` node already has `returnType`), generics left out
at first. Measure with the per-language accuracy line (Java calls found,
now 89%).

## Put graph answers in front of the agent instead of waiting

Agents do not call the graph on change tasks, also with the CLAUDE.md
section (two light runs, 0 calls each). Options, from least to most
intrusive:

- Sharper tool descriptions that name the moment ("before changing a
  constructor or method signature, call `usages`").
- A Claude Code hook (`codegraph install` could write it): after an Edit
  that changes a method signature in a `.java`/`.scala` file, run `usages`
  on that method and add the callers as hook output, so the agent sees the
  call sites it must update without asking.
- A hook before the final answer that runs `impact` on the diff and shows
  callers of changed methods that the diff does not touch.

First step: the post-edit hook on the cba485c223 task, where the agent
missed callers of the changed header factory; one run with, one without.
