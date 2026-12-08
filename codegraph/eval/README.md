# Evaluation harness

Scripts and results behind the numbers in [docs/FINDINGS.md](../../docs/FINDINGS.md).
Nothing here is needed to use codegraph.

Two kinds of measurement:

- **Graph accuracy**: the graph compared with what the compiler resolved
  (`bytecode.py`).
- **Agent tasks**: the same headless Claude Code agent on the same tasks in
  several setups (`run.py`, scored by `score.py`). The setups are `baseline`
  (built-in search and file tools only), `cbm` (upstream codebase-memory-mcp),
  `codegraph`, and `codegraph-bc` (codegraph with class files).

All runs used neo4j/neo4j. The task list and the expected answers were
written down before the runs (`tasks.json`, `truth/`).

## Files

| File | What it does |
| --- | --- |
| `tasks.json` | the 24 tasks: C1-C8 code changes from neo4j history, Q1-Q6 questions (batch 1), H1-H5 harder questions (batch 2), B1-B5 questions where receiver types, overloads or the JDK decide the answer (batch 3) |
| `run.py` | prepares one worktree and one index per task and setup, runs the agent, stores result, patch and transcript |
| `validate.py` | checks that each change task's hidden tests fail on the base commit and pass on the real commit, so they can tell a right change from a wrong one |
| `score.py` | scores the runs: answers against `truth/`, change tasks by their hidden tests (`--tests`), the rubric question Q5 by a model call (`--judge`); writes `scores.json` and `scores.md` |
| `truth.py` | ground truth for Q1-Q6 from source text and git only, independent of any graph → `truth/truth.json` |
| `truth2.py` | ground truth for H1-H5 from bytecode and git → `truth/truth2.json` |
| `truth3.py` | ground truth for B1-B5 from bytecode only; also checks a call chain an agent gave for B5 → `truth/truth3.json` |
| `truth/Q5_rubric.md` | the rubric the judge uses for Q5 |
| `bytecode.py` | graph accuracy: recall and precision of types, methods, fields, inheritance, calls and field access against `javap` output |
| `wiring_report.py` | dependency injection and reflection out of the class files of a built checkout, without a graph: reflection call sites with constant arguments, injection points by number of providers, samples |
| `wiring_vs_grep.py` | for every `REFLECTS` and `WIRED_TO` edge of an indexed repository: whether the using file contains the target's name, and in how many source files that name occurs |
| `semanticdb.py` | Scala: references from scalac's SemanticDB files for one module, compared with the graph's call and read edges there |
| `rust_grep.py` | Rust: for functions whose name is declared once in the repository, the lines where grep finds a call compared with the lines of the graph's `INVOKES` and `REFERENCES` edges |
| `rust_ir.py` | Rust: the graph's calls for one crate against the direct calls in the LLVM IR of a debug build, the nearest thing to class files; counts per kind what each side has alone and how many inferred edges the compiler confirms |
| `java_closure.py`, `java_sites.py` | ground truth from `javap` for the commons-compress questions: everything that reaches a method through static call targets; declarers and callers of a method by the receiver's static type |
| `rust_closure.py` | the same closure for Rust from the LLVM IR, next to the graph's |
| `usage.py` | which graph tools the agents called, errors, and the Cypher they wrote |
| `matrix.sh` | runs and scores all tasks for several models, with and without a shell |
| `matrix_report.py` | the tables across that model matrix |
| `cli_trial.py` | signature changes on a built apache/commons-cli: no graph, the MCP server, or the `codegraph` shell commands, each with a one-line or the `install` instruction; counts graph calls and greps per run, scored by compiling; results in `results/cli-trial/` |
| `bugfix_trial.py` | three real neo4j bug fixes, reverted and given as issues, with `codegraph` in the shell; scored by the fixes' own tests; writes each run's tool calls in order (`steps.txt`); results in `results/bugfix/` |
| `bench.py`, `bench_tasks.json` | change tasks where callers mostly never name the type, run in a built neo4j checkout and scored by compiling; results in `results/bench/`; the steer trial in `results/trial-steer/` |

The truth scripts keep their numbers: each writes the file with the same
number, which `score.py` reads.

## Results

Copied from `WORK` after each run. Each one is cited in FINDINGS.

| Path | What |
| --- | --- |
| `results/runs/` | batch 1 and 2 runs with Sonnet: per task and setup `result.json`, `patch.diff`, `tests.json`, the compressed transcript |
| `results/scores.json`, `results/scores.md` | scores of those runs |
| `results/validation.json` | output of `validate.py` |
| `results/tool-usage.txt`, `results/graph-queries.txt` | output of `usage.py` and `usage.py --queries` |
| `results/matrix/` | scores per model, with and without a shell |
| `results/batch3/run1`, `run2` | two runs of batch 3 in four setups |
| `results/cli-trial/` | `cli_trial.py`: 42 runs in seven arms (`table.md`), then the CLI arms again after two changes to the `usages` answer (`after-sections/`, `after-declaration/`), and with source lines shaped like `grep -n` output (`grep-lines/`) |
| `results/bugfix/` | `bugfix_trial.py`: round 1 (issues that name the classes), round 2 (symptoms only) `round3-usage` (the one-line instruction, two runs each, and `why.txt`) and `round4-usage-in-task` (the same line in the task text), per task `result.json`, `steps.txt`, `patch.diff`, transcript; `t3-query.txt`, the one query for T3 |
| `results/bytecode.json` | graph accuracy after round three |
| `results/bytecode-before-fixes.json` | the same before round three (the "was ... before" numbers) |

## Rerunning

Needs a neo4j clone with full history, Java 21, Maven, the `claude` CLI, and
the indexer built in this checkout (`make -f Makefile.cbm cbm`). A full batch
takes hours and costs real model usage.

Paths come from environment variables. All default to a place under `WORK`:

| Variable | Default | What |
| --- | --- | --- |
| `WORK` | `~/codegraph-eval` | scratch directory: worktrees, indexes, results |
| `NEO4J` | `$WORK/neo4j` | neo4j clone with full history |
| `RESULTS` | `$WORK/results[-MODEL][-noshell][-steer]` | where a run writes |
| `MODEL` | `sonnet` | model for the agent |
| `NOSHELL` | unset | `1`: the agent gets no Bash tool |
| `STEER` | unset | `1`: the codegraph setups also get the CLAUDE.md section `codegraph install` writes |
| `BYTECODE_JARS` | `$WORK/bytecode/C5/jars` | jars for the `codegraph-bc` setup, built at the task's base commit |
| `JAVAP`, `JAVAP_REPO` | `$WORK/bytecode/C5/javap.json`, `$WORK/bytecode/C5/neo4j` | class dump and checkout `score.py` uses to check a B5 call chain |
| `CBM` | `build/c/codebase-memory-mcp` | indexer binary |
| `JUDGE_MODEL` | `sonnet` | model that grades Q5 |

One batch, for example batch 2 in all three setups:

```bash
cd codegraph/eval
python3 run.py prepare --tasks H1,H2,H3,H4,H5
python3 run.py run --tasks H1,H2,H3,H4,H5
python3 score.py --tasks H1,H2,H3,H4,H5
```

Graph accuracy, with jars built at the indexed commit:

```bash
python3 bytecode.py JARS_DIR REPO/.codegraph/graph --repo REPO --out report.json
```

## Semantic entry points (optional, not part of codegraph)

`graphrag.py` compares full-text, BM25 and embedding search for 18 vague
questions on commons-lang (FINDINGS, "Semantic entry points, first try";
PARKED, "Semantic entry points"). Nothing in codegraph uses embeddings; this
is a script to run by hand.

```bash
pip install fastembed rank_bm25 spacy numpy
```

```bash
D=~/graphrag && mkdir -p $D && git clone --depth 1 https://github.com/apache/commons-lang.git $D/cl
```

```bash
codegraph index $D/cl --no-bytecode
```

```bash
codegraph query $D/cl "MATCH (m) WHERE (m:Method OR m:Type) AND m.path STARTS WITH 'src/main' RETURN elementId(m) AS id, labels(m) AS l, m.fqn AS fqn, m.name AS name, m.doc AS doc" --json > $D/corpus.json
```

```bash
codegraph query $D/cl "MATCH (a)-[r:INVOKES|DECLARES|OVERRIDES]->(b) RETURN elementId(a) AS a, type(r) AS t, elementId(b) AS b" --json > $D/edges.json
```

```bash
EMB=jina-code python3 codegraph/eval/graphrag.py $D
```

`EMB` is `jina-code` (best, 253 s to embed on 4 cores), `bge` or `spacy`
(the last needs `en_core_web_md` from the spaCy model releases). The models
come from Hugging Face; behind a proxy that blocks its Xet transfer, set
`HF_HUB_DISABLE_XET=1`. Questions and answers are in the script; for
another repository, replace `Q` and the package prefix `P`.
