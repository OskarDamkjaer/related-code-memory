# codegraph: where it stands

Short status, written 2026-12-04, at the point where quality work and the
rebuild question are parked and the tool goes to a first outside user.
Details and numbers: [FINDINGS.md](FINDINGS.md). Goals: [VISION.md](VISION.md).
How to install and use: the [README](../README.md). What differs from the
upstream indexer: [INDEXER_PATCHES.md](INDEXER_PATCHES.md).

## What it is

One command indexes a JVM repository into a Relate store: types, methods,
calls, inheritance, field access and module dependencies, joined with git
history. A second command gives a coding agent an MCP server on that graph:
full read-only Cypher plus eight shortcut tools (`find`, `usages`,
`hierarchy`, `path`, `impact`, `schema`, `cypher`, `refresh`). The same graph
is open to a person at the same time, through a shell or Neo4j Browser.

## What we learned

- **It helps on questions grep cannot answer in one step.** Call chains
  through overrides, type hierarchies, "what reaches this JDK method", what
  changes together. With bytecode in the graph these take one query.
- **It does not help on small code changes.** The agent makes no graph calls
  and does fine with grep and file reads. A "Code graph" section in CLAUDE.md
  did not change that in the one run we did. The graph is a tool for
  exploration and impact, not for routine edits.
- **Agents do not reach for it by themselves.** Someone has to point them at
  it. `codegraph install` writes that pointer into CLAUDE.md.
- **Java from source is good, with bytecode it is complete.** From source
  alone: about 94% of calls at 96% precision, field reads 83%, writes 78%.
  With class files merged in, calls are what the compiler emitted, and JDK and
  library types become nodes.
- **Kotlin and Scala need bytecode.** From source the graph has roughly half
  of the Kotlin calls and matches Scala calls by name only.

## Parked

Nothing below blocks a first user. Each is written down so that it can be
picked up without redoing the analysis.

| Topic | State | Why parked |
| --- | --- | --- |
| Refresh | Every refresh is a full rebuild, about 2 minutes on neo4j. The MCP server starts one by itself when the checkout moves to another commit. | A delta refresh needs the indexer to say which nodes a changed file owns and the store to replace them in place. Worth doing only if 2 minutes turns out to hurt in practice. |
| Memory | Each open process holds the graph in memory, about 1.2 GB for neo4j. | A property of Relate today. |
| Java calls from source | About 6% of compiled calls are missing. A quarter of those sit in lambdas whose parameter type comes from a project interface, the rest is a mix. | No single cause left. Bytecode closes the gap. |
| Kotlin from source | About half of the calls. | Needs real type resolution in the indexer's Kotlin resolver. Bytecode closes the gap. |
| Overloads | Overloaded methods are one node. With bytecode, `overloads` on the node and on each call tells them apart. | Splitting the node changes method identity throughout the indexer. |
| Evaluation | Steering and `path` were each measured with one run on one model. | Indications, not measurements. More benchmark runs will not answer the open question. |
| Patched indexer | This repository carries about 400 changed lines in the upstream indexer (Kotlin declarations, Java nested types, calls into packages named like `gql` or `config`), listed in INDEXER_PATCHES.md. Upstream files codegraph does not use were removed. | Decided: hard fork at upstream commit 809b60f7, no further merges planned. The patches are ours to maintain. |
| Indexer test suite | Full run after the cut: 11,026 passed, 16 failed. 6 read files that were removed with upstream's packaging, 10 are process-tree and deadline tests that failed before the patches too. Details in INDEXER_PATCHES.md. | Not needed for a first user. The suites that cover the patches pass. |

## The open question

Does a person on a real task reach for it, and for which kind of question?
That is what the first outside user answers. Their first week should decide
what comes next: delta refresh, Kotlin, or nothing.

Recommendation for that user: build with bytecode from the first day. That is
where the tool is clearly better than grep.
