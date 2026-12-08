# Todo

Open work, in the order it is worth doing. Each item says what we know and a
first step, so it can be picked up without redoing the analysis. Rigor is
light on purpose: one run and a look at the transcripts or numbers is enough
to decide whether an item is worth more.

Add new items in the same shape. When one is done or dropped, move its
conclusion to [FINDINGS.md](FINDINGS.md) and delete it here. Items that are
large and that nothing asks for yet go to [PARKED.md](PARKED.md).

Test repositories: neo4j/neo4j (Java and Scala, the baseline),
scala/scala-xml (small Scala), and the fifteen of the hardening passes
(FINDINGS, "Hardening on larger repositories": tags and how they were
indexed). Costs are guesses in working sessions of a few hours.

## 1. Onboarding and installation

Cost: open; a separate piece of work.

[ONBOARDING.md](../ONBOARDING.md) is a guide a colleague points their agent
at: six steps from picking the repository through install, index, a with-and-without
run of one task of theirs, the personal instruction line and a prompt to
judge usefulness later.

Run once on 2026-12-07 by a subagent in this container, on apache/commons-cli
(87 Java files, one Maven module): all eight steps completed, indexer build
6 minutes on four cores, build and index 12 s. Eleven wording problems came
out and are fixed in the guide. Not covered by that run: the agent restart
in step 5 (checked over stdio instead), the real `~/.claude/CLAUDE.md`, an
agent other than Claude Code, a clean machine (Relate was installed
already), macOS, a Gradle project. The install still builds the indexer from C; a
prebuilt binary per platform would remove the largest step.

First step: one person runs the guide on their own machine and repository,
and sends back the closing summary with its problems list.

## 2. Why the graph does not replace grep: current beliefs, and how we test them

Cost: one session per step. Keep this item as the running note: change a
belief here when a run moves it, and put the numbers in FINDINGS.

How we test (FINDINGS, "The tools as shell commands, against MCP"):
`codegraph/eval/cli_trial.py` on a built and indexed apache/commons-cli,
a headless Sonnet agent, tasks of the shape "add a parameter, pass `false`
in every caller", two runs per cell, scored by compiling. Arms differ in
how the graph is offered (none, MCP, shell command) and in the instruction
(one "prefer" line, one sentence that says when to run `usages`, the
install block). What we read is not the score, which is the same
everywhere, but the transcript: the agent's first command, what the grep
in it looks for, the commands between the answer and the edit, and what
the edit is written from.

Beliefs, strongest first:

1. Grep is enough on the tasks we have. Every run compiles in every arm,
   here and in the neo4j rounds. Nothing pushes the agent off grep, and no
   arm can come out ahead on these tasks. Held since round one.
2. Reach was a separate problem, and the shell command solves it. Told
   when to run `codegraph usages`, the agent ran it in all 28 runs, in
   its first command in 26; through MCP, where the tool must be loaded first, in
   7 of 12. One sentence that names the moment and the command is enough.
   "Prefer codegraph" alone is not, for either.
3. The agent asks both at once, and a better answer cannot change that.
   It writes `codegraph usages X; grep ...` as one command before it has
   seen any answer (26 of 28; in the other two a Grep came first). The grep costs it nothing. Half of those
   greps look at the declaring file, half search for callers.
4. What a better answer does change is the step after. With the
   declaration in the answer, the extra command that printed it went away
   on one task (4 of 4 runs before, 0 of 4 after). With an ambiguous name
   answered per declaration, one run of four asked again for the right
   one; before, none did.
5. The agent edits with `sed` and `perl` patterns over files, written on
   receiver names; a few runs edit by the line numbers of the answer (5
   of 40, all on `build`). Printing the source lines as `grep -n` does, so
   that the answer pipes, changed nothing and costs source under `block`
   and `method` (FINDINGS, "Source lines shaped like `grep -n` output").
   So the shape of the lines is not what holds it back, on these tasks.
6. Agents cut the answer (`| head -50`, 4 of 8 runs on the long one). What
   matters has to be in the first lines.
7. Not known: which source the agent follows when the graph and the grep
   disagree. On these tasks they agree, so the runs cannot say.
8. In bug hunting the agent does not see its questions as structural,
   and a shorter instruction does not change that: the one line that
   points to `codegraph --usage` gave no graph question in six runs (two
   read the usage and stopped there).
   Six runs on three reverted neo4j fixes, with the `install --cli`
   section in place: one graph call (a `find`). It grepped for the callers
   of a method, the writers of a field, the subtypes of a class and the
   maps iterated on the way to the transaction log, each a graph question
   (FINDINGS, "Bug fixes that need exploring", one run per task).

Next steps, in this order:

- Belief 7, which decides whether any of this matters: tasks where the
  grep is wrong or too wide and the graph is right. A method reference
  (`Connection::memoryTracker`, neo4j TO1, failed 2 of 3 in both arms),
  the injection question on `CommunitySecurityLog` (FINDINGS, "Guesses,
  and a comparison with grep"), or call sites whose line shares no
  identifier with the declaration. Needs a built neo4j. CLI arm against
  baseline; read which source the edit follows.
- Belief 3: one arm with a sentence that says the answer is the complete
  list and a grep for callers is not needed. Only to see whether an
  instruction moves the opening command; the sentence is false on a
  source-only graph, so it is not one to ship as it is.
- "Tested by" lists the same tests for every overload of a name, also for
  one without callers (seen on `cli.Util.isEmpty(Object[])`), and it comes
  before the callers. In a cut answer that is what the agent reads first.
  Look at where the TESTS edges come from; put callers first.
- Git worktrees answer `[no index]`: the store is in the main checkout.
  Agents that work in worktrees get nothing (ONBOARDING says so). First
  step: when the directory is a linked worktree without a store, answer
  from the main checkout's graph with the worktree as the source tree, so
  the stale note covers what differs; no rebuild from there.
- A sandboxed agent shell (no network, no background processes) cannot
  reach the graph server. Not tried. ONBOARDING points to `install --mcp`
  for that case.
- The cold-start note on a neo4j-sized graph: not seen yet, the start is
  too short on commons-cli.
- If the CLI holds up: the personal line in ONBOARDING.md becomes the
  `when` sentence, and `install` may default to `--cli`.
- Belief 8 (set aside for now, 2026-12-08): a hook on the agent's grep that answers a grep for a name with the
  `codegraph` command for it. Read whether the first grep becomes a graph
  call, and whether T3 finds the leases.
- Ambiguous names outside `find`: `hierarchy Connection` on neo4j says
  "ambiguous (4 matches)" and lists a Scala test type first (round 5 of the
  bug-fix trial, FINDINGS). `find` now ranks main code and the most used
  first; `hierarchy`, `usages` and `path` do not. First step: use the same
  ranking, and when one match is clearly the main-code one, answer for it
  and name the others on an `[also]` line, as `find` does.
- After round 5 the usage text is not what holds agents back: all runs
  read it, one of six asked the graph anything after. Not yet tried: an
  example in the task text of a question the graph answers and grep does
  not, or a task that can only be done with a graph question.
- The line in the task text is read; in the system prompt or CLAUDE.md
  its place is not tested. Next: the same line in CLAUDE.md, written by
  `codegraph install`, to see whether it is read there as in the task.

## 3. `usages` context: what is left

Cost: one session.

What we know: `usages` shows the source of each call site (REFERENCE,
"`usages`: call sites with their source"). Open after the first step:

- Kotlin and Scala: agents used the snippets on real projects during the
  hardening passes and two wrong lines were fixed (`f(a) { block }` in
  Scala, an inlined Kotlin call). Nobody has read snippets against the
  files systematically. Scala calls without parentheses and infix calls
  are matched by name; how often the stored line and the parsed call
  disagree is not known.
- Overriders and method references get no source, only the line of the
  declaration. Field reads and writes carry lines since the hardening
  pass and are listed with them, without a snippet.
- `path` and `impact` list call sites too and show no source.
- The size limit has not met a method with hundreds of callers. On neo4j,
  `usages` on a widely called method with `context: method` would show
  whether cutting at about 24,000 characters and listing the rest bare is
  usable, or whether the answer should page.
- In both trial runs the agent asked for `context: "line"`. If that keeps
  happening, `line` could be the default, or the description could say
  when `statement` differs.

First step: on okhttp and cats as indexed for the hardening pass, call
`usages` on five methods each and read the snippets against the files.
Then the neo4j fan-out check.

## 4. Overloads: what the split left

Cost: half a session each.

Overloads are one node per declaration since 2026-12-07 (FINDINGS, "One node
per overload"), on the assumption that class files are there. Left:

- **No agent run yet.** The split was checked by reading graphs and tool
  answers. First step: the a296e00e8be task (`PageSwapper.write` loses a
  parameter; three overloads) with the hook, two runs, against the numbers
  in FINDINGS "Grep-hard tasks".
- **Compiled signatures with no declaration** (a case class's own `apply`
  next to hand-written ones, a record's canonical constructor): a call to
  one points at every declaration, 433 call sites on neo4j. First step:
  drop the edge when no declaration takes that number of parameters, and
  read 20 of the rest.
- **Calls the compiler does not have** point at every overload that fits
  (3,906 call sites on neo4j, all `origin` `source` or empty). A Java call
  is bound by its argument count; a Scala call is not (10,065 call sites
  on Pekko with released jars, where tests have no class files; FINDINGS,
  "Hardening on larger repositories"). It did matter there: an agent got
  name matches for the wrong overload twice. First step: count arguments
  at Scala call sites too, and only rule out overloads that take fewer
  parameters than the call writes (defaults and several parameter lists
  make the rest unsafe).
- **Small:** `this(...)` in Kotlin and Scala is an edge only with class
  files; a Scala parameter list of implicits counts in `params` and
  `arity`, so `args` on `usages` counts more than the call writes; a
  graph indexed before the split has no `sig`, and `path` and `impact`
  find nothing in it until it is re-indexed.

## 5. Injection and reflection edges: getting the agent to ask

Cost: one session.

What we know: `INJECTS`, `WIRED_TO`, `PROVIDED_BY` and `REFLECTS` are in the
graph since 2026-12-07, with a `certainty` on guesses (FINDINGS,
"Dependency injection and reflection" and "Guesses, and a comparison with
grep"). A grep for a provider's name misses its users (the using file names
it in 9% of cases on neo4j, one run). On one question an agent found 5 of 7
sites with grep and did not call the graph, also after the tool
descriptions were changed; with one sentence in the prompt it called
`usages` and had all 7 in less time. The edges are not `INVOKES`, so `path`
stops at a container.

Open:

- Adoption is the same problem as in "Trial: prefer codegraph": the answer
  is there and is not asked for. Try the instruction line from ONBOARDING
  step 7 with a sentence on containers, and the PreToolUse hint on a grep
  for a class name that has `WIRED_TO` edges.
- More than one question. Candidates: "what runs when this endpoint is
  called" on spring-petclinic-rest; a rename of a member reached only
  through `getMethod` on a class loaded by name
  (`SLF4JLogBridge.setInstantiationContext` in neo4j); a constructor
  change in the only implementation of an injected interface.
- Whether an agent reads `suspected` as "look here too" or as noise, and
  whether 5 is the right number to list. No run has shown a guess to an
  agent yet.
- Whether `path` should cross `WIRED_TO` (a chain through an injected
  interface with one provider is what the agent is after).
- The grep comparison counted words. A grep for the quoted string is
  narrower; measure that before claiming precision for `REFLECTS`.
- The rules go by name (`getInstance`, `bind`, `Provider`). A repository
  with other words for the same thing gets nothing; a small per-repository
  list in `.codegraph/` would cover that.
- Edges name methods, not descriptors, so they sit on every overload. The
  class files have the descriptor of an injected constructor; passing it
  through to the split would put the edge on one.
- A reflective call with nothing constant leaves no trace. A mark on the
  method needs a node property; the wiring pass only adds relationships.
- Libraries that do the reflection (Jackson, JPA, bean validation): a
  class handed to `ObjectMapper.readValue(..., X.class)` has its fields set
  by name. A short list of such calls would give `handed to reflective
  code` edges; not tried.

First step: the hook hint and the instruction sentence, then the three
questions, one run each with and without.

## 6. Overrides of library methods have no edge

Cost: a session.

What we know: no project method has an `OVERRIDES` edge to a library
method (0 in the neo4j graph; FINDINGS, "Bug fixes that need exploring").
`PropertyShardLeases.iterator` is not linked to `Iterable.iterator`, so
"what can this writer reach" over `INVOKES|OVERRIDDEN_BY` stops at every
`for (x : iterable)`, `Runnable.run`, `Comparable.compareTo`,
`Function.apply`. The type hierarchy to the JDK types is there (39 direct
`Iterable` implementors, 59 `Runnable`), and call edges carry
`receiver`, which is how `usages Leases.iterator` finds its callers.
`path` has a hand-off step for executors, which is a guess.

First step: in the bytecode merge, an `OVERRIDES` edge from a project
method to the library method it overrides (name and erased descriptor,
through the supertypes), and `OVERRIDDEN_BY` back. Then the fan-out: an
`OVERRIDDEN_BY` from `Iterable.iterator` reaches every iterable in the
repository. Compare with following the call's `receiver` to its subtypes
only, on the T3 query (`codegraph/eval/results/bugfix/t3-query.txt`).

## 7. After the hardening pass

Cost: each a few hours unless said.

What we know: FINDINGS, "Hardening on larger repositories" (2026-12-07 and
2026-12-08, one run each). The last round of ten questions found nothing
new, and a follow-up on one of its known limits then found a plain bug
(overrides in Scala traits), so this list is what is known, not what is
there. What the passes left:

- **Code without class files is the weak side.** Tests are not in released
  jars, and a partly built checkout has modules like that. Seen:
  - a Scala call inside an anonymous class in a test (`context.x` in
    `new Actor { }`) has no typed receiver;
  - a Java test calling a method a Scala class inherits from a trait
    (`system.actorSelection(...)` in Pekko's Java tests): no edge, the
    Java resolver does not read Scala supertypes;
  - two overloads with the same number of parameters: a source call is
    listed under both and labelled `resolved` (moshi, `Builder.add(Object)`
    and `add(JsonAdapter.Factory)`). First step: label such an edge
    `name-match` when `candidates` is above one;
  - the indexer keeps one line per caller and callee, so a second call in
    the same method has no line of its own.
  First step for the group: count, per repository, the call sites in files
  without class files that grep finds and the graph does not, for ten
  methods; that says which shape is worth a rule.
- **One declaration in several source trees** (guava and android/guava, a
  cross-built Scala module, Kotlin expect and actual). The trees are told
  apart when binding edges, answers say `[copies]`, and `usages` takes a
  `path`. Left: `hierarchy`, `path` and `impact` answer for all copies at
  once, and subtypes of the copies are listed together. First step: the
  same `path` argument on `hierarchy`.
- **Kotlin property overrides** (`override val name`) are not `OVERRIDES`
  edges; an agent read the file for them (exposed, `PostgreSQLDialect`).
  First step: pair the getters in the class files.
- **A Kotlin constructor property and a method of one name** (`route` and
  `route()` in okhttp): reads of the property land on the method.
- **`path` from a framework into a registered lambda** (from ktor's
  pipeline to a handler passed to `get("/x") { }`): the framework calls a
  function type, and which lambda that is the graph does not know. A named
  class handed to an executor is covered by the hand-off step (FINDINGS).
  Not looked into further.
- **The hand-off step in `path` is a guess** (a created class that extends
  a library type and has a method nothing calls). Checked on one chain in
  okhttp. First step: on three repositories, list every hand-off the rule
  would take and read twenty.
- **No unit test** for `OVERRIDES_IN_ANONYMOUS`, overrides by erasure or
  the hand-off step. First step: a small graph in `test_units.py` next to
  `test_path_tool`.
- **Anonymous subclasses in code without class files**: where they are
  created and what they override comes from class files only. A Kotlin
  `object : T` in an unbuilt module is not found.
- **Specialized Scala methods** show as "N overloads share this node" on
  cats (`gt(int, int)`, `gt(long, long)`, ...). Noise in the answer; the
  edges are right. First step: fold `$mc..$sp` variants into the generic
  one in the overload list.
- **Injection edges need class files.** In a repository that is not built
  there are none, and nothing in the answer says why. First step: when
  `usages` on a type finds no injection edges and the file has no class
  files, say so. Dagger (`@Module`, `@Provides`, `@Component`) is not read
  at all; one Play sample has it.
- **A caller listed twice** for a call inside a Scala closure: once as the
  method and once as the class (Gatling `Injector`, zio `FiberRuntime`
  with its `unsafe` member). First step: find which stage attributes the
  lambda to the class.
- **No `module` on sbt repositories:** the column is empty on Pekko,
  Gatling, cats and zio. First step: take the top-level directory that
  holds `src/`.
- **Play routes** are not asked for by the agent. Check what `conf/routes`
  gives in the graph on a built sample before changing anything.
- **What a method calls** is not a tool answer; agents read the method, or
  guessed a `CALLS` relationship in `cypher` (the answer now names
  `INVOKES`). Probably fine as it is. Check on the next agent batch
  whether a `callees` section in `usages` would save a read.
- **`--reuse-index`** fails with "indexer produced no database". Not looked
  into.
- **Memory.** With `CODEGRAPH_QUERY_MEM_GB=2` the shared server could not
  start a worker on neo4j. The default (half of RAM, at least 4 GB) was
  fine in a 4-core container. Not tried: two large repositories served at
  once on a laptop.
- **Not covered:** a large Gradle build indexed from its own `build/`
  directories (all Kotlin repositories here used released jars), delta
  refresh after these changes on anything but the unit fixture.

## 7. A build command given at setup, used only when asked

Cost: under one session.

`index --build CMD` was removed on 2026-12-08 (FINDINGS, "`--build`
removed"): it ran a shell command in the repository and `refresh`, including
the MCP server's own rebuilds, repeated it without being asked. What is left
is manual: build, then `codegraph refresh`. After a pull the graph rebuilds
by itself from whatever class files are there, so files changed since the
last build get source-only edges until the person builds and refreshes
again.

The idea: the person states their build command once, at setup (`codegraph
install` or step 1 of the onboarding guide, where it is asked for already).
It is stored with the graph's options and shown by `status`. It runs only
when asked for, for example `codegraph refresh --build`, never from the MCP
server's own rebuilds and never from the edit hook. The stale and
`[source only]` notes then name that one command instead of a guess.

Open: whether the MCP `refresh` tool may take the option, since that lets
the agent run a stored shell command. The safe default is no.

First step: store the command from `install --build-command CMD`, add
`refresh --build`, and check on the two-module fixture that a plain
`refresh` and a rebuild after a checkout do not run it.

## 8. Rust: what is left

Cost: one session each; low priority until someone works on a Rust
repository with it.

What we know (FINDINGS, "Rust on Relate", "Rust: conversions, drops,
receivers and a compiler view" and "Rust and Java measured the same way";
mostly one run each): the graph is built from
`rust-analyzer scip`, every tool answers on it, and it has most of the
direct calls the compiler emits. Open, in the order it would matter:

- **No question or task separates the arms.** Six question shapes on
  Relate, five on commons-compress and one change task on Relate, two runs
  each for most (FINDINGS, "Rust and Java measured the same way" and the
  section after it): all right with and without the graph. The graph is
  cheaper on closures since `impact --all`. First step: a change where
  the callers are not found by name, such as changing what
  `From<io::Error> for Error` does for one call path, scored by the tests.
  A harder change task was set up and not run (session limit): add a
  parameter to `Vfs::open`, which shares its name with `File::open`,
  `Database::open` and about 50 other `open` functions, scored by
  `cargo check --workspace --all-targets`, two runs per arm.
- **A variable-length match over `INVOKES` does not finish on Relate.**
  `MATCH (c)-[:INVOKES*1..15]->(t)` ran for minutes; agents reach for it.
  First step: see whether Relate has a reachability form that does not
  enumerate paths, and put it in the `query` tool's description.
- **The LLVM IR step is opt-in.** `index --rust-build` runs the build
  (checked on the unit-test fixture only; 2 min 15 s and 20 GB on Relate
  when run by hand, FINDINGS, "Rust: the build's calls merged into the
  graph"). First step: run `--rust-build` on Relate and ripgrep and
  decide whether it should be the default when cargo is there.
- **Edges to one of several functions of the same name.** The merge adds
  an edge to the first node of a fqn; 33 pairs on Relate went to the wrong
  cfg variant or impl. First step: pick by the impl's trait and type text,
  which the demangled symbol has.
- **Drops.** Only a local that is not passed on gets an edge to its
  `drop`; fields, temporaries and values in collections do not, and about
  a quarter of the edges added are wrong on the crates checked. First
  step: read the misses `eval/rust_ir.py` prints for one crate and see
  whether "the function creates the value and no local holds it" covers
  most.
- **Derived methods through collections and calls inside library
  generics** are the largest groups the compiler has and the graph
  lacks. `.clone()` of a collection to the element's `clone` was tried
  and was right about half the time against the IR. First step: read the
  wrong ones `rust_ir.py` prints and see whether the element type or the
  IR look-through depth is at fault.
- **Types are matched by name.** rust-analyzer prints `io::Error` as
  `Error`; the inference picks by the names the file uses and a few rules.
  It held on Relate; ripgrep has few conversions. First step: run
  `rust_ir.py` on a repository that converts between several error types
  of the same name with `?`, and read the wrong ones.
- **First index cost.** rust-analyzer reads every cargo root; the roots
  outside the main workspace cost more than the main one on Relate. First
  step: run the roots in parallel when memory allows, and skip a root
  whose files another root already covered.
- **Other targets.** Code under a `cfg` for another operating system or a
  feature that is off is source-only. First step: a second rust-analyzer
  run with `--all-features` where the workspace allows it, merged by
  symbol.

