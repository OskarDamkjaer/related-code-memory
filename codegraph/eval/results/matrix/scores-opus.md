| task | setup | score | detail | turns | tools | graph calls | tokens(k) | cost $ | wall s |
|---|---|---|---|---|---|---|---|---|---|
| C1 | baseline | 1.0 | files P/R 1.0/1.0, compiles=True, hidden tests pass (12 run) | 9 | 8 | 0 | 238 | 0.32 | 77 |
| C1 | cbm | 1.0 | files P/R 1.0/1.0, compiles=True, hidden tests pass (12 run) | 4 | 3 | 0 | 111 | 0.29 | 46 |
| C1 | codegraph | 1.0 | files P/R 1.0/1.0, compiles=True, hidden tests pass (12 run) | 5 | 4 | 0 | 127 | 0.12 | 48 |
| C2 | baseline | 1.0 | files P/R 1.0/1.0, compiles=True, hidden tests pass (40 run) | 13 | 12 | 0 | 349 | 0.22 | 75 |
| C2 | cbm | 1.0 | files P/R 1.0/1.0, compiles=True, hidden tests pass (40 run) | 18 | 17 | 3 | 583 | 0.36 | 110 |
| C2 | codegraph | 1.0 | files P/R 0.667/1.0, compiles=True, hidden tests pass (40 run) | 23 | 22 | 2 | 721 | 0.42 | 121 |
| C3 | baseline | 1.0 | files P/R 0.8/1.0, compiles=True, hidden tests pass (10 run) | 25 | 24 | 0 | 1149 | 0.84 | 317 |
| C3 | cbm | 1.0 | files P/R 0.8/1.0, compiles=True, hidden tests pass (10 run) | 26 | 25 | 0 | 1141 | 0.77 | 291 |
| C3 | codegraph | 1.0 | files P/R 0.8/1.0, compiles=True, hidden tests pass (10 run) | 32 | 31 | 0 | 1348 | 0.92 | 293 |
| C4 | baseline | 1.0 | files P/R 1.0/1.0, compiles=True, hidden tests pass (212 run) | 7 | 6 | 0 | 253 | 0.34 | 136 |
| C4 | cbm | 1.0 | files P/R 1.0/1.0, compiles=True, hidden tests pass (212 run) | 12 | 11 | 0 | 376 | 0.40 | 144 |
| C4 | codegraph | 1.0 | files P/R 1.0/1.0, compiles=True, hidden tests pass (212 run) | 8 | 7 | 0 | 281 | 0.34 | 131 |
| C5 | baseline | 1.0 | files P/R 1.0/1.0, compiles=True, hidden tests pass (56 run) | 5 | 4 | 0 | 124 | 0.10 | 108 |
| C5 | cbm | 1.0 | files P/R 1.0/1.0, compiles=True, hidden tests pass (56 run) | 4 | 3 | 0 | 108 | 0.09 | 91 |
| C5 | codegraph | 1.0 | files P/R 1.0/1.0, compiles=True, hidden tests pass (56 run) | 7 | 6 | 0 | 149 | 0.11 | 109 |
| C6 | baseline | 0.0 | files P/R 1.0/1.0, compiles=False, hidden tests FAIL (12 run) | 16 | 15 | 0 | 398 | 0.33 | 74 |
| C6 | cbm | 0.0 | files P/R 1.0/0.5, compiles=False, hidden tests FAIL (12 run) | 6 | 5 | 0 | 185 | 0.16 | 44 |
| C6 | codegraph | 0.0 | files P/R 1.0/0.5, compiles=False, hidden tests FAIL (12 run) | 7 | 6 | 0 | 196 | 0.18 | 47 |
| C7 | baseline | 1.0 | files P/R 1.0/0.667, compiles=True, hidden tests pass (1048 run) | 15 | 14 | 0 | 471 | 0.39 | 282 |
| C7 | cbm | 1.0 | files P/R 1.0/1.0, compiles=True, hidden tests pass (1048 run) | 22 | 21 | 0 | 703 | 0.52 | 374 |
| C7 | codegraph | 1.0 | files P/R 1.0/1.0, compiles=True, hidden tests pass (1048 run) | 16 | 15 | 0 | 507 | 0.43 | 247 |
| C8 | baseline | 1.0 | files P/R 1.0/1.0, compiles=True, hidden tests pass (58 run) | 13 | 12 | 0 | 361 | 0.34 | 100 |
| C8 | cbm | 1.0 | files P/R 1.0/1.0, compiles=True, hidden tests pass (58 run) | 18 | 17 | 0 | 428 | 0.37 | 141 |
| C8 | codegraph | 1.0 | files P/R 1.0/1.0, compiles=True, hidden tests pass (58 run) | 9 | 8 | 0 | 260 | 0.26 | 81 |
| Q1 | baseline | 0.992 | P 0.992 R 0.992 (133/133) | 4 | 3 | 0 | 115 | 0.31 | 82 |
| Q1 | cbm | 0.992 | P 0.992 R 0.992 (133/133) | 5 | 4 | 0 | 145 | 0.33 | 71 |
| Q1 | codegraph | 0.992 | P 0.992 R 0.992 (133/133) | 6 | 5 | 1 | 148 | 0.34 | 73 |
| Q2 | baseline | 1.0 | P 1.0 R 1.0 (22/22) | 4 | 3 | 0 | 96 | 0.09 | 20 |
| Q2 | cbm | 1.0 | P 1.0 R 1.0 (22/22) | 3 | 2 | 0 | 81 | 0.11 | 29 |
| Q2 | codegraph | 1.0 | P 1.0 R 1.0 (22/22) | 5 | 4 | 1 | 130 | 0.13 | 33 |
| Q3 | baseline | 1.0 | P 1.0 R 1.0 (36/36) | 6 | 5 | 0 | 178 | 0.26 | 52 |
| Q3 | cbm | 1.0 | P 1.0 R 1.0 (36/36) | 7 | 6 | 0 | 257 | 0.37 | 60 |
| Q3 | codegraph | 1.0 | P 1.0 R 1.0 (36/36) | 5 | 4 | 1 | 149 | 0.23 | 34 |
| Q4 | baseline | 1.0 | names 1.0, counts ok | 6 | 5 | 0 | 171 | 0.19 | 33 |
| Q4 | cbm | 1.0 | names 1.0, counts ok | 6 | 5 | 2 | 170 | 0.14 | 23 |
| Q4 | codegraph | 1.0 | names 1.0, counts ok | 7 | 6 | 1 | 157 | 0.14 | 28 |
| Q5 | baseline | 1.0 | 12/12 | 13 | 12 | 0 | 380 | 0.36 | 62 |
| Q5 | cbm | 1.0 | 12/12 | 17 | 16 | 3 | 405 | 0.42 | 52 |
| Q5 | codegraph | 1.0 | 12/12 | 7 | 6 | 1 | 179 | 0.24 | 39 |
| Q6 | baseline | 1.0 | P 1.0 R 1.0 (8/8) | 4 | 3 | 0 | 98 | 0.11 | 22 |
| Q6 | cbm | 1.0 | P 1.0 R 1.0 (8/8) | 5 | 4 | 0 | 138 | 0.12 | 25 |
| Q6 | codegraph | 1.0 | P 1.0 R 1.0 (8/8) | 6 | 5 | 0 | 152 | 0.13 | 25 |
| H1 | baseline | 1.0 | P 1.0 R 1.0 (8/8) | 6 | 5 | 0 | 153 | 0.14 | 27 |
| H1 | cbm | 1.0 | P 1.0 R 1.0 (8/8) | 5 | 4 | 0 | 139 | 0.12 | 23 |
| H1 | codegraph | 1.0 | P 1.0 R 1.0 (8/8) | 7 | 6 | 2 | 188 | 0.15 | 27 |
| H2 | baseline | 1.0 | P 1.0 R 1.0 (23/23) | 4 | 3 | 0 | 111 | 0.19 | 40 |
| H2 | cbm | 1.0 | P 1.0 R 1.0 (23/23) | 5 | 4 | 0 | 160 | 0.23 | 44 |
| H2 | codegraph | 1.0 | P 1.0 R 1.0 (23/23) | 9 | 8 | 3 | 316 | 0.32 | 46 |
| H3 | baseline | 1.0 | 5/5 of the top 5 | 6 | 5 | 0 | 173 | 0.24 | 60 |
| H3 | cbm | 1.0 | 5/5 of the top 5 | 9 | 8 | 0 | 286 | 0.27 | 80 |
| H3 | codegraph | 1.0 | 5/5 of the top 5 | 7 | 6 | 1 | 193 | 0.19 | 45 |
| H4 | baseline | 0.0 | 9 hops, invalid: unknown method: org.neo4j.kernel.impl.transaction.log.checkpoint.DefaultForceOperation.flushAndForce | 10 | 9 | 0 | 245 | 0.18 | 31 |
| H4 | cbm | 1.0 | 9 hops, valid | 11 | 10 | 1 | 303 | 0.25 | 32 |
| H4 | codegraph | 1.0 | 8 hops, valid | 10 | 9 | 3 | 281 | 0.21 | 94 |
| H5 | baseline | 1.0 | P 1.0 R 1.0 (4/4) | 5 | 4 | 0 | 134 | 0.14 | 25 |
| H5 | cbm | 1.0 | P 1.0 R 1.0 (4/4) | 7 | 6 | 0 | 179 | 0.20 | 36 |
| H5 | codegraph | 1.0 | P 1.0 R 1.0 (4/4) | 7 | 6 | 2 | 200 | 0.19 | 28 |
