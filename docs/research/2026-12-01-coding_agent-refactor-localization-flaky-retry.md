# Refactor-turn localization (CA-10) and the flaky-test re-run (Q9) - 2026-12-01

Two switches, both off by default. This note is the evidence `eval/off_status.yaml` cites for them.

## CA-10: `agent.localization_refactor` (off, waiting for its A/B)

**What it does.** A coding turn localizes the code involved only when the request is a bug or a feature
(`bug_or_feature` in `engine/coding/analysis/localization/turn.py`). Refactor requests (renames, module splits and
moves, migrations, speed-ups: `REFACTOR_REQUEST` in `engine/coding/verification/acceptance.py`, multilingual) that are
neither a bug nor a feature (`refactor_only`) get the localization too when the switch is on. On those turns it is
deterministic only: no model side question for the symbol picks, no spec inference. Bug and feature turns are the same
with the switch on and off. With the switch off (or missing) the refactor turns are unchanged: no localization call,
no note.

**Measured.** `scripts/bench/localization_bench.py` on the 30 v2 tasks with gold files, CPU only, no model:

| | tasks | hit@1 | hit@3 | all gold in top 5 | MRR | p50 | max |
|---|---|---|---|---|---|---|---|
| refactor-only, scan state | 5 | 5/5 | 5/5 | 4/5 | 1.0 | 4 ms | 7 ms |
| refactor-only, index state | 5 | 4/5 | 5/5 | 4/5 | 0.9 | 8 ms | 11 ms |
| all 30, index, named | 30 | 0.867 | 0.967 | 0.933 | 0.923 | 8 ms | 33 ms |

- 5 prompts do not trigger the localization today (`trigger` 0.833), not the 6 of the 2026-11-29 note:
  07_rename_customer_client, 08_split_utils_module, 10_utcnow_migration, 15_perf_dedup, 16_perf_moving_median.
  `trigger_refactor` flags all 5 (0.167).
- With the index, 10_utcnow_migration places `tracker/clock.py` third (its first two are `tracker/sessions.py`,
  `tracker/export.py`, the second a gold file too). So the 2026-11-29 note's "6/6 hit@1 with the index" does not
  reproduce: it is 4/5 hit@1 and 5/5 hit@3 today.
- Cost: a few milliseconds per turn and no model call. The whole-set numbers are unchanged (the new code only adds a
  column and a summary to the bench).

**Still open (why it stays off).** The localization adds a note to the turn's context, which can change what the model
does. The v2 pass-rate and time A/B (the same long GPU run as CA-8 / CA-0) decides whether it is switched on.

Re-run: `python scripts/bench/localization_bench.py --json out.json` (engine Python, no GPU).

## Q9: `agent.verified_results_retry_exec` (off, waiting for its live check)

**What it does.** In a chat turn, `verified_results` refuses a call that already failed the same way when nothing has
changed since (`engine/agents/loop/result_checks.py`). A test run again unchanged can pass the second time (a flaky
test), so with the switch on an execution tool (`run_shell`, `run_python`, `python_session`) gets ONE identical re-run
before the refusal; the next identical call is refused. A successful call that can change something clears the failures
and the re-run budget. Read-only tools keep the refusal. Coding turns keep their own rules (`attempts.py`).

**Measured.** Unit tests only (`tests/unit/agents/loop/test_result_checks.py`): today's refusal of a re-run of a flaky
`pytest` is reproduced with the switch off or missing; with it on, one re-run runs and the second is refused. No speed
or memory effect: one set lookup per refused call, only with the switch on.

**Still open.** Real chats that show the refusal stopping a legitimate re-run of a flaky test.
