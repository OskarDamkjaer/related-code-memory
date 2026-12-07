# Work log

Running log of the autonomous session working through docs/IDEAS.md.
Newest entry last. Each entry: what was tried, result, where the code is.
Read this first after a context compaction.

## Setup (2026-12-04)

- Goal: work on IDEAS.md while promising items remain; new ideas go to
  docs/NEW_IDEAS.md; failed attempts go to their own branch
  (`claude/idea-<name>`), main work stays on `claude/lucid-galileo-lqlp4x`.
- Environment: 4 cores, 15 GB. Network: git clone from GitHub works; Maven
  Central answers 429 on about 1 in 7 requests (Cloudflare); Google's mirror
  maven-central.storage-download.googleapis.com works, but writing global
  ~/.m2 / ~/.sbt config to use it was refused by the permission check.
  sbt launcher cannot start because of the 429s.
- Order: (1) stale class files bug, (2) bytecode merge as accuracy measure,
  (3) delta refresh, cheap shapes first, (4) Scala from source, (5) memory,
  (6) path speed, (7) harder tasks.

## 1. Stale class files bug: done

- Class files (or jars) older than the source file their class maps to are
  skipped as edge sources in `cg_bytecode.merge`; the class still resolves
  names (otherwise project types turned into External nodes, caught in
  testing). `meta.json: bytecode_stale_files`, `status` line, `[source only]`
  note in MCP answers. PARSER_VERSION 5 (cache holds per-class mtimes).
- Test: `test_stale_class_files` (end to end, skips without indexer/relate/javac).
- Noticed: a refresh that crashes leaves the old graph and nothing tells the
  agent (went to NEW_IDEAS).

## 2. Source accuracy from the merge counters: implemented

- `cg_bytecode.source_accuracy(st)`; `bytecode_added_src_*` counts compiler
  edges whose both ends are source nodes (JDK targets cannot be in a source
  graph, so they do not count against it). Logged at index time, stored in
  meta.json. Unit test `test_source_accuracy`. To validate on neo4j.

## 3. Failed rebuilds are visible: done (was a NEW_IDEAS entry)

- `.codegraph/last_index.json` written by every index run (atexit): ok,
  time, short error. `status` prints it; MCP answers get a
  `[rebuild failed]` note while the last run failed and none is running.

## 4. Delta refresh, shape 1: incremental git history: done

- `Exporter.git_log()` caches the raw `git log` output in
  `.codegraph/git-log.cache` (first line: head sha). Same head: cached. Cached
  head is an ancestor: only `old..HEAD` is read and prepended. Otherwise a
  full log. Byte-identical to a full log (checked on neo4j and in
  `test_git_log_cache`, which includes a reset).
- neo4j (86,800 commits): full `git log` 13 s (with a Maven build running);
  50 new commits 0.7 s; unchanged head 0.3 s. Parsing the log stays ~2.4 s.

## 2b. Source accuracy, per language, validated on neo4j

- First version mixed Java and Scala (neo4j has 18k Scala classes in Cypher)
  and gave nonsense (supertypes 38%). Now derived from the final edge
  origins, per language of the source node's file.
- neo4j HEAD 2994b43b (2026-10-20), built with Maven in 5 min (4 cores, one
  429 retried by Maven with -Daether.connector.http.retryHandler.count=10).
  Index with bytecode: 287 s, of which javap 200 s (cold cache).
- Java: calls 89% found / 96% confirmed; reads 83/83; writes 78/98;
  supertypes 100/100. FINDINGS javap eval: calls 94 / 96-98.
- Scala: calls 36/55, supertypes 1/99 (!), reads/writes 0.
- Scala from source can be studied on neo4j's Cypher modules: no sbt needed.
  Downloading the Scala 3 compiler was refused by the permission check
  (pushed a note to the user, then a second one: not needed).

## 5. Scala supertypes from source: fixed

- Indexer stores Scala `base_classes` as the whole `extends ... with ...`
  clause; `cg_export.scala_bases` splits it. Names that resolve to an object
  are mapped to the companion class/trait.
- neo4j Scala supertypes: 1/99 -> 68/97 (found/confirmed). 93% of the rest
  are compiler-added inherited traits, not declared in source.
- Next for Scala: calls (36/55) and reads/writes (0).

## 6. Scala calls: apply/unapply rule, then stopped

- `Exporter.scala_apply_calls`: `Foo(` / `Foo[` in a Scala method that uses
  type Foo -> INVOKES `Foo$.apply`; in a pattern (`case Foo(`, `x @ Foo(`)
  -> `unapply`. 1,514 edges on neo4j, 96% confirmed by the compiler (first
  version without the pattern rule: 77%).
- Scala calls 36 -> 38% found. Remaining misses are parameterless members
  and name guesses that need types. Stopped; SemanticDB went to NEW_IDEAS.

## 7. File history across renames: done (from the README limits ideas)

- 49% of neo4j's current source files had history under older paths.
  `Exporter.current_paths` maps every change to the file's current path
  (newest-first log, rename chains, re-created paths are new files). Git
  log cache format v2 (`--name-status -M`). Matches `git log --follow` on
  5 of 5 files checked. Test `test_git_renames`.
- Profiling of the 74 s export was interrupted by the user; not resumed yet.

## 8. Service loading: done

- `Exporter.service_providers`: META-INF/services in repo files, class dirs
  and jars -> PROVIDED_BY. neo4j: 182 edges. In schema text and README.

## 9. Every call site (with bytecode): done

- merge collects `_lines` per edge in `put`; written as `lines:int[]`
  (Relate array, `;`-separated); `usages` shows `path:4,5`. neo4j: 26% of
  call edges have several sites, ~690k sites were hidden. Source-only needs
  an indexer patch (IDEAS).

## 10. Accuracy per strategy; static import bug: done

- `meta.json: strategy_accuracy` (per language and INVOKES.strategy).
- Found `lsp_static_import_text` 0% on 2,977 Java edges: static imports of
  library methods linked to same-named project methods. Fixed in
  `map_edges`. Java calls 97% confirmed.
- Java `unique_name` is 92% right: do not drop guesses by default.
- Open, small: `lsp_constructor_synth` INVOKES (121) not confirmed though
  correct.

## 11. Memory: shared graph server: done (default on)

- `SharedRelate`: one `relate serve --read-only --http` per store,
  server.json + flock + clients/<pid>. neo4j, 3 sessions: 2.0 GB vs 5.7 GB.
  Swap during a session picked up. `CODEGRAPH_SHARED=0` for the old mode.
- `path` speed: 3.2 s now; the 13 s was a loaded machine. Idea closed.

## 12. Harder tasks, light: running

- `codegraph/eval/light.py`: per commit, worktrees at the parent (plain /
  source-only graph + install), `claude -p` sonnet once each, commit message
  as task, no build. Records cost, turns, graph calls, files found vs the
  real commit's main files.
- Commits: a70dcb0226 (consensus index into rollback entry, 8 main files),
  cba485c223 (last tx id in V11 log header). Results in
  /home/user/work/light/results (not in the repo; rows copied to FINDINGS).
- lsp_constructor_synth: 121 edges were a same-named class in another package; dropped by an import/package check (corrects item 10).
- Results: 0 graph calls in all graph runs (server connected, tools listed,
  CLAUDE.md section present). Files found 8/8 vs 8/8, 2/6 vs 5/6 (variance).
  $1.14 total. Next: hooks that put graph answers in front of the agent.

## 13. Post-edit hook: running

- `codegraph hook` (cg_hook.py): PostToolUse on Edit/MultiEdit/Write of
  .java/.scala/.kt. Finds declarations in old_string that changed in
  new_string (regex), looks up those methods in the edited file, prints
  callers in other files (main code listed, tests counted) and overrides as
  `additionalContext`. `codegraph install --hook` writes .claude/settings.json.
  Logged to .codegraph/hook.log. Probe: additionalContext does reach the agent.
- Hand test on LogFormat.newHeader: 3 main callers + 26 test files, 5.6 s
  (shared server start included).
- light.py: SETUPS env, setup `hook`. Running cba485c223 hook once.
- Scala suffix_match drop: decided no from stored numbers (FINDINGS).
- README Scala numbers updated.

## 14. Every call site without bytecode: done

- Indexer patch (graph_buffer.c, cbm_gbuf_insert_edge): duplicate CALLS keep
  a sorted `sites` list; export writes `INVOKES.lines`. Small project:
  [4,5,7]. neo4j source only: 91% of compiler sites found (69% before), 2%
  extra. Hook output uses lines too.
- Hook run 1 (cba485c223): fired on every edit, showed nothing: agents edit
  one parameter line, declaration not in old_string. Fixed (whole-file
  compare), once per session, hook no longer stops the shared server.
  Replay of run 1's edits: would have flagged TransactionLogFile (missed in
  every run). Run 2 running.
- Hook runs 1-3 (fixed): hook shown 2x each, agent kept old signatures
  and added overloads in 3/3 (2/6 files). Without hook output: changed
  callers (5/6). Written to FINDINGS "Post-edit hook". Next (NEW_IDEAS):
  allow test edits, score by compiling.

## 15. Java calls missed from source: bucketed

- Source-only (sites-wt, 2994b43b) vs bytecode graph, pairs between source
  nodes: 250,547 compiler pairs, 11.1% missing (matches the stored 89%).
  Buckets: var.call 31%, call on a call's result 22%, constructor 14%,
  name not on the line 11%, unqualified 10%, Type.call 4%.
- Repro (scratchpad/chain): `config.build(null)` and `make().build("y")`
  resolve only by unique_name while `.size()` on the same receivers is
  lsp_type_dispatch. Calls with arguments look like the gap. Looking.
- Cause found for part of it: own-file methods registered before imports
  are read -> unknown return type. Fix java_fix_local_returns. neo4j:
  calls found 88.8 -> 89.7%, confirmed 97.2 -> 97.6%. Source-only missing
  11.1 -> 10.2%. Left: generics (Mockito verify), lambda params, patterns.
  (Commit message of that fix lost its code examples to shell backticks;
  FINDINGS has the full text.)
- Identity generics (Mockito verify/spy, InOrder.verify, doX().when(x),
  Objects.requireNonNull): calls found 89.7 -> 90.2%, confirmed 97.8%.
- Pattern variables bound: +386 lsp edges, found flat in absolute terms
  (share moved only because the denominator moved). Found run-to-run noise
  of about 1% in edge counts: new bug in IDEAS. Next: that bug.
- Not a bug after all: same binary gives identical output (3 bytecode runs,
  2 source-only runs). The Mockito-build run alone is odd, unexplained.
  Mockito + patterns together: +1,837 found calls (abs), 97.8% confirmed.

## 16. Hook, judged by compiling

- /home/user/work/compile-cba: worktree at cba485c223^, upstream modules
  installed into ~/.m2 (149 s). light.py COMPILE_WT: apply agent diff,
  test-compile the touched modules alone (about 20 s), count errors.
  Check: real commit 0 errors; earlier graph run (signature changed, tests
  not) 19 errors. Limit: untouched dependent modules are not compiled.
- Running TESTS_OK=1, graph vs hook, 2 runs each (scratchpad/comp.sh,
  log /home/user/work/light/comp-run.log).
- (item 15 cont.) Constructor calls: `new X()` resolved to the class gave
  CREATES only; export now adds INVOKES to the constructor (ctor_of_new:*).
  +3,727 found (90.5 -> 91.9%), new edges 96-98% confirmed. Lambdas on the
  line: only 840, dropped.
- Compile-scored runs (TESTS_OK): 4/4 compile, 0 errors. Hook shown -> kept
  old signature 5/5 overall; without 1/4. No correctness difference on this
  task. Hook idea parked in NEW_IDEAS with a better task shape.
- Task where grep may miss: 7d4c232dc9 (remove autoFlush from
  FileSystemAbstraction.openAsOutputStream; 6 implementations). Compile
  worktree /home/user/work/compile-7d4: whole repo installed (genai-plugin
  needs an enterprise artifact, skipped). Compile check over 21 modules
  that implement or call the method (from the graph): real commit 0
  errors, interface change alone 5 (Maven skips downstream modules, so
  counts are a floor; read as pass/fail). Running graph vs hook x2.
  Result: 4 of 4 runs 8/8 files, 0 compile errors; hook adds nothing when
  the method name is unique. Next: a common-name method (FINDINGS).
- Grep-hard task found by scanning 4,000 commits for signature changes of
  common-name interface methods whose changed callers never name the
  declaring type: 0507e6778c8 (MemoryTracker added to
  CommandReader.read; 12 of 14 changed caller files never name the type,
  calls look like `factory.get(v).read(channel)`). Vague commit message,
  so light.py got TASK_MSG. Compile worktree /home/user/work/compile-0507;
  graph gives the same 4 modules as the real commit; real 0 errors,
  interface alone 3. Running graph vs hook x2 (comp0507.sh).

## 17. Grep-hard task 0507e6778c8: what the graph missed

- graph vs hook x2, compile-scored: errors 3, 0, 26, 3; all 6 main files
  found in 3 of 4. Every agent asked `usages` (first time agents used the
  graph unprompted). Misses: SchemaRuleCommandTest (calls bind to
  LogCommandSerialization.read, an override: usages listed overriders but
  not their callers), V5_11Test `reader.read(ch)` (no edge: indexer bug),
  anonymous BaseCommandReader in EnrichmentCommandReaderFactory (anonymous
  classes are not nodes).
- Fixed: usages and hook list callers of overriding methods; usages and
  hook list overrides in anonymous classes (CREATES + source text);
  java_lookup_method walks on when no overload takes the argument count
  (calls 91.9 -> 92.2% found, 97.8 -> 98.1% confirmed).
- Next: rerun the 4 runs with the fixed graph and tools.
- Rerun with fixes: compile errors 1/0/0/0 (was 3/0/26/3), 6/6 files in
  4/4; the 1 is an agent slip on a listed line. Cost $0.48 -> $0.62 avg.
- Next: more grep-hard commits (scan.py/hard.py; copy them into
  codegraph/eval so they survive).
- Next grep-hard task: 3ac7672a105 (boolean `identifier` added to both
  InputEntityVisitor.property overloads; 25 files, calls look like
  `visitor.property(key, v)`). Compile worktree /home/user/work/compile-3ac,
  install running. Plan: graph lists modules, sanity (real 0, iface >0),
  then graph vs hook x2 with TASK_MSG.
- 3ac7672a105 dropped: its parent does not compile (duplicate
  removedProperties, fixed by the commit itself). Check the parent compiles
  before picking a task. Now a296e00e8be (PageSwapper.write loses
  totalAffectedPages; other write overloads exist), install running in
  /home/user/work/compile-a29.
- a296e00e8be set up: install 617 s, graph modules = real modules (3),
  real 0 errors, interface alone 3. Running graph vs hook x2 (compa29.sh,
  log /home/user/work/light/compa29.log).
- a296 result: graph 0/0 errors, hook 5/1 (agent slips in test files the
  hook named without lines; graph had every site). Hook now lists test
  lines. Overloads share a node there (single-page and vectored write):
  callers of both are mixed in the lists.
- Overloads from source (export): Method.overloads, INVOKES.argcs and
  .overloads; hook filters by the changed overload's arity; usages args=N.
  neo4j: 45,210 edges annotated, 169 edges match no overload (88% of their
  lines not in the compiler: wrong edges). Next: rerun a296 hook arm.
- a296 hook arm v2: 13 / 0 errors; the 13 = same-file callers of a test
  helper the agent changed. Hook now lists same-file call lines. Rerun v3.
- a296 hook arm v3: 0 / 0 errors ($0.15, $0.23). Hook gaps found by the
  bench so far: overrides' callers, anonymous overrides, test lines,
  overload mixing, same-file callers.

## 18. Synthetic grep-hard tasks at neo4j HEAD

- Real commits of the shape run out (12k-commit scan: mostly 2020-2022).
  compile-head: worktree at HEAD (2994b43b), mvn install 268 s.
  Candidates from the graph: interface methods with common names, one
  overload, 5-30 caller files in >= 2 modules, most never naming the type.
  Picked StorageEntityCursor.properties (+CursorContext; 7 modules) and
  MinimalIndexAccessor.drop (+boolean deleteFiles; 6 modules). Baseline 0
  errors, interface alone 2 / 12. light.py: SYNTH=1, TAG. Running graph vs
  hook x2 on both (scratchpad/synth.sh, log light/synth.log).
- Result: graph 1,1 / 0,0; hook 0,2 / 1,0 (props / drop). hook_msgs 0
  everywhere: agents edit with `sed -i`. props misses were all
  TxStateTransactionDataSnapshot:365, no edge: `this.relationship` resolved
  to a same-named local. Fixed in java_lsp.c (class_scope). Hook now also
  fires on Bash writes (git diff against the indexed commit). Neo4j
  accuracy rerun running; then a props rerun with the hook.
- props rerun (props2, after the this.field fix and Bash-aware hook): graph
  1,1; hook 0,1; hook messages 1 and 2. Line 365 missed by none. Misses now:
  calls on `T record` / `CURSOR cursor` (bounded type variables) and one
  missing import.

## 19. Field access and resolver gaps (2026-12-05)

- Inlined constants: 12,208 READS counted wrong; origin inlined now. Reads
  confirmed 83 -> 95%.
- Bounded type variables + anonymous-class callers (indexer): calls 92.2 ->
  93.0% found.
- Bare field reads (export scan): reads found 83.0 -> 94.1%.
- Field writes (export scan): writes found 78.2 -> 90.2%.
- Details in FINDINGS "Field access from source, and three resolver gaps".
- String args + varargs (indexer): InternalLog wrong edges 337 -> 96.
- Self-calls (export + merge): calls found 93.0 -> 93.6%.
- try (var x = ...) close (export): 93.6 -> 94.5%.
- Next: props rerun (props3) with these, graph and hook x2.
- props3: graph 0,0; hook 0,0 (hook msgs 1,1). All misses of rounds 1-2 gone.
- Next: lambdas passed to project functional interfaces (ThrowingConsumer).

- Project-SAM lambdas: 94.52 -> 94.55% (committed, small).
- Bucketing the 11,304 missed Java calls to project methods (scratchpad
  b/bucket.py, b/ident.py): 60% `x.m()` on a plain name; of those 34% have a
  written type (should be easy), 28% lambda params, 20% `var x = ...`.
- Written-type misses: lookup walked only embedded_types[0]. BFS over other
  supertypes: calls 94.55 -> 95.16%, confirmed 98.41%.
- Project SAM barely fired: registry types have no method_qns in the
  resolver passes (now QN prefix index), and own-file method params with
  imported types were UNKNOWN (now re-read in file scope, like returns).
  Calls 95.16 -> 95.28%, confirmed 98.44%. Misses 11,304 -> 9,462.
- Next candidates: generic static method inference (Iterables.forEach),
  inherited JDK type variables, `var x = ...` locals (~900).
- X.class generic returns (mock, resolveDependency, readValue, assertThrows):
  95.28 -> 95.68%, misses 9,462 -> 8,457.
- Enum constants + Owner.Member nested types (is_enum flag on registry
  types): 95.68 -> 95.85%, confirmed 98.52%. Indexer 46 s.
- Open: interface constants (fold only takes Class owners), `fixture.tx`
  in neo4j (repro of field-of-field works; something narrower).
- Own-file fields re-read in the cross pass (imported field types, interface
  and enum constants, enum body fields) + Mockito inOrder: 95.85 -> 96.06%,
  misses 8,457 -> 7,393. Indexer 46 s.
- Record components as fields: 96.06 -> 96.10%, misses 7,286.
- Drop Java suffix_match < 0.2 confidence: found 96.10 -> 95.79%, confirmed 98.51 -> 99.24%.
- Merge: anonymous subclass ctor call at creation site: lsp_constructor 97.7 -> 99.9%, calls confirmed 99.38%.
- Field initializer writes (ctors / type for default ctor; merge records default-ctor puts): writes found 90.2 -> 96.9%, confirmed 99.0%.
- Static initializer + enum constant writes; merge records <clinit> access: writes 96.2%/99.4% of 33,390; reads 91.7%/95.9% of 109,423.
- Drop enum->own constant 'reads' (declarations): reads confirmed 95.9 -> 98.1%.
- this.f reads in export: reads found 91.6 -> 92.4%. Next: var.f via resolver (3,252).
- x.f reads via written variable type: reads found 92.4 -> 94.8%, confirmed 98.1%.
- x.f writes via written variable type: writes found 96.2 -> 97.4%.
- Docs: IDEAS/NEW_IDEAS updated with what is left after this round.
- Rebuild profile (cProfile, neo4j --reuse-index): memoized find_member/source_names/accessor_of in the merge, one regex scan per file for self-calls instead of one compiled regex per method name. Merge 33 -> 23 s, total 126 -> 111 s, output identical (stats and relationship counts). One run.
- Rebuild speed, continued (neo4j --reuse-index, one run each): cyclic GC off during the export 113 -> 87 s (peak RSS 4.50 -> 4.56 GB); bytecode cache JSON -> marshal read with loads(f.read()) 10 -> 2 s; stale cache entries pruned (cache was 1.3 GB, half stale); memoized declaring lookups (merge 23 -> 20 s before GC change, 12 s after). Whole rebuild 126 -> 85 s. Output identical. First run after the change re-runs javap once (194 s).
- Memory: intern member references read from the bytecode cache (2.6M call refs, 177k distinct). Bytecode data 1666 -> 1012 MB, export peak RSS 4.55 -> 3.85 GB, output identical, read +1 s. One run.
- Memory: empty the bytecode classes after the merge (closures keep them in cycles, GC is off): peak 3.85 -> 3.64 GB. An explicit gc.collect() instead cost 5.5 s for the same; dropped. Peak is now the git step and the merge (3.3-3.6 GB). One run.

## 20. Two more synthetic grep-hard tasks, with a baseline arm (2026-12-05)

- Rounds 17-19 never ran a baseline (no graph) on the synthetic tasks, so
  "the graph helps" there is not shown. New tasks at neo4j HEAD (2994b43b),
  every caller file avoids naming the interface:
  idget: add `boolean allowCreate` to IdGeneratorSupplier.get(IdType)
  (14 calls in 8 files, 5 implementations, `get` has 286 same-named
  methods); tokren: rename TokenSet.contains(int) to containsToken (3 calls,
  3 implementations incl. an anonymous one, 73 same-named methods).
  Module sets compile clean; interface alone 9 / 2 errors (lower bounds,
  Maven stops at the first failing module).
- baseline, graph, hook x2 each (scratchpad synth4.sh, log light/synth4.log).
- Result (2 runs per arm): every run 0 compile errors, baseline included.
  Cost / turns, averages: idget baseline $0.22 / 15, graph $0.15 / 11.5,
  hook $0.17 / 13; tokren baseline $0.23 / 22.5, graph $0.10 / 8.5,
  hook $0.14 / 13.5. Same correctness, graph 30-55% cheaper. Why baseline
  managed: callers never name the type, but their variables do
  (`idGeneratorFactory.get(`), and the agent grepped for that.
- Better selection (scratchpad hard2.py): count call lines naming neither
  the interface nor an implementor, case-insensitive (catches variable
  names), and the repository's `.name(` hits against the true sites.
  Picked: rename StoragePropertyCursor.propertyKey (15 sites, 290 grep
  hits, PropertyCursor.propertyKey is a decoy) and PathExpander.expand
  (11 sites, 14 implementations, 1,288 hits). Round 21 runs (synth5.sh).
- Meanwhile (dev worktree, not on the branch yet): Scala name guesses at
  operators and library methods dropped. Scala calls confirmed 56 -> 70%,
  found 38.3 -> 37.7%.

## 21. Baseline on two harder synthetic tasks; Scala and Java quality (2026-12-05)

- pkren and expren (round 20 selection), baseline / graph / hook x2,
  scripts synth5.sh and synth5b.sh (the expren graph and hook runs were
  rerun after the disk filled with indexer caches; compile logs of the
  runs before the incident show BUILD SUCCESS).
- Result: all 12 runs 0 compile errors. pkren cost baseline $0.38/$0.47,
  graph $0.17/$0.18, hook $0.24/$0.08; expren baseline $0.20/$0.14, graph
  $0.16/$0.11, hook $0.23/$0.16. expren baseline cut 1,288 grep hits by
  the argument shape. FINDINGS, "Synthetic tasks against a baseline".
- User direction after this round: speed paused (may move parts to
  another language), focus on Scala and Java quality.
- Landed from the dev worktree: Scala guess drop (confirmed 56 -> 70%),
  Java element types through stream factories and map/flatMap (calls
  95.78 -> 95.89% found). C tests 472 passed, Python unit tests pass.
- Scala partial parses: 49 neo4j files with error ranges; minimizing the
  trigger in StatisticsBackedLogicalPlanningConfiguration.scala
  (scratchpad ddscala.py).
- Scala callees without a source node (137,828): inline accessors mapped
  (landed, -4,321); package objects as types on branch
  claude/scala-package-objects-wip (-6,423 more, Java supertype drop not
  explained yet); a grammar bug behind about 7,900 more, fix needs the
  tree-sitter CLI (asked the user). Found a duplicate-FQN bug
  (ImportCommandTest), in IDEAS.
- Stopped here on the user's request (low on usage). New ideas written:
  Rust rewrite of the export, JVM-based front end. The neo4j checkout's
  index may be from an interrupted run: re-index before measuring.
- 2026-12-07, overloads: export splits Java overloads into one node per
  declaration (split_overloads, after the merge). commons-lang3: with class
  files 1,875 of 1,878 call sites bound to one declaration, source only
  by argument count only (542 of 1,871). usages, path, impact and the hook
  go by overload. Leftovers in TODO 4.
- Overloads, continued: rebased on main; argument types from call text
  taken out (class files assumed); impact by sig; Kotlin and Scala split by
  the compiled method's first line; neo4j indexed: 97% of 148,793 call
  sites into overloads point at one declaration, split 3.5 s. No agent run.
- Overloads: the 138 unsplit methods on neo4j now split (Scala type
  parameters and second parameter lists, record components, nested types
  with one simple name); `this(...)` from Java source; stated return types
  for Kotlin and Scala declarations. Branch merged to main.

