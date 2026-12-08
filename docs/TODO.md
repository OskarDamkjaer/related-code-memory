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

## 1. Onboarding and installation

Cost: open; a separate piece of work.

[ONBOARDING.md](../ONBOARDING.md) is a guide a colleague points their agent
at: eight steps from introduction through install, index, a with-and-without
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

## 2. The agent does not reach for the graph by itself

Cost: under one session for a first test.

What we know: on apache/commons-cli, two signature-change tasks, one Sonnet
run each (FINDINGS, "`usages` with source context"). With the codegraph MCP
server connected and only the line "Prefer using codegraph over grep, awk,
etc for code exploration." in the system prompt, the agent made no graph
call and grepped. With one more sentence that names `usages`, it called it
once and edited from the answer without grep. In that Claude Code version
MCP tools are deferred behind `ToolSearch`, so a line that does not name a
tool may never get the tool loaded. `codegraph install` writes a block that
names the tools; it was not part of these runs.

First step: the same two tasks with the `codegraph install` block instead
of the one line, then with a one-line variant that names the tools
("... use the codegraph tools `find` and `usages` ..."), and read whether
`usages` is called. If the install block is enough, change the personal
line in ONBOARDING.md to name the tools.

## 3. `usages` context: what is left

Cost: one session.

What we know: `usages` shows the source of each call site (REFERENCE,
"`usages`: call sites with their source"). Open after the first step:

- Kotlin and Scala are covered by the `extents` command and a unit test on
  hand-written files, not tried on a project. Scala calls without
  parentheses and infix calls are matched by name; how often the stored
  line and the parsed call disagree on real code is not known.
- Sections without a call-site line get no source: overriders, readers and
  writers of a field, method references. The graph stores the line of the
  declaration for those, not of the use. Field access would need the line
  on `READS`/`WRITES`.
- `path` and `impact` list call sites too and show no source.
- The size limit has not met a method with hundreds of callers. On neo4j,
  `usages` on a widely called method with `context: method` would show
  whether cutting at about 24,000 characters and listing the rest bare is
  usable, or whether the answer should page.
- In both trial runs the agent asked for `context: "line"`. If that keeps
  happening, `line` could be the default, or the description could say
  when `statement` differs.

First step: index a small Kotlin project and scala/scala-xml, call `usages`
on five methods each and read the snippets against the files. Then the
neo4j fan-out check.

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

## 6. After the hardening pass

Cost: each a few hours unless said.

What we know: FINDINGS, "Hardening on larger repositories" (2026-12-07 and
2026-12-08, one run each). The last rounds still found about one thing per
ten questions, so this list is what is known, not what is there. What the
two passes left:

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
- **Anonymous subclasses in code without class files**: where they are
  created and what they override comes from class files only. A Kotlin
  `object : T` in an unbuilt module is not found.
- **Anonymous overrides written at type level** (a Scala `implicit val x =
  new Foldable { }` belongs to the type or the field): `usages` lists
  them, `path` does not continue from them, since it walks methods.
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

## 7. Open time

Cost: the first step is an hour or two.

What we know (FINDINGS, "Where the open time goes", one session on neo4j):
7 s per open, all of it Relate building its in-memory graph and indexes
from the snapshot. No setting or store format changes that. On our side
the most there is to take is about 1.3 s for git history and 0.9 s for
relationship properties, and the floor with everything stripped is 2 s.
So the open cannot be made fast from here; the way out is to open less
often.

- **`codegraph query`, `check` and `stats` open the store themselves**,
  7 s each time, also while a shared server for the repository is running
  and would answer in milliseconds. First step: when `server.json` names a
  live server on the current store, send the statement there
  (`SharedRelate(client=False)`, as the edit hook does) and print the
  rows; fall back to the CLI for relate flags the HTTP API has no
  counterpart for.
- **Report to Relate:** written, with a synthetic repro, in
  [RELATE_OPEN_REPORT.md](RELATE_OPEN_REPORT.md): indexes rebuilt at every
  open, a serial memory-accounting pass, a partly serial adjacency
  rebuild. Not sent. First step: decide where it goes.
- **Not worth doing for speed alone:** dropping `CO_CHANGED` or git
  history by default. It saves about a second and the agent uses both.
