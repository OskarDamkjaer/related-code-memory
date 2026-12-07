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

## 1. Bug: library jars passed to `--bytecode` lose edges

Cost: about an hour.

Jars given with `--bytecode` are read as project classes. A call into a
library class that has no graph node is then counted as compiler-generated
and dropped, instead of becoming an external edge: on commons-lang,
compiler-added calls fell from 19,238 to 11,264 (FINDINGS, "Library types
from the Maven classpath"). A library jar can also carry the project's own
class names (commons-text bundles commons-lang3).

First step: in `cg_bytecode.read`, send jars without a class that matches a
source type to `lib_types` (headers only), and keep class directories as
they are. Check on commons-lang that the counts match a run without jars.

## 2. Bug: `index` runs Maven by itself

Cost: about an hour.

With a `pom.xml`, `index` runs `mvn dependency:build-classpath` for library
types: it writes `target/codegraph.cp` into every module, retries online
when offline fails, and the first javap pass took 204 s on neo4j. A trial
user will not expect that.

First step: make it opt-in (`--libs`), or run it only when `--build` is
set, and print what it does. Keep the jar-header cache.

## 3. Onboarding and installation

Cost: open; a separate piece of work.

Next after the bugs. Nothing in the README or install path was checked on a
clean machine since the build requirement and `--build` came in. First
step: one fresh install on a clean machine, on neo4j and on a small Maven
project, writing down every step that needed knowledge the README does not
give.
