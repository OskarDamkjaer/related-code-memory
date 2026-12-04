# Polish before a first outside user

A work list for one cleanup pass. The goal is that a colleague who opens this
repository understands in five minutes what it is, installs it in fifteen, and
does not trip over leftovers from the experiments. No new features, no
changes to what the graph contains.

Context: [OVERVIEW.md](OVERVIEW.md). Read it first.

## Ground rules

- Behaviour stays the same. After every step: `python3 relate-code/test_units.py`
  passes, and `codegraph index` plus `codegraph query "MATCH (t:Type) RETURN count(t)"`
  work on a small JVM repository.
- This is a fork of codebase-memory-mcp. Our own work is `relate-code/`,
  `docs/relate/` and about 400 changed lines under `internal/cbm/`,
  `src/pipeline/` and `tests/`. Do not delete or reformat upstream files
  unless a task below says so: every such change makes the next merge from
  upstream harder.
- No backwards compatibility to keep. There are no users yet.
- Remove rather than comment out. Git has the history.
- Plain language in docs. State what was measured and what was not.

## One decision to take first

**How much of upstream to keep visible.** Recommended: keep all upstream files
in place and change only the root `README.md` (task 1). The alternative,
deleting what codegraph does not use (`graph-ui/`, `plugin/`, `Formula/`,
install scripts, upstream docs), gives a smaller repository but turns every
upstream merge into conflict work. If the owner prefers the smaller
repository, do it as one separate commit that only deletes.

## Tasks, in order of value

### 1. Root README says what this repository is

Today the root `README.md` is upstream's (1,200 lines, badges, 17 MCP tools).
A visitor sees the wrong project.

- Replace it with a short one: what codegraph is (three sentences), that it is
  a fork of codebase-memory-mcp and why (the indexer), links to
  `relate-code/README.md`, `docs/relate/OVERVIEW.md` and `FINDINGS.md`.
- Keep upstream's text as `docs/UPSTREAM_README.md` and link to it.
- Check `.github/`: workflows, issue templates and CODEOWNERS are upstream's.
  Make sure nothing there runs or notifies on push in this fork. Report what
  was found before removing anything.

Done when: the first screen of the repository on GitHub describes codegraph.

### 2. Install path, once more, by the book

`relate-code/README.md` was tested in a fresh environment, with one gap:
Relate was already installed there, so step 1 (`curl ... | bash`) was not
exercised.

- Run the install section top to bottom on a clean machine or container,
  including the Relate install and a bytecode index.
- Fix every place where the text and reality differ.
- Add a "Try it" block right after install: three questions to ask the agent
  that show what the graph is good for (a hierarchy question, a call chain to
  a JDK method, what changes together with a file).
- Update the README where it has drifted: it says Kotlin "has not been tested
  on a large Kotlin codebase" (it has, on ktor; see FINDINGS), and the Known
  limits should say plainly that Kotlin and Scala need bytecode.
- Move the recommendation "build with bytecode" up, next to `codegraph index`.

Done when: someone who has never seen the project gets from clone to a first
answered question using only the README.

### 3. CLI messages and failure cases

Go through what a first user hits when something is missing, and make each
message say what to do:

- `relate` not on PATH, indexer binary not built, `javap` missing when
  bytecode is asked for, no class files found, not a git repository, store
  missing when `query`/`mcp`/`status` is called before `index`.
- `codegraph --help` and each subcommand's `--help`: complete, same wording
  as the README.
- `codegraph install` run twice, and run in a repository that already has a
  `CLAUDE.md` and `.mcp.json` with other content: nothing of the user's is
  lost.

Done when: each case above prints one or two lines with the fix, no traceback.

### 4. Trim `relate-code/`

- `eval/` grew by accretion: `truth.py`, `truth2.py`, `truth3.py`, `score.py`,
  `matrix.sh`, `matrix_report.py`, `usage.py`, `validate.py`, and 265 result
  files. Decide per file: needed to reproduce a number in FINDINGS, or not.
  Merge the three truth scripts or name them after what they produce. Add
  `eval/README.md`: what each script does, how to rerun one batch, which paths
  are assumed (several are hard-coded to `/home/user/work/...`; make them
  arguments or environment variables with a stated default).
- `eval/results/`: keep the summaries FINDINGS cites, drop raw runs that
  nothing refers to. Check every link from FINDINGS still resolves.
- In `cg_export.py`, `cg_bytecode.py`, `cg_mcp.py` and `codegraph`: remove dead
  code, unused environment switches and leftover debug paths. List every
  environment variable that remains in one table in the README.
- `test_units.py` covers staleness and bytecode names only. Add cheap tests
  for what broke during development: the CLAUDE.md block (insert, replace,
  keep foreign content), absolute bytecode paths, and the `path` tool on a
  tiny fixture graph if one can be built without the indexer.

Done when: every file in `relate-code/` is either used by the tool or
explained in `eval/README.md`.

### 5. Docs: three documents with three jobs

- `VISION.md` (354 lines) holds the original goals plus three rounds of plans.
  Cut it to the goals and the "fulfilled when" list, with one line per round
  on what happened. Plans that were carried out belong in git history.
- `FINDINGS.md` (913 lines) is a lab notebook in the order things happened.
  Reorder it by topic (what helps, graph accuracy, agent behaviour, Relate,
  indexer, how to reproduce), keep every number and every "not measured"
  statement, drop superseded tables or mark them as earlier state. Put a
  ten-line summary at the top.
- `OVERVIEW.md` stays short. Update its test-suite row from FINDINGS.
- Remove this file when the list is done.

Done when: no statement appears in two documents with different numbers.

### 6. The indexer patches

- Write `docs/relate/INDEXER_PATCHES.md`: each change against upstream
  commit 809b60f7 (file, what it does, which test covers it, measured effect).
  `git diff 809b60f7 HEAD -- internal src tests` is the source.
- Record the outcome of the test-suite comparison (changed code against
  unmodified upstream). If a failure is caused by our changes, fix it or state
  it. Note that the full suite takes about 45 minutes here and that one suite
  runs with `CBM_TEST_ONLY=<suite>` or `<suite>:<test>`.
- Say for each patch whether it is fit to offer upstream.

Done when: someone can rebase the patches onto a newer upstream from that
document alone.

## Not in this pass

Delta refresh, Kotlin type resolution, lambda parameter types, one node per
overload, more evaluation runs. All parked in OVERVIEW.md.
