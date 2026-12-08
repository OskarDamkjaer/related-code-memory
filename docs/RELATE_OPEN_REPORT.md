# Bug report for Relate: opening a store takes seconds, most of it on one thread

A draft to send to the Relate developers. Not sent anywhere yet. The numbers
are from one session on 2026-12-08 (four cores, Linux, Relate v1.5.0, files
in the page cache) and are also in [FINDINGS.md](FINDINGS.md), "Where the
open time goes".

## Summary

Opening a store of 360,000 nodes and 3,000,000 relationships (82 MB on
disk) to run `RETURN 1` takes 7.5 s. Decoding the same Parquet files with
pyarrow on one thread takes under a second. More than half of the open is
work on the main thread alone after the files are read: rebuilding
adjacency, a memory-accounting pass over every node, and rebuilding every
index. Read-only and writable opens take the same time. A CLI call or a
server start pays this each time.

## Reproduce

Needs only `relate` on PATH and Python 3. The graph is synthetic.

    python3 codegraph/eval/relate_open_repro.py            # about 2 minutes
    python3 codegraph/eval/relate_open_repro.py --phases   # also samples one open with gdb

The script writes one node file (8 properties) and two relationship files
(one with 2 properties, one with none), runs `relate import`, creates four
range indexes and one full-text index, and times
`relate -d STORE --read-only 'RETURN 1'`.

Output here:

    Relate v1.5.0 | cores: 4
    relate import: 8.5 s
    create 5 indexes (includes one writable open): 12.0 s
    store on disk: 82 MB
    open, read-only, RETURN 1 (best of 3):
      with indexes                 7.55 s
      without indexes              4.97 s
      with indexes, LOAD_THREADS=1 12.55 s
      with indexes, LOAD_THREADS=8 8.28 s
    main thread by phase, one open with indexes:
      1 load nodes                                 5% of 74 samples
      2 load relationships                        18% of 74 samples
      3a rebuild adjacency                        23% of 74 samples
      3b memory accounting (structure_bytes)      12% of 74 samples
      4 rebuild indexes                           42% of 74 samples

## Expected

An open in about the time it takes to read the snapshot, or at least one
that uses the cores it has. An index that was built and checkpointed should
not cost its full build again at every open.

## Observed, by phase

From stack samples of the main thread (`gdb -batch -ex 'bt'` in a loop; the
binary has symbols). The same phases show on a real graph of the same size
(the code graph of neo4j/neo4j, 13 indexes, 7.0 s): 188 samples over three
opens gave load nodes 11%, load relationships 29%, rebuild adjacency 19%,
memory accounting 16%, rebuild indexes 26%.

1. **Indexes are rebuilt at every open, on one thread.**
   `relate::open::open_store_scoped` > `replay_after_ontology` >
   `Graph::rebuild_indexes` > `materialize_detail` > `RangeIndex::insert`.
   The manifest holds the index definitions only. No loader thread was busy
   in any sample of this phase. 2.6 s of 7.5 s on the synthetic graph, 1.3
   to 1.8 s of 7.0 s on the real one. Dropping the indexes removes it.
   Possible fixes: store the built index with the checkpoint, build the
   indexes in parallel (they are independent), or build one on first use.

2. **A memory-accounting pass walks every property of every node, on one
   thread.** `Graph::finish_restore` > `rebuild_adj` >
   `Graph::structure_bytes` > `memory::account::live_node_account_live` >
   `classify_prop` > `core::str::count::do_count_chars`, also
   `Interner::get` and `group_key::norm`. About 1 s. No loader thread busy.
   Possible fixes: add the sizes up while the rows are loaded (that part is
   already parallel), or store the total with the checkpoint.

3. **Part of the adjacency rebuild is serial.** In `Graph::rebuild_adj`,
   `materialize_rel_rows` and `rebuild::fill_labels` run on the main thread
   with no loader busy (17 of 35 samples); `adjacency::build_shard` and the
   count and degree statistics do run on the pool.

4. **The parallel part scales poorly.** One load thread: 12.5 s. Four:
   7.5 s. Eight (on four cores): no better. The file load did use all four
   threads in about 40% of its samples and one or two in the rest.

5. Smaller: properties that are not in every row go into one `properties`
   column and are parsed as JSON per row at open
   (`wal_format_json::props_from_json`, `Value::from_json_tagged_at`).
   On the real graph, stripping node properties down to three took 1.3 s
   off the open.

## What did not matter

- Store format: a `.rl` bundle and a `relate clone` open in the same time
  (a JSON snapshot takes twice as long).
- `--read-only` or not.
- Disk: the files were cached. An empty store opens in 7 ms, so there is no
  fixed start-up cost.

## Why it matters to us

A code graph is built once and then opened read-only many times, by a CLI
call, an editor hook or an agent's server. We keep one server warm to avoid
the open, but its first start and every one-off CLI query still pay it, and
it grows with the repository.
