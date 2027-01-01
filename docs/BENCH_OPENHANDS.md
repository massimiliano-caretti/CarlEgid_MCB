# Comparing CarlEgid with OpenHands on the same tasks

The coding benchmark (`scripts/bench/run_coding_bench.py`) grades any tool's answers with the same hidden checks it
uses for CarlEgid (`--compare-tool`). This is the recipe for OpenHands with the same model, so the comparison
holds at equal conditions.

## 1. Same model, same hardware

OpenHands is now *Agent Canvas* (`OpenHands/OpenHands`, v1.46.0, 2026-11-25; the old CLI is unmaintained) plus the
Software Agent SDK (`openhands-sdk` 1.64.1). Pin the version you compare against and write it in the result label.
Run it against the local Ollama with the model CarlEgid uses (`qwen3.5:9b` on the 8 GB reference machine), on this
computer:

```bash
docker run -it --rm -p 8000:8000 -v /var/run/docker.sock:/var/run/docker.sock \
  -v ~/.openhands:/.openhands --add-host host.docker.internal:host-gateway \
  ghcr.io/openhands/agent-canvas:1.46.0          # UI on http://localhost:8000/canvas
```

In its LLM settings: model `openai/qwen3.5:9b`, base URL `http://host.docker.internal:11434/v1`, any API key. Serve
Ollama with the same context length CarlEgid uses (`OLLAMA_CONTEXT_LENGTH`, at least the 22k OpenHands requires).
Leave the critic (Settings > Verification) off: it calls a hosted model, which breaks the equal-conditions round. Use it
only in the separate "best documented configuration" round. A headless run of every task can use the SDK
(`pip install openhands-sdk==1.64.1`), with one conversation per task working on the copied folder.

Keep the GPU free of other work (the benchmark refuses a busy GPU) and use the same effort-equivalent settings:
one attempt per task, no retries, the same time budget per task as `bench/suite_v2/<task>/task.yaml`.

## 2. The tasks

Every v2 task is a folder with the prompt and its fixture files:

```bash
python scripts/bench/run_coding_bench.py --suite v2 --list          # the tasks and their categories
```

For each task, give OpenHands the working copy (`bench/suite_v2/<id>/project`, copied to a scratch folder) and the
prompt of `task.yaml`; let it finish within the task's time budget.

## 3. Collecting the answers

Save what OpenHands left as one folder per task, either the whole working copy or a patch:

```
~/openhands-runs/
  <task id>/            the working copy as OpenHands left it, or
  <task id>.diff        a git diff of its changes
```

(`ext.find_answer` accepts both forms; a JSON/JSONL predictions file with `{"instance_id", "model_patch"}` works for
SWE-bench style suites.)

## 4. Grading at equal conditions

```bash
python scripts/bench/run_coding_bench.py --suite v2 --compare-tool ~/openhands-runs --tool-name openhands --label openhands-1
python scripts/bench/run_coding_bench.py --suite v2 --model qwen3-coder:30b --label carlegid-1 --html data/bench/carlegid-1.html
python scripts/bench/run_coding_bench.py --suite v2 --compare-only --baseline openhands-1 --label carlegid-1
```

The same hidden checks, constraints (protected files, scope), regression detection and the summary per category
and per language apply to both. The CarlEgid rows also carry the quality extras (shell commands, secrets in the
diff, patch validity, rollback check, peak RAM / VRAM) that `--compare-tool` cannot measure for another tool.

## 5. The lean arm (G2.1)

`eval/plans/ca0-lean3.yaml` runs three arms on ca0-trials4's 4 tasks at 240 s each: `carlegid_lean` (the lean
coding mode on for every turn: terminal, editor, finish over CarlEgid's guarded tools), `carlegid` (the full harness,
the mode named off) and `openhands`. The arms are the plan's conditions; the primary interval is lean - full, the
other pairs are described beside it.

Its length, printed without starting anything:

```bash
python scripts/bench/coding_vs_openhands.py --plan ca0-lean3 --dry-run
```

```text
plan ca0-lean3: 4 tasks, 3 arms (carlegid_lean, carlegid, openhands), cap 240 s per task and arm, ...
longest run: 1.2 h (74 min) = 240 s to start + every task on every arm to its cap (0.8 h (48 min)) + the stop grace
of each (CarlEgid's stream 120 s, OpenHands' pause 90 s); tasks that end before the cap ... make it shorter
```

So at most 74 minutes (48 minutes of caps, 4 to start, the rest only if every task of every arm runs to its cap and
is then stopped), well inside the 5-hour rule; tasks that finish early make it shorter. The whole run is this single
command, from a clean clone of the commit to measure (the OpenHands image already pulled, the GPU free), with the
shared locks when they are set:

```bash
python scripts/bench/coding_vs_openhands.py --plan ca0-lean3 --run lean3-1 \
  --root ~/CarlEgid_staging/ca0-lean3 --key-file <(python -c "import secrets; print(secrets.token_hex(24))") \
  --gpu-lock "$CARLEGID_GPU_LOCK" --staging-lock "$CARLEGID_STAGING_LOCK"
```

The session key is a fresh random one (read once, given to the container only); an empty lock is skipped. The result
is `eval/results/ca0-lean3/lean3-1.json` and the working folder's `state.json` and `campaign.log`. One arm alone:

```bash
python scripts/bench/run_coding_bench.py --suite v2 --model qwen3.5:9b --coding-lean-mode on --label lean-1
```

Written before any run and NOT launched: it needs the GPU and the owner's word. The trials' runner has a reduced
version (trial `lean-mode`, "if time remains": the lean arm alone, paired with the full arm of trial pc8-openhands);
it decides `agent.coding_lean_mode` (off until then).

## 6. Fairness of the automated comparison

`scripts/bench/coding_vs_openhands.py` runs both arms with the plan's frozen facts (`eval/plans/ca0-*.yaml`). What
keeps the two arms at equal conditions:

- **The same cap, graded at the cap.** At the budget the working copy is copied (`scripts/bench/cap_snapshot.py`),
  then CarlEgid's turn is stopped and OpenHands' conversation paused. Either may still write for a while (a tool call
  that was running, up to 90 s until OpenHands' pause lands): those writes are put back before grading and listed in
  the row (`writes_after_cap`). CarlEgid's bench does it with `--grade-at-cap`; the comparison always passes it.
- **The same starting context.** With `frozen.num_ctx` (one of 8192, 16384, 32768, 65536) the staging engine gets it
  as its context choice for the model and the proxy (`ollama_openai_proxy.py --num-ctx`) starts from it; each grows
  it only when a prompt does not fit. Every call's `num_ctx` is recorded for both, and the summary's `fairness` says
  what was set. `--fixed-ctx` pins the proxy to exactly `--num-ctx` for a run that wants no growth at all.
- **The same time accounting.** Per model call, Ollama's own prompt-reading and decoding counts and seconds (load
  and total too): CarlEgid's from its turn traces (row `timing.per_call`), OpenHands' from the proxy's log. They are
  summed per task (`call_times`) and per arm (`descriptive.<arm>.model_calls`).
- **The trajectory kept.** The proxy's `--bodies FILE` keeps, per call, the messages new since the task's previous
  call (all of them when the list shrank, as after a condensation), the tools once per task and the answer; long texts
  are cut in the middle (`--body-max-kb`, 256 a record) and the file stops at `--bodies-max-mb` (512).
- **The tasks both can run.** `ca0-fair23` keeps the 23 v2 tasks whose toolchains exist both here and inside the
  OpenHands container (no cmake, cargo or java there), 600 s each. `ca0-wide12` runs its first 12 at 300 s each (2.8 h
  at the very most), the step after the lean3-3 rematch.
- **CarlEgid's measures kept.** A bench turn runs in a temporary chat by default, and a temporary chat writes nothing
  outside its folder: no trace, no machine calibration (ca0-lean3 recorded "calls 0" for CarlEgid's 4 resolved tasks
  for this reason). Since BENCH-HONEST (2026-12-19) the comparison runs CarlEgid's turns in ordinary chats of the
  staging copy (`run_coding_bench.py --keep-measures`, memory still frozen) unless a plan says
  `frozen.keep_measures: false`, and a CarlEgid row with no trace saved counts as "not measured" in
  `model_calls.not_measured`, never as zero calls. Every turn also saves the
  breakdown of its last request in `context.json` (`GET /api/conversations/<id>/context`: system prompt, tools,
  memories, documents, turn context, conversation) and its sums in the row (`context_parts`), so you can see where
  the prompt's tokens go.

- **Three arms, the same instruments (BENCH-HONEST).** `ca0-new3arm` adds the minimal loop on the same model
  (`scripts/bench/minimal_loop.py`, `run_coding_bench.py --minimal`: its own record of every call) on the 19 tasks of
  ca0-fair23 that were not used to tune the lean mode, 300 s each. The same claim extractor
  (engine/agents/review/claims.py) reads every arm's final message, so false done is counted for all three
  (`descriptive.<arm>.false_done_text`, the unknown ones apart), and `claims` gives the 2 x 2 of CarlEgid's claim
  checker against the hidden tests and the checker's recall on the labelled false claims of bench/claims_fp
  (scripts/bench/bench_claims.py).

- **The same daytime pause on every arm.** The live CarlEgid (8780) and other programs share the bench's Ollama and
  GPU, so a task that waits for the GPU would measure the owner's chat, not the agent. Before every task of every arm
  the bench waits while the live CarlEgid has a chat running (`GET /api/chat-active/all`; an engine that does not
  answer is stopped, so no chat) or another program has a request in Ollama (the process probe of
  `engine/llm/residency/ollama_clients.py`; the arm's own processes are left out), then for `QUIET_S` (60 s) with
  nothing. That wait is logged and never part of the task's budget. While the task runs the same two signals are read
  every 5 s (one GET, one read of the process table: no model call). A task they overlap is *disturbed*: CarlEgid's
  staging turn is stopped, OpenHands' conversation paused; the attempt stays in the raw rows (`results.jsonl`,
  `openhands_attempts.jsonl`) and the task runs again once after the quiet wait. Disturbed again, it is recorded
  *not measured* (`not_measured: "disturbed"`): never a failure, never a pass. The totals read resolved / measured
  with the count not measured beside them (`totals`, `descriptive.<arm>.not_measured`; `per_task` says `null`). The
  rule is in `scripts/bench/live_chat_guard.py` (`bench_guard(..., ollama=..., quiet_s=QUIET_S)`), shared by both
  arms. A stopped run continues with `--run RUN --root DIR --resume` (same plan, same clean commit, not yet
  recorded): the tasks already measured are not run again, and the OpenHands trial resumes its run by itself.

`python scripts/bench/coding_vs_openhands.py --plan PLAN --dry-run` prints the blocks, the cap, the context and the
longest the run can take, and starts nothing.

### Reusing an arm, and several CarlEgid arms in one night

GPU nights are the bottleneck (5 h a run), and an ablation of the rematch re-ran an OpenHands arm identical to the
rematch's. Two options make those nights cheaper without hiding anything:

- **Several CarlEgid arms.** `frozen.carlegid_arms` gives each condition `carlegid_<name>` its own settings on top of
  `frozen.carlegid_sets`; before an arm's block the staging copy is started again with that arm's settings (a fresh
  copy, 60 s counted in the length). `stopping.blocks` (optional) alternates the arms per block where the plan has no
  look, so a plan with one look never stops early.
- **Reused arms** (`scripts/bench/coding_vs_openhands_reuse.py`). Every run records, per arm, its identity: the suite,
  the task ids in order and each task folder's digest, each task's cap, the starting context, the model and its
  digest, grading at the cap, a digest of the grading files and of the arm's driver files; for OpenHands the image id
  and tag, the tool name, the pause wait, the container's settings and the frozen setup; for CarlEgid the commit
  (clean), every staging setting, the harness profile, the lean switch, the extra models and a digest of the live
  local settings; and, at the start, Ollama's version and the machine's fingerprint. A plan's `reuse_arms`
  (`{arm: source plan}`) or `--reuse ARM=RECORD` (the private record `data/results/<plan>/<run>.json` of the run that
  measured it) takes that arm's per-task rows from the record instead of running it, ONLY when every field matches:
  any difference refuses the run and names each differing field (a run with fewer tasks, `--max-tasks`, reuses the
  first rows of the same order). A CarlEgid arm is never reused across different settings or commits; a record from
  before this existed, or one whose arm was itself reused, is refused. The reused arm is recorded with its source
  (plan, run, date, commit, the record's digest) and the statement "not paired in time" (`reused_arms`,
  `_run.paired_in_time` lists the arms that ran); McNemar and the other paired numbers still pair it by task. The
  private record keeps each row's final message, so the reused arm's claims are read again with the same extractor.
  `--live ARM` runs an arm the plan reuses; the dry run leaves reused arms out of the length, checks a given record
  (Ollama's version and the machine are checked at the start) and, when the run does not fit, prints how many tasks do.

`eval/plans/ca0-ablations.yaml` uses both: agent.candidate_fixes and agent.decode_diet as two CarlEgid arms of one
night (4.5 h at the very most), against the rematch's CarlEgid and OpenHands arms reused from its recorded run, from a
clean clone of the same commit. All four arms live would take 8.8 h at the most and with only OpenHands reused 6.8 h
(13 tasks fit), so the rematch's CarlEgid arm is reused too. The second opinion stays its own plan (ca0-second): it
adds a second model and its RAM.

### Several settings in one run: a fold-over design

`eval/plans/ca0-four.yaml` measures four OFF settings (agent.decode_diet, agent.agentless_require_proof,
agent.think_budget_carry, agent.cut_call_note) in one run of at most 4 hours instead of four nights. CarlEgid only.

- **The design** (`design` in the plan, `scripts/bench/coding_vs_openhands_design.py`). Each block names its own tasks
  and its own two arms, one the complement of the other (every setting the other way round). Each task runs on both, so
  its difference holds no level of the task and no interaction of two settings; the settings' signs are orthogonal over
  the blocks, so each main effect is clear of the others. It is not clear of the interaction of the other three settings
  together. Inside a block half of the tasks run each arm first (three steps): balancing the order between
  blocks cannot work for four settings on four blocks. The harness checks all this before it starts.
- **The analysis** (`coding_vs_openhands_effects.py`). Per setting, the effect (on - off) on resolved, generated tokens,
  seconds and false done, with the exact interval of the sign-flip test (`stats.sign_flip_mean`: nothing assumed normal),
  at 0.9875 for four settings. A task without both of its runs is *not measured* and left out, never a zero; a block with
  none measured leaves every effect not estimable.
- **The verdict**, by the plan's rule: *candidate*, *harm*, *not shown* or *not measured*. A candidate goes to a held-out
  run of its own; nothing is switched on, and nothing on tuning tasks is a win.
- **What it cannot show.** 16 pairs find a resolved gain only at 8 tasks won and none lost, and with 80 % power only
  about 2,100 generated tokens or 75 s less per task (from the spread of five dev nights). The decode diet's replay
  promises 18.8 s at most: found in about 1 run of 20. *Not shown* does not mean useless.
- **The limit.** `stopping.max_minutes: 240` replaces the owner's 5 h for this plan: a longer plan is refused, and a
  running step that could end after it is not started (its tasks: not measured), waits and repeated tasks included. A
  wait inside a step already started can still pass it.
- **Whole or resumed.** `--resume` works as always (the minutes used before the stop count); `--max-tasks`, `--smoke`,
  `--reuse` and `--live` are refused, since a part of the design no longer separates the settings.

Every comparison's staging copy also sets `ollama.keep_alive: 10m` since 2026-12-25 (`STAGING_SETS`): with staging's 2m
the embedding model was unloaded during each 5-minute task and the next one lost 10-20 s before its first step (real use
has 30m). It is part of a CarlEgid arm's identity, so an arm recorded with 2m is never reused.

### Replaying recorded steps

Sixteen whole tasks cannot show an effect of a few seconds per task. `scripts/bench/coding_step_replay.py` measures a
setting on the recorded steps where it acts instead (`eval/plans/ca0-step-replay.yaml`, at most 144 minutes of GPU).

- **The steps** come from the turn traces of the dev nights, read only. A request is rebuilt from the trace and used only
  when its recorded hash proves it. A held-out run is refused. The plan keeps the digest of the chosen steps, and a run
  whose choice differs does not start.
- **The two arms.** Off is the recorded request. On is the same request with the texts the engine itself would add
  (`decode_diet`, `think_carry`: imported, never copied). Several draws per arm, in balanced order.
- **No tool call is run.** An edit is applied to a copy of the file in memory, rebuilt from the task's repository and the
  turn's recorded writes. An edit that does not apply also costs the tokens of writing it again.
- **The analysis.** Steps of one task are not independent, so each task gives one number and the exact sign-flip interval
  is taken over the tasks. `--power` simulates on the recorded steps what the plan can find. A task without both arms is
  not measured, never zero.
- **The verdict**: proved, harm, not shown or not measured, by thresholds fixed in the plan. "Proved" is about the step:
  it does not say that a task is solved more often.
- **A setting with too few steps is not run**, and the plan says so (`replay.not_run`).

`--dry-run` prints the usable steps, the choice and the time, and starts nothing. A stopped run goes on with `--resume`.
The time limit is hard: a call still open at the end is closed and its step is not measured. Waiting for the owner's
chats uses no GPU and is not counted.

After the replay, `scripts/bench/coding_step_safety.py --from-run RUN` writes `eval/plans/ca0-step-safety.yaml`: the
settings that proved themselves on together, against all four off, on six whole tasks (90 minutes at the very most).
Commit it before its run. It can show gross harm only, never a win.

`scripts/bench/coding_step_losses.py FOLDER...` reads the same traces and asks no model: the seconds lost in calls cut at
the output limit, and what stopping silent calls earlier would have saved and broken.

### Choosing the engine and the model for coding

`eval/plans/ca0-mtp35b.yaml` asks two questions in one run of at most 4 hours (`scripts/bench/coding_engine_ab.py`): do the
9B's weights end coding tasks sooner on CarlEgid's own llama-server with their multi-token-prediction (MTP) head than on
Ollama, and does the installed 35B solve more in the same time although it is slower?

- **An arm** is an engine, a model file and a draft (`engines` in the plan). llama-server is always started by CarlEgid's own
  backend, in both stages. The files are checked by size and by their first and last MiB before the start.
- **Stage 1, the first look** (at most 40 minutes, hard). Recorded real steps, rebuilt as for the step replay, asked to every
  arm in one order and then in the reversed one. No tool call is run. Per arm: tokens/s written, seconds to the first token,
  cold prompt reading, answers whose tool calls are well formed and whose edits apply, drafts kept, VRAM. An arm below the
  plan's bar goes no further; with none left the run ends there.
- **Stage 2.** Whole development tasks, each twice per arm, the arms' order alternating per block and per repeat. The model is
  loaded before the first task's clock starts. With two arms left, four tasks fit at the very longest and two more run only
  while the limit allows.
- **A quiet machine** (`coding_engine_machine.py`). Besides the chats and the other programs in Ollama, a measure is void when
  other programs kept more than 4 CPU cores busy or one of them was on the GPU. It is taken again once, then *not measured*,
  never a failure. The load average is not used: it counts the bench's own work. A machine that stays busy for 15 minutes
  stops the run, and `--resume` takes only what is missing.
- **The verdicts**: candidate, harm, not shown or not measured, by thresholds fixed in the plan. All tasks are tuning tasks, so
  a candidate goes to a held-out run of its own and nothing is switched on.

## 7. The release gate

`scripts/release/release_gate.sh <label> [baseline] [min-pass-rate]` runs the whole suite three times (variance), compares
it with the previous label and requires the overall pass rate: the three gates of a release in one command.

## 8. The SWE-bench Verified subset (PC-1.5)

The 20 Django instances of `data/bench/swebench/pc15-django20.jsonl` (data and repository mirrors fetched once,
2026-12-19, 1.3 GB) are graded by `scripts/bench/bench_external.py` with the repository's own runner in the task
sandbox, network off. The working copy is put first on the import path (never installed). The interpreters live in
the conda folder the sandbox can read, one per Django version group (SWE-bench's own choice of Python):

| Django | env | Python | extra packages |
|---|---|---|---|
| 2.2-3.2 | `carlegid_swe_py36` | 3.6 | asgiref 3.3.4, contextvars, sqlparse, pytz, docutils, Pillow, jinja2, PyYAML, numpy, argon2-cffi, bcrypt, tblib (versions that still support 3.6) |
| 4.0 | `carlegid_swe_py38` | 3.8 | the same, current versions |
| 4.1-4.2 | `carlegid_swe_py39` | 3.9 | the same |
| 5.0 | `carlegid_swe_py311` | 3.11 | the same |

Checked with the reference (gold) patches, no model: 19 of 20 instances pass every FAIL_TO_PASS and PASS_TO_PASS
test. `django__django-10097` does not: its test patch only adds data files, so the whole suite runs (about 280 s)
and 7 `auth_tests.test_templates` tests fail in that order while they pass alone. It is left out of the scored
subset (counted apart), so a model's result is measured on the 19 whose grading is known to be right.

## 9. The frozen held-out set (CODE-UNSEEN)

Every v2 task has been seen while CarlEgid's coding harness was tuned, so a v2 result is a development result, not a
test. The honest scoreboard is a separate set: `bench/heldout/code_unseen16`, 16 tasks in the v2 format (12 Python,
4 JavaScript; 5 easy, 7 medium, 4 hard for a 9B model in 300 s; bug fixes, features, a refactor that keeps
behaviour, a performance fix, a test-writing task, a red-CI task, CLI and configuration work, a monorepo, two
requests in Italian), written and frozen on 2026-12-22 before any agent ran on them. Its plan is
`eval/plans/code-unseen16.yaml` (CarlEgid vs OpenHands, qwen3.5:9b, 300 s, the telemetry of ca0-new3arm; 3.7 h at the
very most), NOT RUN until the owner says so:

```bash
python scripts/bench/coding_vs_openhands.py --plan code-unseen16 --dry-run
```

The rules, checked by `tests/tooling/test_code_unseen.py`:

- **Never opened while tuning.** No prompt, rule, skill, workflow example, harness change, training example or
  step-by-step study comes from this folder; only the bench's suite table (`--suite unseen`), the comparison harness,
  the evaluation package and the training-data exclusion (`scripts/training/trajectory_filters.py`: a run on these
  tasks never becomes a training example) name it. The suite is never part of `--suite all`.
- **Reported apart.** Its result is its own line, never pooled with v2.
- **Frozen.** The SHA256 of every task folder is pinned in the plan (`frozen.task_sha256`); the test fails when a
  task changes. A broken task is retired and replaced with a new id, never edited.
- **No leakage.** No task reuses a name, a file's content or a prompt (no 8 words in a row in common) of the v1, v2,
  micro, pairs, harness A/B or reasoning sets, and no other plan names its tasks. Every task was checked offline: the
  starting code fails the hidden check (its regression group passing), the reference solution passes it.
- **Once read, used up.** When a run's failures have been studied, the set counts as seen; the next round needs a new
  frozen set.

A second frozen held-out set, on test writing only: `bench/heldout/code_unseen_tw8`, 8 tasks (5 Python with pytest,
3 JavaScript with node:test in ESM and CommonJS) that ask for tests of existing code and are graded by 8-12 hidden
mutants each (the written tests pass on the original code and kill at least 0.8 of them), written and frozen on
2026-12-22 under the same rules (`tests/tooling/test_code_unseen_tw8.py`: every reference suite passes on the original
code and kills every mutant). Its plan is `eval/plans/code-unseen-tw8.yaml` (1.9 h at the very most), NOT RUN until the
owner says so:

```bash
python scripts/bench/coding_vs_openhands.py --plan code-unseen-tw8 --dry-run
```
