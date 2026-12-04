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
- This is a hard fork of codebase-memory-mcp at commit 809b60f7. We do not
  plan to merge from upstream again, so upstream files that codegraph does not
  need can go (task 1). What we use from upstream is the indexer binary, built
  by `make -f Makefile.cbm cbm`. Our own work is `relate-code/`, `docs/relate/`
  and about 400 changed lines under `internal/cbm/`, `src/pipeline/` and
  `tests/`.
- Keep `LICENSE` and `THIRD_PARTY.md`, and say in the README where the indexer
  comes from. The licence requires the attribution.
- No backwards compatibility to keep. There are no users yet.
- Remove rather than comment out. Git has the history.
- Plain language in docs. State what was measured and what was not.

## Tasks, in order of value

### 1. Remove what codegraph does not use

Decided: hard fork. Remove what codegraph does not use, in delete-only
commits so that each one is easy to review and to revert.

- First find out what the build needs: from a clean clone, `make -f
  Makefile.cbm cbm` must still produce `build/c/codebase-memory-mcp` after
  every deletion. Check the Makefile for references before deleting a
  directory.
- Candidates, top level: `graph-ui/`, `plugin/`, `Formula/`, `pkg/`,
  `private/`, `test-infrastructure/`, `tools/`, `scripts/`, `install.sh`,
  `install.ps1`, `flake.nix`, `flake.lock`, `glama.json`, `server.json`,
  `CODE_OF_CONDUCT.md`, `CONTRIBUTING.md`, `DCO`, `MAINTAINERS.md`,
  `SECURITY.md`, and everything in `docs/` except `docs/relate/`. Some of
  these the build may need (generated tables, embedded UI assets): keep those
  and say why in the commit message.
- `.github/`: workflows, issue templates, CODEOWNERS and dependabot are
  upstream's. Remove them, so that nothing runs or notifies on push.
- `.gitignore`: cut to what this repository produces.
- Leave the C sources under `src/`, `internal/` and `vendored/` alone, also
  the parts codegraph does not call (upstream's own MCP server, its CLI, the
  other languages). Cutting inside the C code is a different job with a real
  risk of breaking the indexer.
- `tests/`: keep. It is the only safety net for the indexer patches. See
  task 7 for its state.
- Then move `docs/relate/*` to `docs/` and `relate-code/` to wherever reads
  best from the root (for example `codegraph/`), and fix every path: README,
  the `.mcp.json` that `codegraph install` writes, the indexer lookup in
  `relate-code/codegraph`, links between the documents.

Done when: every top-level entry is either part of codegraph or needed to
build the indexer, and a clean clone builds and indexes.

### 2. Root README says what this repository is

Today the root `README.md` is upstream's (1,200 lines, badges, 17 MCP tools).

- Replace it with ours. Simplest: the current `relate-code/README.md` becomes
  the root README, with three sentences on top about what codegraph is and a
  line that the indexer is a fork of codebase-memory-mcp (link, commit, MIT).
- Link `OVERVIEW.md` and `FINDINGS.md` from it.

Done when: the first screen of the repository on GitHub describes codegraph.

### 3. Install path, once more, by the book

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

### 4. CLI messages and failure cases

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

### 5. Trim `relate-code/`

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

### 6. Docs: three documents with three jobs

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

### 7. The indexer patches

- Write `docs/relate/INDEXER_PATCHES.md`: each change against upstream
  commit 809b60f7 (file, what it does, which test covers it, measured effect).
  `git diff 809b60f7 HEAD -- internal src tests` is the source.
- State of the indexer's test suite on the changed code: 10,987 pass, 55 fail.
  3 were a test that expected the old nested-type names (fixed, that suite now
  passes 87 of 87). 11 are process-tree and deadline tests that failed before
  the changes too. The other 41 are not attributed, and part of the run
  happened on a full disk. Not required for this pass. If someone wants to
  know: the full suite takes about 45 minutes here, one suite runs with
  `CBM_TEST_ONLY=<suite>` or `<suite>:<test>`.
- Say for each patch whether it is worth offering upstream as a courtesy.

Done when: someone can see from that document what differs from upstream and
why, and could carry a patch over by hand if upstream ever becomes
interesting again.

## Not in this pass

Delta refresh, Kotlin type resolution, lambda parameter types, one node per
overload, more evaluation runs. All parked in OVERVIEW.md.
