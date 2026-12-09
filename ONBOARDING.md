# codegraph onboarding

> An idea-stage prototype with one user so far. This guide is for a first
> trial by a colleague. What goes wrong is as useful to hear as what works.

Written for a coding agent. A person starts it with:

> Read ONBOARDING.md in the codegraph checkout and take me through it.

If you came here from a link, get the checkout first, somewhere it can
stay (the agent builds a binary in it and links to it):

```bash
git clone -b claude/rust-support https://github.com/OskarDamkjaer/related-code-memory.git ~/codegraph
```

Then open your coding agent in the repository you want to try it on, and
say: "Read ~/codegraph/ONBOARDING.md and take me through it." It works for
Rust (cargo workspaces) and JVM repositories (Java, Kotlin, Scala). Rust
support is the newest part: tried on Relate's own source and ripgrep, on
Linux only.

## For the agent

Six steps, in order. Rules for the whole run:

- **Be brief.** A message is the progress line, the result in at most five
  lines, and at most one question with a default the person can accept by
  saying "ok". Do not explain what a step is for, do not repeat this guide,
  do not list risks nobody asked about. Details go in the state file.

  ```
  codegraph onboarding  [■■□□□□]  2/6  Install
  ```

- Run the commands yourself and go on without asking. Ask only before
  installing software, downloading a script, running their build, or
  writing a file outside `.codegraph/`. Show the command in the question.
- Keep `<their repo>/.codegraph/onboarding-state.md` once that directory
  exists (it ignores itself in git): step reached, paths, build command,
  the task, and every problem with its command and message. To "continue
  the codegraph onboarding", read it first.
- Where this guide names something of Claude Code, use the equivalent of
  the agent you are and say which.
- Do not commit to their branches or push. If a step fails after two or
  three attempts, stop and show the error. Do not skip ahead.

## Step 1/6: The repository

Say this much, in your own words, and no more:

- codegraph turns a JVM or Rust repository into a graph of types, methods,
  calls, inheritance and git history. The agent asks it from the shell
  (`codegraph usages`, `find`, `hierarchy`, `path`, `impact`, `query`);
  `codegraph --usage` is the short version an agent reads once.
- It is for questions that take grep several steps: callers through
  overrides, implementations, can A reach B. Where one grep does it, it
  does not help.
- For JVM code it needs compiled class files. For Rust it runs
  rust-analyzer itself and needs no build; a debug build adds the
  compiler's own calls if they want them. It is a snapshot: after changes
  the answers say `[stale graph]` until a refresh. Calls through
  reflection or injection (JVM) and code under a `cfg` that is off (Rust)
  are best effort.

Then check the current directory:

```bash
git rev-parse --show-toplevel && git status --short | head -5
git ls-files '*.java' '*.kt' '*.scala' '*.rs' | sed 's/.*\.//' | sort | uniq -c
ls pom.xml build.gradle build.gradle.kts gradlew build.sbt Cargo.toml 2>/dev/null
```

Report the counts and the build tool in one line. Warn only if there is no
JVM or Rust code, or if it is mostly Kotlin or Scala (less tested). Size
is not a reason to warn.

**A Rust repository** (`.rs` files and a `Cargo.toml`) needs no build
command: ask only whether this is the repository, and go to step 2. If it
has JVM code as well, ask for the JVM build command as below.

For JVM code, ask, in one question: is this the repository, and which command compiles
main and test code without running tests? Offer one default:
`mvn -q -DskipTests test-compile` for Maven (`./mvnw` if it is there),
`./gradlew classes testClasses -q` for Gradle. If the repository documents
its own build command, offer that instead. If `test-compile` fails on
modules that need each other's test jars, `install -DskipTests` is the
fallback.

## Step 2/6: Install

Relate, the indexer, `codegraph` on the PATH. Check first, install only
what is missing.

```bash
python3 --version; git --version; cc --version | head -1; c++ --version | head -1; make --version | head -1; javap -version
relate --version || ~/.local/bin/relate --version
```

Needs python3 3.9 or later, a C and a C++ compiler, make, a JDK (for JVM
code), and Relate 1.5.0 or later. For Rust, in the repository (so the
toolchain it pins is the one checked):

```bash
rust-analyzer --version; c++filt --version | head -1
```

Missing rust-analyzer: `rustup component add rust-analyzer rust-src`.
`c++filt` comes with binutils (with the C compiler on Linux, with Xcode's
tools on macOS); it is only needed for the optional compiler step. Missing compiler: `xcode-select --install` on macOS,
`sudo apt-get install -y build-essential` on Debian or Ubuntu. Missing or
old Relate:

```bash
curl -sSfL https://relatedb.ai/install.sh | bash
```

**The indexer** is built in the codegraph checkout, which must stay where it
is afterwards. If there is no checkout yet, ask where to clone it, with
`git clone -b claude/rust-support https://github.com/OskarDamkjaer/related-code-memory.git`. In the checkout root, in the background (several minutes):

```bash
make -f Makefile.cbm cbm -j"$(getconf _NPROCESSORS_ONLN)"
ls -l build/c/codebase-memory-mcp
```

Build it even if they have codebase-memory-mcp installed: this copy has
patches the graph depends on, and it does not touch the other one's data.

**On the PATH:**

```bash
mkdir -p ~/.local/bin && ln -sf "$PWD/codegraph/codegraph" ~/.local/bin/codegraph
command -v codegraph
```

If `command -v` prints nothing, show the PATH line for their shell profile
and ask them to add it. Do not edit their profile.

## Step 3/6: Index

In their repository, in the background:

```bash
<build command>
codegraph index
```

`codegraph` does not run the JVM build: it reads the class files the
build left and stops when there are none. For Rust leave out the build
command: `index` runs rust-analyzer over each cargo workspace, which takes
minutes and a few gigabytes of memory on a large workspace, and keeps its
output for the next run. Read the `rust:` lines it prints: how many files
rust-analyzer read and how many are source-only (behind a `cfg` that is
off; a few is normal).

Then, for Rust, ask once whether to add the compiler's own calls:
`codegraph index --rust-build` runs a debug build of each workspace with
LLVM IR output into `.codegraph/rust-ir` (its own target directory, so
their normal build is untouched). On a large workspace it takes minutes
and tens of gigabytes of disk. Without it the graph has most of the
compiler's calls; with it, all the direct ones. Default: skip it on a
first trial. Indexing takes seconds on a small
repository, minutes on a very large one. If the build fails, show the end
of the output and ask. Do not fall back to `--no-bytecode` without asking.

Then check:

```bash
codegraph status
codegraph query "MATCH (t:Type) WHERE NOT t:External RETURN count(t) AS types"
codegraph query "MATCH (t:Type) WHERE NOT t:External RETURN t.fqn LIMIT 3"
codegraph usages <one of those types>
```

From the long JSON of `status` read only `nodes`, `relationships`, `stale`
and the lengths of `bytecode_stale_files` and `bytecode_uncompiled_files`
(source files without current class files; zero is best), for Rust
`rust_uncovered_files` instead. The type count
should be at least the number of source files. Open one file that `usages`
names and check that the line is there.

Report in three lines: time taken, nodes and relationships, files without
class files (Rust: source-only files). What can go wrong:

- `[no index]`: you are not in the indexed checkout. Git worktrees of it
  count as another checkout and are not supported yet. Tell them if their
  agent works in worktrees.
- `[cold start]`: the graph server was starting. It stops when idle.
- The command works in a plain terminal but not from the agent: its
  sandbox blocks 127.0.0.1 or background processes. Then
  `codegraph install --mcp` writes `.mcp.json`, the agent restarts, and it
  calls MCP tools of the same names instead of shell commands.

## Step 4/6: One task, with and without

A check that the answers are right on their code, and a first look at
whether the graph changes anything.

**The task.** Ask for one question they know the answer to ("who calls X",
"what implements Y", "can A reach B"). A small change (add a parameter and
fix the callers) is also possible, but each run then needs their build, so
on a large repository prefer a question. If they have none, propose two.
Good ones are where grep is noisy: a method name that many unrelated types
declare, one overridden in a hierarchy, or (Rust) a trait method with a
common name, or where a `?` or `.into()` converts one error type into
another. "Everything that can end up calling X" is answered in one
`codegraph impact X --all`. Candidates:

```
MATCH (m:Method) WHERE NOT m:External
WITH m.name AS name, count(*) AS same_name WHERE same_name >= 3
MATCH (c)-[:INVOKES]->(m:Method {name: name}) WHERE NOT m:External
WITH m, same_name, count(DISTINCT c) AS callers WHERE callers >= 10 AND callers <= 50
RETURN m.fqn, callers, same_name ORDER BY same_name DESC LIMIT 40
```

**Before the runs,** note the line count of `.codegraph/usage.jsonl`, and
make no codegraph calls yourself until both runs are done.

**Run A, with the graph.** A subagent (or a second session or headless
run; if there is none, do it yourself and say so) in the repository, with
the task word for word, plus the note from step 5:

> In Java, Kotlin or Scala code, grep misses or mixes up calls through
> interfaces and superclasses, overloads, method references and inherited
> members. `codegraph` has an index of the code built from the compiled
> classes, and is faster for exploring it. When working in these languages,
> start by running `codegraph --usage` once to learn how to use the tool.

For a Rust repository use the Rust note from step 5 instead.

**Run B, without.** A second subagent, same task text, plus:

> Do not use the `codegraph` command.

Do not tell it what run A found. Check that `usage.jsonl` did not grow
during run B.

For a change instead of a question: run A on a branch
`codegraph-trial/graph` in the main checkout, run B in a `git worktree`
outside the repository on `codegraph-trial/baseline` from the same base
(codegraph answers `[no index]` there). Each run commits on its branch.
Compile each with their build command (Rust: `cargo check --all-targets`), then put the main checkout back on
the base and run `codegraph refresh`. Leave the branches and give the
command to remove them. A headless run needs a permission mode that lets
it edit and build: ask which one they accept.

**Report.** Read the tool calls of both transcripts in order, not the
runs' own summaries. Then one table and a verdict:

| | with graph | without |
| --- | --- | --- |
| Result | | |
| Same answer or same files changed? | | |
| codegraph calls, by command | | 0 |
| Other tool calls | | |
| Time, tokens | | |

- Each difference between the two results, checked in the code, and which
  is right.
- What run A did after each codegraph call: a search or read that checked
  the answer, fetched source the answer lacked, or looked for something
  the graph does not hold. This says whether the graph replaced work or
  was added on top.
- If run A made no codegraph calls, say that first: the instruction did
  not take, and that is the finding.
- The verdict in two sentences: saved steps, cost steps, or no difference,
  and why. It is one run of one task.

Ask whether the result matches what they know about the code.

## Step 5/6: Daily use

Two things to set up. Show each and ask before writing.

**The note.** Without an instruction of their own, the agent keeps to grep
and does not use codegraph. The note is the one run A had; the details
are in `codegraph --usage`, so they stay current with the tool. It goes
into their personal agent instructions (`~/.claude/CLAUDE.md` for Claude
Code), not into the repository:

```
In Java, Kotlin or Scala code, grep misses or mixes up calls through interfaces and
superclasses, overloads, method references and inherited members. `codegraph` has an
index of the code built from the compiled classes, and is faster for exploring it.
When working in these languages, start by running `codegraph --usage` once to learn
how to use the tool.
```

For a Rust repository:

```
In Rust code, grep misses calls through traits and generics, conversions behind `?`
and `.into()`, and mixes up methods of the same name on different types. `codegraph`
has an index of the code built from rust-analyzer's analysis, and is faster for
exploring it. When working in Rust, start by running `codegraph --usage` once to
learn how to use the tool.
```

A repository with both gets both. If they want it shared with the team instead, `codegraph install` writes
a section into the repository's CLAUDE.md. If step 3 ended with the
MCP server, the note names the MCP tools instead of the command.

Then ask them to open a new session in the repository and ask "What do
your instructions say about codegraph?". If it does not quote the note,
the note is in a file their agent does not load. This has happened. Find
the right file before going on.

**Permissions.** An agent that asks before each shell command will ask for
every `codegraph` call. Offer allow rules for the commands that only read
(`codegraph usages`, `find`, `hierarchy`, `path`, `impact`, `query`,
`help`, `status`, `--usage`, and `codegraph` alone) in their personal
settings for this repository (Claude Code: `.claude/settings.local.json`). Leave `index`, `refresh` and
`install` to ask.

## Step 6/6: Close

One last message, in this order:

- the verdict and the table from step 4,
- what was installed and where (Relate version, checkout, repository,
  build command), index time, nodes and relationships,
- whether a new session saw the note,
- every problem from the state file, with its step,
- how it stays current: after a pull or commit the graph rebuilds in the
  background at the next codegraph call, and answers say `[stale graph]`
  until then. It does not run the JVM build: after larger changes, build,
  then `codegraph refresh`. For Rust, `refresh` keeps rust-analyzer's output
  and takes edited files from source; `codegraph index` runs rust-analyzer
  again. `codegraph status` shows what is indexed. To remove
  it: delete `.codegraph/`.
- that the tool is theirs to change: they have the source, the tools and
  their descriptions are plain Python and text in the checkout, and
  improvements sent back to the repository are welcome.
- this prompt, to run after a week or so of real work, in a new session in
  the repository:

  ```
  Read the agent transcripts for this repository (Claude Code keeps them in
  ~/.claude/projects/, one directory per repository path; another agent, its
  own session logs) and the codegraph call log in .codegraph/usage.jsonl.
  Tell me in which sessions codegraph was used, where it saved steps or gave
  a wrong or stale answer, and where the agent used grep for something the
  graph would have answered. For each grep that followed a codegraph call,
  say what the grep gave that the graph answer did not.
  ```

Ask them to send that message, and later the output of `codegraph stats`,
to the person who gave them this guide. The verdict and the problems are
the most useful parts.
