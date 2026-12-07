# Working on codegraph

A research prototype: a code graph of JVM repositories in Relate, for coding
agents and people. Read [docs/OVERVIEW.md](docs/OVERVIEW.md) for where it
stands, [docs/REFERENCE.md](docs/REFERENCE.md) for how it behaves, [docs/TODO.md](docs/TODO.md) for open work and
[docs/PARKED.md](docs/PARKED.md) for ideas set aside.

## What to look for

When asked about the state of the project or what comes next, look for what
would make the graph more accurate, faster or more useful to an agent on real
work, and for bugs that give wrong answers. Examples of the kind wanted:
completeness and accuracy of edges, a bug that produces wrong edges, harder
tasks where an agent has to explore, delta refresh in its various shapes,
Scala from source on small projects, memory and query speed. README and
install polish only when asked.

Try things rather than reason from the docs: build, index a small project or
neo4j, query it, read what comes out. Write each idea into docs/TODO.md in
its shape (what we know, a first step). When an idea is done or dropped,
move the conclusion to docs/FINDINGS.md and delete it from TODO.md.

Keep rigor light: one run and a look at the transcripts or numbers is enough
to decide whether an idea is worth more. Say when a result is from one run.

## Practical

- Build the indexer: `make -f Makefile.cbm cbm -j"$(nproc)"` (about 5 minutes
  on four cores, into `build/c/`).
- Unit tests: `python3 codegraph/test_units.py`.
- Quick end-to-end check: a few Java classes in a fresh git repository,
  compiled with `javac -d target/classes`, then `codegraph index`, `query`,
  and `mcp` over stdio.
- The bytecode merge prints `confirmed_*` and `added_*` counts; they compare
  the source graph with what the compiler emitted.
- Evaluation harness and earlier runs: `codegraph/eval/` (see its README).

## Writing docs

Plain and direct, no em-dashes.

Measured numbers go in docs/FINDINGS.md only, with the date, the repository
and how often it was run. README, OVERVIEW, REFERENCE and ONBOARDING
describe behaviour in words and link to FINDINGS, so they do not go out of
date with the next run. TODO and PARKED may quote a number as part of
"what we know"; say where it is from.

It is an idea-stage prototype with one user. Do not write docs that make it
sound like a product.
