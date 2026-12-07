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

## 2. Java from source: generic inference

Cost: one to two sessions.

What is left of the last 4% of Java calls on neo4j is spread thin (FINDINGS,
"More missed calls" and "Java misses, 2026-12-07"). Of 7,256 missed calls
with a line, 1,512 are in a lambda or on a lambda parameter, 649 on a
receiver declared with `var` (text heuristic, one run). Two shapes seen:

- Generic method inference: `Iterables.forEach(nodes, n -> n.getId())`
  binds `T` from the first argument; inherited JDK type variables
  (`ResourceIterator<Node>.forEachRemaining(n -> ...)`).
- An inherited method's type variable is not replaced by the subclass's
  type argument: with `Sub extends Base<L>` and `T getLog()` in `Base`,
  `sub.getLog().warn()` misses `warn`. The call itself resolves.

First step: the second shape in `java_lsp.c` (keep the supertype's type
arguments where the registry records `embedded_types`, substitute in the
inherited-dispatch return), measured on neo4j; then the first.

Also still open, smaller: `var x = expr` locals for field reads (the
export regex sees no type; an indexer change in C, about one session).
