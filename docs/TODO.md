# Todo

Open work, in the order it is worth doing. Each item says what we know and a
first step, so it can be picked up without redoing the analysis. Rigor is
light on purpose: one run and a look at the transcripts or numbers is enough
to decide whether an item is worth more.

Add new items in the same shape. When one is done or dropped, move its
conclusion to [FINDINGS.md](FINDINGS.md) and delete it here. Items that are
large and that nothing asks for yet go to [PARKED.md](PARKED.md).

Test repositories: neo4j/neo4j (Java and Scala, the baseline) and
scala/scala-xml (small Scala). Costs are guesses in working sessions of a
few hours.

## 1. Getting the graph used: a bench of tasks where grep is not enough

Cost: about one session for the first task; further tasks are cheap.

Agents make zero graph calls on real multi-file commits with only the
CLAUDE.md section in place (FINDINGS, "Harder tasks, light"). A post-edit
hook (`codegraph install --hook`) does get its answers read and acted on,
but on most tasks grep finds all callers anyway (FINDINGS, "Post-edit
hook"). On the one task found where grep misses callers (0507e6778c8),
agents asked `usages` unprompted, its gaps caused every miss, and fixing
them took compile errors from 3/0/26/3 to 1/0/0/0.

Real commits of that shape run out: a scan of 12,000 neo4j commits
(`codegraph/eval/find_tasks_*.py`: the parameter count must change and
callers never name the type) gives a handful, most from 2020-2022 or
large refactors.

First step: one synthetic task at neo4j HEAD. Pick from the graph an
interface method with a common name whose callers mostly never name the
type, ask to add a parameter, score by compiling. One build serves any
number of tasks.

Then, with the bench in place:

- Hook wording: say what the callers are for ("update them, or keep the
  old signature on purpose").
- A Stop hook that runs `impact` on the diff.

## 2. Java from source: the cheap part of the last 6%

Cost: about one session for the three small ones; the counting step for
lambdas is an hour.

Done so far (FINDINGS, "More missed calls"): supertype BFS, project
functional interfaces for lambdas, `X.class` generics, enum constants and
nested types, own field types, records, Mockito `inOrder`, and dropping
`suffix_match` guesses under confidence 0.2. What is left is spread thin.
Expect tenths of a point per item.

- JDK seed gaps: `java.net.http` added (see FINDINGS). First step for
  the rest: list the callee classes of misses that are JDK types and not
  in the seed.
- `unique_name` is 89% confirmed (196 wrong on neo4j). First step: read
  the wrong ones.
- Logger overloads: calls resolve to `InternalLog` where the compiler says
  `Log`, or the reverse; the declaring class of an inherited overload.
- Generic method inference: `Iterables.forEach(nodes, n -> n.getId())`
  binds `T` from the first argument; inherited JDK type variables
  (`ResourceIterator<Node>.forEachRemaining(n -> ...)`). First step: count
  the lambda misses whose called method's parameter is a type variable.
  Build it (one to two sessions) only if the count is large.
- `var x = expr` locals for field reads: the export regex sees no type.
  The resolver knows it; let it emit the field reference, or write a
  `var -> type` side table. About one session: an indexer change in C.
