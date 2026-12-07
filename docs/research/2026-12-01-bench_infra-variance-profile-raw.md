# Bench infrastructure: variance (T2), per-phase profile and verification cost (T3), raw baseline (T4)

Date: 2026-12-01. TODO_LIST items 305 (T2), 306 (T3), 307 (T4). All three are long GPU runs: here they are
prepared, tested and dry-run on a staging engine with a fake Ollama; the real runs are queued for the free GPU
(commands below). No result of the real runs exists yet, so no margin is set in this document.

## What was added

| file | what |
|---|---|
| `scripts/bench/paired_stats.py` | `repeat_spread(rows)`, `noise_margins(spread, m)` and the CLI `paired_stats.py spread` (T2) |
| `scripts/bench/coding_bench_results.py` | `compare_categories` / `format_category_comparison`: the per-category table printed by every `--baseline` comparison (T4); `report_comparison` moved here from `run_coding_bench.py` |
| `scripts/bench/profile_compare.py` | the cost of a layer: two runs' per-phase profiles (`profile_runs.py`) on the tasks both ran (T3) |
| `scripts/eval/run_eval.py` | `--results-dir` (a staging run's folder), `--compare BASE.json CURRENT.json` (per suite, no model) (T4); reads the settings named by `CARLEGID_CONFIG` |
| `tests/tooling/test_bench_variance.py` | 6 tests, under 1 s |

### The live chats first

These runs need no option of their own for the owner's live chats: `run_coding_bench.py` and `run_eval.py` already
give way through `scripts/bench/live_chat_guard.py` (`bench_guard`, see `2026-12-01-bench_infra-long-runs.md`). It
waits before every attempt (every case for the eval) while a live chat runs, stops the staging turns when one starts,
and never counts an attempt a live chat overlapped: the coding bench writes it as `skipped` with
`live_yielded: true` and runs it again, the eval reruns the case (`guard.measure`, the `--retry-incomplete` retries
too). The tools below read only graded rows, so a yielded attempt never enters a spread, a profile or a per-category
table.

### T2: repeat spread and the margin it implies

`paired_stats.py spread --results F --label L [--label L2] [--attempts 1 --attempts 3] [--out MD] [--json J]`
reads the latest run of each label and reports, per suite and for ALL, over graded rows only (no skipped,
invalid, hidden-tests-not-run, busy-GPU, engine-error or unanswered rows):

- per task: attempts, passes, flaky (attempts disagree), median / min / max seconds, relative half-range;
- pooled: pass rate of each repeat position (r1, r2, r3) and its range, flaky tasks, the within-task pass variance
  V = sum over tasks of p(1-p) k/(k-1), the pooled within-task SD of log seconds (sigma), the median time range.

The margins for an A/B on the same N tasks with m attempts per task in each arm (both arms as noisy as this run; a
lower bound, a real change can add variance):

| margin | formula | used by |
|---|---|---|
| pass-rate margin (points) | 1.96 sqrt(2 V / m) / N | `harness_compare.py report --margin` (T27, T28, T29, T11) |
| task regression % | exp(1.96 sigma sqrt(2/m) x sqrt(pi/2) if m > 1) - 1 | `run_coding_bench.py --regression-pct` |
| task investigate % | the same with 1 SD | `run_coding_bench.py --investigate-pct` |
| run time ratio | exp(+-1.96 sigma sqrt(2/m) / sqrt(N)) | the whole-run geometric-mean time ratio |
| time floor | median within-task time range (s) | `run_coding_bench.py --time-floor-s` |

The variance of v2 comes from CA-0's CarlEgid arm (v2 x3, `qwen3.5:9b`, label `ca0-carlegid`), so T2 adds only
v1 x3. The current defaults (`harness_compare.py --margin 0.10`, `REGRESSION_PCT` / `INVESTIGATE_PCT` /
`TIME_FLOOR_S` in `coding_bench_results.py`) stay until the measured numbers replace them.

### T3: per-phase profile and the cost of the verification layer

- The profile itself needs no extra GPU time: the bench already sets trace mode `always` on each of its chats
  (`bench_hygiene.enable_trace`), so every task folder of CA-0's CarlEgid arm has `traces/*.jsonl`; `agent.trace:
  always` in the staging settings (the default is `errors`) is only a second guard. Then
  `profile_runs.py --label ca0-carlegid --results-dir <staging>/bench` offline.
- The verification cost: the same model on 8 representative v2 tasks with `--verification-level off`
  (label `t3-verif-off`), against CA-0's rows of the same tasks, with `profile_compare.py`: per task (mean of its
  repeats), then mean over the tasks, the attempts passed, steps, wall seconds, model calls, verification seconds and
  every phase, with delta and ratio.
- The 8 tasks (Python only, every toolchain present, one per category but test_writing and monorepo, which are long
  and whose verification is atypical): `01_invoice_rounding` (bugfix_single), `03_inventory_reservations`
  (bugfix_multi), `04_library_late_fees` (feature_multi), `06_shapes_refactor` (refactor_api),
  `07_rename_customer_client` (rename_move), `09_config_ini_to_toml` (migration), `11_failing_test_slug`
  (failing_test), `15_perf_dedup` (performance).

### T4: CarlEgid against the same model raw, per category

- `run_coding_bench.py --raw` (one request per task, whole files written back, Ollama only) on v2, against CA-0's
  CarlEgid arm: `--baseline t4-raw-v2 --compare-only --label ca0-carlegid` now prints, after the per-task table, a
  per-category table: share of attempts passed on each side (comparable when the repeats differ: raw x1 against
  CarlEgid x3), its delta in points, pass^k (tasks that passed every attempt) and the median seconds.
- `run_eval.py --suite all --raw` against the engine-mode `run_eval.py --suite all` on the staging engine, both with
  `--results-dir <staging>/eval`; `run_eval.py --compare RAW.json ENGINE.json` prints, per suite, the pass rate, the
  delta, the average seconds and the cases that passed on one side only.

## Fixes found while finishing

- The per-category delta was computed from rates already rounded to 3 digits (-0.223 instead of -0.222): it is
  now computed from the counts.
- `run_eval.py` read `config/settings.yaml` directly and ignored `CARLEGID_CONFIG`: on a staging copy its Ollama
  address, context and router came from the versioned file, not from the staging settings (the coding bench already
  honoured `CARLEGID_CONFIG`; the engine URL of the eval did too). It now reads the same file as the bench. Found by
  the dry run below.

## Dry run

Engine-free part (done): `scratchpad/staging_bench_infra_t234/dry_run_raw.py` (not in the repository) starts a fake
Ollama (`tests/integration/fresh_install/fresh_fake_ollama.py`, no GPU) and runs the T4 / T2 commands on v2 task 01
with `--results-dir` in the scratchpad (the live engine, read only, answered `{"conversation_ids": []}`: nothing to
give way to):

| step | result |
|---|---|
| `run_coding_bench.py --raw --label t4-dry-raw` | started, request answered, graded (hidden checks ran), row recorded in the scratch results, live record printed, exit 1 (task failed: the fake answers "Done." with no FILE block), 24 s |
| the same with `--repeat 2 --label t4-dry-raw2` | 2 rows with `repeat` 1 and 2, 47 s |
| `--baseline t4-dry-raw --compare-only --label t4-dry-raw2` | per-task table, then the per-category table (1 vs 2 attempts), exit 0 |
| `paired_stats.py spread --label t4-dry-raw2` | report written; 0 graded attempts (the fake's rows are engine-error rows, correctly left out), exit 1 as designed |
| `run_eval.py --raw --case-id 'code-*' --results-dir ...` | see the incident below |

Incident: before the fix above, `run_eval.py --raw` ignored the dry run's `CARLEGID_CONFIG` (which named the fake
Ollama) and called the real Ollama: `qwen3.5:4b` (installed) answered 3 code cases and part of a 4th, about 9
minutes of GPU, without the GPU lock. No chat was active on the live CarlEgid. The process was stopped as soon as the trace showed real answers; Ollama was left with no
model loaded. Cause fixed (above) and covered by `test_eval_reads_the_staging_settings`.

Engine part (not done): `scratchpad/staging_bench_infra_t234/dry_run.py` starts only the engine of a copied export
tree with a fresh data folder (as `tests/interface/smoke_app.py` does) on 8783 (artifacts 8785; 8784 is held by
another job's ComfyUI, and the bench needs no interface), `agent.trace: always`, a fake Ollama, and runs T2 (v1
task 01 x2), T3 (v2 task 01 standard and `--verification-level off`, then `profile_runs.py` and
`profile_compare.py`), T4 (raw arm, per-category comparison, eval raw and engine on `code-*`, `--compare`). It waited
50 minutes for `staging.lock` and timed out: the staging queue had dozens of waiters with 2-6 h timeouts. The
coordinator can run it under the lock in a few minutes:
`flock staging.lock python <scratchpad>/staging_bench_infra_t234/dry_run.py <worktree> <scratchpad>/staging_bench_infra_t234`
(no GPU; writes only in that folder). The engine-mode code paths it exercises are otherwise covered by the existing
bench tests (218 passed) plus this item's tests.

## The long runs (queued, not run here)

`<S>` is the staging folder; every engine-mode command needs the staging engine running with
`CARLEGID_CONFIG=<S>/settings.yaml`, `agent.trace: always`, the real Ollama, under `staging.lock`; every command
under `gpu.lock`.

| item | command | minutes | staging |
|---|---|---:|---|
| T2 | `run_coding_bench.py --suite v1 --repeat 3 --model qwen3.5:9b --label t2-v1-r3 --results-dir <S>/bench`, then `paired_stats.py spread --results <S>/bench/results.jsonl --label ca0-carlegid --label t2-v1-r3 --out <S>/t2_spread.md --json <S>/t2_spread.json` | 90-120 | yes |
| T3 | `run_coding_bench.py --suite v2 --task 01 --task 03 --task 04 --task 06 --task 07 --task 09 --task 11 --task 15 --verification-level off --model qwen3.5:9b --label t3-verif-off --results-dir <S>/bench`, then (no GPU) `profile_runs.py --label ca0-carlegid --results-dir <S>/bench --out <S>/t3_profile.md --json <S>/t3_profile.json` and `profile_compare.py --label t3-verif-off --baseline ca0-carlegid --results-dir <S>/bench --out <S>/t3_cost.md --json <S>/t3_cost.json` | 40 | yes |
| T4 | `run_coding_bench.py --suite v2 --raw --model qwen3.5:9b --label t4-raw-v2 --results-dir <S>/bench`; `run_eval.py --suite all --raw --model qwen3.5:9b --label t4-raw --results-dir <S>/eval`; `run_eval.py --suite all --model qwen3.5:9b --label t4-engine --results-dir <S>/eval`; then (no GPU) `run_coding_bench.py --suite v2 --results-dir <S>/bench --baseline t4-raw-v2 --compare-only --label ca0-carlegid` and `run_eval.py --compare <S>/eval/eval_*_t4-raw.json <S>/eval/eval_*_t4-engine.json` | 60-75 | raw bench: Ollama only; eval engine side: yes |

All three come after CA-0's CarlEgid arm, on the same model and commit; that arm must be ONE
`run_coding_bench.py --suite v2 --repeat 3` run on staging, labelled `ca0-carlegid`, with `--results-dir <S>/bench`:
`paired_stats.py spread`, `profile_runs.py`, `profile_compare.py` and `--compare-only` read only the latest run of a
label, so three separate x1 runs would give no repeats to T2 and only the last third to T3 and T4.

Review fixes (same day): `profile_compare.py` leaves out the turns that do not measure the harness (as
`paired_stats.graded_row`).

Merge note (2026-12-07): this work first came with a second live-chat mechanism of its own (`live_yield.py`,
`--yield-to`, `--yield-max-wait`). It was left out when the work was brought into the main line, which already has
the reviewed `live_chat_guard.py`: one mechanism only. The commands above therefore carry no `--yield-to`.
