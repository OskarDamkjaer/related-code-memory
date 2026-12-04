# Q5 reference (verified against source at 2994b43b44f by a grep/read-only agent)

Pipeline order (Community edition, normal read query):
1. Entry: embedded `TransactionImpl.execute` -> `javacompat.ExecutionEngine.executeQuery`; Bolt: `QueryRouterImpl.executeQuery` -> `LocalDatabaseTransaction.executeQuery`.
2. `org.neo4j.cypher.internal.ExecutionEngine` (Scala): execute -> doExecute -> getOrCompile, executable-query cache, `masterCompiler.compile`.
3. Pre-parsing: `CachingPreParser.preParseQuery` -> `PreParsedQuery` (options, EXPLAIN/PROFILE, version).
4. Compiler selection: `LibraryMasterCompiler`/`MasterCompiler` -> `CompilerLibrary.selectCompiler` -> `CypherCurrentCompiler.compile`.
5. Parse + plan orchestration: `CypherPlanner`/`TransformingPlanner.parseAndPlan`, `CypherParsing`.
6. Parsing: `Parse` transformer -> `AstParserFactory` -> `Cypher5AstParser`/`Cypher25AstParser` wrapping ANTLR `Cypher25Parser`; AST `Statement`.
7. Frontend: `FrontEndCompilationPhases` - `SemanticAnalysis`, `AstRewriting`, literal extraction -> `BaseState`.
8. Logical planning: `CompilationPhases.planPipeLine`, `CreatePlannerQuery` (IR), `QueryPlanner` (IDP) -> `LogicalPlan`; logical plan cache.
9. Runtime: `CypherCurrentCompiler.computeExecutionPlan` -> `CypherRuntime.compileToExecutable`; Community = `SlottedRuntime` (PhysicalPlanner, pipes) / `InterpretedRuntime` -> `ExecutionPlan`.
10. Execution: `CypherExecutableQuery.execute` -> `executionPlan.run` -> `RuntimeResult` (`PipeExecutionResult`).
11. Result delivery: `StandardInternalExecutionResult` / `QueryExecution`, demand driven via `QuerySubscriber` (`ResultSubscriber` embedded).

Scoring keypoints (1 point each, 12 total): mentions (a) ExecutionEngine as engine entry, (b) pre-parsing (CachingPreParser/PreParsedQuery),
(c) MasterCompiler or CompilerLibrary, (d) CypherCurrentCompiler, (e) CypherPlanner/TransformingPlanner or CypherParsing,
(f) ANTLR parser (Cypher5/25 parser or AstParserFactory/Parse), (g) SemanticAnalysis, (h) AST rewriting,
(i) logical planning via CompilationPhases/QueryPlanner producing a LogicalPlan, (j) runtime compileToExecutable / Slotted or Interpreted runtime producing an ExecutionPlan,
(k) execution producing a RuntimeResult / pipes, (l) result delivery through QuerySubscriber / QueryExecution.
Deduct 1 for each clearly wrong claim (e.g. naming pipelined/parallel runtime as the main path in this repo, wrong order).
