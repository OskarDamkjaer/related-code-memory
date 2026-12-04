# codegraph: a code graph of your repository in Relate

A prototype. It indexes a (JVM) repository with the codebase-memory-mcp indexer,
puts the result into a [Relate](https://github.com/relatedb/relate) store as a
jQAssistant-like graph joined with git history, and gives your coding agent an
MCP server with full Cypher plus a few shortcuts. The IntelliJ MCP keeps doing
the edits; this tells the agent where to look and what is affected.

Background and goals: [docs/relate/VISION.md](../docs/relate/VISION.md).
What was measured: [docs/relate/FINDINGS.md](../docs/relate/FINDINGS.md).

## Install (a few minutes)

Needs `python3` (3.9+, standard library only), `git`, and two binaries:

```bash
# 1. Relate
curl -sSfL https://relatedb.ai/install.sh | bash
```

```bash
# 2. The indexer. If you already have codebase-memory-mcp installed and on PATH,
#    skip this: codegraph uses it (with its own cache directory, your existing
#    indexes are not touched). Otherwise build it from this repository:
make -f Makefile.cbm cbm
```

```bash
# 3. Put codegraph on your PATH (or call it by its full path)
ln -s "$PWD/relate-code/codegraph" ~/.local/bin/codegraph
```

## Use

```bash
cd ~/src/neo4j
codegraph index        # ~2 min for neo4j/neo4j (13k files, 71k commits)
codegraph install      # writes .mcp.json so Claude Code starts the MCP server
```

Other MCP clients: command `codegraph`, arguments `["mcp", "/path/to/repo"]`.

The agent gets five tools:

| Tool | For |
| --- | --- |
| `schema` | labels, relationships, example queries (call once) |
| `cypher` | any read-only Cypher statement |
| `find` | locate a type/method/field by name, `Type.member`, fqn or free text |
| `usages` | callers / implementors / dependents / readers+writers of a symbol |
| `hierarchy` | all supertypes and subtypes of a type |

You can use the same graph yourself, at the same time as the agent:

```bash
codegraph query "MATCH (t:Type {name:'StorageEngine'})<-[:IMPLEMENTS|EXTENDS]-+(i) RETURN i.fqn, i.artifact"
codegraph shell        # interactive Cypher
codegraph serve        # Bolt on 7687 + HTTP on 7474: open Neo4j Browser against it
codegraph status       # which commit is indexed, is it stale
```

Everything opens the store read-only (Relate takes no lease for read-only
opens), so the agent's MCP server, your shell and Neo4j Browser do not block
each other. `codegraph index` builds a new store next to the old one and swaps
it in; a running MCP server notices and reopens it on its next call. Each open
process holds the graph in memory (about 1.2 GB for neo4j/neo4j).

## The graph

```
(:Artifact)-[:CONTAINS]->(:File {path})-[:DECLARES]->(:Type:Class|Interface|Enum)-[:DECLARES]->(:Method|:Field)
(:Package)-[:CONTAINS]->(:Type)
(:Type)-[:EXTENDS|IMPLEMENTS]->(:Type)        (:Method)-[:OVERRIDES]->(:Method)
(:Method)-[:INVOKES {line, confidence}]->(:Method)   (:Method)-[:CREATES|USES]->(:Type)
(:Method)-[:READS|WRITES]->(:Field)           (:File)-[:IMPORTS]->(:Type)
(:Type)-[:DEPENDS_ON {weight}]->(:Type)
(:Person)-[:AUTHORED]->(:Commit)-[:TOUCHED]->(:File)-[:CO_CHANGED {count}]-(:File)
```

`codegraph query "..."` or the `schema` tool prints the full description. The
git part has the same shape Relate's own `git-to-graph` importer writes
(`Person.email`, `Commit.sha`, `File.path`, `CO_CHANGED.count`).

## Architecture rules

A rule is a Cypher file that returns the violations. Put rules in
`.codegraph/rules/*.cypher` (examples in `rules-examples/`), then:

```bash
codegraph check        # exit code 1 if any rule returns rows
```

## Known limits

- Checked against bytecode for the Java part of neo4j: inheritance is
  essentially exact, `INVOKES` has about 88% of the calls at 96 to 98%
  precision, `READS`/`WRITES` about 65% at 85%. Details in FINDINGS.md.
- `INVOKES.strategy` says how a call was resolved: `lsp_*` is type-resolved
  (99% right), `suffix_match` is a name guess (30 to 60% right).
- Overloaded methods are one `:Method` node; calls to any overload point at it.
- Scala calls are matched by name (the indexer has no Scala type resolver).
- Commit counts from the graph can be slightly higher than `git log -- <path>`:
  the graph has every non-merge commit, git simplifies history per path.
- Source-level only: no reflection, dependency injection or generated code,
  and library/JDK types are not nodes.
- `INVOKES.line` is the first call site per caller/callee pair.
- The graph is a snapshot. Re-run `codegraph index` after pulling or after
  larger edits (it always rebuilds; about 2 minutes on neo4j).
- Kotlin goes through the same path as Java but has not been tested on a
  large Kotlin codebase.
