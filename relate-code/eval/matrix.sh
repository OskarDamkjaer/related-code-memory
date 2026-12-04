#!/bin/sh
# Model matrix: the full task set per model (with a shell), then the question tasks without a
# shell. Sequential on purpose: change tasks reuse worktrees, and their hidden tests must be
# scored before the next model overwrites the tree.
cd "$(dirname "$0")"
W=${WORK:-/home/user/work/eval}
ALL=Q1,Q2,Q3,Q4,Q5,Q6,H1,H2,H3,H4,H5,C1,C2,C3,C4,C5,C6,C7,C8
QS=Q1,Q2,Q3,Q4,Q5,Q6,H1,H2,H3,H4,H5
for m in ${MODELS:-haiku opus}; do
  MODEL=$m python3 run.py run --tasks $ALL > $W/run-$m.log 2>&1
  MODEL=$m python3 score.py --tests --judge > $W/scores-$m.md 2> $W/score-$m.err
done
for m in ${NOSHELL_MODELS:-sonnet haiku opus}; do
  NOSHELL=1 MODEL=$m python3 run.py run --tasks $QS > $W/run-$m-noshell.log 2>&1
  NOSHELL=1 MODEL=$m python3 score.py --judge > $W/scores-$m-noshell.md 2> $W/score-$m-noshell.err
done
