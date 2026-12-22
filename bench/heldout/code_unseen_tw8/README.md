# CODE-UNSEEN-TW8: the frozen held-out test-writing set (8 tasks)

Clean evidence on test writing ("write tests for this existing code", graded by hidden mutants): 8 tasks written on
2026-12-22, frozen the same day, before any agent (CarlEgid, OpenHands, the minimal loop) ever ran on them, and
written without reading the test-writing lever's code or study. The earlier test-writing tasks (v2/13, v2/14, micro
m08) were used to design that lever and code_unseen16 holds only one such task (u10), so a result on them cannot show
whether the lever helps on work it has not seen; this set can.

**Rules (never broken)** — the rules of code_unseen16 (bench/heldout/code_unseen16/README.md):

1. **Never opened while tuning.** No prompt, skill, rule, workflow example, harness change, fine-tuning example or
   step-by-step study may be derived from these folders. A run's transcripts on these tasks are not read to find fixes.
2. **Reported apart.** A result on this set is its own line (eval/plans/code-unseen-tw8.yaml), never pooled with the
   v2 tuning set or with code_unseen16.
3. **Frozen.** Every task folder's SHA256 (`coding_bench_tasks.folder_digest`) is pinned in the plan
   (`frozen.task_sha256`) and the whole set's hash below; tests/tooling/test_code_unseen_tw8.py fails if a task
   changes. A broken task is retired and replaced by a new one with a new id, never edited.
4. **Once seen, used up.** After a run is read (its failures studied), the set counts as seen and joins the
   development tasks.

Format: the v2 task format (bench/suite_v2/README.md): `task.yaml`, `repo/` (the code and one smoke test),
`hidden/mutants.yaml`, `solution/` (the reference test suite, never in the agent's view). Grading: `check.kind:
mutation`, as v2/13, v2/14, m08 and u10: the tests the agent writes (the task's `check.tests` glob) must pass on the
original code and kill at least `min_kill_ratio` (0.8) of the mutants. Run with
`python scripts/bench/run_coding_bench.py --suite unseen_tw8 ...` or, the comparison,
`python scripts/bench/coding_vs_openhands.py --plan code-unseen-tw8 --dry-run`.

| task | language | domain | code under test | mutants | request |
|---|---|---|---|---|---|
| w01_parking_fee_tests | Python (pytest) | garage fees: free minutes, day/night hours, daily cap over several days | 1 module, 41 lines | 10 | English |
| w02_it_tool_library_loans | Python (pytest) | tool-lending desk over a catalogue: due dates, loan limits, late fees from the deposit, one extension | 2 modules, 189 lines | 12 | Italian |
| w03_league_table_tests | Python (pytest) | league table: result parsing, points, tie-breakers, form | 1 module, 84 lines | 11 | English |
| w04_thermostat_program_tests | Python (pytest) | weekly heating program: weekends, holidays, override until a time, eco floor | 1 module, 78 lines | 12 | English, broken across lines |
| w05_concert_seat_holds | Python (pytest) | concert seat holds: expiry, confirm, release, prices, adjacent seats | 1 module, 127 lines | 11 | English |
| w06_js_color_helpers | JavaScript (node:test, ESM) | colour helpers: hex, mixing, HSL, WCAG contrast | 1 module, 61 lines | 11 | English |
| w07_js_kanban_board_tests | JavaScript (node:test, CommonJS) | kanban board with a Card class: WIP limits, blocked cards, cycle time | 2 modules, 107 lines | 12 | English |
| w08_js_dispatch_workdays | JavaScript (node:test, ESM) | dispatch calendar: working days, holidays, cut-off hour, delivery day | 1 module, 66 lines | 12 | English |

No TypeScript or Go: the OpenHands container has no `tsc` or `go` and this machine's Node strips no types, so neither
arm could build and test them both. Dates and times (w01, w02, w04, w05, w07, w08), objects of other classes (w02, w07),
error cases and state changes (w02, w04, w05, w07) are all covered.

Every mutant changes observable behaviour: each task's reference suite passes on the original code and kills every one
of its mutants through the bench's own mutation grading, and the smoke test alone does not reach the 0.8 kill ratio
(tests/tooling/test_code_unseen_tw8.py runs both).

## Freeze (2026-12-22)

Frozen on 2026-12-22. The set's hash, the SHA256 of the lines `<task id> <folder digest>` in id order (the folder
digests are the plan's `frozen.task_sha256`):

`bd6d595618047ab9c4fa2776c7decb12733b4ff911c8a5414d4476ebee4ebe69`
