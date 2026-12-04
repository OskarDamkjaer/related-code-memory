| task | setup | score | detail | turns | tools | graph calls | tokens(k) | cost $ | wall s |
|---|---|---|---|---|---|---|---|---|---|
| C1 | baseline | 1.0 | files P/R 1.0/1.0, compiles=True, hidden tests pass (12 run) | 20 | 19 | 0 | 384 | 0.01 | 63 |
| C1 | cbm | 1.0 | files P/R 1.0/1.0, compiles=True, hidden tests pass (12 run) | 22 | 21 | 1 | 404 | 0.01 | 66 |
| C1 | codegraph | 1.0 | files P/R 1.0/1.0, compiles=True, hidden tests pass (12 run) | 22 | 21 | 1 | 240 | 0.01 | 44 |
| C2 | baseline | 1.0 | files P/R 1.0/0.25, compiles=True, hidden tests pass (40 run) | 7 | 6 | 0 | 192 | 0.01 | 75 |
| C2 | cbm | 1.0 | files P/R 1.0/0.25, compiles=True, hidden tests pass (40 run) | 8 | 7 | 1 | 218 | 0.01 | 76 |
| C2 | codegraph | 1.0 | files P/R 1.0/0.25, compiles=True, hidden tests pass (40 run) | 11 | 10 | 3 | 225 | 0.01 | 79 |
| C3 | baseline | 1.0 | files P/R 0.727/1.0, compiles=True, hidden tests pass (10 run) | 52 | 51 | 0 | 2101 | 0.09 | 295 |
| C3 | cbm | 1.0 | files P/R 1.0/1.0, compiles=True, hidden tests pass (10 run) | 47 | 46 | 0 | 1302 | 0.03 | 159 |
| C3 | codegraph | 1.0 | files P/R 0.8/1.0, compiles=True, hidden tests pass (10 run) | 51 | 50 | 1 | 2422 | 0.05 | 272 |
| C4 | baseline | 1.0 | files P/R 1.0/1.0, compiles=True, hidden tests pass (212 run) | 20 | 19 | 0 | 709 | 0.02 | 154 |
| C4 | cbm | 1.0 | files P/R 1.0/1.0, compiles=True, hidden tests pass (212 run) | 21 | 20 | 1 | 765 | 0.02 | 208 |
| C4 | codegraph | 1.0 | files P/R 1.0/1.0, compiles=True, hidden tests pass (212 run) | 31 | 30 | 6 | 1119 | 0.03 | 159 |
| C5 | baseline | 1.0 | files P/R 1.0/1.0, compiles=True, hidden tests pass (56 run) | 1 | 29 | 0 | 45 | 0.02 | 371 |
| C5 | cbm | 1.0 | files P/R 1.0/1.0, compiles=True, hidden tests pass (56 run) | 11 | 10 | 0 | 247 | 0.01 | 101 |
| C5 | codegraph | 1.0 | files P/R 1.0/1.0, compiles=True, hidden tests pass (56 run) | 8 | 7 | 0 | 191 | 0.01 | 92 |
| C6 | baseline | 0.0 | files P/R 1.0/0.5, compiles=True, hidden tests FAIL (6 run) | 15 | 14 | 0 | 394 | 0.01 | 50 |
| C6 | cbm | 0.0 | files P/R 1.0/0.5, compiles=False, hidden tests FAIL (12 run) | 12 | 11 | 0 | 386 | 0.01 | 56 |
| C6 | codegraph | 0.0 | files P/R 1.0/0.5, compiles=False, hidden tests FAIL (12 run) | 10 | 9 | 1 | 245 | 0.01 | 46 |
| C7 | baseline | 1.0 | files P/R 1.0/0.667, compiles=True, hidden tests pass (1048 run) | 19 | 18 | 0 | 514 | 0.01 | 131 |
| C7 | cbm | 1.0 | files P/R 1.0/0.667, compiles=True, hidden tests pass (1048 run) | 22 | 21 | 0 | 572 | 0.02 | 111 |
| C7 | codegraph | 1.0 | files P/R 1.0/0.667, compiles=True, hidden tests pass (1048 run) | 32 | 31 | 4 | 1087 | 0.02 | 223 |
| C8 | baseline | 1.0 | files P/R 1.0/1.0, compiles=True, hidden tests pass (58 run) | 19 | 18 | 0 | 525 | 0.02 | 65 |
| C8 | cbm | 1.0 | files P/R 1.0/1.0, compiles=True, hidden tests pass (58 run) | 17 | 16 | 0 | 472 | 0.01 | 63 |
| C8 | codegraph | 1.0 | files P/R 1.0/1.0, compiles=True, hidden tests pass (58 run) | 12 | 11 | 0 | 239 | 0.01 | 84 |
| Q1 | baseline | 0.992 | P 0.992 R 0.992 (133/133) | 12 | 11 | 0 | 162 | 0.02 | 86 |
| Q1 | cbm | 0.992 | P 0.992 R 0.992 (133/133) | 5 | 4 | 0 | 162 | 0.01 | 65 |
| Q1 | codegraph | 0.985 | P 0.978 R 0.992 (135/133) | 17 | 16 | 10 | 690 | 0.03 | 102 |
| Q2 | baseline | 1.0 | P 1.0 R 1.0 (22/22) | 12 | 11 | 0 | 173 | 0.01 | 31 |
| Q2 | cbm | 1.0 | P 1.0 R 1.0 (22/22) | 5 | 4 | 2 | 114 | 0.00 | 22 |
| Q2 | codegraph | 1.0 | P 1.0 R 1.0 (22/22) | 7 | 6 | 1 | 163 | 0.01 | 25 |
| Q3 | baseline | 1.0 | P 1.0 R 1.0 (36/36) | 10 | 9 | 0 | 218 | 0.01 | 57 |
| Q3 | cbm | 1.0 | P 1.0 R 1.0 (36/36) | 8 | 7 | 4 | 210 | 0.01 | 46 |
| Q3 | codegraph | 1.0 | P 1.0 R 1.0 (36/36) | 4 | 3 | 1 | 111 | 0.01 | 24 |
| Q4 | baseline | 1.0 | names 1.0, counts ok | 8 | 7 | 0 | 234 | 0.01 | 31 |
| Q4 | cbm | 1.0 | names 1.0, counts ok | 7 | 6 | 4 | 213 | 0.01 | 29 |
| Q4 | codegraph | 1.0 | names 1.0, counts ok | 5 | 4 | 3 | 109 | 0.00 | 21 |
| Q5 | baseline | 0.917 | 11/12 | 23 | 22 | 0 | 449 | 0.02 | 39 |
| Q5 | cbm | 0.75 | 9/12 | 35 | 34 | 4 | 1192 | 0.03 | 60 |
| Q5 | codegraph | 0.667 | 8/12 | 11 | 10 | 10 | 348 | 0.01 | 42 |
| Q6 | baseline | 1.0 | P 1.0 R 1.0 (8/8) | 5 | 4 | 0 | 138 | 0.01 | 21 |
| Q6 | cbm | 1.0 | P 1.0 R 1.0 (8/8) | 4 | 3 | 0 | 118 | 0.00 | 18 |
| Q6 | codegraph | 1.0 | P 1.0 R 1.0 (8/8) | 6 | 5 | 3 | 143 | 0.01 | 17 |
| H1 | baseline | 1.0 | P 1.0 R 1.0 (8/8) | 6 | 5 | 0 | 143 | 0.01 | 27 |
| H1 | cbm | 1.0 | P 1.0 R 1.0 (8/8) | 16 | 15 | 0 | 193 | 0.01 | 38 |
| H1 | codegraph | 1.0 | P 1.0 R 1.0 (8/8) | 8 | 7 | 3 | 261 | 0.01 | 32 |
| H2 | baseline | 1.0 | P 1.0 R 1.0 (23/23) | 20 | 19 | 0 | 339 | 0.02 | 65 |
| H2 | cbm | 1.0 | P 1.0 R 1.0 (23/23) | 18 | 17 | 4 | 508 | 0.02 | 66 |
| H2 | codegraph | 1.0 | P 1.0 R 1.0 (23/23) | 10 | 9 | 6 | 236 | 0.01 | 46 |
| H3 | baseline | 1.0 | 5/5 of the top 5 | 15 | 14 | 0 | 596 | 0.02 | 100 |
| H3 | cbm | 1.0 | 5/5 of the top 5 | 8 | 7 | 0 | 315 | 0.01 | 61 |
| H3 | codegraph | 1.0 | 5/5 of the top 5 | 13 | 12 | 7 | 376 | 0.01 | 92 |
| H4 | baseline | 1.0 | 9 hops, valid | 27 | 26 | 0 | 752 | 0.02 | 56 |
| H4 | cbm | 1.0 | 8 hops, valid | 24 | 23 | 20 | 838 | 0.02 | 56 |
| H4 | codegraph | 1.0 | 7 hops, valid | 32 | 31 | 28 | 1009 | 0.03 | 222 |
| H5 | baseline | 1.0 | P 1.0 R 1.0 (4/4) | 11 | 10 | 0 | 345 | 0.01 | 44 |
| H5 | cbm | 1.0 | P 1.0 R 1.0 (4/4) | 29 | 28 | 21 | 563 | 0.02 | 65 |
| H5 | codegraph | 1.0 | P 1.0 R 1.0 (4/4) | 13 | 12 | 9 | 456 | 0.02 | 38 |
