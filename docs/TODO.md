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

## 2. Bug: XML elements indexed as types

Cost: under half a session.

Seen in the onboarding run on commons-cli: 260 of 368 non-external `:Type`
nodes are XML elements (`pom.groupId`, `properties`, `body`, `title`) with
labels `Type:Class`, no language label and no file. They inflate type
counts and can show up in `find`.

First step: in the export, skip indexer nodes from non-JVM files when
writing `:Type`, then re-index commons-cli and check that
`MATCH (t:Type) WHERE NOT t:External AND NOT (t:Java OR t:Kotlin OR t:Scala)`
returns nothing.

## 3. Check: `usages` call counts

Cost: under half a session.

Seen in the same run, not verified: `usages` showed `calls` 1 where `site`
listed three lines, and caller counts that look merged across overloads
(36 callers for a private three-argument constructor). The second may be
the known one-node-per-overload limit; the first looks like a display bug.

First step: reproduce both on commons-cli with `usages` on
`HelpFormatter` constructors and compare with `javap -c`.

## 4. The agent does not reach for the graph by itself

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

## 5. `usages` context: what is left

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

## 6. Semantic entry points (graph RAG)

Cost: one session for a first test.

What we know: agents find symbols by name with grep and the `code_names`
full-text index. Embeddings would help on vague questions whose words are
not in the names ("where is retry with backoff handled"). The upstream
indexer writes `node_vectors` and `token_vectors`; what they hold is not
checked. Relate has vector indexes. The graph part would be: vector hit as
entry point, then expand along calls, supertypes and co-changes for context.

First step: a small local embedding model over names plus doc comments only
(not method bodies), on one repository, scored on a handful of vague
questions against full-text over the same text. Worth more only if it finds
the right symbol in the top 10 where full-text does not.
