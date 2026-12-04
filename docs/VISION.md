# A code graph in Relate: something like this

*The goals this prototype was built against, written before it existed.
"Something like this", not a specification. What happened to them is at the
end.*

## What this is for

A prototype to hand to one person: a colleague who uses codebase-memory-mcp
together with the IntelliJ MCP today and asked whether the same thing could
exist on Relate. The realistic outcomes are "tried it, kept using it" or
"tried it, didn't like it", and both are fine. If they keep using it, it gets
rewritten into something maintainable afterwards.

That means: working beats clean. Shortcuts, rough edges and drifting away
from upstream are all acceptable, as long as they can install it, point it at
a codebase and use it with their agent in a few minutes. Don't spend effort on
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
- **The graph must be usable by a person as well as by the agent.** Only one
  process can have a Relate store open at a time, so "the agent has it open"
  and "I want to run a query myself" collide. That needs an answer, not just
  a note. (The answer: everyone opens the store read-only, which Relate
  allows any number of processes to do.)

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
reaches for it without being told to. That one is theirs to answer.

## What happened

Each round's plans were carried out and are in the git history of this file.
The results are in [FINDINGS.md](FINDINGS.md), the current state in
[OVERVIEW.md](OVERVIEW.md).

- **Thin path.** neo4j/neo4j indexed into Relate in about 2 minutes, queried
  in milliseconds. Relate holds a graph this size without trouble.
- **Round one: the three-setup evaluation.** 19 tasks from neo4j history and
  hand-written questions. The Relate setup did not clearly beat grep or
  upstream; the agents never used a graph on code changes. The success
  criterion above is not met.
- **Extended validation.** The graph checked against bytecode (Java: calls
  88% found, 96% right at the time), a second batch of harder questions (still ties), and
  a check of which change tasks' tests can discriminate.
- **Round two: where grep cannot follow.** Bytecode merged into the graph,
  staleness notes and refresh, Kotlin and Scala measured (from source about
  half of the calls; with bytecode nearly all), `impact` and `codegraph stats`.
  Bytecode halved an agent's cost on questions picked for it, without
  changing correctness.
- **Model matrix.** Three models, with and without a shell. With a shell the
  graph made no measurable difference; without one, codegraph led on the two
  history questions.
- **Round three: steering and graph quality.** `codegraph install` writes
  instructions into CLAUDE.md; two indexer bugs fixed (Java calls 88% → 94%),
  field reads and writes improved, `path` added. One-run smoke tests only.
- **Parked:** delta refresh, Kotlin type resolution, one node per overload.
  They wait for the first outside user.
