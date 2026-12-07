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
- **The eval scripts go by name.** `codegraph/eval/bytecode.py` and
  `truth3.py` compare by name and have not been run against a split graph.
  First step: one `eval/bytecode.py` run on neo4j to see that the found and
  confirmed numbers do not move.
- **Kotlin on a real project.** Checked on a fixture only. First step:
  index ktor with class files and read `split_*` and
  `overload_declarations_unread` in `meta.json`.
- **138 methods on neo4j stay one node**, mostly Scala: a second parameter
  list, or declarations that read the same (a qualified name two nested
  objects share). First step: read 20 of them and see whether the
  compiled method's first line alone could place each declaration.
- **Calls the compiler does not have** point at every overload that fits
  (3,771 call sites on neo4j, all `origin` `source` or empty). Fine while
  class files are the rule. If files edited since the build turn out to
  matter in agent runs, the indexer's resolver knows the argument types
  and could report the declaration it picked.
- **Small:** `this(...)` is an edge only with class files; return types of
  the declarations the indexer did not describe are read for Java only; a
  graph indexed before the split has no `sig`, and `path` and `impact`
  find nothing in it until it is re-indexed.
