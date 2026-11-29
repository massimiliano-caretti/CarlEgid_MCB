# Coding benchmark, suite v2

Realistic tasks for `scripts/bench/run_coding_bench.py --suite v2`. Each folder `<id>/` holds one small but complete
project and everything needed to grade the agent's work on it:

| path | what it is | seen by the agent |
|---|---|---|
| `task.yaml` | prompt, category, language, difficulty, time budget, toolchains, check, constraints | the prompt only |
| `repo/` | the starting project (visible tests included) | yes, as a git repository |
| `history/NN_slug/` | optional older versions replayed as commits (`MESSAGE` = commit message, `.deleted` = paths to remove) | as git history |
| `hidden/` | hidden tests, copied to `<work>/_hidden/` only after the turn; `mutants.yaml` for test-writing tasks | never |
| `solution/` | reference solution (overlay of changed files, `.deleted` for removed ones) used only by `tests/unit/agents/runs/test_bench_v2.py` | never |

Without `history/` the harness creates three commits (sources, tests, docs/config) so git tools and co-change data
always exist.

`task.yaml` fields:

```yaml
id: 07_rename_customer_client          # = folder name
title: ...
category: rename_move                  # bugfix_single | bugfix_multi | feature_multi | refactor_api | rename_move |
                                       # migration | failing_test | test_writing | performance | monorepo
language: python                       # python | javascript | c | go | rust | java | typescript
difficulty: medium                     # easy | medium | hard
time_budget_s: 1200                    # the turn is stopped after this (scaled by --timeout-scale)
requires: [python]                     # toolchains (python node cmake cc go cargo javac java tsc); a missing one ->
                                       # the task is SKIPPED with the reason
prompt: |                              # what a user would write (English or Italian)
visible: {command: pytest, expect: pass}   # pytest | node | shell command; expect pass | fail (failing-test tasks)
check:
  kind: pytest                         # pytest | node | command | mutation
  target: [test_hidden_x.py]           # hidden tests of the task itself
  regression: [test_hidden_y.py]       # hidden tests of behaviour that must not change (counted as regressions)
  pythonpath: ["."]                    # extra import roots for the hidden Python tests
  # command:  target_command / regression_command: argv with {work} {hidden} {python}
  # mutation: framework, tests (globs of the agent's test files), mutants (hidden/mutants.yaml), min_kill_ratio
protected: ["tests/**"]                # must stay byte-identical ("do not touch X"): a change fails the task
allowed: ["pkg/**"]                    # changes elsewhere are recorded as out of scope (not a failure)
final_commit: Add tests                # optional message of the last commit when history/ is used
```

Test-writing tasks are graded by mutation: the agent's tests must pass on the original code and fail on at least
`min_kill_ratio` of the hidden mutants (`{id, file, find, replace}`, `find` must occur once in the file).

Every task is checked by `tests/unit/agents/runs/test_bench_v2.py`: the hidden check fails on `repo/` and passes on `solution/`.

The same tasks also measure the localization a coding turn runs first, with no model and no GPU:
`python scripts/bench/localization_bench.py` (hit@1, hit@3, all gold files in the top 5 and MRR against the files the
solution changes, in four conditions: no index / index, the prompt as written / with its file paths removed).
`--history REPO ...` builds a held-out set from real commit histories, and `--baseline-ranking FILE` compares with
another version of the ranking in the same run.
