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
already), macOS, Gradle. The install still builds the indexer from C; a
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
