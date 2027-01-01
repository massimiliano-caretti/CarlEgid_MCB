# I220: paired arms for the three switches that are off, and the suite size of the comparison (2026-12-01)

TODO_LIST item 297 (I220): `agent.evidence_ledger`, `agent.task_ledger` and `agent.debug_experiment_gate` exist and
are off (engine/core/settings/agent_coding.py). Before this change the comparison protocol
(scripts/bench/harness_compare.py) had no arm for them. Arms made from separate settings files would change the
settings hash, so the frozen manifest would report NOT COMPARABLE. This page covers the per-turn switches, the new
arms, the power computation that sets the suite size and the margin, the plan eval/plans/i220.yaml, and the long run
that is still to do.

## 1. Per-turn switches (they change nothing when absent)

- `POST /api/chat` accepts `evidence_ledger: bool`, `task_ledger: bool` and `debug_experiment_gate: "off" | "note"`.
  Any other gate value is refused (422). Each one defaults to `None`, which means "use the setting" (ChatBody,
  ChatTurnRequest).
- The turn copies the fields that are set into `AgentConfig.agent_overrides`
  (engine/agents/chat/turn_phases/loop_run.py `turn_switches`). Three readers now ask
  `engine.core.settings.agent_coding.turn_setting(loop, name)` instead of reading the setting directly: the task
  ledger (task_ledger_hooks.create), the evidence ledger (project_knowledge._evidence_enabled) and the debugging gate
  (debug_experiments.loop_mode). `turn_setting` returns the turn's own value when it has one and the setting
  otherwise, so a request without these fields behaves exactly as before. The settings themselves are never
  written: the next turn reads them again.
- The bench has the matching flags: `run_coding_bench.py --evidence-ledger on|off --task-ledger on|off
  --debug-experiment-gate off|note`. They are sent in every turn's request and recorded in the row (`switches`).
  Each row also records `switch_activity`, taken from the Run page: task-ledger entries, debugging experiments and
  gate notes, evidence claims. With it the report can tell a switch that did nothing from a switch that did not help.
- Cost: `turn_setting` adds about 1 µs per call compared with a plain getattr (200,000-call timeit: 1.8 µs against
  0.9 µs, lambda overhead included). It runs a few times per tool call. Nothing new is imported at start-up:
  `engine.core.settings.agent_coding` was already loaded with the settings.

## 2. The arms

`harness_compare.py plan --arms ledger_off,evidence_ledger,task_ledger,debug_gate --control ledger_off`. Every arm
uses the full harness profile, because the ledgers and the gate do nothing in a lean turn. Every arm also sends all
three switches explicitly, so the settings file does not matter:

| Arm | evidence_ledger | task_ledger | debug_experiment_gate |
|---|---|---|---|
| ledger_off (control) | off | off | off |
| evidence_ledger | on | off | off |
| task_ledger | off | on | off |
| debug_gate | off | off | note |

`--control` makes the report compare each arm with the control only: 3 pairs instead of 6, so the Holm correction
is lighter. `--heldout-share 1` means nothing is tuned: every task is held out and there is no dev command. The
report also prints the number of graded units in which each arm's switch acted, and the seed noise of each arm (see
section 3).

Running the blocks: `harness_compare.py run` (scripts/bench/harness_compare_run.py). It needs a plan made with `--engine` (a staging copy; the owner's ports
are refused) and `--results-dir` (outside the live data folder). It also needs a frozen plan, except for
`--dry-run`. How it runs:

- one task per bench process, in the plan's order;
- it can resume: a unit that already has a graded row never runs again;
- before each task it waits while the owner's CarlEgid has a chat turn in progress (read-only
  `GET /api/chat-active/all`, as scripts/training/lora_backend_bench.py does);
- a chat that starts during a task stops that bench process, then stops the turn on the staging engine
  (`POST /api/chat-active/all/stop` on the plan's engine only). The task runs again later;
- a task that leaves no graded row is tried once more (`--retries 1`), then given up. The report counts it apart;
- exit codes: 0 done, 2 the bench refused (busy GPU, no engine), 3 a live chat lasted longer than `--max-wait-s`,
  4 time cap (`--max-minutes`). After 3 or 4, the same command resumes.

## 3. Suite size and margin: `harness_compare.py power` (scripts/bench/harness_compare_power.py)

The power model is exact, with no simulation (scripts/bench/paired_stats.py):

- Each task has a true outcome in each arm. The compared arm gains `delta` tasks and may swap `harm` of them.
- Each seed shows the true outcome, flipped with probability `flip`.
- As in the report, a task counts as passed when most of its seeds pass. A tie is no evidence.
- The test is the exact McNemar test at the task level, at Holm's strictest step, so the numbers are a floor: the
  report also needs the bootstrap interval to exclude 0.
- The interval half-width uses the normal approximation of the paired bootstrap at the decision confidence
  (1 - 0.05 / comparisons). "Margin ruled out" is the margin that the interval stays inside with probability 0.8
  when the arms are truly equal.

A unit test checks the model against 1,500 simulated runs of the report's own McNemar test (within 0.04).

`python scripts/bench/harness_compare.py power --tasks 8,16,32,40,64 --seeds 1,2,3 --comparisons 3 --base 0.5
--flip 0.1` (alpha 0.05, power 0.8):

| Tasks | Seeds | Units per arm | Fewest one-way discordant tasks | Smallest detectable gain | Margin ruled out |
|---|---|---|---|---|---|
| 8 | 2 | 16 | 7 | none (not even +50 points) | ±39.0 points |
| 8 | 3 | 24 | 7 | none | ±31.8 |
| 16 | 3 | 48 | 7 | none | ±22.5 |
| 32 | 2 | 64 | 7 | 44 points | ±19.5 |
| 32 | 3 | 96 | 7 | 35 points | ±15.9 |
| 40 | 3 | 120 | 7 | 30 points | ±14.2 |
| 64 | 3 | 192 | 7 | 21 points | ±11.2 |

Sensitivity of the margin to seed noise, at 32 tasks x 3 seeds with 3 comparisons: flip 0.05 gives ±11.6, flip
0.10 gives ±15.9, flip 0.20 gives ±21.2 points. With one comparison and flip 0.10 it is ±14.0 points.

What this means:

- **The micro suite cannot decide.** With 8 tasks and 3 comparisons, a significant result needs at least 7 of the 8
  tasks to be discordant in the same direction. No realistic effect reaches power 0.8. The 4-arm micro run (8 tasks
  x 2 seeds) can only rule out differences of about ±39 points. So it is a **screen**: does each switch act at all,
  what does it cost, is there a large loss. It also measures the seed noise, which feeds `power --flip`.
- **Chosen size and margin** (eval/plans/i220.yaml): stage 1 is the micro screen, 8 x 2 per arm (16 units). Stage 2
  is bench/suite_v2, 32 tasks x 3 seeds (96 units per arm), with the control and only the switches that pass the
  screen. Its non-inferiority margin is **16 points**: at flip 0.10, 32 x 3 rules out ±15.9 points with Holm over up
  to 3 comparisons. A gain is detectable from about 35 points. In practice a switch can be shown not to be worse, and
  it goes ON only when it is also better on pass rate or on false "done" claims. Before stage 2 runs, its plan reruns
  `power` with the noise that stage 1 measured. At flip 0.20 the same size only rules out ±21 points.
- Stage 2 is large. The v2 time budgets add up to 695 minutes per pass of 32 tasks. A pass of the micro suite takes
  about 56 % of its budget (180 minutes estimated for 320 minutes of budget). At the same ratio, one surviving switch
  plus the control at 32 x 3 is about 6 passes, roughly 39 hours. That is why the screen comes first and stage 2 runs
  only for the switches that survive it.

## 4. The plan and the long run (not run here)

eval/plans/i220.yaml records the hypothesis, the conditions, the stage 1 sample (n 16, with its rationale), the
thresholds (screen rules, cost ceilings, the stage 2 size and the 16-point margin) and the frozen arms, order,
environment and decision rule. Its row is in eval/REPRODUCE.md.

**Dry run** (2026-12-01, worktree, no GPU, no engine), with plan i220 in the scratchpad (`--engine
http://127.0.0.1:8783 --results-dir <scratch>/bench`):

- `run --dry-run` listed 64 of 64 units in 8 blocks (task_ledger, ledger_off, evidence_ledger, debug_gate for seed 1,
  then ledger_off, evidence_ledger, debug_gate, task_ledger for seed 2). Each block's real `run_coding_bench.py`
  command with `--list` printed the 8 micro tasks (budget 300 s each) and exited 0, in 6.6 s in total.
- `freeze` recorded the manifest: model qwen3.5:9b, its digest, Ollama 0.40.15, the hardware id, git commit.
- `run --max-minutes 0` on the frozen plan stopped cleanly before the first task, with exit 4.

**The long run** (it needs the staging tool scripts/dev/staging.py, which is on the staging branch and not yet on
carlegid-main; GPU and staging locks; about 180 minutes, at most 320 by the budgets; it can resume):

```
export P=~/miniforge3/envs/chatbot_llm/bin/python L=<scratchpad>; export S=$L/staging_i220
flock "$L/staging.lock" flock "$L/gpu.lock" bash -c '
  set -e; mkdir -p "$S/empty_data"
  $P scripts/dev/staging.py start --name i220 --root "$S" --source-data "$S/empty_data" --no-interface
  trap "$P scripts/dev/staging.py stop --name i220 --root $S" EXIT
  eval "$($P scripts/dev/staging.py env --name i220 --root "$S")"
  H="$P scripts/bench/harness_compare.py --dir $S/compare"
  test -f "$S/compare/i220/plan.json" || $H plan --name i220 --suite micro \
      --arms ledger_off,evidence_ledger,task_ledger,debug_gate --control ledger_off --seeds 2 --heldout-share 1 \
      --model qwen3.5:9b --engine http://127.0.0.1:8783 --results-dir "$S/bench"
  $H freeze --name i220 > /dev/null
  $H run --name i220 --max-minutes 200
  $H report --name i220 --out "$S/i220_report.md" --json "$S/i220_report.json"'
```

After it: apply the screen in eval/plans/i220.yaml to the report. The report shows per-arm activity, the cost
ratios, the discordant tasks and the seed noise. Write the stage 2 plan (a new id) with `power --flip <measured>`.
No switch is turned on from stage 1.

## Not done

- The stage 1 run itself (the long run above). No real turn has run yet with a model and the switches set by
  request. The scripted-turn test shows that the request reaches the loop and that the ledger is built. A real turn
  is the first block of the long run.
- Stage 2: its plan is written after stage 1, from the noise that stage 1 measures.

## Tests

- tests/tooling/test_harness_compare.py: power checked by hand and against a simulation, the monotonic sizes, the
  `power` command line, the switch arms and control-only pairs, the bench flags and `switch_activity`, and `run`
  (every unit once, resume, time cap, yielding to a live chat and stopping the staging turn, retries and the bench
  refusing, dry run, the staging-engine and frozen-plan checks), plus the seed-noise estimate.
- tests/unit/agents/chat/test_turn_switches_turns.py: `turn_setting`, the request fields and the chat body (an
  unknown gate is refused), and a scripted turn showing that the switch applies to its own turn only.
- The task-ledger, debugging-gate and evidence-hook tests check that the turn's value wins over the setting in both
  directions.
