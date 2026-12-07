# codegraph: where it stands

Short status, written 2026-12-04. What could come next, with first steps:
[TODO.md](TODO.md). Details and numbers: [FINDINGS.md](FINDINGS.md).
Goals: [VISION.md](VISION.md).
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
  alone: about 94.5% of calls at 98% precision, field reads 94%, writes 90%.
  With class files merged in, calls are what the compiler emitted, and JDK and
  library types become nodes.
- **Kotlin and Scala need bytecode.** From source the graph has roughly half
  of the Kotlin calls and 53% of the Scala calls (matched by name or by a
  declared receiver type; reads and writes of Scala vals are better, 55%
  and 76% found on neo4j).

## Where it is weak

- **Refresh** is a full rebuild, about 2 minutes on neo4j.
- **Memory:** the graph process holds the whole graph, about 2 GB for neo4j
  with bytecode; agent sessions share one.
- **Accuracy from source:** Java misses about 6% of calls; Kotlin has about
  half, Scala has half of the calls (no type inference). Overloads share one node.
- **Usefulness** is shown only on questions. On code changes agents did not
  use the graph; harder, exploring changes are untested.

Each of these is an entry in [TODO.md](TODO.md) or [PARKED.md](PARKED.md).

## Housekeeping

- **Patched indexer:** about 400 changed lines in the upstream indexer, listed
  in [INDEXER_PATCHES.md](INDEXER_PATCHES.md). Hard fork at upstream commit
  809b60f7, no further merges planned.
- **Indexer test suite:** 11,026 passed, 16 failed after the cut, all
  attributed in INDEXER_PATCHES.md. The suites that cover the patches pass.
