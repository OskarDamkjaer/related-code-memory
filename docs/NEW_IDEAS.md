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
