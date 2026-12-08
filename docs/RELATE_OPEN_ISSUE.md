Opening a store rebuilds every index and re-walks all properties for accounting, on one thread (6 s for 360k nodes / 3M relationships)

**Version:** relate 1.5.0 (latest release), Linux x86-64, 4 cores. Read on `main` at ef67dcf: the code paths below are unchanged there (read only, not built or run).

**Observed.** `relate -d g --read-only 'RETURN 1'` takes 6.1 s wall (10.2 s CPU) on a 79 MB store with 360,000 nodes, 3,000,000 relationships, three range indexes and one full-text index. Without the indexes: 4.2 s. With `RELATE_LOAD_THREADS=1`: 10.1 s. Files are in the page cache; pyarrow decodes a store of this size on one thread in under a second. A writable open and a `.rl` bundle take the same time.

**Expected.** An open close to the cost of reading the checkpoint, or at least one that uses the available cores. An index that was built and checkpointed should not cost its full build again at every open.

**Repro** (about a minute):

```sh
python3 - <<'EOF'
import random
r = random.Random(1); N, M = 360000, 3000000
with open('n.csv', 'w') as f:
    f.write(':ID,name,fqn,path,line:int\n')
    for i in range(N):
        f.write(f'n{i},name{r.randrange(3000)},org.example.p{r.randrange(3000)}.C{i},src/p{r.randrange(3000)}/C{i}.java,{r.randrange(3000)}\n')
with open('r.csv', 'w') as f:
    f.write(':START_ID,:END_ID,line:int\n')
    for _ in range(M):
        f.write(f'n{r.randrange(N)},n{r.randrange(N)},{r.randrange(3000)}\n')
EOF
relate import -d g --nodes Item=n.csv --relationships CALLS=r.csv
time relate -d g --read-only 'RETURN 1'     # 4.2 s
relate -d g 'CREATE INDEX i_name FOR (n:Item) ON (n.name); CREATE INDEX i_fqn FOR (n:Item) ON (n.fqn); CREATE INDEX i_path FOR (n:Item) ON (n.path); CREATE FULLTEXT INDEX i_text FOR (n:Item) ON EACH [n.name, n.fqn]'
time relate -d g --read-only 'RETURN 1'     # 6.1 s
```

**Where the time goes.** Main-thread stack samples (gdb, 188 samples over three opens) of a real store of the same size with 13 indexes, 7.0 s per open:

| Phase | Share | Loader threads busy |
|---|---|---|
| load nodes | 11% | 2 to 4 |
| load relationships | 29% | 1 to 4 |
| `rebuild_adj` | 19% | none in half the samples (`materialize_rel_rows`, `fill_labels`) |
| `structure_bytes` | 16% | none |
| `rebuild_indexes` | 26% | none |

So a bit over half of the open is serial work after the files are read:

1. `Graph::rebuild_indexes` (`relate-executor/src/graph/index.rs`) refills the label index and every declared index from the live graph at each open, in one loop on the calling thread. The manifest stores only the definitions.
2. `Graph::structure_bytes` walks every property of every node and relationship (`live_node_account_live`, `classify_prop`, `do_count_chars`). It runs twice per open: `recompute_used()` at the end of `rebuild_adj` and again at the end of `rebuild_indexes`.
3. Part of `rebuild_adj` runs with the load pool idle.

**Possible directions.** Build declared indexes in parallel or on first use, or store them with the checkpoint; sum the accounting during the already parallel load, or do it once per open instead of twice.

**Why it matters.** Read-mostly stores that are built once and then opened by many short CLI calls pay this on every call.
