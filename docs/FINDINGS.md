# Findings: a code graph in Relate

What was built and measured against [VISION.md](VISION.md), ordered by topic. Sections carry the date they were measured; later
sections in a topic supersede earlier ones.
The tool is in [`codegraph/`](../codegraph/), the evaluation harness and all
raw results in [`codegraph/eval/`](../codegraph/eval/README.md). Where a
number changed over the rounds, the earlier value is kept and marked as such.

## Summary

Short, and without numbers that the sections below would overtake. Follow
the section names for the measurements.

- Relate holds a repository the size of neo4j/neo4j comfortably: built in
  minutes, queried in milliseconds ("Speed and size", "Rebuild speed").
- With class files the graph's calls are the compiler's. Java from source
  alone is close to complete on two projects; Kotlin and Scala from source
  have about half of their calls ("Graph accuracy").
- On questions, agents with a shell answered as well without the graph as
  with it, on three models; the graph bought speed and cost on some
  questions. Without a shell, the graph led, by the questions about git
  history ("What helps: the agent evaluation").
- On code changes, agents solved the tasks tried with grep, with or
  without the graph ("Bench: add a parameter").
- Agents do not reach for the graph unprompted. One instruction line makes
  them use it on some tasks, if it reaches them ("Trial: prefer
  codegraph"). As shell commands, with a sentence that says when to run
  `codegraph usages`, the agent called the graph in every run, against
  about half through MCP; results were the same ("The tools as shell
  commands, against MCP").
- On bug fixes that need exploring, the same setup gave one graph call in
  six runs: the agent asked structural questions with grep. One query
  would have found a place both runs of the hardest task missed ("Bug
  fixes that need exploring").
- Since 2026-12-07 a build is required, and answers say where they rest on
  stale or source-only files ("A build is required").
- Dependency injection and reflection are edges of their own where the
  code names the class or member in an annotation or as a constant, which
  is most injection and about a third of the reflection calls
  ("Dependency injection and reflection"). Half-known sites are kept as
  labelled guesses. The injection edges are what a grep for the name
  misses; on one question the graph had all seven sites and an agent
  found five, with or without it, because it did not ask ("Guesses, and a
  comparison with grep").

## What was built

`codegraph` (Python, standard library only) drives three steps:

1. Run the codebase-memory-mcp indexer with its own cache. It carries a
   few patches for JVM code, see [INDEXER_PATCHES.md](INDEXER_PATCHES.md).
2. Export its SQLite store to CSV with a jQAssistant-like schema, repairing
   what the indexer gets wrong for JVM code (see "Indexer"), and add git history.
3. `relate import` into a new store, create indexes, swap it in.

When class files are there, step 2 also merges what the compiler resolved
(see "Bytecode in the graph").

The agent gets an MCP server with eight tools: `schema`, `cypher` (any
read-only statement), the shortcuts `find`, `usages`, `hierarchy` (round
one), `impact`, `refresh` (round two) and `path` (round three). A person gets
`codegraph query`, `shell`, `serve` (Bolt and HTTP, for Neo4j Browser),
`check` (Cypher rule files that return violations), `status`, `refresh` and
`stats`.

Decisions the vision left open:

| Question | Answer |
|---|---|
| Indexer writes to Relate, or export? | Export. Worked soonest, and the export step is where the JVM fixes live. |
| How do person and agent share the store? | Everyone opens read-only (Relate takes no lease for that), so any number of readers coexist. Re-indexing builds a new store and swaps directories; a running MCP server notices and reopens. |
| How does indexing stay fresh? | A full rebuild, about 1.5 minutes on neo4j. Every answer says when the graph is stale, and the MCP server rebuilds by itself when the checkout moves to another commit. See "Staleness and refresh". |
| Schema | `Type` (+`Class`/`Interface`/`Enum`), `Method`, `Field`, `File`, `Package`, `Artifact`; `EXTENDS`, `IMPLEMENTS`, `DECLARES`, `INVOKES`, `CREATES`, `READS`, `WRITES`, `USES`, `IMPORTS`, `DEPENDS_ON`, `OVERRIDES`; git as `Person-AUTHORED->Commit-TOUCHED->File`, `CO_CHANGED`. Real JVM fully qualified names. |

### Speed and size (neo4j/neo4j)

| | |
|---|---|
| Indexer run | 60 to 80 s |
| Export to CSV (incl. reading 71k commits) | about 45 s |
| `relate import` + indexes | about 20 s |
| Graph | about 380k nodes, 2.7M relationships, 58 MB on disk |
| Memory per process that has it open | about 1.2 GB |
| Cold open from the CLI | 4 to 9 s |
| Warm query through the MCP server | under 100 ms for typical lookups |

A rebuild with bytecode is measured under "Staleness and refresh".

### Install in a fresh environment

A new cloud session on this repository's environment followed the README's
"Install" and "Use" sections on spring-petclinic. Everything worked: Relate
was already there from the environment's setup script (v1.5.0), the indexer
built, `codegraph index` took 2 s (128 types, 245 calls, 969 commits), and
`install`, `status` and two queries ran. So the setup script works, which
had not been seen before.

It did not test the Relate install command itself, since Relate was already
installed. It found gaps in the README, now fixed there: the build takes
about 8 minutes on one core and not "a few", it needs a C/C++ toolchain, and
the checkout has to stay in place because `.mcp.json` points into it.

## What helps: the agent evaluation

In short:

- **The vision's success criterion is not met.** On 19 tasks the Relate setup
  did not clearly beat grep and did not beat upstream codebase-memory-mcp.
  All three setups got almost everything right, at similar cost. On the 8
  code-change tasks neither graph setup called a graph tool even once.
- **Why:** the agent with only a shell is much stronger than the vision
  assumed. It writes multi-step grep/awk/git scripts and gets transitive
  hierarchies, co-change counts and an 8-hop call chain right in under a
  minute. The tasks that fit "small enough to build and test" are also small
  enough for that.
- **Three models, with and without a shell** (see "Model matrix"): with a
  shell the graph makes no measurable difference on opus, sonnet or haiku.
  Without a shell codegraph is ahead on all three, by the two questions
  about history, which only its graph holds.
- **With bytecode in the graph** an agent with a shell got the same answers
  at about half the cost and time, on five questions picked for it
  (batch 3). Speed, not correctness.
- **What the graph did buy:** fewer tokens and tool calls on hierarchy and
  usage questions (Q3: 1 graph call and $0.05 against 5 calls and $0.13),
  and the best score on the one open-ended walkthrough question. That is a
  cost and convenience result, not a correctness result.

Reading after round one: do not expect it to make an agent more correct on
tasks of this size; expect it to be a faster way to ask structural questions, and a store a
person can query and write rules against, which grep is not.

### Setup

- Agent: Claude Code headless (`claude -p`, model alias `sonnet`), one run per
  task and setup, same prompt in all setups. The two graph setups get one
  extra sentence saying a code-graph MCP server is connected.
- Setups: `baseline` (shell, grep, file tools), `cbm` (plus upstream
  codebase-memory-mcp), `codegraph` (plus the Relate graph).
- Each task has its own worktree per setup at the parent commit, with the
  graphs built at that commit, so no future history is visible.
- Tasks were fixed in `codegraph/eval/tasks.json` before running. All runs are kept in
  `codegraph/eval/results/runs/` (result, patch, compressed transcript).
- One rerun: Q1/codegraph, after fixing the subquery problem described under
  Relate issues. The first run is kept next to it; same score.

### Batch 1: questions

| Task | baseline | cbm | codegraph | Notes |
|---|---|---|---|---|
| Q1 files affected by a class move (133 files) | 0.99 / $0.14 / 53 s | 0.99 / $0.29 / 104 s | 0.99 / $0.22 / 66 s | cbm agent used no cbm tool |
| Q2 callers of a method (22 files) | 1.0 / $0.04 / 15 s | 1.0 / $0.09 / 24 s | 1.0 / $0.04 / 17 s | |
| Q3 transitive implementors (36 types) | 1.0 / $0.13 / 33 s | 0.97 / $0.11 / 26 s | 1.0 / $0.05 / 19 s | codegraph: one `hierarchy` call |
| Q4 top authors over a type hierarchy | 1.0 / $0.08 / 30 s | 1.0 / $0.05 / 29 s | 0.5 / $0.04 / 13 s | see below |
| Q5 walkthrough parse to execution (rubric, 12 points) | 8/12 / $0.12 / 34 s | 10/12 / $0.19 / 49 s | 11/12 / $0.16 / 55 s | graded by a model against a fixed rubric |
| Q6 forbidden imports (8 files) | 1.0 / $0.05 / 18 s | 1.0 / $0.05 / 18 s | 1.0 / $0.05 / 15 s | |

Cells are score / cost / wall time. Ground truth comes from source text and
git only (`codegraph/eval/truth.py`), not from either graph.

Q4: the graph answered in one Cypher query with the right three people but
counts of 64/63/26 against 62/58/24. Two real semantic differences, not
noise: the graph counts every non-merge commit that touches a file, while
`git log -- <path>` applies history simplification and hides some
side-branch commits; and the graph identifies people by email, which merges
names. The score stays as pre-registered. In the later H3 the graph agent
noticed the same difference, cross-checked with `git log`, and paid for it
in tool calls.

### Batch 1: code changes from neo4j history

Eight commits, redone from the commit message at the parent commit. "Hidden
tests" are the real commit's test files, put on top of the agent's tree and
run with Maven afterwards.

| Task | baseline | cbm | codegraph | Can the tests discriminate? |
|---|---|---|---|---|
| C1 remove an unused interface method | pass | pass | pass | yes |
| C2 remove a class | pass | pass | pass | no: tests also pass on the untouched parent |
| C3 add consensus index to a log entry (9 files, 3 modules) | pass | pass | pass | yes |
| C4 refactor store channels (7 files) | pass | pass | pass | yes |
| C5 rename an option | pass | pass | pass | no: tests also pass on the parent |
| C6 add a progress getter | compile error | 1 test fails | 1 test fails | yes, but the tests need an API name the commit message does not give |
| C7 deterministic map serialization | 1 test fails | pass | 1 test fails | yes |
| C8 separate file magic for split backups | compile error | compile error | compile error | yes, but again needs undisclosed names |
| Total cost / wall time for all 8 | $0.71 / 467 s | $0.80 / 450 s | $0.69 / 367 s | |
| Graph tool calls in all 8 | | 0 | 0 | |

- Every setup changed the same main files as the real commit wherever the
  real commit's file set was reachable from the message.
- **Neither graph was used at all.** The agents located the code with one or
  two greps and went straight to editing. On tasks this size the graph
  cannot make a difference, in either direction.
- C7 is the only task where setups differ on correctness, in favour of cbm,
  without cbm tools being involved. With one run per cell that is noise.
- C6 and C8 show a limit of "the real commit's tests as judge": tests for new
  API fail on any implementation that picked different names.
- Build and test is possible in this environment. Maven builds of the
  affected modules take 25 s to 13 min per task, tests run offline after
  that. Each setup had its own local Maven repository so parallel agents
  could not see each other's builds.

### Batch 2: harder questions

Chosen after batch 1 had been scored, to test whether batch 1 tied only
because it was easy. Ground truth from bytecode and git (`codegraph/eval/truth2.py`),
fixed before running. The graph for this batch includes the three export
fixes listed under "Graph accuracy".

| Task | baseline | cbm | codegraph |
|---|---|---|---|
| H1 subtypes of `Cursor` that declare `setTracer` themselves (8) | 1.0 / $0.07 / 24 s | 1.0 / $0.08 / 22 s | 1.0 / $0.05 / 19 s |
| H2 signature-change impact for `MinimalIndexAccessor.drop()` (23 files) | 1.0 / $0.12 / 34 s | 1.0 / $0.13 / 34 s | 1.0 / $0.10 / 28 s |
| H3 top 5 files co-changed with a type hierarchy | 1.0 / $0.12 / 64 s | 1.0 / $0.11 / 59 s | 1.0 / $0.15 / 79 s |
| H4 call chain from `Recovery.performRecovery` to `IndexedIdGenerator.checkpoint` (7+ hops, 4 modules) | valid, 9 hops / $0.09 / 28 s | valid, 8 hops / $0.14 / 31 s | valid, 7 hops / $0.19 / 58 s |
| H5 unreferenced methods of `IndexingService` (4) | 1.0 / $0.07 / 22 s | 1.0 / $0.09 / 24 s | 1.0 / $0.06 / 19 s |

- Still ties. The shell-only agent solved every one of these, including the
  call chain, which was checked hop by hop against bytecode.
- H3 correction, made after seeing the answers: my first truth counted all
  non-merge commits and included files deleted since. All three setups read
  the question as `git log -- <paths>` over files that still exist, which the
  wording allows. Both readings are now scored; under the first reading all
  three had 3 of 5.
- H4 is where the graph cost most: 16 graph calls, twice the tokens. The
  agent tried a quantified path pattern with `OVERRIDES` hops inside, which
  Cypher rejects (nested quantification), then walked the chain hop by hop.

### Totals

| Batch | Setup | Score sum | Cost | Wall time | Tool calls | Tokens |
|---|---|---|---|---|---|---|
| Q1-Q6 | baseline | 5.66 / 6 | $0.55 | 184 s | 23 | 0.81M |
| | cbm | 5.80 / 6 | $0.79 | 251 s | 32 | 1.20M |
| | codegraph | 5.41 / 6 | $0.56 | 185 s | 38 | 0.96M |
| C1-C8 | baseline | 5 / 8 | $0.71 | 467 s | 46 | 1.51M |
| | cbm | 6 / 8 | $0.80 | 450 s | 56 | 1.86M |
| | codegraph | 5 / 8 | $0.69 | 367 s | 45 | 1.41M |
| H1-H5 | baseline | 5 / 5 | $0.46 | 173 s | 27 | 0.86M |
| | cbm | 5 / 5 | $0.55 | 170 s | 27 | 0.99M |
| | codegraph | 5 / 5 | $0.55 | 203 s | 45 | 1.40M |

Against the vision's three criteria:

- *Questions answered faster and more correctly:* not shown. Equal
  correctness. Against the shell-only setup codegraph was cheaper on Q3, Q4,
  H1, H2 and H5, about equal on Q2 and Q6, and more expensive on Q1, Q5, H3
  and H4 (the open-ended and multi-hop ones).
- *Changes done sooner and right the first time:* not shown. No graph use.
- *Some tasks only work with full Cypher:* not shown. Code joined with
  history was one Cypher statement in the Relate setup and impossible in
  upstream's Cypher subset, but the agents with `git` on the command line
  got the same answers.

Limits of this evaluation: one run per cell, tasks small enough to build
and test. It says nothing about much larger tasks or about a person using
the graph. Other models and agents without a shell are in the next
section.

### Model matrix: three models, with and without a shell

The same tasks on opus, sonnet and haiku. First with all tools (the sonnet
rows are the runs reported above). Then the eleven questions again with
`Bash` taken away, so the agent has file reading and search tools but
cannot script `grep`, `awk` or `git`. One run per cell.

With a shell:

| Model | Batch | Setup | Score | Cost | Wall | Tool calls | Graph calls |
|---|---|---|---|---|---|---|---|
| opus | Q1-Q6 | baseline | 5.99 / 6 | $1.32 | 271 s | 31 | 0 |
|  |  | cbm | 5.99 / 6 | $1.49 | 261 s | 37 | 5 |
|  |  | codegraph | 5.99 / 6 | $1.21 | 232 s | 30 | 5 |
|  | H1-H5 | baseline | 4.00 / 5 | $0.90 | 183 s | 26 | 0 |
|  |  | cbm | 5.00 / 5 | $1.07 | 216 s | 32 | 1 |
|  |  | codegraph | 5.00 / 5 | $1.06 | 240 s | 35 | 11 |
|  | C1-C8 | baseline | 7.00 / 8 | $2.89 | 1168 s | 95 | 0 |
|  |  | cbm | 7.00 / 8 | $2.96 | 1241 s | 102 | 3 |
|  |  | codegraph | 7.00 / 8 | $2.76 | 1078 s | 99 | 2 |
| sonnet | Q1-Q6 | baseline | 5.66 / 6 | $0.55 | 184 s | 23 | 0 |
|  |  | cbm | 5.80 / 6 | $0.79 | 250 s | 32 | 8 |
|  |  | codegraph | 5.41 / 6 | $0.56 | 185 s | 38 | 16 |
|  | H1-H5 | baseline | 5.00 / 5 | $0.46 | 172 s | 27 | 0 |
|  |  | cbm | 5.00 / 5 | $0.55 | 170 s | 27 | 6 |
|  |  | codegraph | 5.00 / 5 | $0.55 | 203 s | 45 | 31 |
|  | C1-C8 | baseline | 5.00 / 8 | $0.71 | 467 s | 46 | 0 |
|  |  | cbm | 6.00 / 8 | $0.80 | 450 s | 56 | 0 |
|  |  | codegraph | 5.00 / 8 | $0.69 | 367 s | 45 | 0 |
| haiku | Q1-Q6 | baseline | 5.91 / 6 | $0.07 | 265 s | 64 | 0 |
|  |  | cbm | 5.74 / 6 | $0.07 | 240 s | 58 | 14 |
|  |  | codegraph | 5.65 / 6 | $0.07 | 231 s | 44 | 28 |
|  | H1-H5 | baseline | 5.00 / 5 | $0.08 | 292 s | 74 | 0 |
|  |  | cbm | 5.00 / 5 | $0.09 | 286 s | 90 | 45 |
|  |  | codegraph | 5.00 / 5 | $0.08 | 429 s | 71 | 53 |
|  | C1-C8 | baseline | 7.00 / 8 | $0.19 | 1204 s | 174 | 0 |
|  |  | cbm | 7.00 / 8 | $0.12 | 842 s | 152 | 3 |
|  |  | codegraph | 7.00 / 8 | $0.15 | 998 s | 169 | 16 |

Without a shell (questions only):

| Model | Batch | Setup | Score | Cost | Wall | Tool calls | Graph calls |
|---|---|---|---|---|---|---|---|
| opus | Q1-Q6 | baseline | 4.99 / 6 | $1.56 | 257 s | 40 | 0 |
|  |  | cbm | 4.99 / 6 | $2.07 | 304 s | 56 | 19 |
|  |  | codegraph | 5.33 / 6 | $1.79 | 257 s | 55 | 25 |
|  | H1-H5 | baseline | 4.00 / 5 | $1.10 | 136 s | 32 | 0 |
|  |  | cbm | 4.00 / 5 | $1.34 | 180 s | 43 | 8 |
|  |  | codegraph | 5.00 / 5 | $1.13 | 219 s | 38 | 23 |
| sonnet | Q1-Q6 | baseline | 4.71 / 6 | $0.77 | 235 s | 33 | 0 |
|  |  | cbm | 4.74 / 6 | $0.79 | 233 s | 40 | 10 |
|  |  | codegraph | 5.40 / 6 | $0.52 | 155 s | 24 | 11 |
|  | H1-H5 | baseline | 4.00 / 5 | $0.44 | 136 s | 33 | 0 |
|  |  | cbm | 4.00 / 5 | $0.59 | 156 s | 36 | 9 |
|  |  | codegraph | 5.00 / 5 | $0.53 | 241 s | 44 | 37 |
| haiku | Q1-Q6 | baseline | 4.91 / 6 | $0.08 | 260 s | 66 | 0 |
|  |  | cbm | 4.38 / 6 | $0.08 | 264 s | 51 | 28 |
|  |  | codegraph | 5.24 / 6 | $0.08 | 323 s | 52 | 35 |
|  | H1-H5 | baseline | 4.00 / 5 | $0.07 | 221 s | 77 | 0 |
|  |  | cbm | 4.00 / 5 | $0.08 | 259 s | 90 | 38 |
|  |  | codegraph | 5.00 / 5 | $0.07 | 249 s | 60 | 49 |

What it shows:

- **With a shell the graph changes nothing that one run can measure, on any
  of the three models.** Scores are within one task of each other, cost and
  time go both ways. The weaker model did not need the graph more: haiku
  with plain grep scored 5.91 of 6 and 5 of 5.
- **Without a shell codegraph is ahead on every model**, by the same two
  questions each time: Q4 (0 against 0.5) and H3 (0 against 1). Both ask
  about history, and the graph is the only place a no-shell agent can get
  it from. The upstream setup has no history in its graph and scores like
  the baseline. On the other nine questions the setups are within grading
  noise of each other (Q5 is graded by a model against a rubric).
- So the measured value of the graph is the history joined to the code,
  for an agent that cannot run `git`. That is one of the vision's bets, and
  it holds only in that setting. Structure alone (callers, hierarchy,
  dependencies) did not separate the setups with or without a shell.
- Haiku wrote the one statement that ran the graph process out of memory
  (see "Relate"). The cell still scored, because the agent
  recovered with a bounded query.
- Sonnet's change-task row is lower than the other two models' (5 to 6 of 8
  against 7 of 8). C7 and C8 failed on sonnet in every or most setups and
  passed on haiku and opus. I did not rerun sonnet, so that may be run to
  run variation.

Mishaps, for the record: the first attempt at the no-shell runs and part of
batch 3 ran into the account's usage limit and were rerun in full. Two
haiku cells (Q1 and C8 with codegraph) ran while I was editing the server
and were rerun. Three opus answers to Q5 were graded later than the rest.

Raw scores: `codegraph/eval/results/matrix/`.

### Batch 3: does the agent do better with bytecode in the graph

(Round two. How bytecode gets into the graph is under "Graph accuracy".)

Five questions on neo4j, written after bytecode went in, to test what it is
for: callers of a method on a given static receiver type (B1 Java, B2 and B3
Scala), callers of one overload out of seven (B4), and a call chain from
`CheckPointerImpl.forceCheckPoint` into the JDK (B5). Truth comes from
`javap` (`codegraph/eval/truth3.py`), not from any graph. Four setups: the three from
before plus `codegraph-bc`, the same tool with class files indexed. Model:
sonnet. Scores are F1 per source file (a Scala file holds several types, so
type-level scoring punished correct answers), B5 is 1 if every hop of the
chain exists in the compiled code.

| | baseline | cbm | codegraph | codegraph-bc |
|---|---|---|---|---|
| Run 1 score (of 5) | 3.91 | 3.95 | 4.88 | 4.71 |
| Run 2 score (of 5) | 4.95 | 4.91 | 4.91 | 5.00 |
| Run 1 cost / wall | $0.95 / 262 s | $1.09 / 289 s | $1.02 / 300 s | $0.48 / 141 s |
| Run 2 cost / wall | $0.85 / 270 s | $0.89 / 298 s | $0.93 / 288 s | $0.41 / 153 s |
| Tool calls, run 1 / run 2 | 39 / 44 | 45 / 43 | 52 / 62 | 22 / 25 |

What this says, and what it does not:

- **Bytecode halves cost and time. It does not buy correctness on these
  questions.** With a shell, sonnet gets to the same answers by reading code:
  it greps candidates and checks receiver types by hand. Every setup is
  within one file of the truth on B1 to B4 in run 2.
- The run 1 gap for baseline and cbm is B5: both answered with a chain that
  skips hops. In run 2 both found a valid 10-hop chain. One run each is not
  enough to say how often that happens.
- `codegraph-bc` lost points in run 1 on B3 (0.75) because the schema text
  said callers are `:Method` nodes, and Scala class-body calls are attached to
  the type. The schema was corrected and run 2 is exact on all five. That is a
  fix made after seeing a result, so run 2 of `codegraph-bc` is not a blind
  rerun. The other three setups are unchanged between runs.
- The questions were picked because they should be hard for text search.
  They are not a neutral sample, and they still did not separate the setups
  on correctness. Honest reading: for a capable model with a shell, the
  compiled graph is a faster route, not a different capability. Where it is
  a different capability is in things the agent would not think to check
  (the 2,860 Java and 14,247 Scala call edges the source graph has wrong),
  and those do not show up in question answering.

Raw runs: `codegraph/eval/results/batch3/`.

### Harder tasks, light (2026-12-04)

`codegraph/eval/light.py`: two real multi-file neo4j commits, the commit
message as the task, worktrees at the parent, Sonnet, one run with and one
without a source-only graph (`codegraph install`: `.mcp.json` and the CLAUDE.md
section). No build; scored by the real commit's main files the agent changed.

| commit | setup | cost | turns | time | graph calls | main files found |
| --- | --- | --- | --- | --- | --- | --- |
| a70dcb0226 (consensus index into the rollback entry) | baseline | $0.27 | 34 | 59 s | 0 | 8 / 8 |
| | graph | $0.30 | 36 | 70 s | 0 | 8 / 8 |
| cba485c223 (last tx id in the V11 log header) | baseline | $0.21 | 22 | 47 s | 0 | 2 / 6 |
| | graph | $0.36 | 38 | 79 s | 0 | 5 / 6 |

The MCP server was connected with all eight tools, the CLAUDE.md section was
there, and the agent made no graph call in either task: threading a value
through 8 files across 2 modules was done with grep. The 2/6 against 5/6 is
run-to-run variation, not the graph. Same conclusion as on the small tasks,
now on changes that span modules: steering by CLAUDE.md does not get the
graph used. One run per cell.

### Return types of a file's own methods (2026-12-04)

Bucketing the Java calls that source misses on neo4j (source-only graph
against the bytecode graph of the same commit, pairs between source nodes,
one run): 11.1% missing, of which `var x = f(); x.m()` 31% and `f().m()` 22%.
A repro showed the cause for part of it: a method declared in the file being
resolved had its return type read without the file's imports (the cross-file
routes register the file before reading its imports), so `Cfg make()` with
`import b.Cfg` had an unknown return type and every call on its result fell
back to a name guess (`make().size()` came out `unique_name`, `config.build()`
`suffix_match`). The indexer now resolves those return types once the imports
are read (`java_fix_local_returns` in `internal/cbm/lsp/java_lsp.c`).

neo4j with bytecode, merge counters, before and after: Java calls found
88.8% -> 89.7%, confirmed 97.2% -> 97.6%; `lsp_type_dispatch` +3,071 edges,
`suffix_match` -1,148, `unique_name` -294. Source only: missing pairs 11.1%
-> 10.2%. What remains in those buckets is in TODO.

Second step, same day: library generics that return their argument
(Mockito `verify`/`spy` from a static import or `Mockito.`, `InOrder.verify`,
`doReturn(..).when(x)`, `Objects.requireNonNull`) now give the call on their
result the argument's type (`java_identity_generic`). neo4j with bytecode,
one run: Java calls found 89.7% -> 90.2%, confirmed 97.6% -> 97.8%;
`lsp_type_dispatch` +1,891, `suffix_match` -734 (but see below: that run
is an outlier). (The compiler count moved
from 250,771 to 251,592 with the same class files; the merge pairs a few
edges differently, not a different input.)

Pattern variables (`x instanceof Foo f && f.bar()`, `case Foo f -> f.bar()`)
are now bound in the resolver's scope. One run: about 400 calls moved from
name guesses to `lsp_type_dispatch` (+386, `suffix_match` -266). The found
share rose 90.2% -> 90.5%, but only because the compiler count fell (251,592
-> 250,751); found calls in absolute terms were flat (226,986 -> 226,854).
So this improves precision a little, not coverage. Compare absolute found
counts, not shares.

Is the indexer deterministic? Three more neo4j runs with the pattern binary
gave identical merge counters, and two source-only runs gave identical
INVOKES (289,481 edges, no difference). Only the Mockito run stood out
(`java_calls_without_source_node` 131 against 664 and 670 in the runs
before and after, and counters of strategies it does not touch moved), which
is unexplained; its own gain is therefore not trusted. From the run before
the Mockito change to the run after the pattern change, both normal: Java
calls found 225,017 -> 226,854 (+1,837), confirmed 97.6% -> 97.8%.

### Constructor calls from `new` (2026-12-04)

The largest single group of Java calls source missed on neo4j was plain
`new X(...)`: 2,733 of the 25,519 missing caller/callee pairs. The indexer
resolves most `new X(...)` to the class X (strategies `same_module`,
`suffix_match`), and the export turned that into `CREATES` only; the
compiler records a call to X's constructor too, and `usages` of a
constructor reads INVOKES. The export now also writes INVOKES to the class's
constructor node (overloads share it) for those, strategy
`ctor_of_new:<original>`.

neo4j with bytecode, export only (`--reuse-index`), one run: Java calls found
226,854 -> 230,581 (+3,727; 90.5% -> 91.9%), confirmed 97.8% unchanged. The
new edges are confirmed 98% (`same_module`, 2,385), 97% (`suffix_match`,
1,193) and 96% (`qualified_suffix`, 251).

### Overloads from source (2026-12-05)

Overloads share one `Method` node (the indexer's node identity is the
qualified name); the indexer keeps the other declarations' spans as
`variants`. The export now reads each declaration's parameters from source
and counts the arguments at every call line into such a node:
`Method.overloads` / `overloadCount` and `INVOKES.argcs` (aligned with
`lines`) / `INVOKES.overloads` (the declarations that take that count), as
the bytecode merge already did for compiled code. A method is skipped
unless every declaration parses. neo4j source-only, one run: 5,126 methods
with overloads, 45,210 call edges given an overload, 2.4 s.

169 edges (233 call lines) take an argument count no overload takes. The
compiler has no call to that method on 206 of those lines (88%): they are
mostly wrong edges (e.g. `result.stream().count()` bound to
`Iterables.count`). Too few to matter for accuracy (about 200 of 600,000
edges), so they stay; the hook and `usages(args=N)` leave them out anyway.

Parser bugs found on the way, both by checking the no-match edges against
the compiler: `->` counted as a closing `>` (292 false no-matches), and
declarations longer than 12 lines not read.

Uses: the hook lists only the calls with the argument count of the
overload that changed (a296e00e8be, `PageSwapper.write`, 3 overloads: from
all calls of all three to the 7 of the vectored one); `usages` takes `args`.

### Inherited overloads with another argument count (2026-12-05)

`sub.read(ch)` where `Sub` declares only `read(byte, ch)` and a superclass
declares `read(ch)`: the registry's lookup by argument count answers any
method of the name when none takes that count, and `java_lookup_method`
stopped at the first class that had the name. The inherited rule then saw a
two-argument method for a one-argument call and gave no answer (or, on the
receiver's own class, bound the wrong overload). Found on neo4j 0507e6778c8,
where test calls `reader.read(channel)` on `LogCommandSerializationV5_11`
had no edge and an agent missed them. The lookup now keeps such an answer
only as the fallback and walks on.

neo4j with bytecode, one run: Java calls found 91.9% -> 92.2% (+1,505
compiler calls found), confirmed 97.8% -> 98.1%. `lsp_inherited_dispatch`
+839 edges at 100% confirmed; `lsp_type_dispatch` confirmed 99.2% -> 99.6%
(wrong overloads gone).

### One node per overload (2026-12-07)

Overloads sharing one `Method` node gave wrong answers, seen on a fixture
with four `fmt` overloads: the callees of all four were one list, so `path`
found a chain from a caller of `fmt(int)` to what only `fmt(String)` calls;
a subclass overriding `fmt(String)` got the callers of all four as "callers
through the overridden method"; the node's lines were those of one
declaration.

The export now ends with a split (`Exporter.split_overloads`): a Java, Kotlin
or Scala method with several declarations becomes one node per declaration. Everything
before it (the indexer, the edge mapping, the bytecode merge) still works on
one node per qualified name, so node identity changes in one place. The
nodes share `fqn`; `params` (`(Path, String)`), `arity` and `sig` (fqn plus
params) tell them apart. Edges move like this:

- Out of an overloaded method: by line, to the declaration whose span holds
  the call, read or write. Exact for source and compiler edges alike,
  lambdas and anonymous classes included.
- Calls into one, with class files: the merge keeps the descriptor the
  compiler has at each call line, and a descriptor maps to a declaration by
  the first code line of that method in the class file, else by parameter
  types. The line also places the compiler's own variants of a declaration
  (Kotlin `foo$default`, a Scala trait's `foo$`).
- A call in a Scala closure, which the compiler puts on the class and not
  on the method: the declarations that the class calls. Often one.
- Calls into one that the compiler does not have at that line (a file
  edited since the build, code without class files): the declarations that
  take the number of arguments written at the call. When several do, each
  gets the edge and `INVOKES.candidates` says how many.
- `OVERRIDES` pairs declarations with the same parameter types (a type
  variable fits any type). A pair the indexer made by name alone, with no
  declaration that fits, is dropped.
- `DECLARES`, `TESTS`, `REFERENCES` go to every declaration.

The reason given earlier for not doing this ("two models, because code
without class files only has names") does not hold: the declarations and
their spans are in the source either way; only the choice at a call site is
uncertain without the compiler, and that is now a property of the edge.

commons-lang3 3.14.0 (246 files from the sources jar, compiled with `javac`),
one run each:

| | with class files | source only |
|---|---|---|
| methods with several declarations | 467 | 467 |
| nodes after the split | 1,825 | 1,825 |
| call sites into them | 1,878 | 1,871 |
| bound to one declaration | 1,875 | 542 |
| several candidates | 3 | 1,329 |

The design assumes class files. Source only, the argument count leaves most
call sites of this library with several candidates (it overloads by type:
`append(int)`, `append(long)`, ...), and every candidate gets an edge: the
compiler's 1,694 edges are all there, among 8,501. That is the old answer
(all overloads) spelled out as edges, not a wrong one. Reading argument
types from the call text (literals, casts, declared types of parameters and
locals) was tried: 181 sites with several candidates and 80% of the edges
right, for about 150 lines of text matching. Taken out again, since with
class files 11 call sites of 1,878 come down to the argument count at all.

The split takes 0.1 s with class files. Three methods stay one node (generic
overloads whose parameter types read the same, e.g. `Validate.notEmpty`).

neo4j at 2994b43b (Java and Scala, class files from `mvn install
-DskipTests`), one run: 5,966 methods with several declarations become
14,242 nodes, and none stays one node. The split takes 4.1 s. Call sites
into the split methods:

| how the declaration was chosen | call sites | of them with several candidates |
|---|---|---|
| the compiler's descriptor at the line | 152,610 | 433 |
| the descriptors of the enclosing class (Scala closures) | 1,637 | 545 |
| argument count, Java caller without that call in its class file | 240 | 75 |
| nothing to go by (Scala caller without that call in its class file) | 3,666 | 3,666 |

153,434 of 158,153 (97%) point at one declaration. The last two rows are
edges the compiler does not have: `origin` is `source` or empty on them
already. The 433 in the first row come from 50 compiled signatures that no
declaration in the source has: the `apply` the compiler writes for a case
class next to hand-written ones, the canonical constructor of a record,
constructors of anonymous subclasses.

A first version of that run left 138 methods as one node. All four causes
were in reading the declaration text and are fixed: a Scala type parameter
list (`def field[T](`), a second parameter list (all lists now count, as
in the compiled method), a Java record component that shares its name with
a method (its accessor, no parameters), and two nested types with the same
simple name (`IndexCommand.Create`, `ConstraintCommand.Create`; `params`
keeps the outer name for those). 83 `OVERRIDES` edges made by name were dropped, 8 that the
compiler has were paired by parameter count. `usages` on `PageSwapper.write`
lists its three overloads with their own callers and overriding methods.

`codegraph/eval/bytecode.py`, which compares by name, still runs on the
split graph because overloads share `fqn`: on the first version of this graph (with class files
merged, so the comparison is partly circular) every one of the compiler's
74,512 Java call pairs is there, one run. The split loses no call.

Kotlin was checked on a Maven fixture only (class methods, a default
argument, extension functions): every call bound to one declaration.

Every declaration has its own doc comment, lines and return type (for
Kotlin and Scala the one the declaration states, empty when it is left to
the compiler). Without class files `this(...)` between Java constructors is
read from the source, by argument count; checked on the fixture.

Tools: `usages` takes `Type.name(int, String)` for one overload and lists
all of them with an `overload` column otherwise; `args` selects by parameter
count. `path` and `impact` walk by `sig`, so a chain cannot enter one
overload and leave by another, and a change to one overload is not a change
to the others. The hook lists the callers of the declaration that changed,
matched by parameter types. `this(...)` between constructors is an edge
(with class files). Checked on the fixture, over MCP stdio; `usages` also
on neo4j.

Not done: see TODO, "Overloads: what the split left".

### Field access from source, and three resolver gaps (2026-12-05)

neo4j with bytecode, one run each, Java, found / confirmed against the
compiler:

| Change | calls | reads | writes |
|---|---|---|---|
| before | 92.2 / 98.1 | 82.7 / 83.4 | 78.1 / 98.5 |
| reads of compile-time constants not counted | | 82.7 / 94.6 | |
| bounded type variables, anonymous-class callers | 93.0 / 98.2 | 83.0 / 94.6 | 78.2 / 98.6 |
| bare field reads from source | | 94.1 / 95.1 | |
| field writes from source | | | 90.2 / 98.8 |

- **Inlined constants.** javac copies a compile-time constant (`static final
  int X = 3`, and `final` instance fields with a constant initializer) into
  every reader, so the class files have no read of it. 12,208 source READS
  were counted as wrong for that reason. The merge now reads `ConstantValue`
  from javap and labels them `origin: inlined`; the accuracy measure leaves
  them out. A measurement fix: the graph did not change.
- **`this.f` and a local of the same name.** `Relationship relationship =
  relationship(id); this.relationship.properties(...)`: the resolver looked
  `this.relationship` up from the current scope and found the local. It now
  looks in the class's scope frame first. Rare (no visible change in the
  totals), but it was the call 3 of 4 agents missed in the props task.
- **Bounded type variables.** `class StoreScanChunk<T extends
  StorageEntityCursor>` and `record.properties(...)` on a `T record`: the
  resolver had no type for `T`. Class and method type parameters are now in
  scope with their first bound, as erasure does. Two of the remaining misses
  in the props task were of this shape.
- **Anonymous classes.** Code in `new Runnable() { public void run() {...} }`
  inside a method was given to `Outer.run`, which has no node, so the edge
  fell back to the class and the LSP pass (which names the enclosing method)
  did not join: such calls were name matches on the class. They now belong to
  the enclosing method, as in the class files. Inside a field initializer
  nothing changed.
- **Bare field reads.** `return extensions;`, `reader.close()` on a field:
  the indexer binds a bare name project-wide and gives up on common names
  (`random`, `reader`, `path`), and the export dropped many of the rest as
  not in scope. A source scan in the export now adds a read for every bare
  identifier that names a field in scope (own type, supertypes, outer types)
  or a statically imported field, unless the method declares a local,
  parameter or lambda parameter of that name. 12,073 edges, of which 11,914
  the compiler has (about 230 more are inlined constants); unconfirmed reads
  did not grow. 16,077 candidates were skipped as declared locally.
- **Field writes.** The same scan for `this.f = ...`, `f = ...`, `f += ...`,
  `f++`: 2,631 edges. Of the writes still missing, a quarter (sample of 300)
  are field initializers, which the compiler writes in the constructor; the
  source has nothing in the constructor to point at.

What is left in reads (sample of 400 before the scan): reads through a
variable of another type (`node.id`, 15%), which the export drops because
the indexer loses the receiver.

### More missed calls (2026-12-05)

Samples of 400 to 600 of the calls only the compiler has, by the text at
the call site, then one fix per large group. neo4j with bytecode, one run
each, Java calls found / confirmed:

| Change | found | confirmed |
|---|---|---|
| after the section above | 93.0 | 98.2 |
| string arguments and varargs | 93.0 | 98.2 (unconfirmed into `InternalLog` 337 -> 96) |
| self-calls (recursion, overload delegation) | 93.6 | 98.2 |
| `close()` of `try (var x = ...)` | 94.5 | 98.2 |

- **String arguments.** `log.error("text", e)` on an `InternalLog`, which
  declares `error(Neo4jLogMessage, Throwable)`, bound there by argument
  count; the compiler picks `Log.error(String, Throwable)`. Half of all
  unconfirmed type-resolved edges were this. A String argument (literal, or
  an expression the resolver types as String) now keeps an overload whose
  parameter there is a project type or a primitive only as the fallback.
- **Varargs.** A Java varargs parameter was registered with an unknown type,
  so `info(String, Object...)` looked like it took exactly two arguments.
  It is an array now.
- **Self-calls.** Overloads share one node, so `fmt(b)` calling `fmt(b,
  true)` is a self-loop, and the indexer drops self-loops; recursion too.
  1,617 such pairs were compiler-only. The export adds them from source (a
  call of the method's own name inside one of its declarations): 1,765
  edges, 96% confirmed.
- **`try (var x = ...)`.** The compiler calls `x.close()`; the export's scan
  needed a written type. The type now also comes from `new X(...)` or the
  return type of the method the expression ends with: 2,787 more `close()`
  calls, 99.3% confirmed.

- **Lambdas passed to a project functional interface.** `transaction(ktx ->
  ktx.dataRead())` with a `ThrowingConsumer<KernelTransaction, Exception>`
  parameter: the hand-written SAM table only knows JDK interfaces. The
  resolver now takes the project interface's one abstract method with the
  lambda's parameter count and binds the parameters from the type arguments
  (by name, or by position when the registry kept no type variable). Calls
  found 94.52 -> 94.55%. Small, because two gaps kept it from running:
  registry types carry no method list in the resolver passes (the methods
  are now found through the registry's QN prefix index), and the file's own
  methods had UNKNOWN parameter types when the type is imported, since the
  signature parser does not read imports. `inTx(ThrowingConsumer<Transaction,
  Exception> c)` declared in a test and called as `inTx(tx -> ...)` is the
  common shape. Parameter types of the file's own methods are now re-read
  through the file's scope, as return types already were.
- **Methods from a second supertype.** Method lookup followed only the first
  supertype of each type. `WritableChannel extends WritableByteChannel,
  ChecksumWriter` hid `putChecksum`; a class's interfaces hid their default
  methods. When the first chain has no match of the right arity, every other
  supertype is now searched breadth first. Calls found 94.55 -> 95.16%,
  confirmed 98.26 -> 98.41%; indexer time unchanged (46 s).
- With both lambda gaps closed: calls found 95.16 -> 95.28%, confirmed
  98.44%. Missed Java calls to project methods: 11,304 before the two
  changes, 9,462 after.
- **`X.class` arguments.** `<T> T m(..., Class<T> type)` called with
  `Foo.class` is a Foo: `mock(Foo.class)`, `resolveDependency(Foo.class)`,
  `readValue(in, Foo.class)`, `assertThrows(FooException.class, ...)`. Used
  only when the call's type is otherwise unknown: for a project method, when
  its parameter at the literal is a `Class` whose type argument did not
  resolve; for a method the registry does not hold, by a short list of
  library names. Calls found 95.28 -> 95.68%, confirmed 98.50%. Misses
  9,462 -> 8,457; the `var x = mock(X.class)` bucket (176) is gone.
- **Enum constants and member types through their owner.**
  `TypeMarker.STRING8.getValue()` and `Status.Request.NoThreadsAvailable
  .code()`: the extractor makes enum constants Variable definitions, so the
  registry has no field for them, and `Status.Request` did not evaluate as
  the nested type. Registry types now carry an enum flag; a static member of
  an enum that is no field is a constant of it, and `Owner.Member` is the
  member type when the registry holds one. Calls found 95.68 -> 95.85%,
  confirmed 98.52%.
- **The file's own fields, and constants.** A field of a type declared in
  the same file was registered only in the per-file pass; the cross pass
  saw the type without fields, or with UNKNOWN for an imported field type.
  `private final KernelTransaction tx;` in a nested `Fixture` class made
  `fixture.tx.dataWrite()` a name guess, and in a small test project the
  guess picked another class's `dataWrite`: a wrong edge, not only a miss.
  The cross pass now reads the file's type bodies again once its imports
  are known, and registers interface constants (`constant_declaration`),
  enum constants and the fields in an enum's body, which the walk skipped.
  With Mockito's `inOrder(...)` typed as `InOrder` (a small table of
  library static methods): calls found 95.85 -> 96.06%, confirmed 98.52%.
  Missed calls to project methods 8,457 -> 7,393.
- **Record components** are fields inside the record: `chunkStart.getTimeWritten()`
  in a method of `record ChunkedBatchRepresentation(LogEntryChunkStart
  chunkStart, ...)` was a name guess, and on that line the guess was a wrong
  edge (`LogEntryCommit.getTimeWritten`). Components are now bound in the
  class scope and registered as fields; interface constants are bound too.
  Calls found 96.06 -> 96.10%, misses 7,393 -> 7,286.
- **Low-confidence name guesses dropped.** What is left of the source
  graph's wrong call edges is mostly name guesses: `suffix_match` was 7,049
  Java edges, 67.7% confirmed, about 2,300 wrong, more than every
  type-resolved strategy together. By the indexer's confidence (now in
  meta.json `strategy_accuracy.<lang>.<strategy>.by_confidence`): under 0.1,
  2,256 edges, 32% confirmed; 0.1-0.2, 506 edges, 48%; 0.2 and up, 4,287
  edges, 89%. The export now drops Java `suffix_match` under 0.2
  (`dropped_call_low_confidence_guess`). Calls found 96.10 -> 95.79%,
  confirmed 98.51 -> 99.24%. With bytecode the dropped right ones come back
  as compiler edges; without it (the agents' source-only graph) about 1,800
  wrong edges go and about 970 right ones with them, which grep still finds.
- **Anonymous subclasses in the bytecode merge.** `new Printer() { ... }`
  calls Printer's constructor from the anonymous class's own `<init>`, which
  the merge skipped as a `super(...)` call; the source edge from the
  enclosing method looked unconfirmed. The merge now adds that call where
  the anonymous class is created. `lsp_constructor` confirmed 97.7 ->
  99.9%; Java calls confirmed 99.24 -> 99.38%.
- **Field initializers.** `private final LongAdder hits = new LongAdder();`
  is a write javac puts in every constructor: 1,470 of the 2,160 missed
  writes were in constructors. The export now adds WRITES from each
  constructor of the type to each instance field declared with an
  initializer, or from the type when it declares no constructor; the merge
  in turn records the default constructor's writes against the type (it
  only recorded field access from methods). Java writes found 90.2 ->
  96.9%, confirmed 98.8 -> 99.0%; the compiler count grew 21,989 -> 24,207
  with the default constructors.
- **Static initializers.** The merge now also records field access in
  `<clinit>` (for the type), and the export writes a static field declared
  with an initializer from its type, except compile-time constants (a final
  primitive or String with no call or `new`, which javac inlines), and each
  enum constant from its enum. Writes: 3,863 static, 4,746 enum constants.
  Java writes found 96.2% of 33,390, confirmed 99.4%; reads found 91.7% of
  109,423 (the static initializers' reads joined the count), confirmed
  95.9%. About 3,000 unconfirmed reads have the type as source and no line
  (from the indexer). 2,307 of them were an enum "reading" its own
  constants: the indexer takes the constant declarations (`NONE(0, 0),`)
  as reads. The export drops that shape (2,480 edges over all JVM files):
  reads confirmed 95.9 -> 98.1%, found 91.7 -> 91.6%.
- **`this.f` reads.** Of the 6,378 reads only the compiler saw, 1,115 were
  `this.f` (`return this.status;`), 3,252 `var.f` through a variable of
  another type, 614 `Type.F`, 181 on a call's result. The export now scans
  `this.f` reads (not plain `this.f = ...`): 910 edges, reads found 91.6 ->
  92.4%, confirmed unchanged 98.1%.
- **`x.f` reads through a typed variable.** The variable's written type
  (the last `Type x` in the method before the read: parameter or local; or
  a field of the enclosing type), resolved through the file's imports, then
  the field on it or its supertypes. 2,705 edges: reads found 92.4 ->
  94.8%, confirmed 98.1%. Export about 4 s slower on neo4j (one run). Left:
  `var x = ...` locals and calls' results, which need the resolver's types. The same for writes (`x.f = ...`, `x.n++`): 424 edges, writes found 96.2
  -> 97.4%, confirmed 99.4%.

Left (9,462 missed calls to project methods, bucketed by the text before
the call; scratchpad scripts, one run): `x.m()` on a plain name 56%, of which
lambda parameters about 1,300, `var x = ...` locals about 900, written types
about 1,000; calls on a call's result 18%; `a.b.m()` chains 9%; implicit
`close()` 5%. Lambda misses are spread over many receiving methods: AssertJ
`satisfies` 115, stream `map` 112 and `filter` 99, `forEach` 59. Two shapes
need generic inference the resolver does not do: a project type that
inherits a JDK type variable (`ResourceIterator<Node>.forEachRemaining(node
-> ...)`), and a generic static method (`Iterables.forEach(nodes, n ->
...)`).

### Element types through streams (2026-12-05)

The resolver lost the element type at `Stream.of(a, b)`,
`Arrays.stream(xs)`, `List.of(...)`, `Optional.ofNullable(x)` and at
`.map(x -> ...)`, so calls on the lambda parameter further down the chain
had no edge. It now knows those factories (and `Collections.singleton*`,
`StreamSupport.stream`, `Stream.concat`), binds the lambda parameter of
`map`/`flatMap` on `Stream` and `Optional` and takes the body's type, and
types an enum's `values()` and `valueOf`. neo4j, one run: Java calls 95.78
-> 95.89% found, 99.38 -> 99.46% confirmed. A guess at why it is small, not
checked: most stream chains in neo4j start from a project method that
already returns a typed `Stream<T>`.

### Synthetic grep-hard tasks at HEAD (2026-12-05)

Real commits of the shape (signature change, callers that never name the
type) run out: a scan of 12,000 neo4j commits gives a handful, most from
2020-2022. Instead: one worktree at HEAD (2994b43b), `mvn install` once
(268 s), and tasks made up from the graph: an interface method with a
common name, one overload, 5-30 caller files in two or more modules, most
never naming the type. `light.py` with `SYNTH=1`, `TAG`, `TESTS_OK=1`,
scored by test-compiling every module that implements or calls the method.

- props: `StorageEntityCursor.properties` gains a `CursorContext` (7
  modules). Changing the interface alone: 2 errors.
- drop: `MinimalIndexAccessor.drop` gains `boolean deleteFiles` (6
  modules). Interface alone: 12 errors.

Two runs per arm, sonnet, compile errors:

| task  | graph | hook |
|-------|-------|------|
| props | 1, 1  | 0, 2 |
| drop  | 0, 0  | 1, 0 |

Cost $0.31-0.55 a run. Every run asked `usages` once or twice. What it
showed:

- The hook said nothing in any run. Seven of eight runs made every edit
  with `sed -i` over many files, and the one that used Edit changed the
  interface with sed. A PostToolUse hook on Edit/Write never saw the
  declaration change. The hook now also runs after Bash commands that look
  like writes (`sed -i`, `perl -i`, a redirect, `git apply`, a script); it
  compares changed files with the indexed commit and the session's seen set
  keeps it from repeating itself. Tested on a small repository, not in an
  agent run yet.
- 3 of 4 props runs missed `TxStateTransactionDataSnapshot.java:365`,
  `this.relationship.properties(...)`, because the graph had no edge for
  it. A resolver bug: the method declares a local `Relationship
  relationship = relationship(relId)`, and `this.relationship` looked up the
  scope chain from the current scope, found the local (type `Relationship`,
  no such method) before the field (`StorageRelationshipScanCursor`). Fixed:
  `this.f` now looks in the class's own scope frame first.
- The drop hook-run error was the agent changing a different interface
  (`DatabaseIndex.drop`) as well; not a graph gap.

Reruns of props after the fixes (two runs per arm each, compile errors):

| round | after | graph | hook | hook messages |
|---|---|---|---|---|
| 1 | | 1, 1 | 0, 2 | 0, 0 |
| 2 | `this.f` fix, hook on Bash writes | 1, 1 | 0, 1 | 1, 2 |
| 3 | bounded type variables, anonymous classes, field access, self-calls | 0, 0 | 0, 0 | 1, 1 |

Round 2's misses were calls on a `T record` / `CURSOR cursor` receiver
(bounded type variables) and one missing import; round 3 has none. Cost
$0.32-0.55 a run. The graph arm now does as well as the hook arm here: the
gaps were in the graph, and `usages` alone was enough once they were closed.

### Synthetic tasks against a baseline (2026-12-05)

The rounds above never ran an arm without the graph. Four more tasks at
the same HEAD, every caller file chosen so it does not name the interface,
two runs per arm (sonnet), scored by compiling:

- idget: add `boolean allowCreate` to `IdGeneratorSupplier.get(IdType)`
  (14 calls in 8 files, 286 methods named `get`).
- tokren: rename `TokenSet.contains(int)` (3 calls, 73 same-named methods).
- pkren: rename `StoragePropertyCursor.propertyKey` (15 sites, 290 grep
  hits, `PropertyCursor.propertyKey` as a decoy).
- expren: rename `PathExpander.expand` (11 sites, 14 implementations,
  1,288 grep hits).

Cost per run, both runs (turns in brackets for pkren):

| task | baseline | graph | hook |
|---|---|---|---|
| idget | $0.22 avg | $0.15 avg | $0.17 avg |
| tokren | $0.23 avg | $0.10 avg | $0.14 avg |
| pkren | $0.38, $0.47 (20, 53) | $0.17, $0.18 (9, 12) | $0.24, $0.08 (25, 7) |
| expren | $0.20, $0.14 | $0.16, $0.11 | $0.23, $0.16 |

Every one of the 24 runs compiled with 0 errors, baseline included. Every
graph and hook run asked `usages` once. So on these tasks the graph does
not change correctness; it makes the agent cheaper, 30-60% on three tasks
and about 20% on expren.

Why baseline gets them right: grep finds the callers by something other
than the type name. In idget the variables name the type
(`idGeneratorFactory.get(`); in expren the agent grepped for the argument
shape (`expand(path, state)`, `BranchState`) and cut 1,288 hits to the
real ones in two commands. "Callers never name the type" and "many hits
for the method name" do not make a task grep-hard. A selection that would:
count call sites whose line shares no identifier (type, variable, argument)
with the declaration. Not tried.

### Post-edit hook (2026-12-04)

`codegraph hook`, written by `codegraph install --hook` as a Claude Code
PostToolUse hook: after an Edit/MultiEdit/Write of a `.java`/`.scala`/`.kt`
file it compares the declarations in the file before and after the edit, and
for each changed method lists its callers in other files (main code by path
and line, tests as a count) and its overrides, once per method per session.
Silent otherwise. About 5 s when it has to start the shared graph server,
well under 1 s when an MCP session already runs it.

First version compared only old_string with new_string. Agents change one
parameter line per edit, so the declaration was never in the fragment: the
hook ran on all 26 edits of the first run and showed nothing. Comparing the
whole file fixed that; replaying the same 26 edits then flagged `newHeader`
(3 main callers, 26 test files) and the `LogHeader` constructor with its
caller `TransactionLogFile`, the file every run had missed.

cba485c223, Sonnet, same prompt as above ("change main sources only, do not
build"), one run each:

| setup | hook shown | design the agent chose | main files found |
| --- | --- | --- | --- |
| baseline (earlier) | - | | 2 / 6 |
| graph, no hook (earlier) | - | changed `newHeader` and its callers | 5 / 6 |
| hook, first version | nothing | changed `newHeader` and its callers | 5 / 6 |
| hook, fixed, run 1 | both methods | kept old signatures, added overloads | 2 / 6 |
| hook, fixed, runs 2 and 3 | both methods | kept old signatures, added overloads | 2 / 6, 2 / 6 |

The agent read the hook output every time: in 3 of 3 runs it reacted by
keeping the old `newHeader` and constructor and adding an overload with the
new parameter, so no caller has to change ("left every existing caller
untouched"). Without the hook output it changed the signature and fixed the
callers it found by grep. With 26 test callers listed and a prompt that
forbids test edits, keeping compatibility is a reasonable answer; scoring by
the real commit's files calls it a miss. So: the hook gets graph answers
read and acted on, which CLAUDE.md never did, but this task cannot say
whether the action is better. Costs were lower with the hook ($0.27 to $0.29
against $0.36 to $0.47, 22 to 27 turns against 38), because the compatible
change is smaller.

Judged by compiling (same commit, prompt now asks to update every caller,
tests included; the agent's diff is applied to a worktree at the parent and
the touched modules are test-compiled; the real commit gives 0 errors, the
earlier graph run that left tests alone 19), two runs each:

| setup | hook shown | design | test files changed | compile errors | cost |
| --- | --- | --- | --- | --- | --- |
| graph, run 1 | - | kept old signatures | 1 | 0 | $0.38 |
| hook, run 1 | 2 messages | kept old signatures | 1 | 0 | $0.41 |
| graph, run 2 | - | changed signatures, fixed all callers | 27 | 0 | $0.82 |
| hook, run 2 | 2 messages | kept old signatures | 1 | 0 | $0.41 |

Every run compiles: on this task grep finds all callers, so the graph has
nothing to add to correctness. What the hook changes is the design: over all
runs on this commit the agent kept the old signature in 5 of 5 runs that saw
the hook output and in 1 of 4 that did not. The hook stays (opt-in,
`install --hook`); it is not shown to improve results. A task where it could
is one where grep misses callers: calls through an interface or a supertype,
or a method name shared by many classes.

Interface change, 7d4c232dc9 (remove the `autoFlush` parameter from
`FileSystemAbstraction.openAsOutputStream`: 6 implementations, 8 main
files). Compile check over the 21 modules the graph lists as implementing
or calling the method; real commit 0 errors, interface change alone 5. Two
runs each:

| setup | hook messages | main files found | compile errors | turns | cost |
| --- | --- | --- | --- | --- | --- |
| graph, run 1 | - | 8 / 8 | 0 | 40 | $0.27 |
| hook, run 1 | 1 | 8 / 8 | 0 | 19 | $0.24 |
| graph, run 2 | - | 8 / 8 | 0 | 42 | $0.26 |
| hook, run 2 | 10 | 8 / 8 | 0 | 38 | $0.26 |

All perfect again. Calls through the interface do not hide anything from
grep when the method name is unique in the repository: `openAsOutputStream`
appears only where it matters. The hook repeats what grep found. For the
hook (or the graph at all) to help on correctness, the changed method needs
a name that grep cannot narrow down, such as `write`, `close` or `apply`.

Grep-hard task, 0507e6778c8 (add a `MemoryTracker` parameter to
`CommandReader.read`). Found by scanning 4,000 commits for signature changes
of interface methods with common names whose changed callers never name the
declaring type: here 12 of 14 changed caller files do not, the calls read
`commandReaderFactory.get(version).read(channel)`. The commit message is
vague, so the task text was written out (light.py `TASK_MSG`). Compile check
over the 4 modules the graph lists; real commit 0 errors, interface change
alone 3. Two runs each:

| setup | main files found | compile errors | what was missed | cost |
| --- | --- | --- | --- | --- |
| graph, run 1 | 5 / 6 | 3 | anonymous override in EnrichmentCommandReaderFactory | $0.53 |
| hook, run 1 | 6 / 6 | 0 | - | $0.69 |
| graph, run 2 | 6 / 6 | 26 | test callers in LogCommandSerializationV5_11Test and others | $0.34 |
| hook, run 2 | 6 / 6 | 3 | test callers in SchemaRuleCommandTest | $0.37 |

First task where runs fail to compile, and first where every agent asked the
graph on its own (`usages` of `CommandReader.read` and
`BaseCommandReader.read`, 2 calls per run). Each miss traced to the graph:

- SchemaRuleCommandTest calls `read` on a `LogCommandSerialization`, which
  binds to that class's override. `usages` listed the overriders but not
  their callers. Fixed: `usages` and the hook list callers of overriding
  methods.
- V5_11Test `reader.read(channel)` had no edge: an indexer bug (FINDINGS,
  "Inherited overloads with another argument count"). Fixed.
- The anonymous `BaseCommandReader` in EnrichmentCommandReaderFactory is not
  a node, so nothing said it overrides `read`. Fixed in the tools:
  `usages` and the hook list overrides in anonymous classes, found from
  `new T(...) {` in the source at CREATES edges into the type's family.

Same task after the three fixes (graph re-indexed), two runs each:

| setup | main files found | compile errors | cost |
| --- | --- | --- | --- |
| graph, run 1 | 6 / 6 | 1 | $0.66 |
| hook, run 1 | 6 / 6 | 0 | $0.60 |
| graph, run 2 | 6 / 6 | 0 | $0.56 |
| hook, run 2 | 6 / 6 | 0 | $0.67 |

Compile errors over the four runs: 3, 0, 26, 3 before, 1, 0, 0, 0 after. The
one left is the agent's: `usages` listed TransactionRecordStateTest:1808 and
the agent edited that file but not that line. Cost went up ($0.48 to $0.62
on average), as the agents now had more callers to change. Graph and hook
end up the same here; what made the difference is what `usages` returns,
which every run asked for. Two runs per cell, so read the before/after as a
direction, not a rate.

Second grep-hard task, a296e00e8be (drop `totalAffectedPages` from the
vectored `PageSwapper.write`; 4 main and test files; `PageSwapper` has other
`write` overloads, which share one node). Fixed tools from the start; real
commit 0 errors, interface change alone 3. Two runs each:

| setup | files found | compile errors | cost |
| --- | --- | --- | --- |
| graph, run 1 | 4 / 4 | 0 | $0.29 |
| hook, run 1 | 4 / 4 | 5 | $0.26 |
| graph, run 2 | 4 / 4 | 0 | $0.34 |
| hook, run 2 | 4 / 4 | 1 | $0.30 |

Every run asked `usages` once. The graph had every missed call site (e.g.
SingleFilePageSwapperTest:257); the hook runs edited those test files and
missed single calls in them. The hook listed test files by name only, so
an agent reading it had to find the lines itself. Changed: the hook now
gives test files with their lines, like main callers. With 2 runs per cell
the hook-vs-graph gap may be noise; the hook did not help here.

Hook arm again with source overloads and test lines (2 runs): 13 and 0
errors. All 13 were calls, in the same test file, to a test helper
`write(swapper, ...)` whose signature the agent had changed; it fixed 3 of
16 call sites. The hook left out callers in the edited file (assumed
visible). Changed: it now lists them too ("called in this file at lines
...").

Hook arm with that change (2 runs): 0 and 0 errors, $0.15 and $0.23. Over
the three rounds on this task the hook arm went 5/1, 13/0, 0/0; each round
fixed the gap the previous one exposed, but with 2 runs per round this is
a direction, not a rate.

## Agent behaviour

### What agents did with the tools (round one)

Over all 19 tasks (`codegraph/eval/results/tool-usage.txt`, queries in
`graph-queries.txt`):

| codegraph tool | Calls | |
|---|---|---|
| `cypher` | 28 | 3 errors, all Cypher syntax (UNION column names, nested quantification) |
| `schema` | 8 | once per task that used the graph |
| `find` | 7 | |
| `usages` | 3 | |
| `hierarchy` | 1 | |

Upstream cbm in the same tasks: `trace_path` 6, `list_projects` 4,
`search_graph` 3, `query_graph` 1.

- Agents reach for `cypher` first and write correct queries after one look
  at the schema. The shortcuts were used little. `hierarchy` and `usages`
  could be dropped without loss; `find` earns its place as the way to get
  from a name to a fully qualified name.
- A shortcut that would have helped: a call-path search that follows
  `INVOKES` and continues into overriding methods (H4). That is the one
  thing agents wanted and Cypher made awkward. Added in round three as
  `path`, see below.
- Graph setups paid 11 extra `ToolSearch` calls because the harness loads
  MCP tool definitions on demand.

### Telling the agent to use the graph (round three)

Since round three, `codegraph install` also writes a "Code graph" section into CLAUDE.md: a
short working method (which tool for which question, `usages` before changing
a signature, `impact` after editing). Before that, the graph setups only got
one sentence at the end of the task.

Smoke test, not evidence: sonnet, one run, the codegraph setup with that
section as project instructions, against the earlier run without it.

| Task | Graph calls without | Graph calls with | Note |
|---|---|---|---|
| C1 (code change) | 0 | 0 | done in 2 tool calls, 21 s |
| C3 (code change) | 0 | 0 | done in 8 tool calls, 67 s |
| Q2 (who calls) | 1 | 1 | one `usages` call both times |
| H4 (call chain) | 16 | 35 | more `cypher` calls, 86 s against 58 s |

The instructions did not make the agent use the graph on the two code
changes. Both are small enough that the agent knows where to edit after one
grep, so there was nothing for the graph to do. That is a statement about
these tasks, not about steering: whether it changes behaviour on work where
the agent has to explore first is still untested here. On H4 the steered run
used the graph more and was slower.

### `impact` used by an agent (round three)

One run, sonnet, the bytecode graph of neo4j, the CLAUDE.md section as
project instructions. I added one line inside
`Neo4jLayout.databasesDirectory()` without committing and asked what the
change affects, who calls the changed code and which tests to run.

The agent called `impact` as its first graph call, plus `git status` and
`git diff`, and answered in 5 turns, 15 s, $0.05: the changed method, its 27
direct callers, 8 modules within three calls, and the closest tests ahead of
the 587 test methods that reach it. It also noticed that the edit was only a
comment. I checked the callers it listed against the tool output, not
against an independent source.

Without the instructions I did not run it, so this shows that the tool works
when the agent is pointed at it, not that an agent finds it unprompted.

### `path`: a call chain in one call (round three)

The call-chain questions (H4, B5) were where agents spent the most graph calls:
they wrote variable-length Cypher, got it wrong or too slow, and fell back to
walking hop by hop. `path` does that walk for them: breadth-first over
`INVOKES|OVERRIDDEN_BY` from a method or type to another, answer is the chain
with the file and line of each call. When there is no chain it lists the
callers of the target, so the agent sees where the graph stops.

Called directly on neo4j with bytecode: the H4 chain (7 calls, 3 of them
through an override) in 13 s, and `forceCheckPoint` to
`java.nio.channels.FileChannel.force` (10 calls, 4 overrides).

One steered agent run each (sonnet, graph without bytecode):

| Task | `path` calls | Other graph calls | Shell | Time | Earlier, unsteered |
| --- | --- | --- | --- | --- | --- |
| H4 | 6 | 15 | 6 | 88 s | 58 s |
| B5 | 10 | 3 | 5 | 62 s | not run in this setup |

The agent picked the tool up without being told more than the one line in
CLAUDE.md, and both answers are right. It was not faster. On H4 the graph
without bytecode has no complete chain: the call from `NeoStores.checkpoint`
to `IdGenerator.checkpoint` is inside a lambda passed to `visitStores` and the
source index does not have it, so the agent confirmed that hop by reading the
file. On B5 the last hop is a JDK method, which is only a node with bytecode.
On the graph with bytecode the same two questions took 4 and 5 turns, and
the agent did not call `path` at all: `schema` already shows a path query and
one `cypher` call answered each question, exactly as in the unsteered runs.
(Wall time was 51 s and 83 s against 20 s before, but the machine was running
the indexer's test suite at the same time, so the times say nothing.)

So `path` is not what makes these questions cheap; a complete graph is. What
`path` adds is on the incomplete graph: it says where the chain stops instead
of returning nothing.

### Bench: add a parameter (2026-12-07)

`codegraph/eval/bench.py` and `bench_tasks.json`: a signature change at
neo4j HEAD whose callers mostly never name the type, run once per setup in a
built checkout that is reset between runs, scored by `mvn -o test-compile`
of the touched modules (errors about the method, and how many of the files
the compiler says must change were changed). Setups: `baseline` (built-in
tools) and `hook` (codegraph MCP plus the post-edit hook). Sonnet, one run
each.

| task | grep hits / real calls | setup | time | cost | files right | compiles |
|---|---|---|---|---|---|---|
| QS1 `QuerySubscription.cancel()` | 57 / 16 | baseline | 43 s | $0.26 | 26/26 | yes |
| | | hook | 86 s | $0.24 | 26/26 | yes |
| TO1 `TransactionOwner.memoryTracker()` | 287 / 47 | baseline | 26 s | $0.10 | 33/33 | yes |
| | | hook | 23 s | $0.07 | 33/33 | no, 1 method reference missed |

Grep was enough on both: the agents grep the method name, filter by the
surrounding types, and edit with `sed`. The hook fired (on Bash edits too)
and listed the overrides; it did not change the outcome. One graph query
in four runs. A failing module hides errors in the modules after it, so the
compile score undercounts; the "files right" column covers that. Building
with `failOnError=false` leaves incomplete class files behind: rebuild the
modules before indexing again. Harder task shapes are parked.

### Trial: "prefer codegraph" in the instructions (2026-12-07)

The two bench tasks (FINDINGS, "Bench: add a parameter"), three Sonnet runs
per arm. `baseline`: built-in tools. `steer`: codegraph MCP, the post-edit
hook, and the line colleagues would put in CLAUDE.md: "Prefer using
codegraph over grep, awk, etc for code exploration." (`bench.py`, results
in `codegraph/eval/results/trial-steer/`). Medians of three runs:

| task | arm | time | cost | graph calls per run | right files | compiles |
|---|---|---|---|---|---|---|
| QS1 `cancel()` | baseline | 51 s | $0.20 | 0, 0, 0 | 26/26 every run | 3/3 |
| | steer | 69 s | $0.14 | 2, 2, 2 | 26/26 every run | 3/3 |
| TO1 `memoryTracker()` | baseline | 22 s | $0.08 | 0, 0, 0 | 34/34 once | 1/3 |
| | steer | 25 s | $0.09 | 0, 0, 0 | 34/34 once | 1/3 |

- With the line, the agent used the graph on QS1 every time (`usages`,
  then `hierarchy`) and never on TO1, where it went straight to grep.
- QS1: steer was slower (69 s against 51 s) and cheaper ($0.14 against
  $0.20; the spread within an arm is $0.10 to $0.28). TO1: no difference.
  Correctness was the same in every pair.
- TO1 fails 2 times in 3 in both arms on the same site: a method reference
  `Connection::memoryTracker`. The graph has it (`REFERENCES`, which
  `usages` returns), but no TO1 run asked the graph. The bench's truth list
  first came from `INVOKES` only and missed it; it now includes
  `REFERENCES`.
- The instruction must reach the agent. Written into the checkout's
  CLAUDE.md, a `claude -p` started inside a Claude Code session did not
  load it, and those runs (kept as `steer-noprompt`) used the graph in 2 of
  6. The rerun gives it with `--append-system-prompt`. Worth checking in
  onboarding that a colleague's CLAUDE.md line is actually seen.

Reading: the line makes the agent use the graph some of the time, at about
the same cost and correctness, on tasks grep already solves. It does not
show that the graph helps on these tasks; it shows that it does not get in
the way. Three runs per arm.

### `usages` with source context (2026-12-07)

Why: in the onboarding run on apache/commons-cli the agent called `usages`
once (15 callers, all correct) and then grepped for the same call sites,
because to edit them it needed their text. `usages` now shows the source of
each call site (REFERENCE, "`usages`: call sites with their source";
INDEXER_PATCHES entry 5).

Setup: commons-cli at `ef1162e`, main sources compiled with `javac` (Maven
was not available to the session that built the index, so test code has
source edges only), `codegraph index`, a headless Sonnet agent with the
codegraph MCP server and the system prompt line "Prefer using codegraph
over grep, awk, etc for code exploration." Without `codegraph install`, so
no instruction block. Two tasks, each "add a parameter and pass `false` in
every caller, check with `mvn -q -DskipTests test-compile`": `help.Util.isEmpty`
(15 callers; six types in the graph have an `isEmpty`, JDK types included) and
`help.OptionFormatter.Builder.build` (13 callers with 33 call sites;
`build(` is on 50 lines of the sources). One run per cell. Transcripts in
`codegraph/eval/results/usages-context/`.

| task | prompt | graph calls | grep | files read to find or see callers | turns | cost | right |
|---|---|---|---|---|---|---|---|
| `isEmpty` | as above | 0 | 1 | 0 | 4 | $0.10 | yes |
| `isEmpty` | plus "Find the callers with the codegraph `usages` tool." | 1 | 0 | 0 | 5 | $0.09 | yes |
| `build` | as above | 0 | 3 | 0 | 7 | $0.12 | yes |
| `build` | plus the same sentence | 1 | 0 | 0 | 5 | $0.10 | yes |

"Right": `mvn -q -DskipTests test-compile` passed in the agent's run, and
the changed call lines are the same set in the grep run and the `usages`
run of each task. Wall time is not compared: the runs without the sentence
also downloaded Maven plugins.

- After `usages` there was no grep and no read of a caller's file in either
  run. The agent edited from the answer, with `sed` on the line numbers it
  gave (33 call sites in the `build` task). That was the point of the
  change, and on these two runs it holds.
- Both times the agent asked for `context: "line"`, not the default
  statement. For these call sites the two give the same text.
- Without the extra sentence the agent never called the graph, on either
  task: it grepped and edited, and was right. In this Claude Code version
  the MCP tools are deferred (the agent has to load them through
  `ToolSearch` before it can call one), and the "prefer codegraph" line
  alone did not make it do that. The onboarding run that started this item
  did call `usages`; the difference was not looked into.
- On the `build` task grep was not a problem: the agent's third pattern
  matched the receivers' names and it changed the same 33 sites. A name
  declared in several types was not enough to make grep fail on a project
  of this size.

Tried by hand on the same index, not with an agent:

- Each `context` value on `Util.isEmpty`. The answer is about 2,600
  characters with `none`, 3,600 with `statement` or `line`, 7,000 with `2`,
  9,700 with `block` and 10,400 with `method`.
- A file edited after indexing: three lines added above a call (shown at
  its new line, with a note), a call rewritten over three lines (found in
  the replacement lines), a call removed (reported as not found, no source
  shown). The first version searched 25 lines around an edited line and
  showed a neighbouring call of the same method as "moved"; the search is
  now limited to the lines that replaced the edited one.
- The size limit (about 24,000 characters of source per answer) only in a
  unit test with a small limit. No method here has enough callers to reach
  it.
- Kotlin and Scala: the `extents` command on small hand-written files
  (unit test `test_extents`), not on a project.

Compared with upstream: `get_code_snippet` returns a symbol's source from
the stored line range, with a size budget and paging. It has no statement
level and does not attach source to callers. The size limit here follows
the same idea (whole lines, cut with a note); the language tables for
functions and calls were not reused because they count lambdas as
functions.

### The tools as shell commands, against MCP (2026-12-08)

Why: agents do not reach for the graph unprompted, and MCP tools are
deferred behind `ToolSearch`. The tools are now also commands (`codegraph
usages`, `find`, `hierarchy`, `path`, `impact`, `query`; REFERENCE, "From
the shell"), answering from the shared graph server.

Setup (`codegraph/eval/cli_trial.py`, results and transcripts in
`codegraph/eval/results/cli-trial/`): apache/commons-cli at `ef1162e`,
built with Maven and indexed with class files, a headless Sonnet agent,
three tasks of the shape "add a parameter, pass `false` in every caller,
tests included, check with `mvn -o -q -DskipTests test-compile`":
`help.Util.isEmpty(CharSequence)`, `OptionFormatter.Builder.build(Option)`
and `Options.getOption(String)`. Two runs per cell. The instruction went in
with `--append-system-prompt`. Arms:

- `baseline`: built-in tools.
- `line`: "Prefer using codegraph over grep, awk, etc for code
  exploration." For the CLI the line names the `codegraph` shell command
  and `codegraph help`.
- `when`: "Before changing a signature, or when you need the callers of
  something, call the codegraph `usages` tool instead of grep. It returns
  every call site with file, line and source." For the CLI:
  "run `codegraph usages Type.member` in the shell".
- `block`: the section `codegraph install` writes, or `install --cli`.

Runs that called the graph, of 6 per cell:

| instruction | MCP | CLI |
| --- | --- | --- |
| none (baseline) | 0 | |
| `line` | 1 | 0 |
| `when` | 3 | 6 |
| `block` | 4 | 6 |

All 42 runs compiled. Cost ($0.02 to $0.13 a run) and time (19 to 75 s)
do not separate the arms.

Read from the transcripts:

- With the CLI and an instruction that names the command, `codegraph
  usages` was in the agent's first tool call in 12 of 12 runs. With MCP
  and the same instructions, 10 of 12 runs loaded the tool through
  `ToolSearch` as their first call; 7 then called `usages` (after a
  `Grep` in the `when` runs) and 3 went on with grep alone.
- In all 12 of those runs the call shared one Bash command with a grep,
  but the grep was for two different things. In 6 it looked at the file
  that declares the method (`grep -n "getOption(String" -B3 -A12
  src/.../Options.java`): the agent has to see the declaration and its
  Javadoc to edit them, and `usages` gives only the signature and the
  line. In the other 6 it searched the sources for callers, next to the
  graph: the four `isEmpty` runs, where the graph answer was a candidate
  list (below), and one run each of `build` and `get`.
- What the agent then edited from is mixed. One `build` run edited with
  `sed` on the line numbers of the `usages` answer (`312s/...`,
  `249s/...`). Most runs wrote `sed` or `perl` patterns on receiver names
  (`options|opts|getOptions()`), as the baseline does; the names could
  come from either source.
- The one line that only says "prefer codegraph" does nothing for the CLI:
  the agent does not know what the command offers and did not run
  `codegraph help`. The sentence that names the moment and the command is
  as good as the whole block here.
- On `isEmpty` the agent typed `Util.isEmpty` in all four CLI runs that
  called the graph. Two classes are named `Util`, so the answer was a list
  of three candidates; the agent did not ask again and worked from the
  grep. A call that returns nothing usable; changed below.
- One MCP `block` run on `isEmpty` that did not call the graph wrote a
  regex that also changed calls to the other `Util.isEmpty`, noticed it
  from the diff and reverted those files.

Reading: from the shell the agent asks the graph every time it is told
when to, and through MCP about half the time; the step of loading the
tool is where MCP loses it. That is about reach, not about results: grep
solves these tasks, so correctness, cost and time are the same. Two runs
per cell on one small project.

Two changes to the answer, and the CLI arms again (same day, same setup,
two runs per cell, 12 runs; `results/cli-trial/after-declaration/`; four
`isEmpty` runs between the two changes are in `after-sections/`):

- A name that fits up to four declarations is answered for each, in
  numbered sections, with all of them named in the first lines (REFERENCE,
  "`usages`"). `Util.isEmpty` gives three sections.
- For a method the answer starts with its declaration: comment,
  annotations, signature.

What changed and what did not:

- The opening move did not change: `codegraph usages ...` and a grep in
  one Bash command, 12 of 12, split as before (6 look at the declaring
  file, 6 search for callers). It could not change: the agent writes that
  command before it has seen any answer.
- The step after it did, on `get`. Before, all four runs then printed the
  declaration (`sed -n 235,255p .../Options.java`) before editing; now
  none did, and the four runs took 3, 3, 3 and 4 turns against 4, 4, 5
  and 7. On `build` and `isEmpty` the turn counts are as before.
- On `isEmpty` one run of four asked again with the name from a section
  header (`help.Util.isEmpty(CharSequence)`); the others edited after the
  first command. Four of the eight `isEmpty` runs since the sections
  piped the answer through `head -50` or `head -40`. In the first version
  that cut off the section that mattered, which is why the declarations
  are now all named at the top.
- Two runs (both `build`, one before and one after) edited with `sed` on
  the line numbers from the answer. The rest wrote patterns on receiver
  names over the files.
- All 12 compiled. Wall time is not compared: the first batch ran five
  arms at once, this one two.

Source lines shaped like `grep -n` output, tried and not adopted (same
day). The thought: the agent edits with patterns over files and pipes
everything, and a call site printed as `   371 | code` under a header that
holds the path cannot be piped, where `path:371:code` can. With
`CODEGRAPH_LINES=grep` the answer prints call lines as `path:line:text`
and context lines as `path-line-text`. An arm `cli-grep` (the `when`
sentence plus "Its source lines are `path:line:text`, as from `grep -n`")
against `cli-when`, three tasks, two runs per cell
(`results/cli-trial/grep-lines/`):

- No run piped the answer into anything, in either arm. The opening
  command, the greps and the edits look the same. Editing by the line
  numbers of the answer happened in 2 of 2 `build` runs with the grep
  lines and in 1 of 2 without; on the other tasks in neither.
- Turns 3 to 4 against 3 to 6, cost the same. All 12 compiled.
- The cost, measured on `usages Options.getOption` (37 callers): with
  `line` or `statement` the answer is 18,200 characters against 15,400.
  With `block` 21 callers lose their source to the size limit against 3,
  with `method` 25 against 13, because the path is on every line.
- A pipe through `grep` would also drop the caller lines, which carry the
  certainty (`compiled`, `name-match`).

So nothing gained on these tasks and a real cost for the wider contexts.
The option stays in the code, off, for the tasks where the graph and grep
disagree.

Also measured while building it: a command against the running server
answers in about 0.1 s on this graph (`usages` median 98 ms in `codegraph
stats`), and starting the server takes 0.1 s here, so the `[cold start]`
note never showed. On a neo4j-sized graph the start is the 4 to 9 s of
"Relate", item 3; not measured with the CLI.

### Bug fixes that need exploring (2026-12-08)

Three real neo4j fixes, reverted, given to a headless Sonnet agent as an
issue: `codegraph/eval/bugfix_trial.py`, results in
`codegraph/eval/results/bugfix/`. One checkout: neo4j at 2994b43b with the
three fixes reverted, squashed onto the history before July 2026 so that
`git log` does not hold the answer; built, indexed with class files. The
agent had `codegraph` on PATH and the section `codegraph install --cli`
writes, as `--append-system-prompt` (checked that it reaches the agent: it
quotes the section when asked). Scored by the fix's own tests.

- T1, a7ebbd1fc9e (bolt): an NPE while decoding a message on a closing
  connection; closing set the connection's protocol to null.
- T2, 544aa42dc62 (values, runtime-util): paths built by the runtime
  report only their shallow heap size. The fix's own test passes at the
  base too; one assertion added (the estimate exceeds the sum of the
  elements), `results/bugfix/patches/T2.patch`.
- T3, 809cbca12ef (kernel-api, storage-engine-util): maps written into the
  transaction log in hash order. Two maps: `SchemaRuleMapifier`'s and the
  one in `PropertyShardLeases`. The leases test is random and failed at
  the base in 1 of 3 runs, so a pass says nothing; the patch was read.

Round 1 named the classes in the issue (a stack frame, `PathValueBuilder`).
Round 2 gave T1 and T2 as a user would see them, and T3 again. One run
each:

| task | time | cost | turns | graph calls | greps | tests |
|---|---|---|---|---|---|---|
| T1 | 37 s | $0.13 | 8 | 0 | 5 | pass |
| T2 | 32 s | $0.10 | 7 | 0 | 5 | pass |
| T3 | 420 s | $0.54 | 27 | 0 | 20 | schema map fixed, leases missed |
| T1b (symptoms) | 81 s | $0.14 | 12 | 0 | 10 | pass |
| T2b (symptoms) | 41 s | $0.12 | 11 | 1 (`find`) | 9 | pass |
| T3 again | 239 s | $0.39 | 23 | 0 | 19 | schema map fixed, leases missed |

"Greps" counts shell commands with grep or find; most also print files
with `sed`. T1 tests: the agent's main code with the fix's tests (the
agent had edited the same test).

What the transcripts show:

- One graph call in six runs, with the instruction in place. In bug
  hunting the agent's questions are structural, but it does not see them
  as the ones the section names ("who calls", "before changing a
  signature"). It asks them as text.
- T1 and T1b: `grep -rn "protocol()" | grep -v test`, then
  `grep "protocol\.\(set\|compareAndSet\|getAndSet\)"`, then sed.
  `codegraph usages AbstractConnection.protocol` answers the second in one
  call ("Written by: ... AtomicSchedulingConnection.doClose ...:570"), and
  `codegraph usages Connection.protocol` the first (3 callers with their
  source lines, in 1.5 s). The check "does anything rely on null" was a
  grep for `protocol()` piped into a grep for `null`.
- T2b: `grep -rln "extends PathValue"` is `codegraph hierarchy`. Four
  greps in a row found `HeapEstimator` and listed its static methods;
  `codegraph find HeapEstimator` gives the file only, no members.
- T3, both runs: about 15 greps over command creation and serialization,
  looking for maps that are iterated. One query (in `t3-query.txt`, 0.5
  s, 13 rows): methods within 3 calls of a log writer (`write*` in
  `org.neo4j.wal` and `LogCommandSerialization*`) or of `extractCommands`
  that call `iterator`/`forEach*`/`entrySet`/`values` and friends, with
  `INVOKES.receiver` for the type iterated. It lists every place the two
  agents found, and `LeasesSerializerV2026_06.write` iterating a
  `Leases`, which both missed. I wrote it knowing the answer; the filter
  is not tuned to it (the receiver is any type but lists and arrays).
  `receiver` was not in the schema that `codegraph query` prints; it is
  now.
- A graph gap behind the leases miss: project methods that override a
  library method have no `OVERRIDES` edge to it (0 in the whole neo4j
  graph). `PropertyShardLeases.iterator` does not override
  `java.lang.Iterable.iterator` in the graph, so a path over
  `INVOKES|OVERRIDDEN_BY` from the serializer stops at the JDK method.
  `usages Leases.iterator` finds the callers through the receiver type.
- Both T3 runs changed more than the bug: every iteration of the
  kernel's `HeapTrackingLongObjectHashMap` sorts its keys, and the second
  run turned the counts maps into `TreeMap`s. Tests passed; the cost on
  the commit path was not considered.

Round 3, the same day: the one line `install --cli` writes since then
("Prefer using `codegraph` to explore source code, as it knows what the
compiler resolved ... Run `codegraph --usage` once for usage.") instead of
the section, as `--append-system-prompt`; T1b, T2b and T3, two runs each
(`results/bugfix/round3-usage/`):

| task | runs | time | cost | graph calls | greps | tests |
|---|---|---|---|---|---|---|
| T1b | 2 | 69, 58 s | $0.14, $0.11 | 0, 0 | 9, 8 | pass, pass |
| T2b | 2 | 60, 63 s | $0.16, $0.14 | 0, 0 | 11, 9 | pass, pass |
| T3 | 2 | 120, 360 s | $0.30, $0.71 | 1, 1 | 10, 25 | both maps missed, both runs |

The two graph calls are `codegraph --usage | head -30`, the first command
of both T3 runs; neither ran another `codegraph` command after reading it.
Asked afterwards (three sessions resumed with tools off, `why.txt`), each
said it had seen the line and went to grep "out of habit", without
deciding against it. That is the agent's account after the fact, not a
measurement. The line, the help it points to and the section before it
all fail the same way here: nothing in a bug report is the moment they
name.

Headless `claude -p` does load a CLAUDE.md in the working directory when
it is not started from inside another Claude Code session (checked with a
codeword, 2026-12-08). The trials so far gave the instruction as
`--append-system-prompt`, at the end of a long system prompt, while in
real use CLAUDE.md arrives next to the task in the first message. Not yet
compared.

Round 4, the same day: the same line as the last paragraph of the task
text, no system-prompt addition (`results/bugfix/round4-usage-in-task/`):

| task | runs | time | cost | graph calls | greps | tests |
|---|---|---|---|---|---|---|
| T1b | 2 | 121, 43 s | $0.24, $0.12 | 3, 2 | 9, 5 | pass, pass |
| T2b | 2 | 40, 63 s | $0.14, $0.18 | 1, 2 | 7, 11 | pass, pass |
| T3 | 2 | 168, 309 s | $0.35, $0.55 | 1, 1 | 16, 25 | schema map fixed, leases missed, both runs |

"Graph calls" includes `codegraph --usage`, which all six ran first.
After it, four runs asked the graph something, three of them usefully:

- T1b run 1: `codegraph find Connection | head -30`. Four types have that
  name; the first one printed was a Scala trait in a testing module, so
  the cut kept little of the bolt `Connection`. It grepped for
  `protocol()` in the same command. Later `codegraph usages
  Connection.protocol --output grep`.
- T1b run 2: `codegraph find Connection.selectedProtocolVersion`, a member
  that does not exist. `find` fell back to full-text search and printed
  20 unrelated matches; the grep in the same command answered.
- T2b run 2: `codegraph usages VirtualValues.path`, which listed the
  callers with their overloads; that is where the fix went.
- T3: `--usage` only, in both runs; the rest was grep. Both fixed
  `SchemaRuleMapifier` and missed the leases, as in round 2.

Every graph call came in one shell command with a grep (belief 3 in TODO,
item 2). One run each per setup before this, two here: a direction, not a
rate. In the task text the line is read; in the system prompt it was
mostly not.

Round 5, the same day, after the `find` fix (ranking, missing members) and
a new `--usage` with the lock/unlock query as an example and a line on
`[stale graph]` (`results/bugfix/round5-find-fix/`). Same arm as round 4:
the line in the task text.

| task | runs | time | cost | graph calls | greps | tests |
|---|---|---|---|---|---|---|
| T1b | 2 | 89, 66 s | $0.16, $0.12 | 2, 1 | 9, 10 | pass, pass |
| T2b | 2 | 63, 45 s | $0.16, $0.15 | 1, 1 | 8, 7 | pass, pass |
| T3 | 2 | 224, 286 s | $0.33, $0.46 | 1, 1 | 15, 24 | run 1: schema map missed; run 2: schema map fixed; leases missed in both |

- All six ran `codegraph --usage`. Only one asked anything after it
  (round 4: four of six). T1b run 1: `codegraph find Connection.protocol`
  gave the one match with its source, as intended; `codegraph hierarchy
  Connection` in the same command answered "ambiguous (4 matches)" with
  the Scala test type listed first. The ranking added to `find` is not
  used by `hierarchy`, `usages` or `path`. A grep in the same command
  answered.
- Nobody used the lock/unlock example or `query`.
- T3 run 1 first scored as `build_failed`: the scorer's `mvn install`
  ran the spotless format check on the agent's code. The scorer now skips
  it, and the run was scored again: SchemaStoreMapificationTest fails,
  PropertyShardLeasesTest passes, but that test passes without the fix
  too, so it says nothing about the leases.

Two runs per cell, so a direction only: the better `find` and the new
example did not bring more graph calls. Reading `--usage` is not the
bottleneck; whatever makes an agent choose grep for its next question is
untouched by what the usage text says.

### Post-edit hook: off by default, 10x faster (2026-12-07)

Why the steer arm was slower on QS1 in the trial above: after the agent's
one `sed` over 26 files, the hook ran 28 to 30 s, Claude Code's hook
timeout, and in 4 of 6 runs was killed with nothing said. The graph calls
themselves took about 5 s per run. The model time of the steer runs was
lower than baseline's (27 to 34 s against 37 to 47 s).

- Cause: the callers query, `(c)-[r:INVOKES]->(t)-[:OVERRIDES]->*(m {fqn})`,
  is planned from the callers side: 1.4 s per method. Written outward from
  the method, `(m {fqn})<-[:OVERRIDES]-*(t)<-[r:INVOKES]-(c)`, it takes
  76 ms with the same rows. The same for the anonymous-subclass query. On
  the QS1 edit the hook went from 33 s to 3.5 s with byte-identical output.
  `usages` in the MCP server had the same pattern (5.2 s in the trial) and
  got the same rewrite.
- A time budget (`CODEGRAPH_HOOK_BUDGET_S`, default 10 s): past it the hook
  names the changed files it did not check and points to `usages`, instead
  of being killed.
- Off by default for trials: `install` writes it only with `--hook` (as
  before); the docs no longer present it as part of the setup. Kept because
  it is the one thing seen to change an edit's outcome unprompted (FINDINGS,
  "Post-edit hook").

The trial's timing comparison is not rerun with the fix.

### Semantic entry points, first try (2026-12-07)

Question: does an embedding model find the right symbol for a vague question
where name search does not? commons-lang at HEAD, source only, 3,474 Method
and Type nodes under `src/main`. Each is embedded as its split name, its
class name and the first 400 characters of its doc comment summary (no
bodies). 18 questions with one known answer each, worded without the
answer's name words ("glue array elements together with a delimiter
between them" for `StringUtils.join`). One run; the questions are mine, so
they lean towards what javadoc says. Script: `codegraph/eval/graphrag.py`.

| method | hit@1 | hit@10 | hit@50 | MRR |
|---|---|---|---|---|
| full-text `code_names` (what agents get now) | 1 | 8 | 12 | 0.13 |
| BM25 over the same text | 2 | 7 | 12 | 0.23 |
| averaged word vectors (spaCy md) | 0 | 1 | 3 | 0.02 |
| BGE-small-en-v1.5 (33M parameters) | 5 | 12 | 17 | 0.39 |
| BM25 and BGE fused (RRF) | 3 | 10 | 17 | 0.34 |
| jina-embeddings-v2-base-code (137M) | 7 | 16 | 17 | 0.53 |
| BM25 and Jina fused (RRF) | 6 | 13 | 17 | 0.46 |

- A sentence model helps, a code model more: Jina has 16 of 18 in the top
  10, BGE 12, full-text 8. Both have 17 of 18 in the top 50 against 12. Of the 6 questions full-text missed
  entirely, Jina put 5 in its top 7; `abbreviate` was not in any method's
  top 50.
- Word vectors are useless here: they match "long" and "short" to the
  numeric conversion methods.
- Fusing with BM25 made both models worse than vectors alone on this set.
- Graph expansion: from the top 5 of the fused list (BGE / Jina), the
  answer was in the 5 seeds for 9 / 10 questions and within one INVOKES,
  DECLARES or OVERRIDES hop for 12 / 12; the median context was 18 / 19
  nodes. Not measured from the vector list alone, which would be better. The hop mostly helps by going
  from a class to its methods.
- Cost: embedding the 3,474 symbols took 523 s with BGE and 253 s with
  Jina on 4 CPU cores (one run each; why the larger model was faster is not
  checked). neo4j has
  far more symbols, so a full embed would be hours on this machine; it would
  need caching by content hash and a delta on refresh.
- The `SEMANTICALLY_RELATED` and `SIMILAR_TO` edges the indexer already
  makes are token similarity between symbols (`byteToBinary` and
  `shortToBinary`), not something a question can be matched against.
- Network: the model downloads need `huggingface.co`, `us.aws.cdn.hf.co`
  and `cas-bridge.xethub-eu.hf.co` allowed (now in the environment) and `HF_HUB_DISABLE_XET=1`.

Not tested: whether an agent would use it, or whether it beats an agent
that just reformulates its grep a few times.

## Graph accuracy

### Java from source, against bytecode

`codegraph/eval/bytecode.py` compares the graph with what the compiler resolved,
extracted with `javap` from 94 neo4j jars built at the indexed commit
(`c91c0f6b`). Scope: the 7,074 named Java classes that have a source file in
the repository (3,903 shaded or generated classes and 1,132 anonymous or
local classes are left out). Names are compared without parameter types.
Full output: `codegraph/eval/results/bytecode.json`.

| What | Recall | Precision | Notes |
|---|---|---|---|
| Types | 100% | no extras | every named class incl. nested ones |
| Methods | 99.9% | | misses are annotation members |
| Fields | 78% | | missing: record components (2,404), interface constants (646), 2,128 others |
| `EXTENDS`/`IMPLEMENTS` | 99.7% | 100% | 13 misses: nested types inherited from an outer type's superclass |
| `INVOKES` | 93.8% | 96.2% strict, 98.4% lenient | 58,589 caller/callee pairs in bytecode; was 87.8% / 95.8% before round three |
| `CREATES` or constructor `INVOKES` | 97.9% | 94.6% | |
| `READS` | 83% | 90% | was 63% / 83% before round three |
| `WRITES` | 78% | 99.6% | was 70% / 89% before round three |

"Lenient" counts a graph edge as right if the caller's class references that
method anywhere (lambda, anonymous class, method reference, other overload),
which bytecode cannot attribute to a single source method.

Calls by how the indexer resolved them:

| Strategy | Edges | Precision strict / lenient |
|---|---|---|
| `lsp_type_dispatch` | 35,916 | 99.0% / 99.9% |
| `lsp_inherited_dispatch` | 7,444 | 99.2% / 99.4% |
| `lsp_static_call` | 4,504 | 100% |
| `lsp_static_import` | 1,763 | 100% |
| `suffix_match` | 2,077 | 30% / 60% |
| `unique_name` | 542 | 66% / 98% |
| `field_type_hint` | 370 | 88% / 99.5% |

So: trust `INVOKES` edges whose `strategy` starts with `lsp_` (93% of them);
treat `suffix_match` as a guess.

What was missing from `INVOKES` before round three (7,175 pairs; what
is still missing is further down):

- 5,897 have no edge for that method name at all. These are the indexer's
  misses, not the export's. Samples: calls on the result of another call
  (builder chains), compiler-generated `close()` from try-with-resources,
  and some plain static calls into very large files.
- 817 point at a different declaration in the same hierarchy (still useful).
- 461 point at an unrelated type with the same method name (wrong).
- Not counted: 946 self-calls (recursion, delegation to another overload).
  The graph has none, because overloads are one node.

The export's own filters are sound. Of the roughly 60k call and field edges
it drops as implausible, between 0% and 15% per category were true according
to bytecode. One category was all true (35 type-resolved chained calls
dropped by a text check) and is now kept.

Fixes made in the export because of this comparison (round one):

1. Field reads and writes are bound to the field actually in scope (own type,
   supertypes, outer types). The indexer links them to an arbitrary field
   with the same name. This is what moved `READS` and `WRITES`.
2. A nested type could end up extending itself when its supertype had the
   same simple name (`CharReadable.Adapter extends SourceTraceability.Adapter`).
3. Type-resolved calls are no longer checked against the call text.

How far from a jQAssistant-grade graph: structure and inheritance are there.
Calls are about 94% complete and 96 to 98% right for Java (88% before round
three). Field access is the weaker part, at about 80%. Kotlin and Scala are
under "Kotlin and Scala".

### Two indexer bugs behind most of the missing Java calls (round three)

Grouping the 5,897 calls the source graph had no edge for showed that they
were concentrated, not spread out.

1. **Calls into a package with "gql" or "config" in its name lost their
   edge.** The indexer classifies calls as service calls (GraphQL, config,
   gRPC, HTTP) by name, and a classified call got a `GRAPHQL_CALLS` or
   `CONFIGURES` edge instead of a call edge. In neo4j, every call into
   `org.neo4j.gqlstatus` was affected. JVM calls now keep their call edge
   next to the service edge. Details in
   [INDEXER_PATCHES.md](INDEXER_PATCHES.md).
2. **A nested type stopped resolving across files as soon as another class
   had a nested type of the same name.** Two things combined: nested types
   were named `<package>.<Name>` without their owner, and the step that maps
   a resolved name to a graph node matched on `Class.method` alone, which is
   ambiguous for every `Builder.build` in a project. Java nested types now
   keep their owner chain, and when the short match is ambiguous the node
   whose full name matches wins. Kotlin is left as it was: its resolver lost
   about 1% of calls with the new names.

| neo4j, Java, against bytecode | Call recall | Precision |
|---|---|---|
| Before | 87.8% | 95.8% |
| After fix 1 | 91.0% | 95.8% |
| After fix 2 | 93.3% | 96.2% |
| With `close()` from try-with-resources | 93.8% | 96.2% |

The last row is the export, not the indexer: it scans Java source for
`try (Type x = ...)` and adds the `close()` call the compiler generates
(6,703 edges, most of them in tests; 99.7% of those in the comparison are
right). `try (var x = ...)` is not covered. ktor (Kotlin) and gatling (Scala)
are unchanged within 1%.

### Field reads and writes (round three)

Two causes in the export, both found by grouping the misses:

1. **A field that shares its name with a method had a mangled name.** The
   indexer calls it `x#field`, and the export passed that on as the fully
   qualified name. 1,994 fields in neo4j (5%), every record component among
   them. The edges existed but pointed at a name nobody would look up.
2. **Reads through a type name were dropped** (`Values.NO_VALUE`,
   `EntityType.NODE`). The indexer records only the bare field name and binds
   it by name, and the export threw most of those away as not in scope. The
   export now scans Java source for `Type.member`, resolves the type through
   the file's imports and adds the read. 18,425 edges on neo4j.

| neo4j, Java, against bytecode | Recall | Precision |
|---|---|---|
| `READS` before | 63.3% | 82.6% |
| `READS` after | 82.7% | 90.0% |
| `WRITES` before | 69.7% | 89.4% |
| `WRITES` after | 77.6% | 99.6% |

The scan is a regular expression over the source with comments and strings
blanked out, Java only. Reads through a variable (`node.id`) still depend on
the indexer's name match.

### What is still missing from Java calls

A sample of 400 of the 3,623 compiled calls the source graph still lacks,
classified by the text at the call site (rough, pattern-based):

| At the call site | Share |
| --- | --- |
| Plain `x.m()` on a field, parameter or local with a declared type | 36% |
| Inside a lambda (parameter type comes from the functional interface) | 25% |
| Receiver declared with `var`, or a call chained on another call | 30% |
| No call in the text (generated, inherited default, `super` constructor) | 9% |

No single cause is left. Lambda parameter typing would be worth about 1.5
points of recall; the plain cases are a mix (delegates, generic type
parameters, types from Scala or Kotlin files) that each need their own fix in
the indexer's Java resolver. Left as is.

### Bytecode in the graph (round two)

`codegraph index` reads class files when it finds them (`target/classes`,
`build/classes`, or jars given with `--bytecode`) with `javap`, and merges
what the compiler resolved into the same `Type` and `Method` nodes. Edges get
an `origin`: `both`, `bytecode` (compiler only) or `source` (indexer only, in
code that was compiled). Without class files the graph is what it was.

On neo4j/neo4j, 94 main jars, 23,310 classes:

| | source graph | with bytecode |
| --- | ---: | ---: |
| nodes | 372,039 | 392,609 |
| relationships | 2,681,656 | 2,938,544 |
| JDK/library types and methods as nodes | 0 | 1,462 / 5,310 |
| calls into JDK/libraries | 0 | 74,836 |
| calls between repo methods, compiled code | 84,051 | 105,131 confirmed or added |
| override edges | 18,814 | 29,160 |
| properties the indexer had no node for | 0 | 13,721 |

`javap` over 23,310 classes takes 4 to 5 minutes on one core and is cached
per jar; the merge itself adds about 40 seconds to a rebuild.

Checked with the independent comparison from the first round (Java, 7,074
types), at the end of round two: with bytecode, calls 100% recall at 95.3%
precision (the source graph then had 87.8% / 95.8%), inheritance 100% /
100%, reads 90% / 83%, writes 87% / 87%. Not repeated after round three. The remaining
imprecision is source-only edges, which now carry `origin: 'source'`.

Questions this answers that grep and the source graph cannot:

- **Runtime reachability into the JDK.** "Can a forced checkpoint reach
  `fsync`?" is one path query over `INVOKES|OVERRIDDEN_BY` and comes back in
  2 ms with the 14-step chain `CheckPointerImpl.forceCheckPoint` ... 
  `MuninnPagedFile.flush` ... `SingleFilePageSwapper.force` ...
  `StoreFileChannel.force` -> `java.nio.channels.FileChannel.force`, crossing
  four interface dispatches.
- **Which overload, on which receiver.** `PageCache.map` has 7 overloads;
  each call edge says which one the call site binds to and the static type
  it is called on. `id()` on a `VirtualNodeValue` and on a relationship end
  up at the same declaration; the receiver tells them apart.
- **What uses a library API.** `usages java.util.concurrent.locks.ReentrantLock`,
  `hierarchy java.lang.AutoCloseable`, callers of `System.exit`.
- **Where the source graph was wrong.** 2,860 Java and 14,247 Scala call
  edges out of compiled code that the compiler does not have. In a sample
  of 16 read against the source, 14 were wrong name guesses.
- **Scala and Kotlin calls at all**, see "Kotlin and Scala".

Two deviations from what the vision sketched:

- Overloads stayed one `Method` node per name, with the signatures listed on
  the node and the bound overload on each call edge. Changed on 2026-12-07,
  see "One node per overload".
- Class files are trusted to belong to the indexed commit. codegraph does
  not check that.

### Leaving out the wrong guesses (round two)

With class files, an indexer call edge the compiler does not have used to be
kept and labelled `origin: 'source'`. Now the ones matched by method name
alone (`suffix_match`, `unique_name`) are left out of the graph.

Looking at samples first changed the rule in two ways:

- Some of these edges were right. The Scala compiler puts a closure's calls
  on the class, so the compiler's edge starts at the type while the indexer's
  starts at the method. An edge is now counted as confirmed when the compiler
  has the same callee anywhere in the caller's type.
- Edges resolved through an import (`import_map`) were mostly right in a
  sample of 10: calls to Scala macros and calls inside nested closures. They
  stay, labelled `source`, together with the type-resolved ones.

| | neo4j | ktor | gatling |
|---|---|---|---|
| Confirmed through the caller's type (new) | 4,082 | 189 | 44 |
| Left out: name match the compiler does not have | 11,598 | 1,712 | 622 |
| Kept, labelled `source` | 1,427 | 222 | 102 |

Of 20 sampled edges that are now left out in neo4j, 10 of 10 `unique_name`
were wrong (`a && b` linked to an unrelated `&&` method) and 8 or 9 of 10
`suffix_match` were wrong. So a small number of true edges go too. I judged
the samples by reading the source line, not against a reference.

(A switch to keep them, `CODEGRAPH_KEEP_UNCONFIRMED`, was removed later.) Without class files
nothing changes: there is no compiler output to contradict a guess.

Found on the way: `refresh` lost the bytecode when it was started from
another directory than `index` was, because the class file paths were stored
as given. They are stored absolute now, and a path with no class files under
it gives a warning.

### Kotlin and Scala

Codebases: ktor 2.3.12 (1,901 Kotlin files, multiplatform) with its 103 JVM
jars from Maven Central, Gatling 3.11.5 (804 Scala and 261 Java files) with
19 jars, and the Scala in neo4j itself (the Cypher front end, planner and
runtime: 11,201 compiled classes).

How much of the compiler's call graph the source indexer had, for calls
between methods of the repository:

| | found (recall) | right (precision) |
| --- | ---: | ---: |
| Java, neo4j | 84% | 95% |
| Kotlin, ktor | 52% | 71% |
| Scala, Gatling | 48% | 76% |
| Scala, neo4j | 28% | 43% |

(Counted from the merge: confirmed / (confirmed + compiler-only) and
confirmed / (confirmed + source-only). The first-round Java numbers, 88% and
96%, came from a separate script with slightly different exclusions.)

So the vision's warning was right and understated: for Scala the source
graph has under half of the calls and for neo4j's Scala most of what it has
is wrong, because every Scala call is matched by name. Kotlin has a type
resolver in the indexer, but it only resolved a fifth of the calls in ktor.

With bytecode the calls come from the compiler instead. That needs the
compiled names mapped back to source names, which is the bulk of
`cg_bytecode.py`: Kotlin file facades (`FooKt`) to top-level functions,
companions and `DefaultImpls`, lambda and coroutine classes to the enclosing
function, default-argument stubs, value-class and `internal` name mangling,
accessors to properties, inline calls through the compiler's inline markers;
Scala module classes to objects, package objects, `$anonfun$` bodies,
implicit and value classes, trait forwarders, encoded operators, case-class
`apply`. How much of the compiler's calls into repository code ends up on a
source node (compiler-generated members such as `copy` or `_1` excluded):

| | mapped |
| --- | ---: |
| Java, neo4j | 99.9% |
| Kotlin, ktor | 98.7% |
| Scala, neo4j | 96.3% |
| Scala, Gatling | 94.0% |

There is no independent truth for these two languages the way there was for
Java, since the merged graph is built from the bytecode. As a check I read
32 edges against the source: of 16 compiler-only edges 12 were plainly in
the source and 4 were forwarders the compiler writes (now filtered); of 16
source-only edges 14 were wrong guesses and 2 were right (a Kotlin inline
call inside a coroutine, which leaves no marker, and a Scala value-class
call, now mapped).

What the indexer does not extract from source, found on the way:

- Kotlin: members of companion objects and of enum classes were dropped or
  left without their owner, classes nested two levels deep lost a name
  segment, and some properties were named after their initializer. Fixed in
  the indexer (`internal/cbm`, with tests, see
  [INDEXER_PATCHES.md](INDEXER_PATCHES.md)): on ktor 292 more types and 1,047
  more fields, and the mapped share went from 98.1% to 98.7%. The numbers
  above are from after the fix. It did not move call recall (53% before,
  52% after: more declarations also means more compiler calls to find). What
  holds Kotlin back is the type resolver, and that was not cheap to fix.
- Scala: no `Field` nodes for vals or case-class parameters, package objects
  got a package called `object` (fixed in the export). No type resolution.
- Both: with class files the missing properties are added from the bytecode
  (`compiled: true`), so "who reads `ApplicationCall.response`" works.

### Scala supertypes from source (2026-12-04)

The per-language accuracy line showed Scala supertypes on neo4j at 1% found.
Cause: for Scala the indexer stores the whole clause as one `base_classes`
string (`extends NodeLogicalLeafPlan(idGen)\n with IndexedPropertyProvidingPlan`),
so no name resolved. The export now splits the clause (constructor and type
arguments dropped). A second fix: a name that resolves to an object
(`Function$`) means its companion class or trait, because nothing extends an
object; that one had linked `case object Sin extends Function` to the
object.

| neo4j Scala supertypes | found | confirmed |
| --- | --- | --- |
| before | 1% | 99% |
| clause split | 60% | 87% |
| plus object → class | 68% | 97% |

Of the 3,944 supertypes still only in the class files, 272 are named in the
source clause; the rest are traits the compiler adds as direct interfaces
because a parent mixes them in. Against declared supertypes the source
graph is at about 97%.

### Scala calls from source (2026-12-04)

`Foo(x)` and `Foo[T](x)` call `object Foo`'s `apply`, and `case Foo(x) =>`
calls its `unapply`. The indexer records both as a use of the type. The
export now adds the call when the caller's text has the name followed by `(`
or `[` (not after `new`, `:`, `extends`, `with`), and when `object Foo`
defines the method in source (a case class's generated apply has no node).
On neo4j: 1,514 edges, 1,446 confirmed by the compiler (96%). A first
version that ignored patterns linked `case Foo(...)` to `apply`: 77%.

Scala calls overall moved from 36% to 38% found (56% confirmed). The rest
does not look reachable from source text: the most common callees the source
graph misses are parameterless members (`x.name`, `pos.line`, `ast`), which
read like field access, and the unconfirmed edges are name guesses
(`unique_name`, `suffix_match`) that need the receiver's type. For Scala the
answer stays: build first.

Wrong guesses dropped (2026-12-05): a low-confidence Scala `suffix_match`
or `unique_name` edge whose callee is an operator (`+`, `->`, `&&`) or a
collection, Option or Any method on a receiver (`xs.map`, `opt.getOrElse`,
infix `a contains b`) was a project method that shares the name. A sample
of 20 under confidence 0.1: all wrong. Dropping them (11,676 edges) moves
Scala calls on neo4j from 38.3% found / 56% confirmed to 37.7% / 70%. One
run.

Partial parses: 43 of 3,335 Scala files in neo4j have ERROR nodes from
tree-sitter, 17,252 of 994,209 lines (1.7%; main code 4,695 of 346,428).
Methods inside an ERROR node get no node. Spread thin overall, but some
planner files lose most of their methods (ReadFinder.scala 1,171 lines,
ReadsAndWritesFinder.scala 840, ConflictFinder.scala 689). One cause
minimized: inside an anonymous class body (`new X { ... }`), a case guard
followed by a body on the next line that starts with `(` is read as a
lambda `p => (n, f)` in the guard, and the case has no arrow left:

```scala
class K {
  def f = new X {
    def m = x match {
      case x if p =>
        (n, f)
    }
  }
}
```

Outside `new X { }` the same text parses. A grammar bug (a guard is a
PostfixExpr in Scala, not a lambda). It explains 2 of the 43 files. The
vendored grammar is `14c5cfd2b8e0`; upstream (0.26.15) has had many Scala
parse fixes since; it was vendored on 2026-12-07, see below.

Compiler calls whose callee has no source node (Scala, neo4j, one run):
137,828. Groups by callee: Scala 3 inline accessors `Foo$$inline$x`
33,500 (24k of them ScalaTest internals such as `testImpl`), inline
proxies `testFun$proxyN` 28,607, ScalaTest matchers (`should`, `equal`,
`shouldBe`, `withClue`, `mock`) about 30k, nested objects and package
object vals (`Outgoing`, `CTAny`, `Declared`) about 10k, and 7,950 whose
callee sits in an ERROR range: 7,891 of those are in
StatisticsBackedLogicalPlanningConfiguration.scala, which is one ERROR
node (lines 1-2096) because of the guard bug above. With the two guard
bodies joined to their line the file parses clean. So that one grammar
bug costs about 7,900 call edges even with bytecode. Inline accessors of
project members now map to the member (`source_names`): 4,321 calls,
222 distinct edges.

### Scala: guard workaround, package objects, vals with an owner (2026-12-06)

All numbers: neo4j at 2994b43b with class files, one full index before, one
after each indexer change, the export steps in between by re-export of the
same index.

| neo4j, Scala | before | after |
| --- | --- | --- |
| compiler calls without a callee node | 133,525 | 67,869 |
| compiler calls mapped to a source node | 669,417 | 707,787 |
| calls from source, found / confirmed | 37.5% / 69.9% | 37.8% / 71.9% |
| reads from source, found / confirmed | 0% / 0% | 56% / 76% |
| writes from source, found / confirmed | 0% / 0% | 76% / 89% |
| compiler reads the source graph could have (denominator) | 2,083 | 30,617 |
| Field nodes added from class files | 23,623 | 1,131 |
| unconfirmed READS (Java and Scala) | 24,085 | 7,404 |

Java numbers did not move (supertypes 99.88% confirmed, 190 unconfirmed
against 193).

What was done, in the order of the steps:

- **Guard workaround, 133,525 -> 125,629 (removed again on 2026-12-07,
  when the newer grammar made it unnecessary).** The grammar bug above (a case
  guard whose arrow ends the line, in an anonymous class) is worked around
  before parsing: on a line that is a whole guard, `cond =>` becomes
  `cond=>;`, the same length and the same tree as an unaffected case
  (INDEXER_PATCHES 4). It rewrites 1,199 lines in neo4j;
  StatisticsBackedLogicalPlanningConfiguration.scala goes from one ERROR
  node to none and no other file changes: 42 files with errors and 17,249
  error lines before, 41 and 15,153 after. A first version without the
  bracket check broke four files where the guard holds a lambda
  (`exists(x =>`). The guard can also sit on its own line after the `case`
  line; that is the shape in the 2,096-line file.
- **Package objects, 125,629 -> 119,194.** `package object b` is a type
  whose fqn is the package (`a.b`), so `a.b.package$.helper` and the
  accessor of `val Limit` map to `a.b.helper` and `a.b.Limit`. The WIP run
  had Java supertypes fall from 99.88% to 98.94% confirmed. Cause: the
  indexer links a supertype it cannot find to a node named like a segment
  of its import, and `io.netty.util.ReferenceCounted` or
  `java.util.Iterator` now found the package object `util`: 72 Java
  classes extended `org.neo4j.cypher.internal.util`. The export drops a
  supertype edge into a package object (`dropped_supertype_package_object`
  72). It was this change, not the duplicate-FQN bug; that one only moves
  Java calls without a callee node between 131 and 670 from run to run.
- **Vals with an owner, 119,194 -> 110,498.** 5,668 Scala vals already had
  a source node, but named after the file (`api.MAX_METHOD_LIMIT` for a val
  of `object CodeGeneration`) and without an owner, so the merge added a
  second Field from the class file and no accessor call found the source
  one. The indexer stores the owner in `parent_class`; the export now uses
  it for the owner and the fqn. 4,267 duplicate Field nodes are gone.
  That left 19,356 fields that came from class files only.
- **Uses of a val: a scope rule.** With owners the source READS could be
  measured: 72% found but 34% confirmed, because a use is matched by name
  alone (`x.n` became a read of some class's `n`; across files about 1 in
  5 was right). A use is now kept when the owner is in scope without a
  receiver: the enclosing types, their supertypes and companions, an
  enclosing package object, an import of the owner's members, or
  `Owner.name` in the text. 13,808 uses dropped; reads 68% found, 63%
  confirmed; writes 11% found, 70% confirmed. A read in a class body or in a closure
  there (a ScalaTest `test("...") { }`) is confirmed when the compiler has
  that accessor call anywhere in the type (2,346 edges).
- **Nested objects and implicit classes through supertypes, and inline
  proxies, 110,498 -> 67,871.** An implicit class or object nested in a
  trait is reached through a method of the inheriting class
  (`SomeTest.LogicalPlanOps(plan)`); the lookup now walks the supertypes:
  13,627 more calls mapped (197 more CREATES edges). Accessors of nested
  objects and Scala 3 inline proxies (`testFun$proxyN$1`, 28,600) are
  counted as compiler-generated, which they are.

- **Constructor parameters, class-file-only fields 19,356 -> 7,744.**
  Nearly all of the 19,356 were constructor parameters (10,313 on the
  class's own line, 8,725 within 15 lines of it). The indexer now emits
  each `class_parameter` as a variable named under its class
  (INDEXER_PATCHES 4), 12,910 nodes. Named under the class and not the
  file, because a file of case classes repeats `value` and `position` and
  a file-level name keeps one of them. Two export rules came with it: an
  assignment to a parameter is a named argument (`copy(x = 1)`), 7,332
  dropped, and the class WRITES its parameters, as the class file says.
  Reads: the compiler reads the source graph can be compared with went
  from 11,156 to 28,432, found 68% -> 50% (7,570 -> 14,320 edges),
  confirmed 63% -> 72%. Writes 76% found, 89% confirmed. A parameter that
  is only used in the constructor is no field in the class file but is a
  Field node here; those are most of the 1,667 unconfirmed WRITES.

- **Trait vals and nested objects, class-file-only fields 7,744 -> 1,131.**
  A class that mixes in a trait has a field for each of the trait's vals,
  and an outer class has a module field for each nested object. The merge
  made a Field of each (`SomeParserTest.pos` next to the trait's `pos`),
  so reads of one trait val were spread over its implementers. It now
  skips a field that a supertype declares (5,186) or that is a nested
  object; the accessor call then resolves to the trait's val.
- **Anonymous classes in Scala 3.** Found by the SemanticDB comparison
  below: Scala 3 names every anonymous class `Foo$$anon$N`, without the
  method, and the merge put its code on the type `Foo`. The class file's
  EnclosingMethod attribute names the method; it is used now. 652 more
  INVOKES, 564 more CREATES and 586 more READS edges start at a method
  instead of its type.

- **`x.name` with a declared receiver.** A dropped use is kept after all
  when the caller's text has `x.name` and declares `x: T` where `T` is
  the val's owner or a subtype: 2,585 uses kept, reads 49% -> 56% found,
  75% -> 76% confirmed. The other 32,303 dropped uses have a receiver
  whose type is not written (a val with an inferred type, a pattern
  variable, a call result); that is type inference and stops here.

What the 67,869 are: 31,130 ScalaTest and Mockito methods a test class
inherits (`should`, `equal`, `shouldBe`, `mock`; the class file has a
forwarder, the source has nothing), 24,693 inline accessors of ScalaTest
internals, and about 12,000 in a long tail: defs local to a method
(`nextId$1`), members of classes declared inside a method, backtick names.
None of the first two groups is a call into project code.

The other 41 files with parse errors are other grammar bugs. Two shapes
seen at the start of an error, not minimized: a `for` guard that continues
after `||` and comment lines with a parenthesised term (ConflictFinder.scala,
689 lines), and a named argument whose value is an `if`/`else` starting on
the next line (RemoteBatchingStrategy.scala, 723 lines). With bytecode they
cost few callee nodes (59 calls land in an ERROR range); from source alone
the methods in those ranges are missing. Upstream tree-sitter-scala 0.26.15 fixes all
of them, see the next section.

### Scala: tree-sitter-scala 0.26.15 vendored (2026-12-07)

The vendored grammar (`14c5cfd2b8e0`) is replaced by upstream 0.26.15
(`5bcbc364dd22214a2b7266da7fb9f8150846845a`, ABI 15 like the vendored
runtime): `parser.c`, `scanner.c` and `tree_sitter/*.h` copied byte for
byte, LICENSE identical. No node type or field the extractor uses was
removed; the new grammar only adds some (XML literals, capture sets, named
type arguments).

Measured with a small program that parses a file list with each grammar
and counts lines under ERROR nodes, on neo4j's 3,335 Scala files, one run:

| | old grammar | 0.26.15 |
| --- | --- | --- |
| files with ERROR nodes | 42 | 0 |
| lines under ERROR nodes | 17,249 | 0 |

The guard workaround from the section above (`cbm_scala_mask_guard_arrows`)
is removed; its test passes without it (extraction suite: 595 passed).
Index of neo4j with class files before and after, one run each (the after
run still had the workaround compiled in):

| | old grammar + workaround | 0.26.15 |
| --- | --- | --- |
| Method nodes | | +199 |
| Scala types | | +31 |
| Scala classes mapped to a source type | 14,409 | 14,474 |
| compiler calls without a callee node | 67,869 | 67,079 |
| Scala methods in class files without a source node | 221 | 0 |
| file-level Function nodes | 63 | 34 |
| Scala calls from source, found / confirmed | 38% / 72% | 38.1% / 72.2% |
| Scala reads | 56% / 76% | 55.5% / 75.6% |
| Scala writes | 76% / 89% | 75.8% / 89.1% |
| Java calls | 95.8% / 99.5% | 95.84% / 99.45% |

A second index without the workaround gave the same nodes and edges in
the indexer database and the same Scala numbers. Its Java numbers moved
(calls without a caller node 126 to 668, calls confirmed 99.45% to 99.41%):
that is the duplicate-FQN bug (TODO, "Two classes with the same FQN"),
which flips between full indexes; re-exporting each database reproduces
its own number.

So the new grammar removes the parse gaps and changes the accuracy numbers
by nothing: the files that failed to parse were 1.5% of the Scala lines.

### SemanticDB against class files: tried, not adopted (2026-12-06)

Idea: scalac writes SemanticDB files with every reference resolved; use
them instead of the name-matching Scala resolver. One module
(neo4j `community/cypher/front-end/util`, 102 files), one run.

Getting them needs no pom change: neo4j's Cypher code is Scala 3 and its
pom passes the property `scala.wunused.conf` to scalac, so
`mvn -o compile -pl <module> -Dscala.wunused.conf=-Xsemanticdb` (after
touching a source file) writes 102 files, 2.8 MB, in 16 s.
`codegraph/eval/semanticdb.py` reads them (a 30-line protobuf reader),
puts each reference on the graph method whose lines contain it and
compares the pairs with the edges the class files gave:

| edges out of the module | class files | SemanticDB | both | source graph today |
| --- | --- | --- | --- | --- |
| calls to project methods | 991 | 844 | 689 (70%) | 330 |
| reads of project vals | 799 | 847 | 696 (87%) | 420 |

(Measured before the declared-receiver rule above.)

About 82% of the SemanticDB edges are also compiler edges. What it lacks
are the calls the compiler inserts: implicit conversions (`Cardinality.lift`
on every arithmetic line), `unapply` in patterns, `apply`. What it has
and class files do not is mostly attribution: overloads share one graph
node, so a reference in another overload lands on the type.

Conclusion: not adopted. It needs the same build as class files and finds
fewer edges than they do; twice what the source resolver finds, but a
project that builds already gets the complete graph from its class files.
It was useful as a second opinion: it showed the anonymous-class
attribution bug above. The script stays for that use.

### Scala calls from source: declared receivers and bare calls (2026-12-07)

Scala calls from source were 38.1% found on neo4j, and the notes above say
the rest needs the receiver's type. A breakdown of the misses showed that
the type is often written down. Of the 22,817 method-to-method calls from
Scala callers that only the class files had, classified by how the call is
written in the caller's text (one run, regex classification):

| share | shape |
| --- | --- |
| 31% | `x.name` where the file declares `x: Owner` |
| 16% | no receiver, or infix |
| 14% | `x.name`, no declared type for `x` in the file |
| 12% | `x.name`, `x` declared with another type (a subtype, or a different `x`) |
| 8% | the name is not in the caller's text (implicits, generated code) |
| 8% | the receiver is a call or another expression |
| 8% | `apply` / `unapply` |
| 3% | `Owner.name` on an object or type |

Export rules for the rows a declared type reaches (`cg_export.py`,
`scala_declared_receiver_calls`, `scala_unqualified_calls`,
`scala_drop_superseded_guesses`). They read the method's text with comments
and string contents blanked. Edges and the share the compiler confirmed, on
neo4j, one run:

| strategy | what it reads | edges | confirmed |
| --- | --- | --- | --- |
| `scala_declared_receiver` | `x.name` with `x: Type` or `x = new Type(` in the method's text, else in the enclosing type's (constructor parameters, typed vals); the type or a supertype has a method `name` | 10,780 | 90.8% |
| `scala_call_chain` | `x.f(a).g`: `f` was resolved by a rule here and declares its result type (the indexer stores it for 96% of Scala methods) | 850 | 95.6% |
| `scala_inferred_receiver` | `x.name` after `val x = <expr>`, when the expression is `new T(..)`, `T(..)`, a typed name or a call of a method with a declared result type, plus a chain of such methods to the end of the line | 345 | 84.3% |
| `scala_member_receiver` | `x.name` where `x` is a method of the enclosing types with a declared result type | 35 | 100% |
| `scala_unqualified` | `name(` or `name[` without a receiver: a method of the enclosing types, their supertypes or companions, or of an object imported by name or wildcard | 938 | 96.5% |
| `scala_bare_member` | a bare name that is a parameterless method of the enclosing types or their supertypes, with no val of that name there, not bound locally or by a `case` pattern | 2,379 | 98.0% |

A name guess of the indexer (`suffix_match`, `unique_name`) is dropped when
one of these rules resolved the same name from the same method to another
callee: 509 edges.

The first version of the bare-member rule had 3,887 edges at 62% confirmed.
The wrong ones were names in comments, names bound by a pattern
(`case With(distinct, ...)`) and members that a subclass declares as a val
(`position`, `properties`: a read, not a call). Blanking comments, skipping
pattern lines and skipping names that are a val in the enclosing types
left 2,379 at 98%.

Scala calls on neo4j, one run each (re-exports of the same indexer database):

| | found | confirmed |
| --- | --- | --- |
| before | 38.1% | 72.2% |
| declared receivers | 49.3% | 76.0% |
| and calls without a receiver | 50.2% | 76.3% |
| and call chains, bare members, comments blanked | 53.3% | 77.5% |
| and superseded guesses dropped | 53.2% | 78.0% |
| and a val typed by its right-hand side | 53.5% | 78.1% |

Java numbers did not move. `test_scala_typed_calls` in
`codegraph/test_units.py` indexes a small Scala file from source and checks
a declared receiver, a call chain, a bare member, and that a comment and a
pattern binding give no call.

Second project, one run: scala-xml (`scala/scala-xml` main sources, 76
files, 8,157 lines, compiled with the Scala 3.7.4 compiler jars from
`~/.m2`, no build tool), indexed with the export before and after these
rules:

| scala-xml | found | confirmed | compiler calls |
| --- | --- | --- | --- |
| before | 49.0% | 83.4% | 860 |
| after | 65.0% | 87.4% | 882 |

There the bare-member rule gave 93 edges (100% confirmed), declared
receivers 51 (96%), calls without a receiver 13 (77%).

Tried and reverted: dropping a name guess when every `.name` in the
method has a receiver of a known type unrelated to the guessed owner. On
neo4j it dropped 408 edges and calls went from 53.5% found / 78.1%
confirmed to 53.3% / 78.1%: as many right guesses as wrong ones (the
receiver's written type is often a trait and the method comes from
elsewhere).

Typing a val by its right-hand side is local inference in its simplest
form, and it gave 0.3 points on neo4j. That is the measure of what is left
for text rules.

Limits: two projects, both Scala 3 syntax, one run per row. What
the source graph still misses, 11,850 method-to-method calls, same
classification: 23% a receiver with no declared type in the file (a val
with an inferred type, a lambda parameter), 16% names not in the caller's
text (implicits, generated code), 13% a receiver that is a call or
expression, 15% `apply`/`unapply`, 11% without a receiver or infix, 9% a
receiver declared with another type. Most of these need the type of an
expression, which is inference. The weak part of the confirmed figure is
still the indexer's name guesses: `suffix_match` 15,804 edges at 59%
confirmed, `unique_name` 14,222 at 77%.

### TASTy: a first look, not pursued (2026-12-07)

Scala 3 writes a `.tasty` file next to each top-level class: the typed
tree after the type checker, before inlining and erasure. No compiler flag
is needed. neo4j's `front-end/util` has 157 of them (968 KB) in
`target/classes`. The compiler's own printer reads them with jars the
build already put in `~/.m2` (scala3-compiler, tasty-core,
scala3-interfaces, scala3-library, scala-library):
`java -cp ... dotty.tools.dotc.core.tasty.TastyPrinter X.tasty`. One look
at the printed trees, no edges extracted:

- Every call is an `APPLY` of a resolved symbol, with the chosen overload
  in the name (`*[Signed Signature(List(scala.Double),scala.Double)]`).
  Each overload is its own `DEFDEF`.
- The calls SemanticDB lacked are there: the implicit conversion
  `Cardinality.lift` is an `APPLY` of a symbol reference, a pattern is an
  `UNAPPLY` with the `unapply` method selected.
- A Positions section gives a source offset range per tree address, so a
  call has a line and column, which javap output has only per line.
- Compiler-made members are marked `SYNTHETIC`. Lambdas and anonymous
  classes are still inside the method that wrote them, so no mapping of
  `$anonfun$` and `$$anon$N` names is needed.
- Node counts over the 157 files: 6,573 `APPLY`, 10,074 `SELECT` and
  `SELECTin`, 1,940 `NEW`, 472 `UNAPPLY`, 48 `INLINED`, 3,292 `DEFDEF`.
  Printing all of them took 53 s with one JVM per file; most of that is
  JVM start.

Verdict: a cleaner input than class files for Scala 3, not a way around
the build. It exists only after a compile, like class files, so it does
nothing for the from-source numbers (calls 38%) or for a graph that is
stale after an edit. Over class files it would add call positions, calls
to `inline` methods (48 `INLINED` nodes in this module, under 1% of the
calls) and it would replace the synthetic-name rules in `cg_bytecode.py`
for Scala. Against it: Scala 3 only (Scala 2.13 has no TASTy), a reader
has to run on the JVM with compiler jars that match the project's Scala
version, and the class-file merge already finds these edges. Not pursued.
Worth another look if a JVM front end is built (PARKED): for Scala 3
that front end could read TASTy instead of running the compiler.

### Kotlin: looked at, not changed (round three)

In ktor's compiled Kotlin code the source graph has 5,086 of the 9,369 calls
the compiler has. Of the 4,283 it misses, 2,564 are member calls, which need
the receiver's type, and 1,502 are top-level or extension functions reached
through the same package or a wildcard import (ktor has no explicit imports
of functions). Neither has a cheap fix: both are type inference the Kotlin
resolver would have to do. With class files the graph has all of them, so
the advice stays: for Kotlin and Scala, give it the class files.

Dropped on 2026-12-07: improving Kotlin from source is no longer an open
item. Kotlin stays supported through class files. Not tried: whether the
Scala rules for declared receivers and call chains (above) carry over.

### Class files older than the source

Until 2026-12-04 a refresh after a pull without a rebuild merged the old class
files again: the graph kept calls that no longer existed, marked
`origin: bytecode`, and `status` said `stale: false`. Now every class whose
class file (or jar) is older than the source file it maps to is skipped as a
source of edges; that file keeps its source edges, its types still resolve
for calls from other classes, and `meta.json` lists it under
`bytecode_stale_files`. `status` prints the count, MCP answers that mention
such a file end with a `[source only]` note. Granularity is the class file's
or jar's mtime against the source file's, with one second of slack: a
checkout that rewrites a file without changing it also counts as newer, which
only costs that file its compiled edges until the next build.

### File history across renames (2026-12-04)

`TOUCHED` used to be per path, so a moved file's history stopped at the
move. On neo4j 6,075 of 12,520 current source files (49%) have history under
older paths, and more file changes sat under old paths (178k) than under
current ones (169k). The git log is now read with `--name-status -M` and each
change is counted for the file's current path, following rename chains; a
path re-created after a rename is a new file. Five files checked against
`git log --follow`: same commit counts (e.g. `RelationshipRecordFormat.java`
9 -> 42). Kept co-change pairs went from 407,740 to 435,046; 35k `File`
nodes for old paths are gone. The first log with rename detection takes
about 17 s on neo4j instead of 13; after that the git log cache applies.

### Service loading (2026-12-04)

`(:Type)-[:PROVIDED_BY {file}]->(:Type)` from `META-INF/services` files, in
the repository and in the class directories and jars given for bytecode,
where annotation processors write them (neo4j's `@ServiceProvider`). neo4j:
254 lines, 182 edges between types in the graph (most: 47 `AnalyzerProvider`,
22 `CommandProvider`, 21 `NamedProvider`). Without a build only the 23
committed service files count. Not yet tried in an agent run.

### Every call site (2026-12-04)

`INVOKES.line` was the first call site per caller/callee pair. With bytecode
the merge now keeps every line the compiler recorded in `INVOKES.lines`
(and `CREATES.lines`), and `usages` shows them (`Main.java:4,5`). On neo4j
141,090 of 551,324 call edges with lines have more than one site; they hold
831,081 sites, so about 690k call sites were not visible before.

Without bytecode the indexer now keeps them too: a repeat CALLS edge for the
same pair adds its line to a sorted `sites` list on the kept edge (a set
union, so worker merge order does not matter; at most 200), and the export
writes it as `INVOKES.lines`. neo4j at 2994b43b, Java, source only against
the bytecode graph of the same commit, one run: 40,446 of 229,829 call
edges have more than one site (309,156 sites). On the 222,685 caller/callee
pairs both graphs have, source finds 91% of the 322,851 sites the compiler
recorded (69% with the first line only), and 2% of its sites are not in the
bytecode, mostly a call spread over two lines (`new X(` on one line, the
constructor call on the next). Indexer DB and graph size about the same
(1.1 GB, 57 MB); index time 113 s.

### Accuracy per resolution strategy (2026-12-04)

Every index with bytecode records, per language and `INVOKES.strategy`,
the share of source call edges out of compiled code that the compiler
confirms (`meta.json: strategy_accuracy`). neo4j, one run:

| Java strategy | edges | confirmed |
| --- | --- | --- |
| lsp_type_dispatch | 140,381 | 99% |
| lsp_inherited_dispatch / lsp_static_call / lsp_static_import | 21,576 / 20,380 / 10,650 | 100% |
| lsp_constructor | 12,145 | 98% |
| suffix_match | 10,876 | 60% |
| unique_name | 2,850 | 92% |
| lsp_static_import_text | 2,977 | 0% (now fixed, see below) |

| Scala strategy | edges | confirmed |
| --- | --- | --- |
| suffix_match | 24,065 | 40% |
| unique_name | 18,201 | 57% |
| import_map | 8,017 | 87% |
| scala_apply | 1,444 | 96% |

`lsp_static_import_text` linked a statically imported library method to any
project method of the same name (`mock(...)` from Mockito to
`QueryStateHelper.mock`, `assertThrows` to a test helper). It was exempt from
the static-import check because its name starts with `lsp_`. Now the target
must be declared by the class the static import names (explicit or `.*`):
2,978 edges dropped, the 2 left are right, Java calls 96% -> 97% confirmed.
This matters most without bytecode, where those edges stayed.

`lsp_constructor_synth` showed 0% on 121 edges. They looked right at first
(`new TransactionId(...)` to a constructor `TransactionId.TransactionId`), but
neo4j has two `TransactionId` types and the edge went to the other one: a
constructor matched by the class's simple name. The class must now be the
one the caller's imports and package resolve the name to; all 121 dropped.

Dropping Scala `suffix_match` without bytecode (decided from the numbers
above, no new run): of about 54k Scala source edges out of compiled code,
about 30k are right. `suffix_match` holds 24k edges of which 9.7k are right,
so leaving it out would take precision from about 56% to 68% and lose a
third of the right edges (calls found from about 38% to 26%). `usages`
already lists these edges last, marked `name-match`. Kept: a reader can skip
a marked guess, but cannot get back a missing caller.


### Two classes with one FQN (2026-12-07)

neo4j has two `org.neo4j.importer.ImportCommandTest` classes. The merge took
the type node with the lowest node id for a class name, and node ids change
between full indexes, so the class file landed on either type: Java calls
without a caller node were 141 in one run and 663 in the next.

Now, when two types share a name, the merge takes the one whose source path
shares the most leading directories with the class file's output directory,
then the smallest path. Checked on a two-module fixture (same `p.T` in `a/`
and `b/`): with only `a/target/classes` the compiled edges go to `a`'s type,
with only `b/target/classes` to `b`'s. On neo4j, two full indexes: Java
calls without a caller node 125 and 125. Still open: only the first class file of a name is read, so
the second module's type keeps source edges only.

### JDK seed: java.net.http (2026-12-07)

`HttpClient`, its builder, `HttpRequest`, its builder and `HttpResponse`
are now in the indexer's JDK seed (`java_stdlib_data.c`). On neo4j,
`HttpResponse.body()` alone was 132 missed calls. Checked on a fixture with
a project method also named `body()`: the old indexer drew a source call
from `r.body()` to it, the new one draws none. Not measured on neo4j.

### Generated sources (2026-12-07)

The indexer skipped every `target/` directory, so sources generated at
build time (annotation processors, protobuf, parsers) were not in the
graph. It now walks a `target/` that holds `generated-sources` or
`generated-test-sources`, and in it only those two, even when `.gitignore`
lists `target/`. Checked on a fixture: a generated class is indexed and a
call to it resolves, a stray file elsewhere in `target/` is not, and a
`target/` without generated sources is still skipped. Gradle's
`build/generated` is not handled. Not run on neo4j.

### A second Java project: commons-lang (2026-12-07)

apache/commons-lang at HEAD (1,591 classes, `mvn test-compile`, one run),
Java from source against the compiler:

| | found | confirmed | compiler edges |
|---|---|---|---|
| calls | 98.6% | 97.0% | 16,879 |
| reads | 98.0% | 97.4% | 4,895 |
| writes | 99.1% | 97.3% | 2,083 |
| supertypes | 97.7% | 99.8% | 599 |

Found is higher than on neo4j (calls 95.8%), confirmed lower (99.4%). The
wrong calls are mostly name guesses: `suffix_match` at confidence 0.5 has
338 edges at 38% confirmed, `unique_name` 168 at 44%, `lsp_outer_dispatch`
35 at 26%. On neo4j `unique_name` was 89%. The resolver's guesses are tuned
to neo4j; the type-based strategies (`lsp_type_dispatch` 7,594 edges,
`lsp_static_call` 5,199) are at 99.9% on both. Indexing took 18 s.

### Library types from the Maven classpath (2026-12-07)

When the repository has a `pom.xml`, `index` runs `mvn
dependency:build-classpath` (test scope, every module, offline first),
caches the jar list until a pom.xml changes, and reads each jar's class
headers with plain `javap` (kind and supertypes, no bytecode, cached per
jar). Library supertypes then join the walk the JDK types already had.
`--no-libs` turns it off.

On neo4j: 466 jars, 117,021 library types, 2,903 library supertype
edges; javap took 204 s on the first run (cached after, 0 s), Maven 6 s.
On commons-lang: 23 jars, 6,605 library types, 4 s for Maven and 16 s for
javap on the first run. 13 library supertype edges, for example
`BeforeEachCallback EXTENDS Extension`, so the project's three JUnit
extensions now show up under `Extension`; before, none did. Calls and
the accuracy numbers are unchanged.

Library jars are kept apart from the project's classes on purpose. Passing
them as `--bytecode` (which the docs said works) made things worse on
commons-lang: compiler-added calls fell from 19,238 to 11,264, because a
call into a library class that is "known" but has no graph node is
counted as compiler-generated and dropped instead of becoming an external
edge. And commons-text bundles commons-lang3, so a jar can carry the
project's own class names. Gradle is not handled, and `--bytecode` with
library jars still has this problem.

### Java misses, 2026-12-07

neo4j at HEAD, one run each, calls found / confirmed against the compiler:

| change | found | confirmed |
|---|---|---|
| before | 95.84% | 99.44% |
| `HttpResponse.body()` returns its type argument | 95.84% | 99.44% |
| inherited overloads in one class resolve | 96.09% | 99.48% |
| a generic method's type variable from the other arguments | 96.11% | 99.49% |

- Inherited overloads: `lsp_inherited_dispatch` gave no answer when the
  nearest supertype declared two methods of the name with the same argument
  count (`AbstractLogProvider.getLog(Class)` and `getLog(String)`). Overloads
  in one class are one graph node, so the choice cannot be wrong; only a
  distinct overload in another class still blocks. 979 more edges, still
  100% confirmed. Missed `getLog` calls 87 to 4, `Log.warn/debug/error/info`
  252 to 83. This was the "Logger overloads" item; the overload mix-up
  (`InternalLog` where javac says `Log`) was 22 of the 252.
- JDK seed: of the top missed callees none was a JDK type left out of the
  seed after `java.net.http`. `response.body().data()` misses went 53 to
  48; the rest have `var response = client.call()`, a generic return
  through `var`.
- `unique_name` wrong edges (195 on neo4j Java): the ones read are calls on
  library receivers guessed onto the only project method of that name, for
  example AssertJ `assertThat(x).isLessThan(y)` onto
  `KernelVersion.isLessThan`, a buffer's `writeInt` onto
  `PackstreamBuf.writeInt`. With class files they are dropped; without,
  they stay.
- Generic method inference: a lambda passed as `Consumer<T>` next to an
  `Iterable<T>`, `T[]` or `T` argument now gets that argument's (element)
  type, so `Iterables.forEach(nodes, n -> n.getId())` resolves. The
  registry keeps type variables as unknown types, so this goes by position
  and needs all candidate arguments to agree. 21 more type-resolved edges
  on neo4j, +0.02 points. Of 7,208 remaining Java call misses, 951 are on a
  line with a lambda; a sample of 14 shows no common shape (lambdas passed
  to AssertJ and library methods, project SAMs through
  `executeTransactionally`, generic getters like `this.getDecoder()`).
- `CODEGRAPH_DUMP_DROPPED=file` writes the dropped guesses (strategy,
  confidence, file, line, caller, callee) for reading.

### Library jars: fixed, and opt-in (2026-12-07)

- Jars given with `--bytecode` none of whose classes is a source type are
  now read as libraries (types and supertypes only). On commons-lang with
  its 23 dependency jars: compiler-added calls 19,237, the same as without
  the jars (11,264 before the fix), plus 13 library supertype edges; 21
  jars counted as libraries, the 2 that bundle copies of the project's
  classes stay (the project's class directories come first).
- Reading the Maven classpath is opt-in: `index --libs`. It says that it runs
  `mvn dependency:build-classpath` and writes `target/codegraph.cp` in each
  module; `refresh` keeps the option.

### Gradle: generated sources and library types (2026-12-07)

The walk now treats a Gradle `build/` like a Maven `target/`: a `build/`
that holds `generated` is walked, and in it only `generated`. `--libs` on a
Gradle build (no `pom.xml`, a `build.gradle[.kts]` or `settings.gradle[.kts]`)
runs `./gradlew` (or `gradle`) with an init script that adds a task printing
each project's `testRuntimeClasspath` and `runtimeClasspath`; the build files
are not changed. Offline first, online if that fails, cached until a build
file (including `gradle.properties` and `libs.versions.toml`) changes. The
jars go through the same javap cache as Maven's.

Checked on one fixture (Gradle 8.14, one module, Guava): a class in
`build/generated/sources/...` is indexed and the call to it confirmed by the
compiler, a file in `build/tmp` is not; 6 jars, 1,913 library types, the
Gradle call took 1 s with a warm daemon. Not run on a real Gradle project.
Open: a `build/generated` in a non-JVM repository is now walked too; older
Gradle versions with other configuration names are untested.

### Only JVM files declare types (2026-12-07)

The indexer also parses XML, YAML and scripts, and returns an XML element
as a `Class`. The export wrote those as `:Type:Class` nodes without a
language label: on apache/commons-cli 260 of 368 non-external types were
elements of `pom.xml` and the site's XML (`pom.groupId`, `properties`,
`body`). The export now takes types, methods and fields from JVM source
files only. commons-cli after the fix: 108 types, all Java, equal to
`classes_matched_to_types`; 4,482 nodes instead of 4,801; the
source-against-compiler line is unchanged (calls 98% found, 99%
confirmed). `test_stale_class_files` has a `pom.xml` and fails without the
fix. Not re-indexed on neo4j, so its node counts elsewhere in this file
are from before and include such nodes.

### `usages`: number of calls per caller (2026-12-07)

The `calls` column counted edges, and there is one `INVOKES` edge per
caller and callee, so it said 1 next to `site` values like `329,337,341`.
It now shows the number of call sites. The note under a cut-off section
said "1 more rows not shown" whatever the real number, because the query
asks for one row past the limit; it now says "more rows not shown". The
other thing seen in the onboarding run, caller counts merged across
overloads (a constructor with 36 callers), is the one-node-per-overload
limit: the answer says "2 overloads share this node" and has an `overload`
column per caller. Checked on commons-cli.

## Dependency injection and reflection (2026-12-07)

One run per repository, on the built checkouts named below. The numbers
come from `codegraph/eval/wiring_report.py` (class files only) and from the
`wiring:` line that `codegraph index` prints.

### What the class files say

`cg_bytecode.py` read calls, field access, supertypes and flags. It now
also keeps, per class, field and method (parameters included), the
annotations with their values, the generic signature where one matters,
and for every call the class literals and name-like string constants that
reach it as receiver or argument. The constants come from one linear pass
over each method's instructions with a stack of values; the stack is
forgotten at jumps, so a constant picked by a conditional is not seen. A
string counts as name-like when it has no whitespace, which keeps messages
out. For a handful of calls that hand an object to a container
(`satisfyDependency`, `toInstance`, `registerSingleton` and the like) the
static type of the argument is kept too: from a `new`, a field, a return
type, a cast or the local variable table.

Cost on neo4j's kernel module (1,465 classes, two runs each, one thread):
4.9 s before, 5.0 s after; the cached result grew from 4.9 MB to 5.1 MB.
The analysis of all of neo4j takes under 3 s on top of the merge.

### Repositories

| repository | commit | what it uses | classes |
| --- | --- | --- | --- |
| neo4j/neo4j | 2994b43b | its own `Dependencies` resolver, `@Context` in procedures, a test `@Inject`, `Services` over `ServiceLoader`, Guice in one Scala test module, Java and Scala | 30,279 |
| spring-projects/spring-petclinic | 1a87d29 | Spring Boot, Spring Data | 53 |
| spring-petclinic/spring-petclinic-rest | 476026a | Spring Boot, three repository implementations chosen by `@Profile` | 145 |
| playframework/play-samples, `play-scala-starter-example` | 4d3b2a8 | Play with Guice, Scala | 28 |
| the same, `play-java-starter-example` | 4d3b2a8 | Play with Guice, Java | 28 |
| the same, `play-scala-rest-api-example` | 4d3b2a8 | Play with scala-guice (`bind[A].to[B]`), Scala 2 | 35 |
| the same, `play-java-dagger2-example` | 4d3b2a8 | Play with Dagger 2, Java | 36 |

The neo4j build needs `mvn install` (a shaded Lucene jar is made at
package time) and `MAVEN_OPTS=-Xss64m` for the Scala 3 compiler. The Play
samples build with the sbt launcher jar from Maven Central.

### Injection points and their providers

An injection point is an annotated field, constructor, method or
parameter (`@Inject`, `@Autowired`, `@Resource`, `@Context`, ...), the only
constructor of a Spring component, the parameters of a `@Bean` or
`@Provides` method, or a call that asks a container by class literal
(`getBean`, `getInstance`, `resolveDependency`, `ServiceLoader.load`, ...).
A provider is a component class, a `@Bean`/`@Provides` method, the target
of `bind(X.class).to(Y.class)` or `@ImplementedBy`, a registered instance
whose static type is known, a `META-INF/services` entry, or, last, a class
whose generic supertype names the type (`FooProvider implements
Provider<Foo>`). A provider fits when its type is the requested type or a
subtype of it.

| repository | injection points | one provider | several | none |
| --- | --- | --- | --- | --- |
| neo4j | 2,588 | 1,871 | 449 | 268 |
| spring-petclinic | 19 | 13 | 0 | 6 |
| spring-petclinic-rest | 79 | 46 | 8 | 25 |
| play-scala-starter-example | 15 | 5 | 0 | 10 |
| play-java-starter-example | 12 | 5 | 0 | 7 |
| play-scala-rest-api-example | 32 | 9 | 0 | 23 |
| play-java-dagger2-example | 12 | 4 | 0 | 8 |

In the Spring and Play repositories every injection point without a
provider asks for a library type (`DataSource`, `EntityManager`,
`ControllerComponents`, `MockMvc`): the framework's own configuration
provides it, and library jars are not read for annotations. All requests
for a project type have a provider. The 8 with several in
spring-petclinic-rest are the repositories with a JDBC, a JPA and a Spring
Data implementation; the edge carries each candidate's `@Profile`.

neo4j, by how the code asks (main and test code apart):

| how | where | points | one | several | none |
| --- | --- | --- | --- | --- | --- |
| `@Inject` field (JUnit extensions) | test | 1,534 | 1,183 | 255 | 96 |
| `resolveDependency(X.class)` | test | 639 | 462 | 108 | 69 |
| `resolveDependency(X.class)` | main | 159 | 121 | 31 | 7 |
| `@Context` field (procedures) | main | 66 | 53 | 0 | 13 |
| `@Context` parameter (JAX-RS) | main | 59 | 0 | 0 | 59 |
| `@Context` field | test | 41 | 12 | 12 | 17 |
| `Services.load*(X.class)` | main | 38 | 16 | 18 | 4 |
| `@Inject` constructor (Guice) | main | 15 | 15 | 0 | 0 |

(Eight smaller rows left out.) What made the difference on neo4j:

- The resolver's providers are objects, not class literals:
  `satisfyDependency(obj)`. Of 181 such call sites the argument's type was
  known at 97 from `new`, fields and return types, and at 177 with the
  local variable table.
- The test `@Inject` fields are filled by JUnit extensions such as
  `TestDirectorySupportExtension extends StatefulFieldExtension<TestDirectory>`.
  Reading the type argument of such classes took the fields without a
  provider from 778 to 88 of 1,526.
- Main code is not wired to what tests register: with that rule the main
  `resolveDependency` sites with several providers went from 44 to 31.
- JAX-RS `@Context` parameters get their values from the server, nothing in
  the repository declares them.

Scala type arguments are not class literals at the call. `bind[A].to[B]`
with a `ClassTag` (Scala 3 fixture) passes `A.class` to `ClassTag.apply`
just before the call. With a Scala 2 `TypeTag` (scala-guice in
play-scala-rest-api-example) the name is a string inside a generated
`Module$$typecreator1$1` class; reading it there resolved the one binding
of the sample (`PostRepository` to `PostRepositoryImpl`). Only plain
classes are read this way, a tag of a generic type is skipped. The Dagger
sample needed nothing new: its `@Provides` methods and `@Inject`
constructors are in the class files as annotations. Dagger `@Binds`,
Guice multibinders and Spring `getBean("name")` are covered by the unit
fixture only, no sample repository uses them.

"Several" is often the honest answer on neo4j: the same type is registered
per database and globally, or under an interface and its implementation.

### Reflection

Call sites of the JDK's reflection API in neo4j, and those whose class and
name arguments are constants:

| API | sites | constant |
| --- | --- | --- |
| `Class.forName` | 25 | 15 |
| `Class.getMethod`, `getDeclaredMethod` | 35 | 16 |
| `Class.getField`, `getDeclaredField` | 17 | 2 |
| `Class.getConstructor`, `getDeclaredConstructor` | 32 | 0 |
| `ClassLoader.loadClass` | 5 | 1 |
| `MethodHandles.Lookup.find*` | 6 | 2 |
| `Atomic*FieldUpdater.newUpdater` | 6 | 6 |
| all | 126 | 42 |

Of the 42, 26 name a project class or member and 16 a JDK or library one.
The other repositories have no such call. So the JDK API is the small
part. Most reaching by name goes through something else:

| kind | edges in neo4j | what it is |
| --- | --- | --- |
| `annotation` | 1,730 | an annotation names a class or a method a framework then uses: `@MethodSource("factory")` 1,027 facts, `@EnumSource(X.class)` 392, `@ExtendWith(X.class)` 143 |
| `class and name` | 126 | a call passes `X.class` and the name of a member of `X`: neo4j's code generator (`methodReference(Owner.class, ..., "name")`), `getFieldOffset`, `getVarHandle` wrappers |
| `class name` | 55 | the full name of a project class as a string argument |
| JDK API | 25 | the table above, project targets, one edge per caller and target |
| `config` | 16 | the full name of a project class in a pom, a launcher script or a configuration file |

Two rules were needed to keep `class and name` honest, both found by
reading the samples: a setting named after the field it is stored in
(`static final boolean x = flag(X.class, "x", ...)`) is not a lookup, and
with several class literals the first one that has the member is the
owner. In spring-petclinic-rest the same rule finds
`validator.validateValue(Person.class, "firstName", ...)`.

### In the graph

`cg_wiring.py` turns the facts into edges after the bytecode merge:
`INJECTS` (injection point to requested type), `WIRED_TO` (injection point
to provider, with the number of candidates), `PROVIDED_BY` (a declared
binding) and `REFLECTS`. neo4j: 2,557 `INJECTS`, 3,017 `WIRED_TO`, 228 new
`PROVIDED_BY`, 1,952 `REFLECTS`. None of them is an `INVOKES` edge, so
`path` does not follow them. `usages` lists them for a method, type or
field, and when a method has no callers it names its annotations
(`@GetMapping`, `@Bean`) as the likely reason.

### Guesses, and a comparison with grep (2026-12-07)

The idea: a site that does not fully resolve still says something. Keep it
as an edge with a `certainty`, and let `usages` list the narrow guesses and
only count the wide ones. One run on neo4j (commit 2994b43b), samples read
against the source.

What was added, with the edges it gave on neo4j:

| guess | rule | edges |
| --- | --- | --- |
| member name without a class | `x.getClass().getMethod("name")`: members of that name. `likely` if the declaring class is one the calling method touches, else `suspected` with `fanout` = how many members share the guess. Not kept above 30. | 52 (1 likely) |
| class without a member name | `X.class.getMethod(dyn)`: an edge to `X`, kind `some member` | 2 |
| handed to reflective code | `X.class` passed to a project method that takes a `Class` and looks members up on it. Not when a class passes itself. | 21 |
| members listed | `X.class.getDeclaredFields()` and the like, on a constant class (not a guess) | 6 |
| subtype for an injection point | no declared provider and the requested type is abstract: its concrete project subtypes, up to 10. `likely` when there is one. | 30 (18 likely) |

Of the 19 JDK sites with a name and no class: 1 resolved near, 10 by name
alone, 7 name nothing in the project, 1 fits more than 30 members. The
fan-out is two-humped: 1 to 4 members or 6 and more. `usages` lists a
guess shared by up to 5 members and prints one line with the count for the
rest (`suspected=true` lists them); of the 52 edges 33 are behind that
line. Without the rule against a class passing itself the third row was
226 edges, 197 of them `shallowSizeOfInstance(Self.class)` in a static
initialiser.

Read against the source: `NeoBootstrapper` calls
`bridge.getMethod("setInstantiationContext", ...)` on a class loaded by
name; the one member of that name is the right one. `getDeclaredField(
"globalPageCache")` fits two classes, one right, one wrong, both shown as
suspected. `getDeclaredMethod("load")` in `HeapAllocation` fits 21 project
methods and means none of them (the class is a JDK one): counted, not
listed. The subtype guesses (14 sampled) are plausible by name, such as
`ActorImpl` for `@Inject Actor` in tests and `CommunityNeoWebServer` for
`AbstractNeoWebServer`; they were not read against the source.

Would grep have found it? For each edge, whether the file of the using
side contains the target's simple name as a word, and in how many source
files that word occurs (`codegraph/eval/wiring_vs_grep.py`, over the
`.java`, `.scala` and `.kt` files):

| edges | count | name is in the using file | files with the name, median | 90th percentile |
| --- | --- | --- | --- | --- |
| `WIRED_TO`, one declared provider | 1,824 | 9% | 18 | 27 |
| `WIRED_TO`, one of several declared | 1,193 | 8% | 7 | 115 |
| `WIRED_TO`, subtype guess, one | 18 | 44% | 3 | 5 |
| `WIRED_TO`, subtype guess, several | 12 | 0% | 4 | 31 |
| `REFLECTS`, annotation | 1,730 | 100% | 11 | 484 |
| `REFLECTS`, class and name | 126 | 98% | 53 | 1,494 |
| `REFLECTS`, JDK API, constant | 25 | 100% | 9 | 246 |
| `REFLECTS`, JDK API, guessed | 52 | 100% | 219 | 259 |
| `REFLECTS`, handed to reflective code | 21 | 100% | 4 | 42 |

So the two kinds differ. For injection the using file does not name the
provider in nine cases of ten: a grep for the implementation's name cannot
find who gets it, and that is 3,000 edges. For reflection the name is in
the file by construction (it is a string constant there), so grep finds
the site; what the graph adds is that it is one site and not one of the 11
to 219 files where the word occurs. A grep for the quoted string would be
narrower than the word count used here; that was not measured.

Where it stands: the guesses are cheap and few on neo4j (107 edges next to
5,000 named ones). The weight is in the edges that already resolved;
labelling them (`wired`, `candidate`, `named`) in `usages` is the part an
agent will meet most often. The cut-off of 5 comes from this one
distribution.

One question to an agent (Sonnet, headless Claude Code, one run per row):
"I am about to change `CommunitySecurityLog`; list every non-test method
that gets an instance from the resolver or by injection, possibly by
asking for a supertype, and where it is registered." Seven methods ask
`resolveDependency` for `AbstractSecurityLog`, five in Java and two in
Scala (`classOf[AbstractSecurityLog]`). `usages` on the class lists all
seven under "Wired in where a supertype is asked for".

| setup | sites found | tools | time |
| --- | --- | --- | --- |
| search and file tools only | 5 of 7 | grep with `*.java`, read | 23 s |
| graph available | 5 of 7 | grep, read; no graph call | 21 s |
| graph available, the tool descriptions say `usages` covers this | 5 of 7 | grep, read; no graph call | 21 s |
| graph available, prompt starts "Start with the codegraph usages tool." | 7 of 7 | `usages` twice | 14 s |

The misses are the two Scala sites: the agent searched Java files only. In
two further runs the graph tools failed (my setup: the shared graph
server could not start in the container, then a half-finished rebuild);
the agent fell back to grep without the file filter and found all seven.
So grep can find them and the graph has them; what decided the answer was
whether the agent asked the graph, which it did only when the prompt said
so. That matches "Trial: prefer codegraph". The first hinted run gave the
start line of each method instead of the call line; `WIRED_TO` carries the
line of the injection point or lookup since then.

Since the overload split (same day) an edge to or from a method with
overloads is on every overload of that name: the wiring pass names
methods, not descriptors.

### What it does not see

- A class or member name put together at run time: 84 of the 126 JDK
  reflection sites in neo4j. Where half of it is constant there is a guess
  (see above); a reflective call with nothing constant leaves nothing.
- Providers inside libraries (Spring Boot auto-configuration). Library jars
  are read for type headers only.
- Which of several candidates wins where a profile, a condition or the
  order of registration decides.
- Bindings in Spring XML or in generated code that is not compiled into the
  class directories; Play's generated router is seen only as class names in
  strings.
- Proxies and aspects.
- Files edited since the build: these edges come from class files only.
- Which overload: a constructor injection or a reflective lookup of an
  overloaded name is on all overloads.

## Hardening on larger repositories (2026-12-07)

One pass, to find what breaks before other people try it. Everything here
is from one run.

### Repositories

| repository | language | class files | nodes | relationships | index |
|---|---|---|---|---|---|
| neo4j (2994b43b, partly built) | Java, Scala | 298 class directories; 2,023 source files have none | 241,624 | 1,961,952 | 201 s |
| Apache Pekko 1.1.3 | Scala, Java | 9 released jars as `--bytecode`, no build | 99,861 | 591,058 | 61 s |
| Gatling 3.13.5 | Scala, Java | 12 released jars, no build | 17,092 | 91,522 | 8 s |
| jackson-databind 2.18.2 | Java | built with Maven | 30,974 | 254,759 | 18 s |
| play-samples | Java, Scala | a few samples built | | | |
| spring-petclinic, spring-petclinic-rest | Java | built | | | |

Times are on four cores in a container, with nothing else running. Released
jars from Maven Central next to the source of the same tag work as class
files: on Pekko 6,255 of 8,375 classes matched a source type. Tests and
modules without a jar stay source-only. Three repositories could not be
built here (guava wants a JDK 27 toolchain, jackson master wants snapshot
parents, Pekko's sbt build wants a blocked repository), which is how the
jar route came up.

### Method

1. A smoke script that calls every tool about 400 times per repository with
   symbols picked from the graph, odd arguments included, and flags
   exceptions, "internal error", empty answers for symbols that exist and
   answers above 100,000 characters.
2. 25 small questions over all the repositories (callers of one overload,
   subtypes and where they are created, writers of a field, a call chain,
   what a signature change touches, what a container injects), each given
   to a headless agent (Sonnet) with the instruction to use the graph tools
   first and to say when it fell back to grep. The transcripts were read
   for wrong answers from the graph, for calls that failed, and for places
   where the agent went to grep.

### What it found, all fixed

Crashes and failed calls:

- `find`: an IndexError on substring and full-text matches of methods;
  parentheses in the query broke the full-text search; a parameter list
  was applied after the row limit; library members came before the
  repository's own.
- Agents write `query`, `name` or `target` for `symbol`, and `source` and
  `target` for `from` and `to`. All accepted now.
- An error that is not a wrong argument is written with its traceback to
  `.codegraph/errors.log`. The shared server's bare "internal error" names
  `server.log` and the memory setting.

Wrong or missing edges:

- neo4j, modules without class files: compiled code calling into them got
  an external twin of a type the graph has, so `usages` on the source type
  missed those callers. 56,686 such calls now land on the source type.
  11,310 of them are the `apply` of a case class and are `CREATES` edges;
  13,635 are other members the Scala compiler writes (`unapply`, `_1`,
  `copy`, default arguments) and are counted, not linked; 281 name a
  member the source does not have.
- A Scala supertype the source parser resolved to the wrong type of the
  same name: 150 `EXTENDS` and 31 `IMPLEMENTS` edges between compiled types
  on neo4j that the class files do not have are dropped.
- A chained Java call is recorded at the line its statement starts on, so
  its argument count was not read and it pointed at every overload. On
  Pekko 13 two-argument calls were listed as callers of a three-argument
  overload.
- A compiled Scala call to a method with a context bound or an implicit
  parameter list (`def f[T: ClassTag](a: A)`) has one more parameter in
  the class file than in the source and was put on every overload: both
  `DynamicAccess.createInstanceFor` overloads showed the same 30 callers,
  now 3 and 28.
- One overload calling another in a file without class files had no edge
  at all (caller and callee share a name): 843 such edges on Pekko, 263 on
  jackson-databind.
- A call between overloads made from inside a Scala lambda was dropped by
  the merge.

Slow:

- `usages` on a method took about 3 s on Gatling, the smallest of the
  graphs, and the smoke run there looked stuck. One statement,
  `(m)-[:OVERRIDES]->+(s)<-[:INVOKES]-(c)`, is planned badly by Relate as
  one pattern and is immediate as two `MATCH` clauses. After the change
  the 398 calls take 13 s on Gatling, 25 s on jackson-databind and 73 s on
  Pekko. On neo4j they take about 4 minutes with a 2 GB cap on the graph
  process, where 3 broad `find` calls died of the cap; with the default
  cap those answer.

Answers that sent the agent to grep:

- `(Class, String)` did not match `(Class[T], String)`; `Outer.Inner.X`
  with its package did not find `Outer$.Inner.X`.
- `usages` context for `f(a) { block }` in Scala showed a line inside the
  block, since that is where the compiler puts the call.
- `path` to a type ended at any of its methods and passed the place where
  the type is created, which was the question. It ends there now.
- Constructor overloads were not told apart in the field sections of
  `usages`.
- `impact` takes a symbol, not only a diff.
- A guess by name with one candidate was labelled `suspected`; it is
  `likely`.
- Nested Scala type arguments printed cut (`Command[A]]`).

### How the questions went

In 13 of the 25 the agent used the graph tools only; in 12 it also read
files or grepped. A run took 6 to 45 seconds. An answer from the graph
alone was not always right before the fixes above (the wrong supertype,
the unnamed constructor overloads). Of the 12 with a fallback, 7 were to
confirm a line or to fill a gap that is fixed above, and in 5 the graph
could not answer:

- callers of one overload from code without class files: a Scala module
  of neo4j that is not built, and Pekko's Java tests, which are not in the
  released jars. Name matches only;
- a Dagger module (Play sample): not supported, and the sample was not
  built;
- a Play route to its controller: the agent did not ask, and went to
  `conf/routes`;
- a reflective `getConstructor().newInstance()` at the end of a chain
  (Gatling): the agent grepped for it.

On petclinic the graph said, rightly, that a Spring Data repository has no
implementation in the repository; what stands behind it at run time the
agent said from its own knowledge.

Open points from this pass are in TODO, "After the hardening pass".

### Second pass: more repositories, until the questions stopped finding things (2026-12-07 and 2026-12-08)

Eight repositories added, all from a release tag with the released jars as
class files and no build. One run each, four cores.

| repository | language | nodes | relationships | index |
|---|---|---|---|---|
| guava v33.3.1 | Java | 82,323 | 544,741 | 48 s |
| moshi 1.15.1 | Kotlin, Java | 3,615 | 23,916 | 3 s |
| okhttp 4.12.0 | Kotlin | 11,219 | 65,893 | 6 s |
| exposed 0.56.0 | Kotlin | 12,001 | 74,816 | 10 s |
| kotlinx.coroutines 1.9.0 | Kotlin | 13,071 | 95,046 | 5 s |
| ktor 3.0.1 | Kotlin | 24,872 | 154,929 | 9 s |
| zio v2.1.13 | Scala | 23,546 | 174,656 | 26 s |
| cats v2.12.0 | Scala | 14,842 | 98,913 | 7 s |

With the seven from the first pass that is fifteen. After the last change
all fifteen were indexed again: no traceback, and the smoke script (398
calls per repository) flags only the answers it is meant to flag. neo4j
took 219 s to index on that run and Pekko 60 s.

Method: rounds of 8 to 10 new questions to a headless agent (Sonnet, graph
tools first), read the transcripts, fix, index again, next round. About
100 questions after the first 25. The first rounds gave about five things
to fix each, the later ones one or two, and the last round (10 questions)
gave nothing that is not already a known limit in TODO. That is where it
stopped. "Stopped finding" is a statement about these questions and these
repositories, not about the graph.

What it found, fixed unless it says otherwise.

Kotlin:

- A member property was named at file level by the indexer, so reads from
  source and from class files were on two nodes. They meet on one now.
- A property and a method of one name: `usages` answered with the wrong
  one. The name without parentheses is the property, with them the method.
  Left: a constructor property and a method of one name (TODO).
- A call the class files do not have was on every overload. It is bound by
  argument count, counting default values and a trailing lambda.
- The static copy of a default method in `DefaultImpls` was listed as
  another overload.
- `class A : okhttp3.Authenticator` arrived as supertype `okhttp3` and had
  no edge.
- A lambda in the initializer of a top-level property was not part of the
  property, so its reads were lost: `added_READS` on ktor went from 2,200
  to 2,675.
- A call line past the end of the file was reported as "edited since
  indexing". It is the body of an inline function; `usages` says so.

Scala:

- A class file implementing `Order$mcZ$sp` did not implement `Order`:
  implementers of `cats.kernel.Order` went from 17 to 26.
- The parser ends a braceless method on the line the next one starts on,
  and the text rules then read the next method's head as part of it. One
  wrong caller on Pekko led to it; 5,663 method ends are clamped there.
- `import a.b.{` with the selectors on the following lines was read as
  empty, and `import org.apache.pekko` followed by `import pekko.x.Y` was
  not resolved.
- From source alone: calls in class bodies were not read (a test suite is
  mostly that), nor `Obj.method(` where the object inherits the method,
  nor a receiver that is a val of the enclosing type, nor an object named
  with part of its package (`scaladsl.Source.x(`).
- A call the released jar has inlined was dropped together with the guess
  it replaced. It stays, labelled unconfirmed.
- `Type.member` did not find a member the companion object inherits.

The source graph against the class files, before and after these (the
merge's own line, one run each). "Found" is the share of the compiled
calls that the source graph also had, "confirmed" the share of the source
graph's calls that the class files have:

| repository | calls found | confirmed |
|---|---|---|
| Pekko | 32% to 48% | 56% to 66% |
| zio | 34% to 41% | 51% to 52% |
| cats | 23% to 27% | 69% to 75% |
| Gatling | 53% to 56% | 80% to 81% |

For Kotlin the same line reads, at the end: okhttp 60% found and 74%
confirmed, moshi 72% and 97%, exposed 57% and 75%, coroutines 62% and
70%, ktor 48% and 77%. guava (Java): 67% and 95%. In compiled code the
class files supply the rest; these numbers say how much to trust code
without class files, and for Scala that is still weak.

All languages:

- One declaration in several source trees (guava and android/guava, Kotlin
  expect and actual): a jar's classes went to whichever copy came first.
  They go to the tree that fits the jar, source edges to the copy nearest
  the caller, answers say `[copies]`, and `usages` takes a `path` to keep
  to one tree.
- A jar downloaded before the checkout made every source file look edited
  since the build, and those files were then silently treated as source
  only (37 files on moshi). A jar from outside the repository is not
  judged by its file time.
- A call to a library method through a repository type that inherits it
  (`owners.save(x)` on a Spring Data repository) had no edge the type
  could be asked for: 16 such calls on petclinic, 365 on jackson-databind,
  48 on Gatling, 14 on okhttp.
- From source alone a call was kept for one overload of the caller only:
  143 more on Pekko.
- Objects used as values had no edge; they are `USES` with lines.
- Interfaces the parser called classes are relabelled from the class
  files.

Tools:

- `hierarchy` and `usages` on a type list where anonymous subclasses are
  created (class files only), and say when there are none.
- `path` takes `Type.member` where a supertype declares the member.
- `(SerializerProvider, Object)` finds the declared `(SerializerProvider,
  T)`.
- A receiver filter in `usages` dropped every caller from code without
  class files.
- A tool says which arguments it ignored; an empty `cypher` answer names
  relationship types the graph does not have (agents write `CALLS`).

What the last round still showed, all in TODO: `path` does not follow an
object handed to an executor (okhttp, `enqueue` to `AsyncCall.run`);
overrides inside anonymous instances are not `OVERRIDES` edges (cats,
`foldLeft`: the graph lists 3 overriders, grep finds 9 declarations); a
compiled caller listed twice on zio.

### Overrides in anonymous classes and hand-offs in `path` (2026-12-08)

Follow-up on two of those. One run, ten repositories indexed again, no
traceback and a clean smoke run.

- The cats case was two things. Named traits were missing too: a Scala
  trait that narrows a type parameter (`EitherKFoldable extends
  Foldable[EitherK[F, G, *]]`) has `foldLeft(EitherK, ..)` in its class
  file against `foldLeft(Object, ..)`, and the bridge is in the classes
  that mix it in. Such a method now overrides when exactly one supertype
  method of that name fits with `Object` in those places: 222 more
  `OVERRIDES` on cats, none on the other nine. `usages` on
  `cats.Foldable.foldLeft` lists 13 overriders, before 3.
- An override in an anonymous class is an `OVERRIDES_IN_ANONYMOUS` edge
  from the member the class is written in, with the line. The methods a
  Scala class gets as forwarders for every trait it mixes in are left out;
  with them cats had 19,562 such edges, without 2,411. Others: zio 905,
  jackson-databind 145, coroutines 80, okhttp 61, Gatling 45, exposed 34,
  moshi 32, ktor 18. `usages` on `Foldable.foldLeft` lists 28 places.
  The section in `usages` that did this from source text had been dead
  since the first hardening pass (a second function of the same name
  replaced it).
- `path` from `RealCall.enqueue` to `RealInterceptorChain.proceed` in
  okhttp found nothing. It now answers with 2 calls and one hand-off
  through `AsyncCall.run`, and says the hand-off is assumed. The rule: a
  reached method creates an object of a class that extends a library
  type, and that class has a method nothing in the repository calls. How
  often that rule is wrong has not been looked at; it is tried only when
  calls give no chain.
- An anonymous class written at type level (a Scala `implicit val x = new
  Align { }` belongs to the type or the field, not to a method): the edge
  carries the first and last line of each override, and `path` goes on
  with the calls of that type or field that are on those lines. On cats,
  `Align.padZip` to `Ior.right` is found through the instance in
  `OptionInstances`. Checked on that one chain.
- Speed of the tools is unchanged within what one run shows: the 398
  smoke calls on Gatling took 16 s with the tool code from before these
  changes and 17 s after, run one after the other. (An earlier 11 s was
  measured when the machine was doing nothing else.)

## Staleness and refresh

The graph is a snapshot of the working tree, uncommitted edits included, so
"indexed commit differs from HEAD" is not enough. At index time codegraph
records the commit and a content hash of every dirty source file. From that
it can name exactly the files that differ now (committed since, edited,
reverted, new), in about 0.2 s on neo4j.

- Every MCP answer that could be affected ends with a `[stale graph]` note:
  indexed commit against the checkout, the changed files, and which of them
  the answer itself mentions. An agent that edits `A.java` and then asks for
  callers gets told that line numbers and calls in `A.java` may be off.
- `refresh` (MCP tool) and `codegraph refresh` rebuild in the background
  with the options of the last index. Readers keep the old store until the
  new one is swapped in.
- The MCP server starts that rebuild itself when the checkout moves to
  another commit. For uncommitted edits it only reports, unless
  `CODEGRAPH_AUTO_REFRESH=always`.

`impact` (MCP tool) answers the question that comes right after an edit:
it takes the lines that differ from the indexed commit, finds the members
they fall in, and lists direct callers (also those bound to an overridden
supertype method), everything that reaches the change within N calls, the
test files among those and the modules touched. A one-line edit in
`MuninnPagedFile.flushAndForce`: 77 direct callers through
`PagedFile.flushAndForce`, 33 non-test callers in 7 modules and 24 test
files within 3 calls, in about 1 s. The idea is from FalkorDB's Auryn, as is
`codegraph stats`, a local log of which tools agents called, how long they
took and how large the answers were (no arguments or answers are stored).
`impact` has not been through the agent evaluation.

A rebuild is a full rebuild of export and import. Measured on neo4j with
bytecode (4 cores, javap output cached): 1 min 44 s, of which 5 s for the
indexer (it re-parses only changed files), 75 s for the export (22 s of
that git history, 8 s the bytecode merge) and 22 s for the import. A first
index from nothing adds about a minute of parsing and 4 to 5 minutes of
javap. I kept the full rebuild instead of patching the store per file:
cross-file edges are resolved globally in the export, and under two minutes
in the background after a pull is cheap. It is not cheap enough to run
after every edit, which is why uncommitted edits are reported per answer
instead of triggering a rebuild.

### Rebuild speed (2026-12-05)

The numbers above had grown with the accuracy work: 126 s for a rebuild
from an unchanged index on neo4j (export 100 s, import 24 s). A cProfile run
pointed at three things, fixed in this order (one run each, `--reuse-index`):

| Change | Rebuild |
|---|---|
| before | 126 s |
| memoized member lookups in the bytecode merge; one self-call regex scan per file instead of one compiled regex per method name (41,000 compiles) | 111 s |
| memoized declaring-class lookups | 110 s |
| no cyclic garbage collection during the export | 87 s (from 113 s with the same cache format) |
| bytecode cache as `marshal` read with `loads(f.read())` (10 s to 2 s) | 85 s |

The collector was the largest single cost: the export keeps millions of
small objects alive until it ends and the collector rescanned them again and
again. Turning it off for the export changed peak memory from 4.50 to 4.56
GB. Export stats, relationship counts and source accuracy are identical
before and after. The bytecode cache also never removed entries of changed
jars; it had grown to 1.3 GB, half of it stale, and is now pruned.

Peak memory of the export went from 4.55 to 3.64 GB: the 2.6 million call
references read from the bytecode cache are 177,000 distinct strings, now
one copy each (bytecode data 1.67 to 1.01 GB), and the class data is
released after the merge. What remains is spread: the merge's per-edge sets
and indexes, the git step's co-change counter (1.46 million pairs) and the
relationship rows (3.3 million).

With one source file changed: 107 s, of which 19 s indexer, 58 s export and
23 s import. Left: the export's main mapping pass (about 20 s, one large
function), CSV writing (about 8 s), git history parsing (about 5 s; reading
new commits is already incremental) and the import (23 s, one pass in
Relate with nothing to tune).

### Indexer cache on disk (2026-12-07)

`codegraph index --compact` (the default since later on 2026-12-07,
`--no-compact` to keep it) deletes `.codegraph/indexer` after the export
(1.1 GB on neo4j against 76 MB for the graph). `refresh` keeps the option,
and each refresh is then a full index (46 s instead of 19 s on neo4j).
Checked on a small fixture: index, refresh, no indexer directory left.
Nothing else in codegraph reads that directory.

Not done: skipping node_vectors, token_vectors and nodes_fts in the indexer.
`src/pipeline/pipeline_delta.c` reads the vector tables, so dropping them
would need a change to delta indexing, not a flag.

### A build is required (2026-12-07)

For trials: `index` stops when the repository has Java, Kotlin or Scala
sources and no class files, before the indexer runs, and names the build
command for Maven, Gradle or sbt. `--no-bytecode` is the explicit way to a
source-only graph. `--build CMD` runs a build before indexing and is kept
for `refresh` (and for the MCP server's own rebuilds); a failed build keeps
the old graph. Besides files whose class files are older than the source,
the merge now counts files with no class files at all (a module not built);
`index` and `status` report both, by module, and answers that use such a
file end with a `[source only]` note. Checked on a two-module fixture:
refusal without class files, `--build`, an unbuilt module reported, an
edit picked up as a compiled edge by `refresh`.

### `--build` removed (2026-12-08)

`index --build CMD` is gone. It ran a shell command in the repository and
`refresh`, including the MCP server's own rebuilds, ran it again without
being asked. We do not know how a given project builds, so the person
builds; `index` still stops without class files and names a command, and
stale or unbuilt files are still reported. A `build` option stored by an
earlier index is ignored. Checked on a three-class fixture, one run.

### Source calls the class file contradicts (2026-12-08)

Found in a colleague trial on the full neo4j repository (with enterprise,
at 9b58bfc34630). `usages StorageCommand.serialize` listed
`GraphUpdates.java:273` and `:278` as callers of an override. Those lines
call `MutableNode.serialize(long, ctx)`. The receiver is a `var` from a
generic, so the parser fell back to the declared type of the assignment
target (`NodeCommand node = ...`, strategy `lsp_type_dispatch`). The merge
kept that guess as `origin: source` next to the compiled edge.

The merge now drops a source call edge when the class file has a call at
the same line, from the same caller, to a method of the same name, and the
guessed method's type is unrelated: not a supertype or subtype of the
compiled callee's type, not a supertype of the compiled receiver (so
`CountsStore.close` on a `GBPTreeCountsStore` stays), and not a copy of the
same class in another module. On that neo4j, one run: 1,098 edges dropped,
707 of them `suffix_match` edges that were dropped before as name guesses.
The rest: `field_type_hint` 223, `import_map` 44, Scala receiver guesses
about 60, `lsp_type_dispatch` 25. A sample of 10 checked by hand were all
wrong edges. Test: `test_contradicted_source_call`.

`index --reuse-index` with no indexer database left (compact, the default,
removes it) now warns and runs the indexer instead of failing.

## Memory and query speed (2026-12-04)

Each MCP server used to keep its own `relate serve` with the whole graph:
1.86 GB for neo4j with bytecode. Now all MCP servers of a repository share
one read-only `relate serve --http` (`SharedRelate` in `cg_mcp.py`): the first
starts it detached, whoever sees a swapped store restarts it under a file
lock, the last to exit stops it. Three concurrent sessions on neo4j, one
run: 2.0 GB in one process instead of 5.7 GB in three, identical answers. A
reindex during a session is picked up on the next call (checked on a small
repository). `CODEGRAPH_SHARED=0` restores one process per session.

`path` from `CheckPointerImpl.forceCheckPoint` to `FileChannel.force` takes
3.2 s on the current graph (6 calls, 1,766 methods looked at); the 13 s
measured in round three was on a machine running the indexer test suite.
The first call of a session waits for the store to open (6 s on neo4j), or
not at all when the shared server is already up.

## Relate

Works well: bulk import (20 s for 2.7M relationships), read-only opens
without a lease, quantified path patterns, full-text index, Bolt and HTTP
serving for Neo4j Browser, stable under 3 parallel agents.

Issues, in order of how much they cost:

1. **The MCP server's `read_cypher` rejects `CALL { ... }` subqueries** with
   "Only MATCH queries are allowed for read-query", although they only read
   and the CLI runs them. Agents write such queries. Worked around in
   `cg_mcp.py` by falling back to the CLI for that error.
2. **Memory per reader, and no ceiling on a query.** Each process holds the
   whole graph (1.2 GB for neo4j, 1.5 GB with bytecode). One statement an
   agent wrote, `(i:Type)-[:IMPLEMENTS|EXTENDS*1..]-(t:Type)` with no
   direction and no upper bound, grew the process to 11 GB until the kernel
   killed it. Relate has no memory limit per query and the 60 s timeout
   came too late. `cg_mcp.py` now caps the address space of its Relate
   child (half of physical memory by default, `CODEGRAPH_QUERY_MEM_GB`),
   restarts it, and answers with how to bound the path.
3. **Cold open takes 4 to 9 s** per CLI call, so the MCP server keeps a warm
   `relate serve` child process.
4. `relate import` only creates new stores (no incremental update), needs
   string ids, and rejects CSV files with a header but no rows.
5. The `relate` binary does not trust the system CA bundle behind a TLS
   proxy, so extension download fails there.

## Indexer

The patches made to the indexer itself, and the state of its test suite,
are in [INDEXER_PATCHES.md](INDEXER_PATCHES.md).

### What the export has to repair

For JVM code, codebase-memory-mcp as it is today:

- has path-based qualified names, not JVM ones;
- collapses overloads into one node;
- writes `IMPORTS` edges that are not usable (the export rebuilds them from
  source);
- links supertypes, field usage and unresolved calls by simple name, to
  whichever same-named declaration it finds;
- keeps one edge per caller/callee pair, with the line of the first call.

The export fixes the first, third and fourth with package and import
information parsed from source. The second and fifth remain.

### A rebuilt indexer needs an empty cache

The indexer only re-reads files that changed, so after the round-three fixes a
`refresh` kept the old answers. `codegraph index` now notices that the
indexer binary changed and starts from scratch.

## Rust: the source graph against rust-analyzer (2026-12-08)

A first look at whether the graph has a case for Rust. One run on
BurntSushi/ripgrep at tag 14.1.1 (98 `.rs` files, about 50k lines). The
indexer ran on its own (`index_repository`, mode full), not through
`codegraph index`: the export is written for JVM code and was not tried.
The reference is `rust-analyzer scip` (rust-analyzer 1.97.0), read with a
small protobuf reader; a call is a reference to a function or method
symbol, placed in the function whose definition range encloses it. Scripts
were throwaway and are not in the repository.

Cost: `rust-analyzer scip` took 20 s after `cargo fetch`, the indexer
under 3 s.

Calls (`CALLS` edges from `.rs` files, as caller/callee pairs between
functions of the repository):

| | pairs | in SCIP |
|---|---|---|
| indexer, all strategies | 4829 | 67% |
| indexer, `lsp_*`, `qualified_suffix`, `import_map`, `field_type_hint` | 2195 | 97.5% |
| SCIP pairs the indexer has | 3228 of 4545 | 71% recall |
| same, kept strategies only | | 47% recall |

Per strategy, the share of pairs SCIP confirms: `lsp_method_dispatch` 99%
(767), `lsp_direct` 97% (522), `qualified_suffix` 98% (322),
`unique_name` 67% (568), `suffix_match` 34% (1971), `same_module` 25% (95).
The name guesses are the wrong edges: `x.clone()` on a test struct linked
to `ignore::Error::clone`, `serde_json::Deserializer::from_str` to
`Glob::from_str`, `char::from` to a `From` impl in grep-cli. Calls into
std and dependencies have no node to go to, so a guess picks a same-named
method in the repository. The pattern is the one seen for Java ("trust
`lsp_` edges").

Missing calls are mostly method calls on generic or builder receivers
(`ReadByLine::new(..).run()`, `matcher.captures_at`, setters on builders).

Trait impls: the indexer's `IMPLEMENTS` has the named impls of `Sink`,
`Matcher` and `Captures`, but not the blanket ones (`impl Sink for &mut
S`, `Box<S>`, `impl Matcher for &M`). Two crates both define
`RegexMatcher`, which the indexer does not tell apart by name. SCIP has no
`relationships` from rust-analyzer; the trait is only in the symbol string
(`impl#[Type][Trait]method().`). It does resolve derived impls and
operator sugar (`?` to `Try::branch`, `From` conversions).

What it says: a Rust graph from source with only the trusted strategies
is precise but has under half the calls. SCIP is a cheap stand-in for
class files here (seconds, not a build), so the shape would be the same as
for the JVM: parse, then replace with SCIP. Whether that helps an agent on
Rust is untested.

## Rust on Relate: the graph from rust-analyzer (2026-12-08)

After the comparison above, Rust was wired into `codegraph index` with
`rust-analyzer scip` as the compiler layer: nodes and edges for Rust come
from its output, the indexer adds files, git and a source-only fallback.
Tried on ripgrep 14.1.1 and on Relate's own source (the public repository
at v1.4.0, commit 5085467, 2234 `.rs` files, about 713k lines). Everything
below is one run on a four-core container.

Cost on Relate:

| Step | Time |
| --- | --- |
| `rust-analyzer scip` on the main workspace | 203 s, peak about 6 GB, 113 MB output |
| the same over all three cargo roots (main, a lab crate, the fuzz crate) | 478 s |
| first `codegraph index`, rust-analyzer included | 548 s |
| `codegraph index` again with no `.rs` change (output reused) | 73 s |

On ripgrep rust-analyzer took 20 s.

What comes out on Relate: 66,283 nodes and 467,543 relationships. 2223
files from rust-analyzer with 3320 types, 29,605 functions and methods,
14,890 fields, 172,774 calls, 712 trait impls and 7517 derived ones. 11
files are source-only (a feature or cfg that is off); with only the main
workspace given it was 37.

Checks, since there is no second compiler view for Rust:

- `eval/rust_grep.py`: for functions whose name is declared once, the
  lines where grep finds a call against the graph's edge lines. Relate,
  600 names: all 773 grep lines are in the graph; 29 lines are in the
  graph only, functions passed as values. ripgrep, 400 names: 97.9% of
  grep lines in the graph; the rest are grep matching a same-named method
  of a dependency or code under a cfg that is off. Before calls in
  `macro_rules!` bodies were added, those were the misses.
- Trait impls on Relate: 708 `IMPLEMENTS` edges that are not derives,
  against 716 `impl .. for` lines by grep. One trait method checked by
  hand (`PatternStats.label_rows`): 21 overriders, as grep finds.
- `path` from the CLI's `main` to `Vfs::rename` found a chain of ten
  calls through a trait method and its impl.

What had to be worked around in rust-analyzer's SCIP: it marks only
definitions (no write or import roles), has no relationships and no
occurrence for an impl block, so impls and supertraits are read from the
source text between the symbols; derived methods are referenced but never
defined; doc-comment links count as references.

What it says: with rust-analyzer the Rust graph answers the same
questions as the JVM one, for the price of minutes instead of a build.
The gaps at that point were conversions through `.into()` and `?`, `Drop`,
procedural macros, no receiver type on a call, and no agent use. The next
section takes them up.

## Rust: conversions, drops, receivers and a compiler view (2026-12-08)

The gaps the first pass left, taken up the same day on the same Relate
checkout (v1.4.0, commit 5085467) and ripgrep 14.1.1. Everything is one
run unless it says otherwise.

**A second view.** `eval/rust_ir.py` compares the graph with the LLVM IR
of a debug build (`cargo rustc -p CRATE --lib -- --emit=llvm-ir -C
symbol-mangling-version=v0`), which names every function a function
calls directly. It is to Rust what `javap` output is to the JVM graph,
with these differences: a call through `dyn` is not a direct call in the
IR; a call on `T: Trait` is to the impl there and to the trait method in
the graph (counted as agreeing); the build has its own features and cfg;
a call written in a `macro_rules!` body is caller to macro to callee in
the graph (counted as agreeing). Instances of library generics are looked
through three levels, so the `From::from` behind a `?` and the `drop`
behind a scope end count as calls of the function.

| Crates | Callers compared | IR pairs the graph has | Graph pairs the IR has, `dyn` calls left out |
| --- | --- | --- | --- |
| relate-storage, before the inference below | 883 | 1856 of 2004, 92.6% | not measured the same way |
| relate-storage and relate-executor | 5196 | 11,936 of 12,321, 96.9% | 11,936 of 12,040, 99.1% |
| ripgrep: the `rg` binary and six library crates | 760 | 1241 of 1298, 95.6% | 1241 of 1264, 98.2% |

Pairs the graph has as `REFERENCES` (a function passed as a value, 102
on Relate and 6 on ripgrep) are left out of the middle column on both
sides. The ripgrep libraries are mostly generic code that a library build
does not instantiate, so few of their callers can be compared.

What the IR has and the graph lacks, on Relate (385 pairs): 140 derived
methods reached through a collection, 124 calls made inside a library
generic (a callback, an iterator adapter), 43 drops, 41 `Deref` and
`DerefMut`, 9 conversions, 28 other. What the graph has and the IR
lacks, on Relate (299): 195 calls of a trait method, which is `dyn`
dispatch there; 82 from code the build did not have on (rust-analyzer
read it with features the default build lacks); 22 inferred edges (next
table). No call written in the source was found wrong.

**The same measure on the JVM side,** for comparison. With class files
the JVM graph is the compiler's by construction. The number that
compares is the source graph against bytecode: for Java on neo4j 93.8%
of the compiler's calls with 96.2% precision ("Graph accuracy"), for
Scala and Kotlin about half the calls ("Kotlin and Scala"). The Rust
graph is built from rust-analyzer, not from the compiler, and has 96.9%
and 95.6% of the compiler's direct calls with 99.1% and 98.2% of its own
confirmed. So against the compiler's output Rust sits above Java from
source and below JVM code with class files, where the remaining few
percent do not exist.

**Calls nobody writes.** rust-analyzer's SCIP output has the inferred type
of every local variable as text. With the signatures of the functions
called, that gives the type before a `?`, an `.into()` or a method call
and the type of a local at the end of its scope. Checked against the IR
on all nine crates:

| Inferred | Edges in the compared callers | Confirmed by the IR |
| --- | --- | --- |
| `?` to `From::from` | 53 | 49 (the other 4 sit in `#[cfg(test)]` blocks) |
| `.into()` to `From::from` | 31 | 31 |
| a derived method to the same method of a field's type | 67 | 62 |
| a method call through `Deref` | 37 | 28 |
| drop of a local | 23 | 17 |

On the whole of Relate, 43 of the 103 hand-written `From` impls have no
caller in the graph now; it was 62 before. Tried and taken out again
because the IR confirmed only about half: `.clone()` of a collection to
the element's `clone`, drops of what a local's fields hold, and `.into()`
linked by the source type alone when that type is a library's (6 right of
28 on relate-executor). rust-analyzer prints `io::Error` as `Error`, so a
type is picked by the names the file uses. ripgrep has an `Error` in
several crates but converts with `map_err`, so it tested that little: 2
conversions, both right.

**Receiver types.** A call of an impl's method has the impl's type as
`receiver`. For a trait's own method the type of the receiver expression
is worked out the same way: 399 of the 773 such caller and method pairs on
Relate have one; the rest are calls on a generic or `dyn` value or on an
expression the text rules do not follow.

**Refresh.** A refresh no longer runs rust-analyzer: edited `.rs` files
come from source parsing, the others keep their edges, and calls into an
edited file are kept by name. After an edit to one file of Relate the
refresh took 94 s, against 548 s for a first index; all 30 of that file's
symbols were found again and `usages MemoryVfs::rename` listed the same
callers as before the edit, with the `[source only]` note.

**Four agent questions,** each asked once with the `codegraph` commands
described in the prompt and once with grep only (subagents of this
session, same model, no build allowed). Tool calls, seconds and tokens
are as the harness reported them.

| Question | With the graph | Without |
| --- | --- | --- |
| Impls and call sites of the trait method `PatternStats::label_rows` | 21 and 16; 1 call, 24 s, 66k | 21 and 16; 2 calls, 27 s, 73k |
| Impls and non-test call sites of `Vfs::open`, with every other `open` left out | 14 and 9; 4 calls, 37 s, 80k | 14 and 9; 5 calls, 48 s, 81k |
| A call chain from the CLI's `main` to `Vfs::rename` | the ten-step chain; 4 calls, 42 s, 72k | the same chain; 11 calls, 39 s, 82k |
| Functions under `relate-storage/src/vfs` that turn an `io::Error` into the crate's `Error` through `?` or `.into()` | 43; 7 calls, 49 s, 94k | 43; 11 calls, 67 s, 111k |

All eight answers are right and each pair agrees. The 43 are the 40
functions the IR has plus 3 that convert only on another platform; the
agent with the graph used the graph's list as a start, found the 5 it
lacked by reading, and left out the 3 cfg(test) ones. What it says: on
these questions agents get there either way, with a few calls fewer with
the graph and no difference in correctness. That is the result the JVM
side has for questions grep can answer ("What helps: the agent
evaluation"); the JVM questions where the graph did change the answer
(receiver types, overloads, what reaches a JDK method) have no Rust
counterpart tried here. One run per cell.

## Rust and Java measured the same way (2026-12-08)

The section above compared Rust numbers of that day with JVM numbers from
earlier sections. Here both sides are measured with the same steps in one
session: the graph from source against the compiler's output, and the
same five question shapes put to agents with and without the graph.

Repositories: Relate v1.4.0 (commit 5085467) for Rust, and Apache
commons-compress at tag `rel/commons-compress-1.28.0` for Java, with the
released `commons-compress-1.28.0.jar` from Maven Central as the
compiler's output (a Maven build of the checkout was refused by the
session's permission layer; the jar is the build of that tag, and the
index found no class older or newer than its source to complain about).
Test code is not in the jar, so everything below is main code.

**Graph against the compiler.** For Java, `eval/bytecode.py` on a store
indexed with `--no-bytecode`; for Rust, `eval/rust_ir.py` as above. Both
count caller and callee pairs inside the repository.

| | Compiler's calls the graph has | Graph's calls the compiler has |
| --- | --- | --- |
| Java from source, commons-compress (4670 pairs) | 99.4% | 97.7% |
| Java from source, neo4j (earlier section "Graph accuracy") | 93.8% | 96.2% |
| Rust, relate-storage and relate-executor (12,321 pairs) | 96.9% | 99.1%, `dyn` calls left out |
| Rust, ripgrep, seven crates (1298 pairs) | 95.6% | 98.2%, `dyn` calls left out |

The index's own line for commons-compress with the jar says the same in
round numbers (calls 97% found, 98% confirmed; it counts overloads and
JDK callees too). With class files the Java graph then takes the
compiler's edges, so nothing is left to miss; for Rust that step was
added afterwards (next section but one). Java from source also has supertypes at 278
of 278 and field reads at 98.0% found with 81.4% confirmed on this
repository; Rust has no field-read check.

How often run: the Java check once. The Rust check on ripgrep twice, the
second time after deleting the stored rust-analyzer output and indexing
again: the same 1241 of 1298 pairs both times. On Relate the index was
built several times during the day while the inference changed, and the
96.9% is one run of the final code.

**Five questions, both languages, with and without the graph.** Same
setup as above (subagents of this session, same model, no build). The
truth for the Java questions is from `javap` on the jar, for Rust
question 5 from the LLVM IR; neither comes from the graph. Each cell:
answer, tool calls, seconds, tokens.

| Question shape | Java, graph | Java, grep | Rust, graph | Rust, grep |
| --- | --- | --- | --- | --- |
| 1. Implementations and callers of an interface or trait method with a unique name | right (15 and 7); 2, 14 s, 64k | right; 4, 18 s, 63k | right (21 and 16); 2, 21 s, 66k | right; 3, 31 s, 73k |
| 2. The same for a common name (`finish`, `open`), other methods of that name left out | right (15 and 21); 4, 25 s, 73k | right; 4, 28 s, 69k | right (14 and 9); 4, 29 s, 78k | right, counts one call in a test-support crate as well (10); 5, 36 s, 73k |
| 3. A call chain from `main` to a method behind dynamic dispatch | right, 6 steps; 3, 19 s, 67k | the same chain; 3, 15 s, 64k | right, 10 steps; 4, 39 s, 66k | the same chain; 10, 37 s, 79k |
| 4. A question about types: callers of `getName()` on exactly `ZipArchiveEntry`; functions that convert `io::Error` through `?` or `.into()` | right (17 of 17); 10, 41 s, 84k | right; 4, 29 s, 72k | right (43); 10, 58 s, 86k | right (43); 7, 52 s, 95k |
| 5. Everything that reaches a method through direct calls, to any depth (`Inflater.inflate`; `vfs::bundle::write_page`) | right (29 of 29); 10, 122 s, 78k | right (29 of 29); 8, 50 s, 76k | right (24 of 24); 10, 177 s, 77k | right (24 of 24); 10, 45 s, 78k |

The table is the first run of the Java questions and of Rust question 5,
and the second run of Rust questions 1 to 4.

**Second runs.** All five Java questions and Rust question 5 were then
asked a second time, both arms (12 runs). Every answer was right again
and equal to the first run's. Tool calls and seconds, graph then grep:
Java 1: 3, 18 s and 3, 17 s. Java 2: 4, 28 s and 3, 26 s. Java 3: 3, 20 s
and 3, 22 s. Java 4: 5, 37 s and 7, 36 s. Java 5: 8, 89 s and 7, 53 s.
Rust 5: 14, 193 s and 8, 44 s. So every question shape has two runs per
arm in both languages, 40 runs in all, and all 40 answers are right.

**A larger closure (Rust question 6).** Everything in relate-executor that
reaches the private generic `memory::fit_capacity`: 127 functions in the
LLVM IR. One run per arm. Both arms listed 122 functions, found the same
119 of the 127, missed the same 8 and added the same 3. The 8 are reached
through a call on a generic parameter (`P::from_map` in `impl<P:
PayloadProps> Payload<P>`) or through a closure handed to a library
generic, which the IR resolves per instance, which the question as worded
did not clearly include, and which the graph does not have either, with
or without the IR merge; the 3 were not checked. The
answers do not differ; the cost does: with the graph 19 tool calls, 236 s
and 125k tokens, with grep 22 calls, 304 s and 161k tokens.

**Why the graph was slow on closures, and the fix.** The agents with the
graph walked callers one level per query, because `impact` stopped at
three calls and printed counts, and a variable-length Cypher match over
`INVOKES` did not finish on Relate. `impact` now takes `--all` (callers
to any depth, listed by name, also for a JDK or library method) and
`--no-overrides`. The three closure questions asked again with that
command in the prompt, one run each, with the graph only:

| Question | Before, with the graph | With `impact --all` | With grep |
| --- | --- | --- | --- |
| Java 5, 29 methods | right; 10 and 8 calls, 122 and 89 s | right; 2 calls, 22 s, 65k | right; 8 and 7 calls, 50 and 53 s |
| Rust 5, 24 functions | right; 10 and 14 calls, 177 and 193 s | right; 5 calls, 21 s, 69k | right; 10 and 8 calls, 45 and 44 s |
| Rust 6, 127 functions | 119 found; 19 calls, 236 s | the same 119 found; 15 calls, 83 s, 101k | 119 found; 22 calls, 304 s |

What it says:

- Java and Rust behave the same. On every shape both arms are right in
  both languages, with a call or two fewer with the graph on the plain
  questions and no gain on questions 4 and 5.
- Question 5 was chosen as one grep should fail on: a closure of 24 and
  29 functions over several files. It did not fail; the agent traced it
  by hand in 8 to 10 calls, and did the same for 127 functions in 22
  calls. So no question tried in this session separates the arms on
  correctness, in either language; on closures the graph is the cheaper
  way once `impact --all` exists. The earlier JVM result that
  the graph changes answers came from larger repositories and harder
  tasks ("What helps: the agent evaluation"); nothing here repeats or
  contradicts it for Rust.
- On the type question in Java the agent with the graph needed more
  calls than the one with grep: it tried several commands before finding
  the receiver filter. On question 5 the agents with the graph took two
  to four times as long as the ones with grep, in both languages, until
  `impact --all` was added (above).
- A bug seen on the way: a fixture function in a `tests.rs` file that its
  parent includes under `#[cfg(test)]` with a `#[path]` and another module
  name was not marked as test code. The agent left it out by reading the
  file. Fixed after the runs: a file named `tests.rs` or `*_test(s).rs`
  and a module named `*_test(s)` count as test code.

## Rust: the build's calls merged into the graph (2026-12-08)

What Java had and Rust lacked after the section above: with class files
the JVM graph takes the compiler's edges. `index` now does the same for
Rust with the LLVM IR of a debug build (REFERENCE, "Rust"): a call both
have is marked `confirmed`, a call only the build has is added.

| Repository, crates built | Functions in the IR | Confirmed | Added | In the graph, not in the IR | Compiler's calls the graph has afterwards |
| --- | --- | --- | --- | --- | --- |
| Relate: relate-storage, relate-executor | 5953 | 12,096 | 398 | 446 | 12,289 of 12,322, 99.7% (was 96.9%) |
| ripgrep: `rg` and six libraries | 1911 | 1924 | 226 | 126 | 1298 of 1298 (was 95.6%) |

The last column is `eval/rust_ir.py` on the index after the merge, so it
is the merge checking itself; the 33 pairs left on Relate are functions
that share a name with another (cfg variants, several impls), where the
edge went to the other one. "Functions in the IR" is larger than the
callers compared before because generic functions of one crate that
another crate instantiates are in that crate's IR; ripgrep's libraries
are mostly such code. "Not in the IR" is calls through trait objects and
code under features the build did not have on, plus the inferred edges
the build does not confirm (22 on Relate, see above). The index of Relate
with the merge took 93 s with rust-analyzer's output reused; the merge
itself is a few seconds. One run on each repository.

The files above came from one `cargo rustc` per crate. A whole workspace
in one go also works: `RUSTFLAGS="--emit=llvm-ir -C
symbol-mangling-version=v0" cargo build` on ripgrep took 25 s and wrote 33
files, dependencies included, and the index over them gave the same
counts within one (1925 confirmed, 227 added). One run.

The whole of Relate that way: `cargo build --workspace` with those flags
took 2 min 15 s here with the dependencies already downloaded, wrote 305
`.ll` files (292 after keeping the newest per crate) and a 20 GB target
directory. The index over them: 12,384 functions, 23,299 calls confirmed,
1790 added, 790 not in the IR; 120 s in all, against 93 s with two crates.
One run. So "only the crates that were built" is a matter of running one
build command, as "only the classes that were compiled" is for JVM code.

So the state is the same as on the JVM side: rust-analyzer alone gives
what Java from source gives, and with a build's output next to it the
compiler's direct calls are in the graph. What is the same on both sides
and sometimes read as a Rust gap: a call through a trait object is an
edge to the trait method, exactly as a call through a Java interface is
an edge to the interface method (the bytecode says `invokeinterface
Shape.area`, not which class); `usages`, `path` and `impact` go on to the
implementations through `OVERRIDES` in both languages. And the build's
output speaks for what was built: the features that were on for Rust,
the classes that were compiled for the JVM. Differences that remain: the
IR has calls only, where class files also give fields read and written,
supertypes and overrides (rust-analyzer already has those); the IR step
is optional and `index` does not ask for it; and it is one day old,
tried on two repositories.

**A change task on Rust.** On copies of Relate: give the trait method
`PatternStats::label_rows` a second parameter and update every
implementation and call in the repository, test code included, without
running cargo. Scored afterwards by `cargo check --all-targets` on the
three crates that use it. Two runs with the graph (edits in the copy,
graph of the same commit) and two with grep only.

| | With the graph, run 1 and 2 | With grep, run 1 and 2 |
| --- | --- | --- |
| `cargo check`, errors | 0 and 0 | 0 and 0 |
| Implementations and calls changed | 21 and 16, both | 21 and 16, both |
| Files edited | 17, both | 17, both |
| Tool calls, seconds, tokens | 3, 19 s, 70k and 3, 21 s, 69k | 2, 23 s, 65k and 3, 19 s, 68k |

The four results are the same edit, byte for byte. It is the change-task
version of question 1 (a method with a unique name), so it shows that an
agent can finish a Rust change with the graph and that the build accepts
it, not that the graph helps; the JVM change tasks ended the same way
("What helps: the agent evaluation"). A change where the name is common
or the callers are implicit is the one that could separate the arms and
was not tried.

**Scala, measured in the same session** for the third leg of the
comparison: scala-parser-combinators at tag v2.4.0 with the released
`scala-parser-combinators_2.13-2.4.0.jar` (53 Scala files, one run). The
index's line for the source graph against the compiler: calls 48% found
and 71% confirmed, supertypes 69% found, reads 55% found. That agrees
with "about half" from the larger repositories ("Kotlin and Scala"). A
second small one, scopt 4.1.0 against `scopt_2.13-4.1.0.jar` (29 Scala
files, one run): calls 71% found and 86% confirmed, supertypes 95% found. Rust
without a build has 96 to 97% of the compiler's calls, so Rust from
rust-analyzer alone is well above Scala from source, and with a build
both take the compiler's calls.

## Known gaps

As of 2026-12-08. Numbers are in the sections named.

- Overloads are one `Method` node per declaration. A call the compiler
  does not have (no class file, or a file edited since the build) has an
  edge to every overload that takes its number of arguments, in Scala to
  every overload ("One node per overload", "Hardening on larger
  repositories"). JDK and library
  methods are one node per name.
- Java from source misses a few percent of calls: inherited type
  variables, `var` locals, JDK seed gaps and many small shapes ("Java
  misses, 2026-12-07"). With class files this does not matter, except for
  files edited since the build.
- Scala and Kotlin from source alone have about half the calls ("Kotlin
  and Scala", "Scala calls from source", and per repository in "Hardening
  on larger repositories"). The build requirement covers it, except for
  tests when released jars stand in for a build.
- Anonymous classes are not nodes. Where they are created, what they
  override and the hand-off step in `path` come from class files only;
  the hand-off is a guess. A chain from a framework into a lambda
  registered with it is not found.
- Reflection and dependency injection are edges only where the code names
  the class or member in an annotation or as a constant, or as a labelled
  guess, and never calls ("Dependency injection and reflection").
- Rust without a build's LLVM IR: drops are found for locals only, no
  derived method reached through a collection, no call made inside a
  library generic; conversions and receiver types are inferred from type
  text ("Rust: conversions, drops, receivers and a compiler view"). With
  the IR those calls are added for the crates built ("Rust: the build's
  calls merged into the graph"). Either way code under a cfg that is off
  is source-only, and a call through a trait object is an edge to the
  trait method only.
- Gradle: generated sources and `--libs` are checked on one fixture, not
  on a real project ("Gradle: generated sources and library types").
- Class files are assumed to match the checked-out source; only "older
  than the source file" is detected. Kotlin inline calls inside coroutines
  stay unconfirmed.
- Git history in the graph differs from `git log -- <path>` (full history,
  people by email). `CO_CHANGED` only covers changesets of at most 50 files
  with at least 2 shared commits; exact counts need `TOUCHED`.

## Reproducing

How to rerun a batch, which script produces which number, and which paths
the scripts assume: [codegraph/eval/README.md](../codegraph/eval/README.md).
The graph accuracy check alone:

```bash
python3 codegraph/eval/bytecode.py JARS_DIR REPO/.codegraph/graph --repo REPO --out report.json
```
