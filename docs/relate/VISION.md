# cbm-relate: a code graph for JVM projects, in Relate

*Working name. A vision sketch, not a plan.*

## The idea in one paragraph

`cbm-relate` turns a Java, Kotlin or Scala repository into a property graph
stored in [Relate](https://github.com/relatedb/relate), Neo4j's embedded
Cypher database. It takes the source indexer from codebase-memory-mcp (CBM)
and drops everything else: the SQLite store, the home-made Cypher-to-SQL
engine, the web UI, the test-impact machinery and the daemon. The result is one
binary that indexes code, keeps the graph fresh while you work, and gives
agents and humans full Cypher 25 over it. The schema is close to
jQAssistant's, so architecture rules written for jQAssistant carry over, and
code joins with git history and documentation in the same graph.

## What it feels like to use

```bash
# macOS or Linux, one binary (Relate is linked in, nothing else to run)
brew install cbm-relate            # or curl | bash

cd ~/src/my-service
cbm-relate index                   # writes .cbm/graph.rl next to the repo
cbm-relate query "MATCH (c:Class)-[:EXTENDS*]->(:Class {name:'AbstractController'}) RETURN c.fqn"
cbm-relate check                   # runs the architecture rules in .cbm/rules/
cbm-relate mcp                     # MCP server over stdio for Claude Code, Cursor, IntelliJ
```

In Claude Code you register it once (`claude mcp add cbm-relate -- cbm-relate
mcp`). The agent then asks "who calls `OrderService.cancel` and which of those
paths are untested?" and gets an answer from one Cypher query instead of
twenty greps. The IntelliJ MCP stays responsible for edits and refactorings.
cbm-relate tells the agent *where* and *what is affected*; IntelliJ does the
change.

The store is an ordinary Relate store. Stop the server and you can open it with
the `relate` CLI, the Python package or a notebook, and use `neo4j-viz` to draw it.

## What is in the box

| Part | Where it comes from |
|------|--------------------|
| Tree-sitter parsing for Java, Kotlin, Scala (and the other languages CBM parses, at no extra cost) | CBM, unchanged |
| Type-aware call resolution for Java and Kotlin (overloads, generics, lambdas, extension functions, companion objects) | CBM's "Hybrid LSP", unchanged |
| Build-file awareness: Gradle, Maven, sbt modules become `:Module` nodes with `DEPENDS_ON` | CBM extraction, extended for sbt |
| File watcher with incremental reindex (only changed files are rewritten) | CBM, rewired to Relate |
| Storage, transactions, full-text and vector indexes, Cypher 25 | Relate via its C API |
| MCP server | small, new; seven tools |
| Architecture rules (`cbm-relate check`) | new; jQAssistant-style Cypher rules |
| Git history and file tree in the same graph | Relate's `git-to-graph` and `fs-to-graph` importers |

What is deliberately gone: the web UI, the per-test coverage and Smart CI work,
the session daemon, the 46 agent installers (only Claude Code and a
generic MCP config remain), and CBM's own vector code (Relate's vector index
replaces it).

## The graph

The model is source-level, and its JVM part is shaped like jQAssistant's
so that existing rules carry over with little or no change.

```
(:Module {name, buildTool})-[:CONTAINS]->(:Package {fqn})-[:CONTAINS]->(:Type)
(:File {path})-[:DECLARES]->(:Type)

(:Type:Class | :Type:Interface | :Type:Enum | :Type:Annotation | :Type:Record
 | :Type:Object | :Type:Trait)
   {fqn, name, visibility, abstract, final, firstLineNumber, lastLineNumber}

(:Type)-[:DECLARES]->(:Method {signature, name, visibility, static, ...})
(:Type)-[:DECLARES]->(:Field {name, signature, visibility, static, ...})
(:Type)-[:EXTENDS]->(:Type)
(:Type)-[:IMPLEMENTS]->(:Type)
(:Type)-[:DEPENDS_ON {weight}]->(:Type)
(:Method)-[:INVOKES {lineNumber}]->(:Method)
(:Method)-[:OVERRIDES]->(:Method)
(:Method)-[:READS|WRITES {lineNumber}]->(:Field)
(:Method)-[:THROWS]->(:Type)
(:Type|Method|Field)-[:ANNOTATED_BY]->(:Annotation)-[:OF_TYPE]->(:Type)
(:Method)-[:TESTS]->(:Method)
```

Every code node also carries a language label (`:Java`, `:Kotlin` or `:Scala`)
and a shared base label `:Code`. With `--jqa-compat`, all JVM nodes also get
`:Java`, so jQAssistant rules that match `(:Java:Type)` run unchanged across
Kotlin and Scala too.

`(:File {path})` is the join point. Relate's `git-to-graph` uses the same key,
so after `cbm-relate index --with-git` the store also holds

```
(:Person)-[:AUTHORED]->(:Commit)-[:TOUCHED]->(:File)
(:File)-[:CO_CHANGED {count}]->(:File)
```

and ADRs or other Markdown docs become `(:Document)-[:MENTIONS]->(:Type|Method)`.

Indexes created on every store: unique `fqn` per type and method, full-text
over names, signatures and doc comments, a vector index over code embeddings,
and a range index on `File.path`.

## MCP tools

Seven tools, down from CBM's 17. Two of them pass Cypher straight through; the
rest are shortcuts for what agents ask most often.

| Tool | What it does |
|------|--------------|
| `get_schema` | Labels, relationship types and properties, plus ten example queries for this schema |
| `read_cypher` | Any read-only Cypher 25 query |
| `search` | One box: full-text and vector search over names, signatures and doc comments |
| `trace` | Callers or callees of a method, 1 to 15 hops, optionally across overrides and interfaces |
| `get_source` | Source of a type or method by `fqn` (graph lookup, then a file read) |
| `outline` | Declarations of one file or package |
| `index` | Index or reindex a repository; reports what changed |

The agent skill that ships with it is mostly Cypher recipes for this schema,
not tool documentation.

## Questions it answers

```cypher
// Who can reach this method, up to 6 hops, excluding tests?
MATCH p = (caller:Method)-[:INVOKES]->{1,6}(m:Method {fqn: $fqn})
WHERE NOT caller:Test
RETURN p

// Classes that change together with OrderService but have no static dependency on it
MATCH (a:File)-[cc:CO_CHANGED]->(b:File)-[:DECLARES]->(t:Type),
      (a)-[:DECLARES]->(:Type {name: 'OrderService'})
WHERE cc.count > 5 AND NOT (t)-[:DEPENDS_ON]-(:Type {name: 'OrderService'})
RETURN t.fqn, cc.count ORDER BY cc.count DESC

// Hotspots: high fan-in, touched often, by many people
MATCH (t:Type)<-[:DEPENDS_ON]-(d:Type)
WITH t, count(d) AS fanIn
MATCH (t)<-[:DECLARES]-(:File)<-[:TOUCHED]-(c:Commit)<-[:AUTHORED]-(p:Person)
RETURN t.fqn, fanIn, count(DISTINCT c) AS commits, count(DISTINCT p) AS authors
ORDER BY fanIn * commits DESC LIMIT 20
```

## Architecture rules

`.cbm/rules/` holds Cypher files in the jQAssistant style: *concepts* add
labels (for example, mark everything under `..api..` as `:Api`), and
*constraints* return violations. `cbm-relate check` runs them, prints the
violations and exits non-zero, so the same rules run locally, in CI, and as an
MCP tool the agent calls before it proposes a change.

```cypher
// constraint: domain must not depend on infrastructure
MATCH (d:Type:Domain)-[:DEPENDS_ON]->(i:Type:Infrastructure)
RETURN d.fqn AS violator, i.fqn AS dependency
```

Because the rules are just Cypher over a jQAssistant-shaped schema, existing
jQAssistant rule sets are a starting point rather than something to rewrite.

## What it is not, and known gaps

- **Source-level, not bytecode.** jQAssistant reads compiled classes and sees
  every resolved call. cbm-relate reads source: Java and Kotlin calls are
  type-resolved, Scala calls are only name-based (CBM has no Scala type
  resolver), and calls through reflection, DI containers or generated code
  will be missing. A later option is an importer for jQAssistant's own bytecode
  scan as a second source of truth.
- **One process per store.** While the MCP server runs, it owns the store; other
  tools query through it or wait.
- **One repository per store.** Several repositories in one graph would need
  a parent store or cross-store queries, which Relate does not have.
- **Relate is young** (1.x). Expect gaps in Cypher coverage and speed that
  still has to be measured on large codebases.

## Open questions

1. Is `--jqa-compat` (everything JVM is `:Java`) the right default, or should
   compatibility be opt-in?
2. Should the store live next to the repo (`.cbm/graph.rl`, easy to find and
   delete) or in a cache directory (keeps the working tree clean)?
3. Is a bytecode importer worth it early, given that it closes the Scala and
   generated-code gaps?
