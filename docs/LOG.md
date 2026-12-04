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
