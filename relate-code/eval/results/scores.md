| task | setup | score | detail | turns | tools | graph calls | tokens(k) | cost $ | wall s |
|---|---|---|---|---|---|---|---|---|---|
| C1 | baseline | 1.0 | files P/R 1.0/1.0, compiles=True, hidden tests pass (12 run) | 7 | 6 | 0 | 175 | 0.06 | 33 |
| C1 | cbm | 1.0 | files P/R 1.0/1.0, compiles=True, hidden tests pass (12 run) | 4 | 3 | 0 | 107 | 0.05 | 31 |
| C1 | codegraph | 1.0 | files P/R 1.0/1.0, compiles=True, hidden tests pass (12 run) | 5 | 4 | 0 | 128 | 0.06 | 30 |
| C2 | baseline | 1.0 | files P/R 1.0/0.25, compiles=True, hidden tests pass (40 run) | 4 | 3 | 0 | 92 | 0.03 | 27 |
| C2 | cbm | 1.0 | files P/R 1.0/0.25, compiles=True, hidden tests pass (40 run) | 4 | 3 | 0 | 103 | 0.03 | 28 |
| C2 | codegraph | 1.0 | files P/R 1.0/0.25, compiles=True, hidden tests pass (40 run) | 3 | 2 | 0 | 69 | 0.02 | 25 |
| C3 | baseline | 1.0 | files P/R 1.0/1.0, compiles=True, hidden tests pass (10 run) | 10 | 9 | 0 | 326 | 0.19 | 89 |
| C3 | cbm | 1.0 | files P/R 1.0/1.0, compiles=True, hidden tests pass (10 run) | 17 | 16 | 0 | 593 | 0.27 | 127 |
| C3 | codegraph | 1.0 | files P/R 1.0/1.0, compiles=True, hidden tests pass (10 run) | 7 | 6 | 0 | 261 | 0.18 | 68 |
| C4 | baseline | 1.0 | files P/R 1.0/1.0, compiles=True, hidden tests pass (212 run) | 8 | 7 | 0 | 276 | 0.15 | 137 |
| C4 | cbm | 1.0 | files P/R 1.0/1.0, compiles=True, hidden tests pass (212 run) | 8 | 7 | 0 | 283 | 0.15 | 84 |
| C4 | codegraph | 1.0 | files P/R 1.0/1.0, compiles=True, hidden tests pass (212 run) | 9 | 8 | 0 | 313 | 0.16 | 74 |
| C5 | baseline | 1.0 | files P/R 1.0/1.0, compiles=True, hidden tests pass (56 run) | 4 | 3 | 0 | 94 | 0.03 | 17 |
| C5 | cbm | 1.0 | files P/R 1.0/1.0, compiles=True, hidden tests pass (56 run) | 4 | 3 | 0 | 106 | 0.04 | 16 |
| C5 | codegraph | 1.0 | files P/R 1.0/1.0, compiles=True, hidden tests pass (56 run) | 4 | 3 | 0 | 96 | 0.04 | 16 |
| C6 | baseline | 0.0 | files P/R 1.0/0.5, compiles=False, hidden tests FAIL (0 run) | 6 | 5 | 0 | 151 | 0.05 | 38 |
| C6 | cbm | 0.0 | files P/R 1.0/0.5, compiles=True, hidden tests FAIL (6 run) | 8 | 7 | 0 | 164 | 0.06 | 39 |
| C6 | codegraph | 0.0 | files P/R 1.0/0.5, compiles=True, hidden tests FAIL (6 run) | 7 | 6 | 0 | 178 | 0.06 | 39 |
| C7 | baseline | 0.0 | files P/R 1.0/0.667, compiles=True, hidden tests FAIL (525 run) | 8 | 7 | 0 | 203 | 0.09 | 62 |
| C7 | cbm | 1.0 | files P/R 1.0/0.667, compiles=True, hidden tests pass (1048 run) | 8 | 7 | 0 | 211 | 0.09 | 56 |
| C7 | codegraph | 0.0 | files P/R 1.0/0.667, compiles=True, hidden tests FAIL (525 run) | 9 | 8 | 0 | 165 | 0.08 | 56 |
| C8 | baseline | 0.0 | files P/R 1.0/1.0, compiles=False, hidden tests FAIL (0 run) | 7 | 6 | 0 | 196 | 0.10 | 65 |
| C8 | cbm | 0.0 | files P/R 1.0/1.0, compiles=False, hidden tests FAIL (0 run) | 11 | 10 | 0 | 291 | 0.11 | 69 |
| C8 | codegraph | 0.0 | files P/R 1.0/1.0, compiles=False, hidden tests FAIL (0 run) | 9 | 8 | 0 | 204 | 0.09 | 59 |
| Q1 | baseline | 0.992 | P 0.992 R 0.992 (133/133) | 4 | 3 | 0 | 110 | 0.14 | 53 |
| Q1 | cbm | 0.992 | P 0.992 R 0.992 (133/133) | 7 | 6 | 0 | 222 | 0.29 | 104 |
| Q1 | codegraph | 0.992 | P 0.992 R 0.992 (133/133) | 9 | 8 | 2 | 306 | 0.22 | 66 |
| Q2 | baseline | 1.0 | P 1.0 R 1.0 (22/22) | 3 | 2 | 0 | 74 | 0.04 | 15 |
| Q2 | cbm | 1.0 | P 1.0 R 1.0 (22/22) | 4 | 3 | 1 | 127 | 0.09 | 24 |
| Q2 | codegraph | 1.0 | P 1.0 R 1.0 (22/22) | 3 | 2 | 1 | 73 | 0.04 | 17 |
| Q3 | baseline | 1.0 | P 1.0 R 1.0 (36/36) | 6 | 5 | 0 | 183 | 0.13 | 33 |
| Q3 | cbm | 0.973 | P 0.947 R 1.0 (38/36) | 6 | 5 | 2 | 160 | 0.11 | 26 |
| Q3 | codegraph | 1.0 | P 1.0 R 1.0 (36/36) | 3 | 2 | 1 | 74 | 0.05 | 19 |
| Q4 | baseline | 1.0 | names 1.0, counts ok | 5 | 4 | 0 | 135 | 0.08 | 30 |
| Q4 | cbm | 1.0 | names 1.0, counts ok | 6 | 5 | 2 | 161 | 0.05 | 29 |
| Q4 | codegraph | 0.5 | names 1.0, counts off | 4 | 3 | 2 | 98 | 0.04 | 13 |
| Q5 | baseline | 0.667 | 8/12 | 8 | 7 | 0 | 237 | 0.12 | 34 |
| Q5 | cbm | 0.833 | 10/12 | 12 | 11 | 3 | 447 | 0.19 | 49 |
| Q5 | codegraph | 0.917 | 11/12 | 21 | 20 | 8 | 309 | 0.16 | 55 |
| Q6 | baseline | 1.0 | P 1.0 R 1.0 (8/8) | 3 | 2 | 0 | 73 | 0.05 | 18 |
| Q6 | cbm | 1.0 | P 1.0 R 1.0 (8/8) | 3 | 2 | 0 | 82 | 0.05 | 18 |
| Q6 | codegraph | 1.0 | P 1.0 R 1.0 (8/8) | 4 | 3 | 2 | 98 | 0.05 | 15 |
| H1 | baseline | 1.0 | P 1.0 R 1.0 (8/8) | 7 | 6 | 0 | 179 | 0.07 | 24 |
| H1 | cbm | 1.0 | P 1.0 R 1.0 (8/8) | 4 | 3 | 0 | 124 | 0.08 | 22 |
| H1 | codegraph | 1.0 | P 1.0 R 1.0 (8/8) | 4 | 3 | 2 | 100 | 0.05 | 19 |
| H2 | baseline | 1.0 | P 1.0 R 1.0 (23/23) | 5 | 4 | 0 | 145 | 0.12 | 34 |
| H2 | cbm | 1.0 | P 1.0 R 1.0 (23/23) | 6 | 5 | 1 | 209 | 0.13 | 34 |
| H2 | codegraph | 1.0 | P 1.0 R 1.0 (23/23) | 6 | 5 | 4 | 166 | 0.10 | 28 |
| H3 | baseline | 1.0 | 5/5 of the top 5 | 7 | 6 | 0 | 205 | 0.12 | 64 |
| H3 | cbm | 1.0 | 5/5 of the top 5 | 7 | 6 | 0 | 215 | 0.11 | 59 |
| H3 | codegraph | 1.0 | 5/5 of the top 5 | 14 | 13 | 7 | 411 | 0.15 | 79 |
| H4 | baseline | 1.0 | 9 hops, valid | 8 | 7 | 0 | 192 | 0.09 | 28 |
| H4 | cbm | 1.0 | 8 hops, valid | 10 | 9 | 5 | 292 | 0.14 | 31 |
| H4 | codegraph | 1.0 | 7 hops, valid | 20 | 19 | 16 | 570 | 0.19 | 58 |
| H5 | baseline | 1.0 | P 1.0 R 1.0 (4/4) | 5 | 4 | 0 | 133 | 0.07 | 22 |
| H5 | cbm | 1.0 | P 1.0 R 1.0 (4/4) | 5 | 4 | 0 | 147 | 0.09 | 24 |
| H5 | codegraph | 1.0 | P 1.0 R 1.0 (4/4) | 6 | 5 | 2 | 152 | 0.06 | 19 |
