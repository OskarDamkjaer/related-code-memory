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

Nothing in the README or install path was checked on a
clean machine since the build requirement and `--build` came in. First
step: one fresh install on a clean machine, on neo4j and on a small Maven
project, writing down every step that needed knowledge the README does not
give.

## 2. Semantic entry points (graph RAG)

Cost: one or two sessions.

What we know (FINDINGS, "Semantic entry points, first try", one run on
commons-lang): jina-embeddings-v2-base-code over names and doc comments
finds the answer to a vague question in the top 10 for 16 of 18 questions,
BGE-small for 12, full-text for 8. Embedding took 253 s for 3,474 symbols
on 4 cores. Word vectors do not work.

First step: an agent trial, not more retrieval numbers. Add a `search`
mode that embeds the question and returns the top 10 with one hop of
context, store vectors in a Relate vector index, and run a few eval tasks
whose prompts describe behaviour rather than names, with and without it.
Speed matters before neo4j: cache embeddings by text hash, try a quantized
model.
