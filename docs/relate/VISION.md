# A code graph in Relate: something like this

*A sketch of where this could go. Everything below is "something like this",
not a specification. The details are for whoever builds it to discover.*

## The picture

You open a large JVM codebase, say the public
[neo4j/neo4j](https://github.com/neo4j/neo4j) repository. Next to it sits a
graph of that code: packages, types, methods, who calls what, who extends
what, which files change together, who touched them. The graph lives in
[Relate](https://github.com/relatedb/relate), Neo4j's embedded Cypher
database, so it's a file on disk, there's no server to run, and the full
Cypher language is available against it.

Your coding agent uses that graph the way you would use an IDE's "find
usages" and "type hierarchy", except it can ask any question Cypher can
express. "What breaks if I change this signature?" becomes one query instead
of twenty greps and a pile of file reads. The IntelliJ MCP keeps doing what
it's good at: the actual edits and refactorings. The graph tells the agent
where to look and what is affected.

When you're done with the agent, the graph is still there. You can query it
yourself, draw it, or write rules against it: "the kernel must not depend on
the procedure API", "nothing outside this package calls that internal
class". That's the jQAssistant idea, and the old architecture-documentation
work could pick up again on top of it.

## The bets

These are the ideas worth testing. How each is realized is open.

1. **Reuse a good indexer, swap the database.** codebase-memory-mcp already
   parses Java, Kotlin and Scala with tree-sitter and resolves Java and Kotlin
   calls with type information. Its weak part, for this purpose, is that it
   stores everything in SQLite and implements its own subset of Cypher.
   Relate offers real Cypher, full-text and vector indexes, and a C API that
   the C indexer could link against.
2. **Small surface, full query language.** Instead of many special-purpose
   tools, an agent gets Cypher plus a handful of shortcuts for the questions
   it asks constantly. Which shortcuts those are should come from watching
   agents work, not from guessing up front.
3. **A familiar schema.** If the graph looks roughly like jQAssistant's, rules
   and habits carry over.
4. **Code joined with everything around it.** Relate already has importers for
   git history and file trees. If code nodes share a key with those (the file
   path is the obvious candidate), questions can span code, history and
   documentation.

## Schema ideas

Illustration only, to make the picture concrete:

```
(:Package)-[:CONTAINS]->(:Type:Class)-[:DECLARES]->(:Method)
(:Type)-[:EXTENDS|IMPLEMENTS]->(:Type)
(:Type)-[:DEPENDS_ON]->(:Type)
(:Method)-[:INVOKES]->(:Method)
(:File {path})-[:DECLARES]->(:Type)

// from Relate's git importer, joined on File.path
(:Person)-[:AUTHORED]->(:Commit)-[:TOUCHED]->(:File)
(:File)-[:CO_CHANGED]->(:File)
```

The kind of question that becomes cheap:

```cypher
// Files that change together with this class but have no static dependency on it
MATCH (a:File)-[cc:CO_CHANGED]->(b:File)-[:DECLARES]->(t:Type),
      (a)-[:DECLARES]->(target:Type {name: $name})
WHERE NOT (t)-[:DEPENDS_ON]-(target)
RETURN t.fqn, cc.count ORDER BY cc.count DESC
```

## We know the vision is fulfilled when

Two agents get the same tasks on the same codebase, neo4j/neo4j. One has the
graph; the other has only the usual search and file reads. The agent with the
graph clearly wins:

- **Questions get answered faster and more correctly,** with fewer tool calls
  and tokens. For example: "who calls X?", "what implements this interface
  across modules?", "what would a change to this signature affect?", "how
  does a query get from parsing to execution?".
- **Changes are done sooner and are right the first time,** checked by
  building and running the relevant tests. For example: change the signature
  of a widely used method, move a class between modules, or remove a
  dependency between two packages.
- **People reach for it without being told to,** for questions and rules that
  were too tedious to answer before.

If the agent with the graph doesn't clearly win on a codebase this size,
that's worth knowing too. The tasks are best chosen together with someone who
knows the neo4j code well, so they reflect real work.

## Things we already know to watch

- Scala calls are matched by name only. codebase-memory-mcp has no Scala type
  resolver, so Scala parts of the graph will be less precise.
- Source-level analysis misses calls made through reflection, dependency
  injection or generated code. jQAssistant reads bytecode and doesn't have that
  gap. Importing bytecode as well is one possible answer.
- Only one process can have a Relate store open at a time. That shapes how
  indexing, agents and humans share the graph.
- Relate is young (1.x). We don't know yet how it performs on a codebase the size
  of neo4j.

## Left open on purpose

The name, the commands, the tools, the exact schema, where the store lives,
how indexing stays fresh, how rules are written, and what gets cut from
codebase-memory-mcp. All of that is for whoever builds it, ideally guided
by what the evaluation shows.
