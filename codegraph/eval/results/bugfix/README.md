# Bug-fix trial, 2026-12-08

Traces of `../../bugfix_trial.py` on neo4j (2994b43b with three fixes
reverted), Sonnet, `codegraph` on PATH with an instruction as system prompt: the
`install --cli` section in rounds 1 and 2, the one line in round 3, in the task text in rounds 4 and 5. One run per task in rounds 1 and 2, two in rounds 3 to 5. Write-up: docs/FINDINGS.md, "Bug fixes
that need exploring".

| Path | What |
| --- | --- |
| `round1/T1`, `T2`, `T3` | issues that name the classes |
| `round2/T1b`, `T2b` | the same bugs, described as symptoms only |
| `round2/T3` | T3 again |
| `round4-usage-in-task/TASK/run-N` | the same line as the last paragraph of the task text, two runs per task |
| `round5-find-fix/TASK/run-N` | as round 4, after the `find` fix and the new `--usage` text; T3 run 1 rescored with spotless skipped |
| `round3-usage/TASK/run-N` | the one line that points to `codegraph --usage`, two runs per task; `why.txt`: three agents asked afterwards why they did not use it |
| `*/transcript.jsonl.gz` | the full `claude -p --output-format stream-json` trace: every message, tool call and tool result |
| `*/steps.txt` | the tool calls in order, with the shell command; `bugfix_trial.py log DIR` rebuilds it from the transcript |
| `*/patch.diff` | what the agent changed |
| `*/result.json` | time, cost, turns, counts of graph calls and greps, hidden-test result |
| `*/rescore.log` | T1 and T1b scored again with the agent's main code and the fix's tests (the agent had edited the same test file) |
| `patches/T1.patch`, `T2.patch`, `T3.patch` | the tests used for scoring: the fixes' own tests; T2 with one added assertion |
| `patches/fix-*.patch` | the real fixes (main code only) |
| `t3-query.txt` | the one query that answers T3's search, and its output |

The prompts are in `bugfix_trial.py` (`TASKS`). To read a trace:

```bash
zcat round2/T3/transcript.jsonl.gz | jq -c 'select(.type=="assistant") | .message.content[] | select(.type=="tool_use") | .input'
```
