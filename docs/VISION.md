# A code graph in Relate: something like this

*A sketch of where this could go. Everything below is "something like this",
not a specification. The details are for whoever builds it to discover.*

## What this is for

A prototype to hand to one person: a colleague who uses codebase-memory-mcp
together with the IntelliJ MCP today and asked whether the same thing could
exist on Relate. The realistic outcomes are "tried it, kept using it" or
"tried it, didn't like it", and both are fine. If he keeps using it, it gets
rewritten into something maintainable afterwards.

That means: working beats clean. Shortcuts, rough edges and drifting away
from upstream are all acceptable, as long as he can install it, point it at
a codebase and use it with his agent in a few minutes. Don't spend effort on
maintainability, upstream mergeability or polish beyond that.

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
yourself or write rules against it: "the kernel must not depend on
the procedure API", "nothing outside this package calls that internal
class". That's the jQAssistant idea, and the old architecture-documentation
work could pick up again on top of it.

## The bets

These are the ideas worth testing. How each is realized is open.

1. **Reuse a good indexer, get the graph into Relate.** codebase-memory-mcp
   already parses Java, Kotlin and Scala with tree-sitter and resolves Java
   and Kotlin calls with type information. Its weak part, for this purpose,
   is that it stores everything in SQLite and implements its own subset of
   Cypher. Relate offers real Cypher, full-text and vector indexes, and a C
   API. What matters is that the graph ends up in Relate and is queried
   there. Whether the indexer writes to Relate directly or the existing
   store is exported into it is open; take whichever works soonest.
2. **Small surface, full query language.** Instead of many special-purpose
   tools, an agent gets Cypher plus a handful of shortcuts for the questions
   it asks constantly. Which shortcuts those are should come from watching
   agents work, not from guessing up front.
3. **A familiar schema.** If the graph looks roughly like jQAssistant's,
   habits carry over. Only roughly: jQAssistant reads bytecode and this reads
   source, so existing rules won't run unchanged. Where the two pull apart,
   a graph the indexer can fill accurately wins over matching jQAssistant.
4. **Code joined with everything around it.** Relate already has importers for
   git history and file trees. If code nodes share a key with those (the file
   path is the obvious candidate), questions can span code, history and
   documentation.

If the bets conflict, the first one decides: a correct graph in Relate that
an agent can query is the core, the rest builds on it.

## Scope

- **JVM first.** Java and Kotlin are what gets attention, Scala as far as the
  indexer already takes it. The other languages the indexer supports stay in
  and may keep working, but don't spend real work on them and don't let them
  hold anything up.
- **Nothing has to be removed.** The web UI and other extras can stay if they
  don't get in the way. Cut only what blocks progress.
- **The graph must be usable by a person as well as by the agent.** Only one
  process can have a Relate store open at a time, so "the agent has it open"
  and "I want to run a query myself" collide. That needs an answer, not just
  a note.

## Find out early

Before building much, get the thinnest possible path working end to end on
neo4j/neo4j: index it, get the graph into Relate, answer one real question
with Cypher. Relate is young and nobody knows yet how it behaves at this
size. If it can't hold the graph, or indexing and queries are too slow to be
usable, stop and write down what was found. That is a valid result, and more
useful than a polished tool on a toy codebase.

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

The same agent gets the same tasks on neo4j/neo4j in three setups:

1. only the usual search and file reads,
2. upstream codebase-memory-mcp as it is today,
3. the Relate-backed graph.

The second setup is the one that matters most. A code graph beating grep is
already believed; the question is whether Relate adds something over what
our colleague already uses.

**The tasks come from the repository's own history.** Pick commits from the
public neo4j/neo4j history that represent real work: a signature change to a
widely used method, a class moved between modules, a dependency between two
packages removed, a bug fixed across several files. For each, check out the
parent commit, hand the agent the task as the commit describes it, and
compare what it produces with what the commit actually did, plus building
and running the relevant tests. Add a few pure questions with answers that
can be checked against the code ("who calls X?", "what implements this
interface across modules?", "how does a query get from parsing to
execution?").

Some care is needed for this to mean anything:

- The graph must be built at the parent commit. The git history in the graph
  must not contain the commit being redone or anything after it.
- Choose the tasks before running them, and keep all of them in the results,
  including the ones where the graph lost or made no difference.
- A dozen or so tasks of mixed size is enough. Each should be small enough
  that the relevant tests can actually be built and run.
- If the public history turns out to be unsuitable (squashed dumps, commits
  too large to redo), say so and fall back to tasks written by hand, clearly
  marked as such.

The vision is fulfilled when the third setup clearly beats the first and is
at least as good as the second, with something the second can't do at all:

- **Questions get answered faster and more correctly,** with fewer tool calls
  and tokens.
- **Changes are done sooner and are right the first time,** closer to what
  the real commit did, with the build and tests passing.
- **Some tasks only work with full Cypher,** for example ones that join code
  with history, or that need a query the upstream Cypher subset can't
  express.

Report the numbers per task and per setup, not just a verdict. If the Relate
setup doesn't clearly win on a codebase this size, that's worth knowing too.

Beyond what can be measured here, the real test is whether our colleague
reaches for it without being told to. That one is his to answer.

## Extended validation

*Added after the first evaluation round. The first batch of questions mostly
tied across the three setups because grep handles them, so the comparison
above needs two more legs before the verdict means much.*

**Check the graph against bytecode.** Compiled classes are exact ground
truth for a JVM codebase: the compiler has already resolved every call,
supertype and field access, and this is what jQAssistant reads. Build some
neo4j modules, extract those facts with `javap`, and compare them with the
graph built at the same commit:

- Precision and recall for type coverage, `EXTENDS`/`IMPLEMENTS`, `INVOKES`
  and `CREATES`, for Java at least. Break `INVOKES` down by how the indexer
  resolved the call, so it is visible which kinds of edges can be trusted.
- Say what the comparison cannot see (lambdas, anonymous classes, overloads
  collapsed into one node, Scala name mangling) instead of counting those
  as errors or silently dropping them.
- Use the result: fix what is cheap to fix in the export, and list the rest
  as known gaps with their size. The numbers answer "how far is this from a
  jQAssistant-grade graph", which is what bets 1 and 3 rest on.

This needs no agent runs, so it should be a script that can be repeated
after every change to the indexer or the export.

**A second batch of harder questions.** Upstream's evaluation plan sorts
developer questions by the Sillito et al. taxonomy: finding a starting
point, building on it (callers, implementors), understanding a subgraph,
and questions across subgraphs. The first batch sits mostly in the second
group. Add four to six neo4j questions from the last two groups, the kind
where one grep is not enough: multi-hop reachability ("which public entry
points can reach X"), architecture ("which modules depend on the internals
of Y"), code joined with history. Same rules as before: answers checkable
against ground truth that does not come from the graph (bytecode, source
text, git), questions fixed before any run, all results kept. Mark this
batch as chosen after seeing the first one.

**Know which change tasks can discriminate.** For each change task, run the
real commit's tests both on the untouched parent and on the real commit. A
task whose tests pass on the parent cannot tell a correct change from no
change; report it, and judge those tasks on files changed and compilation
only.

**Report quality, speed and cost separately,** per task and setup. A cheaper
run with the same answer is a cost result, not a correctness result.

Upstream's own benchmarks (`docs/BENCHMARK.md`, `docs/EVALUATION_PLAN.md`)
are not reused as they are: they exercise tools on small repositories
without independent ground truth, and give the graph agent per-question
tool hints. Here all setups get the same prompt.

## Next round

*Added after the first evaluation. The first round showed that an agent with
a shell answers most structural questions about source code as well as the
graph does. So the next round goes where grep cannot follow, and fixes what
would make the tool annoying in daily use.*

**Bytecode in the graph.** The accuracy check against bytecode showed how
much the compiler knows that a source-level indexer does not: every call
resolved, overloads kept apart, calls made by generated code, what
frameworks and libraries are actually invoked. A text search cannot see any
of that. Bring it into the graph, something like this:

- When compiled classes or jars are available for the indexed commit, read
  them and add what they say: exact call, field-access and inheritance
  edges, one node per overload with its real signature, and the library and
  JDK types the code touches.
- Join it with the source graph instead of replacing it: the same `Type`
  and `Method` nodes, edges marked with where they come from, so a query can
  ask for "calls the compiler confirmed" or "calls only the indexer saw".
  Source keeps what bytecode has lost (line ranges, comments, unresolved
  code that does not compile yet).
- It must stay optional. A repository that has not been built gets the
  graph it gets today.
- Then show questions it answers that neither grep nor the source graph
  can: which overload is called, what reaches a library API, what a lambda
  or generated accessor calls, where the source graph was wrong.

**Staleness.** A graph that silently describes last week's code is worse
than no graph. The tool should know how old its picture is and deal with
it, something like this:

- Every answer can say when it may be out of date: indexed commit against
  HEAD, and which files have changed since, including uncommitted edits by
  the agent itself.
- Catching up should not need to be remembered. After a pull, a checkout or
  a batch of edits the graph refreshes on its own or with one obvious
  command, without blocking whoever is querying the old one.
- If a full rebuild stays the mechanism, it has to be cheap enough to run
  often. If not, update only what changed. Which of the two is for the
  builder to find out; say what a refresh costs on neo4j.

**Kotlin and Scala for real.** So far only Java has been checked. Pick one
well-known open-source codebase that is mostly Kotlin and one that is
mostly Scala, index them, and measure the graph the same way Java was
measured: against bytecode where the names can be matched, against source
text where they cannot. Report what works, what does not, and fix what is
cheap. The Scala parts of neo4j itself count, and matter most to the
colleague.

Not in this round: drawing the graph. Serving it to Neo4j Browser is enough.

**Candidates for the round after** *(from comparing with FalkorDB's Auryn,
a similar tool; not decided)*:

- Update only what changed. Auryn caches parses by git blob and applies a
  graph-level diff, and claims a resync about 150 times faster than a full
  ingest. Our refresh is a full rebuild of about two minutes on neo4j, which
  is the reason uncommitted edits are only reported and not indexed.
- No edge rather than a wrong one. *Done:* when class files exist, call
  edges matched by name alone that the compiler does not have are left out
  of the graph. See FINDINGS, "Leaving out the wrong guesses".
- Already taken from it in round two: `impact` (what the current diff
  reaches) and a local usage log (`codegraph stats`).
- Not taken: embeddings and semantic search (agents find things by grep
  without trouble), a viewer, GitHub metadata.

## Round three

*Added after the model matrix. Agents with a shell answered as well without
the graph as with it, and on the code-change tasks never called a graph tool.
That says as much about habit as about the graph: an agent uses its built-in
tools unless it is told otherwise. In real use someone will tell it.*

**Point the agent at the graph.** So far the graph setups got one sentence
at the end of the task ("prefer it over grep and file reads"). That was not
enough to change what the agent does, and it is not how the colleague would
use it. From now on the Relate setup gets what a user would put in their
project instructions: a short working method, explore through the graph
first, fall back to grep and file reads. Something like this:

- `codegraph install` writes that instruction next to the MCP registration,
  so it is the default and not something to remember.
- The wording is short and says when the graph is the better tool (callers,
  hierarchy, what a change reaches, history) and when it is not (reading one
  file, searching for a string).
- Report it as a steered setup. It no longer answers "does the agent find the
  graph by itself", and the results must not be mixed with the earlier ones.

**Keep testing lightweight.** No more full matrices. A change to the tool is
checked on a handful of questions, one model, one run, enough to see that the
agent uses the tool and that the answer is right. Numbers from such runs are
smoke tests, not evidence, and are reported as that.

**Quality of the graph.** The accuracy check against bytecode is the measure.
It needs no agent and can be repeated after every change. Work the known gaps
in order of how often they give a wrong or missing answer:

- Java calls on intermediate results (builder chains), most of the 12% of
  calls the source graph misses.
- Field reads and writes, 63 to 70% complete. Record components and constants
  are not fields yet.
- One node per overload when class files exist. Today overloads share a node
  and calls between them are invisible.
- Kotlin type resolution, the reason only half the Kotlin calls are found
  from source.

**Validate what was built but not checked.** `impact` and leaving out wrong
name matches have not been used by an agent. The install path has not run in
a fresh environment. Eleven indexer tests fail and have not been compared
with an unmodified build.

Not in this round: updating only what changed on refresh. It waits for the
colleague to say whether a two-minute rebuild is a problem.

## Things we already know to watch

- Scala calls are matched by name only. codebase-memory-mcp has no Scala type
  resolver, so Scala parts of the graph will be less precise.
- Source-level analysis misses calls made through reflection, dependency
  injection or generated code. jQAssistant reads bytecode and doesn't have that
  gap. Importing bytecode as well is one possible answer.
- The agent being evaluated may know neo4j from its training. That affects
  all three setups equally, but it makes old, famous commits poor tasks.
- Building and testing neo4j is heavy. If the environment can't do it,
  say so rather than quietly dropping the build-and-test part of the
  evaluation.

## Left open on purpose

The name, the commands, the tools, the exact schema, where the store lives,
how indexing stays fresh, how rules are written, how the graph gets into
Relate, and how people and agents share the store. All of that is for
whoever builds it, ideally guided by what the evaluation shows.
