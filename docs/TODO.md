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

## 4. `usages` with source context, parsed on demand

Cost: one to two sessions.

In the onboarding run the agent called `usages` once (15 callers with file
and line numbers, all correct) and then grepped for the same call sites.
The transcript shows why: to edit the calls it needed their text, which
`usages` does not return, and one grep gives both the list and the text. So
on a change with a greppable name the graph call is added on top of the
grep, not instead of it. One run.

Design agreed on 2026-12-07:

- `usages` gets a `context` parameter: `statement` (default), `none`
  (today's list), `line`, a number of surrounding lines, `block`, `method`.
  Statement and not line as the default: a line can hold several
  statements, and a statement can span several lines.
- Extents are not stored in the graph. When `usages` answers, the files
  with call sites are parsed with tree-sitter and each site's enclosing
  statement, block and method are looked up by line. Nothing to re-index,
  and it covers call edges that come from class files only (1,889 of about
  4,950 on commons-cli), which stored extents from the source parser would
  miss. It also gives the right method for an overload, where the shared
  node's `startLine`/`endLine` belong to one overload only.
- This needs a small entry point in the indexer binary (file and lines in,
  extents out); tree-sitter and the grammars are in it already.
- Open: sites in files edited since indexing, where the stored line may
  point at the wrong place (mark them, or match the callee name near the
  line); a size budget for `method` and `block` on large fan-outs.

First step: the indexer entry point for Java and `context` in `usages`,
then rerun the commons-cli task from the onboarding run and one task with
a name declared in several types, and read in the transcripts whether the
grep after `usages` goes away.

## 5. Semantic entry points (graph RAG)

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
