# Coding agent: settings A/B arms on a staging copy (T29, F114b, F110b, T37, CA-8)

Date: 2026-12-01. Status: everything is prepared and dry-run; no arm has been measured yet. Every arm needs more than
30 minutes of GPU, so all of them go to the coordinator's queue for the free GPU (owner's decisions 1, 2 and 4 of
2026-12-01). No default changes until the arms are measured.

## Why a staging copy

None of the five switches is a per-turn option of `scripts/bench/run_coding_bench.py`:

| item | switch | default | where it is read |
|---|---|---|---|
| T29 | `agent.architect_editor` + `agent.editor_model` | off, "" | engine/agents/strategy/architect_editor.py |
| F114b | `agent.localization_model_picks` | true | engine/coding/analysis/localization/turn.py, engine/tools/code/localize.py |
| F110b | `agent.repro_finish_gate` | false | engine/coding/analysis/reproduction.py |
| T37 | `agent.failing_test_prefetch`, `agent.probe_nudge` | on, on | engine/coding/analysis/failing_test_prefetch.py, engine/coding/strategies/probe_scripts.py |
| CA-8 | the localization ranking before CA-1 | (code) | engine/coding/analysis/localization/ranking.py (pre-CA-1 = `321aae3c7`) |

So each arm needs its own engine with its own configuration (or its own copy of the code, for CA-8).
`scripts/bench/coding_staging_ab.py` measures ONE arm per run:

1. takes the staging lock (one staging copy at a time) and, unless `--dry-run`, the GPU lock (both flock, blocking);
2. waits while a chat is in progress on the live CarlEgid (`/api/chat-active/all`, https then http);
3. exports the measured commit with `git archive` into `<root>/src-<sha>[-<arm>]` (an immutable copy; CA-8's arm gets
   ranking.py from `321aae3c7`);
4. starts a staging copy with `scripts/dev/staging.py` (ports 8783/8785, `--no-interface`, a FRESH EMPTY data folder,
   outward services off, no model warmed up) with the arm's `--set KEY=VALUE`, and refuses to go on when the merged
   staging configuration does not hold them;
5. runs the arm's bench invocations against it (`--engine`, `--results-dir <root>/bench`, `--label <arm>-<n>`,
   `--harness-profile full`); before each task (the bench's `--> ` line) a live chat pauses the bench (SIGSTOP) until
   it ends, and every live chat seen is logged to `bench/live_chats.jsonl` so that the report drops the overlapping
   rows' times (pass/fail kept);
6. stops the staging copy (also on SIGTERM / Ctrl-C, so `timeout` and the queue are safe) and appends the arm's
   record to `bench/arms.jsonl`.

`python scripts/bench/coding_staging_ab.py report --root <root>` (scripts/bench/coding_staging_ab_report.py) prints per arm: tasks,
passed, median turn seconds, seconds to the first step, the localization's own seconds and the turns that used the
model picks (F114b), failing-test pre-fetches, print-only probe scripts and nudges (T37), architect -> editor
hand-offs (T29), the red/green verdicts effective / unproven / ineffective and the finish gate's red-then-green notes
(F110b); then each arm against its baseline arm on the same (task, repeat) pairs.

The data folder is empty on purpose: the live data (memories, edit statistics, earlier runs) would make the arms
depend on what the owner did that day, and the bench tasks carry their own repositories.

## Offline checks (no GPU)

### T29: can `auto` engage at all? No.

`decide()` (architect_editor.py) needs an editor first. With `agent.editor_model: ""` the editor is the best installed
model whose profile is `coder`; the installed models (`qwen3.5:9b`, `qwen3.5:4b`, `qwen3-vl:8b`,
`qwen3.5-uncensored:9b`) have no coder name, so `resolve_editor` returns none and `auto` stops there. Even with the
editor named, both of auto's reasons fail on this machine:

- (a) measured edit-reject share >= `architect_editor_reject_rate` (0.35) over at least `edit_format_min_samples`
  edits: the live data folder holds no `edit_stats.json` at all (checked read-only on 2026-12-01), and a staging copy
  with a fresh data folder starts at zero too;
- (b) `residency.can_coexist([9b, 4b])`: 6.6 GB + 3.4 GB (Ollama sizes) > 8 GB of VRAM, so False.

So the A/B is `on` against `off`, as the plan allows, recorded here. With `on` and no usable editor the turn now logs
why nothing changed (architect_editor.py `_warn_no_editor`, tests/unit/agents/strategy/test_models_architect_editor.py).
The arms use the global switch with the editor named (one model per arm), not strategy_overrides:

| arm | turn model (architect) | editor | baseline |
|---|---|---|---|
| t29-off-4b | qwen3.5:4b | - | - |
| t29-on-4b | qwen3.5:4b | qwen3.5:9b | t29-off-4b |
| t29-off-9b | qwen3.5:9b | - | - (or CA-0's rows, see below) |
| t29-on-9b | qwen3.5:9b | qwen3.5:4b | t29-off-9b |

Tasks: 8 Python v2 tasks of five kinds: 01 (bug, single), 02 and 24 (bug, multi), 04 and 22 (feature, multi), 06
(refactor), 11 and 12 (failing test). Each "on" turn swaps the two models once (architect, then editor), which is
part of what is measured. Turn it on (D1) only for a model whose "on" arm passes more tasks with no task lost.

### CA-8: which v2 tasks can the ranking change? Seven.

`scripts/bench/localization_bench.py --suite v2 --baseline-ranking <ranking.py of 321aae3c7>` (17 s, CPU):

| | hit@1 | hit@3 | MRR |
|---|---|---|---|
| current ranking, scan + named prompt (the first turn on a project) | 0.867 | 0.967 | 0.923 |
| pre-CA-1 ranking, scan + named | 0.700 | 0.767 | 0.733 |
| current, index + named | 0.867 | 0.967 | 0.923 |
| pre-CA-1, index + named | 0.800 | 0.933 | 0.866 |

Triggered tasks whose first localized file differs between the two rankings (scan or index, named prompt):

| task | current top | pre-CA-1 top |
|---|---|---|
| 02_report_dates | ledger_report/__init__.py (miss) | nothing (miss) |
| 03_inventory_reservations | warehouse/__init__.py (gold 2nd) | nothing |
| 17_monorepo_geo_units | geo_core/distance.py (hit) | nothing |
| 19_js_double_discount | src/cart.js (hit) | nothing |
| 22_api_pagination | notesapi/handlers.py (hit, index) | notesapi/storage.py |
| 23_optparse_to_argparse | backup_tool/cli.py (hit) | backup_tool/__init__.py |
| 24_price_cache_ttl | pricing_svc/service.py (hit) | pricing_svc/settings.py |

20_js_emitter_once_off and 28_rust_word_freq differ too, but both rankings put a gold file first, so they are left out.
On the other 21 triggered tasks the two rankings give the same first file: a turn there cannot differ because of the
ranking, so they are not measured. The CA-8 set is `02 03 17 19 22 23 24` (node is installed for 19).

### Dry runs

`staging_ab.py run <arm> --dry-run` does everything but the turns (the bench gets `--list`). See "Dry-run log" below:
the full dry run could not get the shared staging lock today, so its parts were checked one by one.

## The arms (`python scripts/bench/coding_staging_ab.py list`)

| arm | items | model | runs | settings | vs | GPU min |
|---|---|---|---|---|---|---|
| shared-a | F114b, F110b, T37 | 9b | micro m01 m02 m03 m04 m07 x2; micro m05 m06 m08; v2 01 02 03 11 12 24 | defaults | - | ~105 |
| f114b-no-picks | F114b | 9b | micro m01 m02 m03 m04 m07 x2 | localization_model_picks=false | shared-a | ~35 |
| f110b-gate-on | F110b | 9b | micro m01 m07; v2 01 02 03 24 | repro_finish_gate=true | shared-a | ~47 |
| t37-prefetch-off | T37 | 9b | micro m02 m03; v2 11 12 | failing_test_prefetch="off" | shared-a | ~27 |
| t37-nudge-off | T37 | 9b | micro (8 tasks) | probe_nudge="off" | shared-a | ~28 |
| t29-off-4b | T29 | 4b | v2 01 02 04 06 11 12 22 24 | defaults | - | ~40 |
| t29-on-4b | T29 | 4b | same | architect_editor="on", editor_model=qwen3.5:9b | t29-off-4b | ~45 |
| t29-on-9b | T29 | 9b | same | architect_editor="on", editor_model=qwen3.5:4b | t29-off-9b | ~45 |
| t29-off-9b | T29 | 9b | same | defaults | - | ~40 |
| ca8-baseline-ranking | CA-8 | 9b | v2 02 03 17 19 22 23 24 | ranking.py of 321aae3c7 | ca8-new-ranking | ~70 |
| ca8-new-ranking | CA-8 | 9b | same | defaults | - | ~70 |

One shared A arm serves F114b, F110b and T37 (the plan's "arm A can be shared"): about 6 h of GPU in all with the
optional arms, about 4.5 h without them. `t29-off-9b` and `ca8-new-ranking` can be skipped only when CA-0's CarlEgid
rows of the same tasks were measured on a staging copy of the SAME commit; then compare by hand with those rows.

Rules of the comparison (all arms):

- every arm of one item is measured on the same commit (`--rev`), with the same model and on staging;
- F114b, T37: a switch stays as it is unless the other arm is better on pass rate with no task lost; for T37 a switch
  stays on only if its arm shows no regression (pass rate, turn time, time to the first step, probe-script count);
- F110b: the gate stays off unless the gate-on arm passes as many tasks; the trace count wanted is how many red/green
  verdicts say "unproven" instead of "effective" (report column proofs e/u/i);
- 1 seed except F114b (2 seeds, the localization tasks are short and the picks are model output).

## How to run (the queue)

From the checkout that holds the measured commit (after this branch and `scripts/dev/staging.py` are merged, drop
`--staging-tool`):

```
P=~/miniforge3/envs/chatbot_llm/bin/python
S=<scratchpad>
$P scripts/bench/coding_staging_ab.py run <arm> --root $S/staging_ab --python $P \
   --staging-lock $S/staging.lock --gpu-lock $S/gpu.lock \
   --live-data "/home/user/PYTHON CODE/CarlEgid_MCB/data" [--staging-tool <staging.py>] [--rev <commit>]
$P scripts/bench/coding_staging_ab.py report --root $S/staging_ab --json $S/staging_ab/report.json
```

Exit codes: 0 done, 2 refused (busy staging tool, a setting not applied, the staging copy did not start), 3 not
started or stopped because a live chat lasted longer than `--max-wait-s` (default 1 h). The staging copy is stopped
in every case.

## Results

None yet: the arms wait for the free GPU. The results go here, with the report table, when they are measured.

## Dry-run log

2026-12-01, worktree commit 379209fbf:

- `staging_ab.py run t29-on-4b --dry-run` and `run ca8-baseline-ranking --dry-run` were queued on the shared
  staging lock at 16:17. The lock was held by other staging runs (the T54 matrix on 8783/8785, then a queue of about
  twenty others), so after 50 minutes the first one was ended by `timeout` (exit 124, killed while waiting: no staging
  copy started, nothing written to `bench/arms.jsonl`) and the second one was stopped by hand. Its output was only
  visible at exit, so stdout is now line-buffered (a queue's log shows "waiting for <lock>" and each task live).
- The parts were then checked without a staging instance:
  - every arm's task selection: `run_coding_bench.py ... --list` lists the 8 T29 tasks, the 5 x 2 micro
    localization tasks and the 7 CA-8 tasks (budgets 300-1800 s);
  - `export_source` for `ca8-baseline-ranking`: the exported ranking.py is byte-identical to `321aae3c7`'s and the
    staging tool is copied in when the commit has none;
  - `scripts/dev/staging.py create` (no start: no port, no model) with every arm's `--set` on an empty data folder:
    `missing_sets` finds all of them in the merged configuration, ports 8783/8785, data_dir inside the staging
    folder, and the engine's own loader (`get_settings`) reads architect_editor=on, editor_model=qwen3.5:9b,
    localization_model_picks=False, repro_finish_gate=True, failing_test_prefetch=off, probe_nudge=off, and
    `architect_editor.mode()` = on;
  - tests/tooling/test_staging_ab.py (arms, commands, YAML sets, live-data refusal, export with a replaced file,
    live-chat wait https/http, the bench paused by a live chat, report metrics) and
    tests/unit/agents/strategy/test_models_architect_editor.py: pass.
- Still to see on the first queued run: the staging engine start / stop through `staging_ab.py` itself (the queue's
  first arm is its proof; exit 2 with the staging tool's message if it does not start).
