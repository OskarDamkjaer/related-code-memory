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

[ONBOARDING.md](../ONBOARDING.md) is a guide a colleague points their agent
at: eight steps from introduction through install, index, a with-and-without
run of one task of theirs, the personal instruction line and a prompt to
judge usefulness later. Written 2026-12-07, not run yet. Nothing in it or in
the README was checked on a clean machine since the build requirement and
`--build` came in. The install still builds the indexer from C (compiler,
make, 5 to 10 minutes); a prebuilt binary per platform would remove the
largest step.

First step: run ONBOARDING.md with an agent on a clean machine, on a small
Maven project, and fix every step that needed knowledge the guide does not
give. Then one colleague.
