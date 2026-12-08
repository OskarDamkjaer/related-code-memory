# codegraph onboarding

> codegraph is an idea-stage prototype with one user so far. This guide is
> for a first trial by a colleague. It is expected to have rough spots:
> what goes wrong is as useful to hear as what works.

This file is written for a coding agent. A person starts it with:

> Read ONBOARDING.md in the codegraph checkout and take me through it.

If you are a person, you can read along: the steps are the same by hand.

## For the agent: how to run this

You are walking one person through a first trial of codegraph. Eight steps,
in order, one at a time.

- Start every message with the progress line and the step's title, in a
  code block:

  ```
  codegraph onboarding  [■■■□□□□□]  3/8  Install
  ```

  One filled box per step reached. Under it, what this step does in one or
  two sentences, then do it.
- Run the commands yourself. Ask before anything that installs software,
  downloads a script, or runs their build. Show the command in the question.
- After each step, say what was checked and what came out, in a few lines.
  Then go on. Stop only where a step says "ask".
- Keep state in `<their repo>/.codegraph/onboarding-state.md` once that
  directory exists (it ignores itself in git): the step reached, the paths,
  the build command, their test task, and every problem you hit. If the
  session ends before the guide does, the state file is how you resume.
  When asked to "continue the codegraph onboarding", read it first.
- Write problems down as they happen, with the command and the message.
  Step 8 hands them back. This guide has not been run on a clean machine
  yet, so expect some.
- The person may be running any coding agent. Where this guide names
  something of Claude Code (`~/.claude/CLAUDE.md`,
  `~/.claude/projects/`, subagents), use the equivalent of the agent you
  are, and tell the person which file or feature you used instead. If your
  agent has no equivalent, say so and write it down as a problem.
- Do not edit their repository outside what a step says. Do not commit to
  their branches or push anything.
- If a step fails and you cannot fix it in two or three attempts, stop,
  show the error and say which step it was. Do not skip ahead.

## Step 1/8: What it is

Tell them this, briefly, in your own words. Do not paste the section.

**What it is.** codegraph turns a JVM repository into a graph: types,
methods, calls, inheritance, field access, module dependencies and git
history. It is stored in Relate. The agent asks it from its shell with a
few commands (`codegraph usages`, `find`, `hierarchy`, `path`, `impact`,
`query`); a person can query the same graph with Cypher.

**What it is for.** Questions that take grep several steps: who calls this
through overrides, what implements this interface, can this method reach
that one, what does my diff reach. On small edits where one grep is enough,
it does not help and agents do not use it.

**How it works.** A parser reads the source and gives every declaration a
node. Then `javap` reads the compiled class files, and the calls, field
accesses and supertypes in the graph are the ones the compiler emitted.
Git history is joined in per file. The result is a snapshot of the working
tree at index time.

**Limits, say all of them:**

- It needs a build. `codegraph index` stops without class files. A file
  that was edited since the last build is answered from source parsing
  only, and the answer says so (`[source only]`).
- The graph goes stale when files change. Answers that touch a changed
  file end with `[stale graph]` and name the files. A refresh is a full
  rebuild: the project's own build, then minutes of indexing on a large
  repository. It runs in the background, and by itself when the
  checkout moves to another commit.
- Java with Maven is the tested case. Kotlin and Scala work only as far
  as their build succeeds, and were tried on libraries only. Gradle is
  supported but barely tried.
- A call made through reflection or dependency injection is not a call in
  the graph. Injection points, bindings and reflection with constant names
  are edges of their own, best effort; `usages` lists them with a
  certainty.
- The graph process holds the whole graph in memory: gigabytes for a very
  large repository.
- It is an idea-stage prototype, tried by one person on a few open-source
  repositories. On routine changes, a small trial showed no clear gain and
  no loss. The measurements are in docs/FINDINGS.md.
- Installing needs a C toolchain and several minutes, because the indexer
  is built from source. There is no prebuilt binary.

Ask: any questions before we pick a repository?

## Step 2/8: Pick the repository

Ask which repository they want to try it on. A good first one:

- Java, built with Maven or Gradle, and it builds on this machine today.
- One they know well, so they can judge the answers.
- Checked out locally with a clean or nearly clean working tree.

Then check, in that repository:

```bash
git rev-parse --show-toplevel && git status --short | head
```

```bash
git ls-files '*.java' '*.kt' '*.scala' | sed 's/.*\.//' | sort | uniq -c
```

```bash
ls pom.xml build.gradle build.gradle.kts gradlew build.sbt 2>/dev/null
```

Report the file counts per language and the build tool. Say plainly if it
is a poor fit: mostly Kotlin or Scala (works only with a passing build,
less tested), no JVM code (does not work), or over about 15,000 source
files (larger than anything it was tried on).

Ask for the build command that compiles main and test code without running
tests. Offer the usual one: `mvn -q -DskipTests test-compile` for Maven,
`./gradlew classes testClasses -q` for Gradle. Record the repository path
and the build command.

## Step 3/8: Install

Three things: Relate, the indexer, `codegraph` on the PATH. Check first,
install only what is missing.

```bash
python3 --version; git --version; cc --version | head -1; c++ --version | head -1; make --version | head -1; javap -version
```

Needs python3 3.9 or later, a C and a C++ compiler, make, and a JDK. If the
compiler is missing: on macOS `xcode-select --install`, on Debian or Ubuntu
`sudo apt-get install -y build-essential`. Ask before running either.

**Relate**, version 1.5.0 or later:

```bash
relate --version || ~/.local/bin/relate --version
```

If missing or older, ask, then:

```bash
curl -sSfL https://relatedb.ai/install.sh | bash
```

**The indexer.** It is built in the codegraph checkout, the directory this
file is in. The checkout must stay where it is afterwards. If you are
reading this file from somewhere else than a checkout, ask where to clone
it first. Then, in the checkout root (several minutes; run it in the
background and say so):

```bash
make -f Makefile.cbm cbm -j"$(getconf _NPROCESSORS_ONLN)"
```

```bash
ls -l build/c/codebase-memory-mcp
```

Build it even if they have codebase-memory-mcp installed already. This copy
has patches the graph depends on, and it does not touch the other one's
data.

**codegraph on the PATH:**

```bash
mkdir -p ~/.local/bin && ln -sf "$PWD/codegraph/codegraph" ~/.local/bin/codegraph
```

```bash
command -v codegraph && codegraph --help | head -5
```

If `command -v` prints nothing, `~/.local/bin` is not on their PATH. Show
the line for their shell's profile and ask them to add it; do not edit
their profile yourself.

## Step 4/8: Build and index

In their repository, run the build command from step 2 yourself, then index:

```bash
<build command>
codegraph index
```

`codegraph` does not run the build: it reads the class files the build left
and stops when there are none. Run both in the background and tell them what
to expect: their build, then seconds of indexing for a small repository and
minutes for a very large one. Report the time it took. After later edits the
order is the same: build, then `codegraph refresh`.

If the build fails, show the end of the output and ask. Do not fall back to
`--no-bytecode` without asking: that graph is close to complete for Java
but has about half of the calls for Kotlin and Scala, and it is not what
this trial is about.

When it finishes, read the last lines of its output and report:

- node and relationship counts,
- the `confirmed_*` and `added_*` counts of the bytecode merge (how much of
  the source graph the compiler agreed with, and how much it added),
- `stale_files` and `uncompiled_files` in the merge line: source files
  whose class files are older or missing. Zero means every file is covered.

Then two checks:

```bash
codegraph status
```

The output is long JSON. Read `commit`, `nodes`, `relationships`, `stale`,
`bytecode_stale_files` and `bytecode_uncompiled_files`; leave the rest.

```bash
codegraph query "MATCH (t:Type) WHERE NOT t:External AND (t:Java OR t:Kotlin OR t:Scala) RETURN count(t) AS types"
```

The count should be at least the number of source files and usually not
more than a few times that (nested types count). If it is zero or far
off, stop and show both numbers.

## Step 5/8: Connect the agent

There is nothing to register and nothing to restart: the agent runs
`codegraph` in its shell, inside their repository. Check that it works
from your own shell, the way a later session will use it:

```bash
codegraph help
codegraph query "MATCH (t:Type) WHERE NOT t:External RETURN t.fqn LIMIT 3"
```

Take one of the types it prints and run:

```bash
codegraph usages <that type>
```

The answer should list what uses the type, with files and lines. Open one
of the files and check that the line is there. If the first call ends
with a `[cold start]` note, that is the graph server starting; it stops by
itself when idle. If a command prints `[no index]`, you are not in the
repository that step 4 indexed. If `codegraph` is not found, step 3 did
not put it on the PATH of the shell your agent uses: fix that, and write
it down as a problem.

**Permission prompts.** An agent that asks before each shell command will
ask for every `codegraph` call, also when it is joined with a grep in one
command. Offer to allow the commands that only read: `codegraph usages`,
`find`, `hierarchy`, `path`, `impact`, `query`, `help`, `status`. Use the
personal, uncommitted settings of their agent for this repository (Claude
Code: allow rules for Bash commands with those prefixes in
`.claude/settings.local.json`). Show the rules and ask before you write
them. Leave `index`, `refresh` and `install` to ask: they write.

If their agent runs shell commands in a sandbox without network or
without leave to start background processes, the commands cannot reach
the graph server, which listens on 127.0.0.1 and is started by the first
call. Try one command the way a session would run it. If it fails there
and works in a plain terminal, the MCP server is the option: `codegraph
install --mcp` writes `.mcp.json`, the agent starts the server outside the
sandbox and calls its tools (`usages`, `find` and the others) instead of
shell commands. It needs a restart of the agent, and the note in step 7
then names the `usages` tool instead of the command. Write down which of
the two they ended up with.

**Git worktrees are not supported at the moment.** The graph is in
`.codegraph/` of the checkout that was indexed. In a worktree of the same
repository the commands answer `[no index]`. Tell them, since some agents
do their work in worktrees: codegraph then only answers in the main
checkout.

Nothing is written into their repository by this step. The instruction
that makes the agent use the commands is step 7.

## Step 6/8: Verify with a real task

A check that the graph answers correctly on their code, and a first look at
whether it changes anything. One task, done twice: once with the graph,
once without.

**Ask for the task.** One small thing they know the answer to, or can judge
quickly. Either a question ("who calls X", "what implements Y and in which
modules", "can A reach B") or a small change (add a parameter to a method
and fix the callers, rename something used in several modules). If they
have none, propose two from their code. Prefer a task where grep is
noisy, because that is where the graph can show a difference: a method
whose name many unrelated types also declare (`close`, `get`, `apply`),
or one overridden in a hierarchy. A method with a unique name is solved
by one grep, with or without the graph. `codegraph query "..."` can list
candidates, methods with 10 to 50 callers whose name is declared in
several other types:

```
MATCH (m:Method) WHERE NOT m:External
WITH m.name AS name, count(*) AS same_name WHERE same_name >= 3
MATCH (c)-[:INVOKES]->(m:Method {name: name}) WHERE NOT m:External
WITH m, same_name, count(DISTINCT c) AS callers WHERE callers >= 10 AND callers <= 50
RETURN m.fqn, callers, same_name ORDER BY same_name DESC LIMIT 40
```

If nothing comes back, drop the `same_name` condition. Confirm a pick with
`codegraph usages` before proposing it.

**Set up.** Note the current branch and commit as the base. Note the line
count of `.codegraph/usage.jsonl` now. It is not zero: your own calls so
far are in it. Make no codegraph calls yourself until both runs are done,
so that the growth during run A is run A's.

**Run A, with the graph.** For a change: create branch
`codegraph-trial/graph` from the base in the main checkout. Start a
subagent (or the equivalent in your agent: a second session or a headless
run; if there is none, do the run yourself and say so) with the task, word
for word as they gave it, plus this line:

> Before changing a signature, or when you need the callers of something,
> run `codegraph usages Type.member` in the shell instead of grep. It
> returns every call site with file, line and source. `codegraph help`
> lists the other commands.

For a change, tell it to commit on the branch when done. When it returns,
note where its transcript is (for step 8), and note its tool calls, tokens and time, and the new line count of
`usage.jsonl`. If the run's result does not list tool calls, count them in
its transcript. For a change, run their build command now, while the main
checkout is still on the branch, and note whether it compiles. Then switch
the main checkout back to the base branch and run their build command
again, so the class files match the base.

**Run B, without.** For a change: `git worktree add` a second checkout
outside the repository on a new branch `codegraph-trial/baseline` from the
same base. It has no graph: `.codegraph/` is not part of a worktree, so
`codegraph` answers `[no index]` there. Start a second subagent in that
directory, with the same task text and this line instead:

> Do not use the `codegraph` command.

Do not tell it what run A found or changed. When it returns, note the same
numbers and its transcript, and check that `usage.jsonl` did not grow during run B. If it
grew, say so: the comparison is then not clean.

If you use a headless run for either (Claude Code: `claude -p`), it needs a permission mode that lets it edit and run the build
without prompts: ask the person which one they accept, do not pick one
for them. For a question instead of a change,
skip the branches and keep both answers as text.

**Break down the results** in one table and a few lines:

| | with graph | without |
| --- | --- | --- |
| Result | | |
| Same answer or same files changed? | | |
| Compiles (for a change: their build command, A in the main checkout, B in the worktree) | | |
| codegraph calls, by tool | | 0 |
| Other tool calls | | |
| Time, tokens | | |

- For a change: `git diff --stat` of each branch against the base, and
  `git diff codegraph-trial/graph codegraph-trial/baseline`. Name every
  file one run changed and the other did not, and say which is right.
- For a question: list what one answer has and the other lacks, and check
  each difference in the code.
- If run A made no codegraph calls, say so first. Then the commands work
  but the instruction did not take, and that is the finding.
- If run A ran `codegraph` and a grep for the same thing, say which of the
  two its edit followed, as far as the transcript shows.
- Any `[stale graph]` or `[source only]` notes run A saw.
- Say that this is one run of one task. It shows that the installation
  works and what the two ways look like on their code. It does not show
  which is better.

Ask them whether the result matches what they know about the code. Run
`codegraph refresh` so the graph is back on the base. Leave
both branches for them to look at, and give the commands to remove them
later:

```bash
git worktree remove <path> && git branch -D codegraph-trial/graph codegraph-trial/baseline
```

## Step 7/8: The personal note

Tell them this plainly: without an instruction of their own, the agent
will not use codegraph. It keeps to grep and file reads. In a small trial
a general line ("prefer codegraph over grep") did close to nothing, and a
sentence that says when to run which command made the agent run it every
time, usually together with a grep
([docs/FINDINGS.md](docs/FINDINGS.md), "The tools as shell commands,
against MCP").

The note:

```
In repositories that have a .codegraph directory: before changing a
signature, or when you need the callers, implementations or users of
something, run `codegraph usages Type.member` in the shell instead of
grep. It returns every call site with file, line and source.
`codegraph help` lists the other commands.
```

It goes into their personal agent instructions, not into the repository,
so it does not land in a commit their team did not ask for. For Claude
Code that is `~/.claude/CLAUDE.md`; for another agent, its user-level
instruction file (for example a global `AGENTS.md` or rules file). The
first words make it apply only where there is a graph.

Show the file and the note, and ask before you write it. If they would
rather have it per repository and shared with the team, `codegraph
install` writes a longer "Code graph" section into the repository's
CLAUDE.md.

**Check that it is seen.** This has failed before: the line was in a
CLAUDE.md that the agent process never loaded. Ask them to open a new
agent session in the repository and ask:

> What do your instructions say about codegraph?

If it does not quote their note ("run `codegraph usages` ... instead of
grep"), the note is in the wrong place for their setup. Find out where
their agent reads instructions from before going on.

## Step 8/8: Judge it

The journey ends with the question that matters: did the graph change
anything? There is one prompt for that. Run it now on the two runs from
step 6, and give it to them to keep for later.

**The prompt.** Show it to them in a code block:

```
Read the agent transcripts for this repository (Claude Code keeps them in
~/.claude/projects/, one directory per repository path; another agent, its
own session logs) and the codegraph call log in .codegraph/usage.jsonl.
Tell me in which sessions codegraph was used, where it saved steps or gave
a wrong or stale answer, and where the agent used grep for something the
graph would have answered. For each grep that followed a codegraph call,
say what the grep gave that the graph answer did not.
```

**Run it now.** Do what the prompt says, on the transcripts of run A and
run B only. Read the tool calls in order; do not go by the runs' own
summaries. Report, in this order:

1. What run A asked the graph, what came back, and what it did next.
2. Every search or file read in run A after a codegraph call, and what it
   was for: checking the answer, getting source text the answer did not
   include, or something the graph does not hold. This is the part that
   says whether the graph replaced work or was added on top.
3. What run B did instead, and whether it got to the same place in fewer
   or more steps.
4. A verdict in two or three sentences: on this task, did the graph save
   steps, cost steps, or make no difference, and why. Say that it is one
   run of one task.

If they have no agent transcripts (an agent that keeps none), do the same
from the tool calls the two runs reported.

**Daily use,** briefly:

- Use the agent as usual. Where the graph helps most: call chains, "who
  reaches X", hierarchies, impact of a change across modules.
- After a pull or a commit the graph rebuilds in the background, starting
  at the agent's next codegraph call. Until it is done, answers carry the
  `[stale graph]` note. It does not run the build: after larger changes,
  build, then `codegraph refresh`.
- `codegraph status` says which commit is indexed and what changed since.
  `codegraph refresh` rebuilds now. `codegraph stats` summarises the call
  log: calls, errors, stale answers and time per tool. The log holds tool
  names, times and sizes only, no arguments and no answers.
- It answers in the checkout that was indexed, not in git worktrees of
  it.
- To remove it from a repository: delete `.codegraph/`, and the "Code
  graph" section in CLAUDE.md if `codegraph install` wrote one.

**Close.** The last message, in this order:

- the verdict from above,
- the table from step 6,
- what was installed and where (Relate version, checkout path, repository,
  build command), index time, node and relationship counts,
- whether the personal note was seen by a new session,
- every problem from the state file, with the step it happened in,
- the prompt again, with one line: run this after a week or so of real
  work, in a new session in this repository.

Ask them to send that message, and later the output of `codegraph stats`,
to the person who gave them this guide. The verdict and the problems list
are the most useful parts.

Tell them also that the tool is theirs to change. They have the source:
the tools, their descriptions and the "Code graph" section are plain Python
and text in the checkout, and they can reshape them to fit how they work.
Improvements sent back to the repository are welcome.
