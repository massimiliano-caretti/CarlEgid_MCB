# RSN-M2: the method-ranker pilot's 12 development problems

Twelve small coding problems, three in each of four families, written for RSN-M2 (TODO_LIST, the method-ranker
pilot; docs/research/2026-12-19-coding-method-ranker.md §3) and for nothing else. They are NOT lab task cases
(engine/agents/lab/task_cases.py never lists this folder, eval/lab/task_split.json never holds them) and none of them
reuses a task of bench/suite_v2, bench/suite_micro, bench/tasks, eval/lab/task_pairs or the ca0-new3arm plan
(tests/tooling/test_reasoning_pilot_tasks.py checks it). Every one is a development problem: the pilot is a
feasibility check, never an unseen measurement.

Each folder has the v2 format of bench/suite_v2 (README there): `task.yaml` (the prompt is all the agent sees),
`repo/` (the starting project, its visible tests pass), `hidden/` (the hidden tests: they FAIL on `repo/`),
`solution/` (the reference: the hidden tests PASS on it) and, for the four contrast problems, `decoy/` (the obvious
method's solution: the hidden tests FAIL on it, which is what makes the contrast real). Grading is the coding
bench's own (scripts/eval/lab_tasks.py grade): CPU only, deterministic (call counts, not wall time, except four
generous speed checks run in a subprocess), no network. `task.yaml` also carries a `pilot:` block that only the
pilot's analysis reads:

    family      batching | search | dependency_ordering | state_transitions
    contrast    true when the wording suggests a method that is wrong here (the decoy is that method)
    expected    the method cards that fit (RSN-2 ids); [] = silence is the right call; gap:<name> = the method that
                fits is missing from the library (a recorded RSN-2 gap: a ranker cannot invent it)
    obvious     contrast problems: the method the wording suggests
    pairs_with  the problem with similar wording and another constraint, or another wording and the same structure

| family | problem | role | fits |
|---|---|---|---|
| batching | batch_price_lines | two methods qualify | bin_packing, reuse_by_key |
| batching | batch_digest_mail | the same structure in other words (Italian) | bin_packing, reuse_by_key |
| batching | batch_ledger_transfers | contrast, silence: each transfer must see the earlier ones | none |
| search | search_first_broken_build | monotone predicate | monotone_binary_search |
| search | search_backup_route | two methods qualify | widest_path, monotone_binary_search |
| search | search_first_slow_release | contrast, silence: latency is not monotone | none |
| dependency ordering | order_migration_plan | library gap | gap:topological_order |
| dependency ordering | order_build_duration | longest chain, thousands deep | dynamic_programming |
| dependency ordering | order_night_waves | contrast: waves are a colouring, not layers | graph_colouring |
| state transitions | state_order_workflow | finite workflow | state_machine |
| state transitions | state_ticket_events | two methods qualify (Italian) | state_machine, shortest_path |
| state transitions | state_rate_limiter | contrast, silence: the state is the last `limit` times | none |

The plan that uses them: eval/plans/rsn-m2-pilot.yaml; the runner: scripts/eval/reasoning_pilot.py (`--dry-run`
prints the plan, the cap and the worst-case duration and starts nothing).
