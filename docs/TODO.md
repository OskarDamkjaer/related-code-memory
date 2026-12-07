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
