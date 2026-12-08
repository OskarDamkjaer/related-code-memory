# Indexer patches

The indexer under `src/`, `internal/` and `vendored/` is
[codebase-memory-mcp](https://github.com/DeusData/codebase-memory-mcp) at
upstream commit `809b60f7` (2026-12-04), MIT. This is a hard fork: we do not
merge from upstream. Everything that differs from that commit in the C code is
listed here, about 460 lines in 16 files for entries 1 to 4, a new file of
about 500 lines for entry 5, plus the Scala grammar, which is
upstream tree-sitter-scala copied unchanged (entry 4). To see it:

```bash
git diff 809b60f7 HEAD -- src internal tests
```

Measured effects are on neo4j/neo4j (Java) and ktor (Kotlin), against what the
compiler emitted (`codegraph/eval/bytecode.py`). Details in
[FINDINGS.md](FINDINGS.md) under "Kotlin and Scala" and "Two indexer bugs
behind most of the missing Java calls".

## 1. Kotlin declarations

Commit `8b4113d5`. Four extraction bugs in Kotlin code:

| Bug | Fix | Where |
| --- | --- | --- |
| `companion object { ... }` has no name node, so it got no definition and its members were dropped | the unnamed companion is a type called `Companion`; a named one keeps its name | `extract_defs.c` `extract_class_def`, `extract_unified.c` `compute_class_qn`, `lsp/kotlin_lsp.c`, `doclink_jvm.c` |
| members of an `enum class` sit in an `enum_class_body` that the body lookup did not know, so they became file-level functions | `find_class_body` knows `enum_class_body` | `extract_defs.c` |
| tree-sitter-kotlin has no `name` field on classes, so a class nested two levels deep lost one name segment | one helper, `cbm_kotlin_class_name`, used by the def walk, the call-scope walk and the enclosing-function name | `helpers.c`, `helpers.h`, `extract_defs.c` `compute_class_qn` |
| `val factory = Jetty` was named `Jetty`: the initializer's identifier was taken before the declared name | look in `variable_declaration` first; no name for `val (a, b) = ...` | `extract_defs.c` `resolve_kotlin_var_name` |

Tests: three new tests in `tests/test_extraction.c`
(`kotlin_companion_object_members`, `kotlin_object_declaration`,
`kotlin_nested_class_qn`). Expectations that encoded the old names were
updated in `tests/test_doc_mentions_jvm.c` and
`tests/test_kotlin_typed_calls.c`.

Effect on ktor: 292 more types, 1,047 more fields; compiled calls that map to
a source node 98.1% → 98.7%. Kotlin call recall from source did not move
(53% → 52%): more declarations also means more compiled calls to find.

Upstream: **worth offering.** Plain bugs, language-local, with tests.

## 2. JVM calls classified as service calls keep their call edge

Commit `11bef907`. The indexer classifies calls as service calls (GraphQL,
config, gRPC, HTTP) by name. A classified call got a `GRAPHQL_CALLS` or
`CONFIGURES` edge instead of a call edge. In neo4j every call into
`org.neo4j.gqlstatus` lost its call edge that way. For Java, Kotlin and Scala
the call edge is now emitted next to the service edge.

Where: `src/pipeline/pass_parallel.c` `emit_service_edge`,
`src/pipeline/pass_calls.c` `emit_classified_edge`.

Tests: none of its own. Covered only by the bytecode comparison.

Effect on neo4j: Java call recall 87.8% → 91.0%, precision unchanged at 95.8%.

Upstream: **worth reporting as an issue**, not as this patch. The patch is
JVM-only; the underlying question is whether a name-based classification
should ever replace a resolved call, which is upstream's design decision.
A repro is one Java call into a package named `...gqlstatus`.

## 3. Java nested types resolve across files

Commit `4dac9edb`, test expectation updated in `71fe165c`. Two parts:

- Nested Java types keep their owner chain in cross-file names
  (`p.Outer.Inner`, not `p.Inner`). Flattened, every `Builder` in a package
  shared one name, was marked ambiguous, and no call on one resolved across
  files. Java only: the Kotlin resolver keys nested types by the flat name and
  lost about 1% of calls with the chain. Switched per file through a
  thread-local flag. Where: `src/pipeline/pass_lsp_cross.c`
  (`pxc_jvm_identity`, `pxc_jvm_rename`, `pxc_jvm_chain_qn`).
- When the `Class.method` tail of a resolved call matches several graph nodes
  (every `Builder.build` in a project), the node whose full name ends with the
  whole resolved name wins instead of the call being dropped. Where:
  `src/pipeline/lsp_resolve.h` `cbm_pipeline_lsp_target_node_policy`.

Tests: none of their own. `tests/test_java_type_scope.c` was updated where it
expected the flat name (`q41.X41` is now `q41.Outer41.X41`; the calls it
checks still resolve to the same methods). That suite passes 87 of 87.

Effect on neo4j: Java call recall 91.0% → 93.3%, precision 95.8% → 96.2%.
ktor and Gatling unchanged within 1%.

Upstream: **the tie-break is worth offering**: small, language-neutral,
removes a whole class of dropped calls. The owner-chain part is worth an
issue rather than this patch, because the thread-local switch and the
Java-only scope are workarounds for how the Kotlin resolver names nested
types.

## 4. Scala: newer grammar, package objects, constructor parameters

Three changes for Scala (FINDINGS, "Scala: guard workaround, package objects,
vals with an owner" and "tree-sitter-scala 0.26.15 vendored").

| Bug | Fix | Where |
| --- | --- | --- |
| tree-sitter-scala `14c5cfd2b8e0` left ERROR nodes in 42 of neo4j's 3,335 Scala files (17,249 lines); one cause, minimized: a case guard whose arrow ends the line, inside an anonymous class body, turned a 2,096-line file into one ERROR node | grammar replaced by upstream 0.26.15 (`5bcbc364dd22`), files copied unchanged; 0 files with ERROR nodes | `internal/cbm/vendored/grammars/scala/`, MANIFEST.md |
| `package object b { ... }` was no definition: its vals had no owner and its defs were file-level functions | `package_object` is a Scala class type | `lang_specs.c` `scala_class_types` |
| constructor parameters (`case class A(x: Int)`) had no definition | each `class_parameter` is a Variable with `parent_class` and a qualified name under the class (`A.x`), so same-named parameters of several classes in one file stay apart | `extract_defs.c` `extract_scala_class_parameters` |

Tests: `extract_scala_guard_arrow_in_anonymous_class`,
`extract_scala_package_object_is_a_type` and
`extract_scala_class_parameters_are_variables` in `tests/test_extraction.c`.

Effect on neo4j with class files, one run each: compiler calls without a
callee node 133,525 → 119,194 with package objects (and the export change
that names them) and a text workaround for the guard bug; 67,869 → 67,079
from the grammar alone, measured at the end. Constructor parameters: fields
that only class files had 19,356 → 7,744.

Upstream: all three are **worth offering**. The grammar bump is a re-vendor
with no extractor change.

## 5. `extents`: statement, block and method around a line

A new subcommand, `codebase-memory-mcp extents`, used by the `usages` MCP
tool to show the source of a call site (REFERENCE, "`usages`: call sites
with their source"). It reads requests on stdin (`path`, `line`, optionally
the callee name, a search window and a constructor flag, tab separated),
parses each file with tree-sitter and prints the first and last line of the
enclosing statement, block and method, plus whether a call of that name was
found on the line. It reads no project and needs no daemon.

Where: `src/cli/extents.c`, `src/cli/extents.h`; one branch in `src/main.c`
`handle_subcommand`; `extents` in the stateless list in
`src/daemon/bootstrap.c`; `Makefile.cbm` `CLI_SRCS`.

The node types that count as statement, block, method and call are tables
in `extents.c` for Java, Kotlin, Scala and Rust. Upstream's `CBMLangSpec` has
function and call node types per language, but counts lambdas as functions
and has no statement level, so they are not used here.

Tests: none in C. `test_extents` and `test_usages_context` in
`codegraph/test_units.py` run the built binary.

Upstream: **not for upstream as it is.** Upstream answers the same need
with `get_code_snippet` (a symbol's source from stored line ranges, with a
size budget).

## The indexer's test suite

The C test suite (`make -f Makefile.cbm test`) was run in full after this
repository was cut down to codegraph: 11,026 passed, 16 failed, 10 skipped.

- 6 failures read files that were removed with upstream's packaging and
  scripts (listed below).
- 10 are process-tree and deadline tests (`test_subprocess.c`,
  `test_index_supervisor.c`, one in `test_mcp.c`). Tests of this kind failed
  before the patches too; they depend on the machine's process handling, not
  on the indexer's output.

An earlier full run, before the cut and partly on a full disk, had 55
failures, 41 of them not attributed. They do not occur in this run.

A full run takes about 45 minutes. One suite: `CBM_TEST_ONLY=<suite>` or
`CBM_TEST_ONLY=<suite>:<test>` with the test runner
(`make -f Makefile.cbm build/c/test-runner`, about 20 minutes on four cores).
The suites that cover the patches pass: `extraction` 595, `java_type_scope`
87, `doc_mentions_jvm` 44, `kotlin_typed_calls` 1.

Removing upstream's packaging and scripts breaks a few upstream tests that
read those files from the checkout, by design. They test upstream's release
contract, not the indexer (checked after the cut):

- `tests/test_cli.c`: the supported-agent list must appear in `README.md`,
  `pkg/npm/README.md`, `docs/index.html` and `docs/llms.txt`.
- `tests/test_diagnostics.c` `diagnostics_soak_discovers_daemon_emitted_paths`:
  reads `scripts/soak-test.sh`.
- `tests/test_test_impact.c` `test_policy_repository_rules_map_every_kind_of_path`:
  reads upstream's `.codebase-memory.json`.
- `tests/test_security.c`, 3 tests: read or copy `scripts/vendored-checksums.txt`
  and `scripts/security-vendored.sh`.

The shell and Python scripts in `tests/` (contract checks, coverage and soak
helpers) were run by upstream's CI, which is gone. They are kept as they were
and not run.
