# The trials, in one command

Every trial left (the owner's list of 2026-12-10, plus every switch still waiting for a measure, 2026-12-11), in a
fixed order, within a hard 5 hours of trial time. You launch it; nothing starts it by itself.

```bash
# first: what will run, how long, the switches each trial judges, what is skipped and why, what is missing
~/miniforge3/envs/chatbot_llm/bin/python scripts/trials/run_all.py --dry-run --base-model <Qwen3-1.7B folder>

# optional, any time before: the preparation alone (the screens' sample files, the Qwen3-1.7B folder written as a
# GGUF, agent A's container images, the models checked; a missing model is never pulled). The run does it too,
# before its 5 hours start, but only the steps its trials read (below).
~/miniforge3/envs/chatbot_llm/bin/python scripts/trials/run_all.py --prepare --base-model <Qwen3-1.7B folder>

# the run (from the main checkout, when you do not need the GPU for a while; pause it at any time: below)
~/miniforge3/envs/chatbot_llm/bin/python scripts/trials/run_all.py --base-model <Qwen3-1.7B folder>

# after a stop: the same command with --resume skips the trials already passed or failed
~/miniforge3/envs/chatbot_llm/bin/python scripts/trials/run_all.py --base-model <Qwen3-1.7B folder> --resume
```

Other options: `--training-python` (default `~/miniforge3/bin/python`), `--model` (default `qwen3.5:9b`, the coding
trials and the judge), `--editor-model` (default `qwen3.5:4b`: PC-2.4 live and the chat, media and engine screens),
`--samples` (the screens' sample folder), `--gpu-lock` / `--staging-lock` (or `CARLEGID_GPU_LOCK` /
`CARLEGID_STAGING_LOCK`: taken GPU first), `--rerun TRIAL` with `--resume`, `--only TRIAL`, `--date`. The three
optional trials (`gpu-artifact-proactive`, already measured and adopted; `gpu-artifact-proactive-more`;
`gpu-artifact-answer-first`) are outside the 5 hours: each runs only with `--only`, and the dry run lists them.

## Prepared, waiting for the owner's go (2026-12-19, PERF-1c and RSN-M2 2026-12-22)

Six more trials run only when named (`scripts/trials/plan_waiting.py`); they pause themselves before each
repetition, case, request or turn (your pause, or your chat on CarlEgid), and all but `exl3-vs-gguf` keep a
checkpoint, so `pause`, `pause --free-gpu`, `resume` and `--resume` below work for them too (`exl3-vs-gguf`, ~30 min,
runs again from its start). Use a new `--date`. None of these reads the 5-hour plan's preparation, so a run of only
these prepares nothing (no samples, no GGUF, no image pulled; see "Preparation and wall time" below).

```bash
# RT-10: llama-server, vLLM (on the --base-model folder) and Strata, the runtime coordinator off then on (~2 h, cap 2.5 h)
~/miniforge3/envs/chatbot_llm/bin/python scripts/trials/run_all.py --only rt10-runtime-campaign \
    --base-model <Qwen3-1.7B folder> --date <date>-rt10
# RSN-10: the small helper (Qwen3.5-0.8B on a CPU-only llama-server, 4 threads, its timeout 6 s in the hinted arm
# only: the global reasoning.assistant_timeout_s stays 3.0) against silence on hard coding turns (~2 h)
~/miniforge3/envs/chatbot_llm/bin/python scripts/trials/run_all.py --only small-helper --date <date>-helper
# RT-11: Qwen3.5-9B EXL3 3.00 bpw on TabbyAPI against the same model's GGUF in Ollama, speed and a 16-question
# quality set, order GGUF EXL3 EXL3 GGUF (~30 min, cap 60 min; refused below 6,500 MB free VRAM)
~/miniforge3/envs/chatbot_llm/bin/python scripts/trials/run_all.py --only exl3-vs-gguf --date <date>-exl3

# ollama.context_shared_card: a model split by a taken card is whole again once it is free (~6 min, card free)
~/miniforge3/envs/chatbot_llm/bin/python scripts/trials/run_all.py --only shared-card --date <date>-card
# The built-in skills on trial, each on its own case with and without, graded blind: the 18 for programming
# (skill-set-coding) and the 23 others (skill-set-other), one evening each (~2.5 h, cap 298 min; a stop keeps what was
# measured, the same command with --resume goes on)
~/miniforge3/envs/chatbot_llm/bin/python scripts/trials/run_all.py --only skill-set-coding --date <date>-skills
# PERF-1c: memory.next_cut_with_request off then on, paired, on --editor-model (default qwen3.5:4b, the live default
# and summary model): 4 scripted long chats x 28 turns per arm, order OFF ON ON OFF (~62 min, cap 75 min)
~/miniforge3/envs/chatbot_llm/bin/python scripts/trials/run_all.py --only perf-1c-next-cut --date <date>-perf1c
# RSN-M2: the method-ranker pilot, ONLY after the owner's second yes (the dry run first): one session of at most
# 4.75 h (cap 290 min) runs the next of its 144 runs and keeps them in data/trials/rsn-m2-pilot/ (the same folder on
# every date); run it again on another night until the report says something other than "incomplete" (3 sessions at
# the worst: 13 h 28 min 30 s in all)
~/miniforge3/envs/chatbot_llm/bin/python scripts/trials/run_all.py --only rsn-m2-pilot --date <date>-rsn-m2
```

**RSN-M2 (`scripts/eval/reasoning_pilot.py`, plan `eval/plans/rsn-m2-pilot.yaml`).** 12 development problems
(`eval/reasoning/pilot/`: batching, search, dependency ordering, state transitions; one contrast case per family, three
where silence is right) x the arms D (RSN-2's hint), N (silence), A (the next admissible method), G (a length-matched
generic cue) x seeds 42, 43, 44, the hard profile, qwen3.5:9b frozen by digest, 240 s per run for every arm, each run
in its own child and isolated engine, killed at 330 s at the latest. The report: rescues / losses / net against N with
95 % intervals over problems, recoverable misses per family, and the stop rules written before any run (a generic cue
or a fixed action that explains the gains stops the line of work); the D, N and A runs become RSN-DATA rows
(`rsn-data/rows.v1.jsonl`). Without a model: `python scripts/eval/reasoning_pilot.py --dry-run` (the plan, the cap and
the exact worst case); tests: `tests/tooling/test_reasoning_pilot.py`, the graders `test_reasoning_pilot_tasks.py`.

**PERF-1c (`trial_next_cut.py`).** The chats (`next_cut_chats.py`) plant six facts in turns 1-2, change one in turn 9,
fill the window with long work notes and ask the facts back seven times from turn 14, graded by fixed patterns (no
judge). The window is CarlEgid's own for the turn's fixed prompt (`ollama.num_ctx` 12,288 the floor, raised by the
planner to fit the system prompt and the tools: 16-32k), with `performance.grow_before_compaction=false` (on, the
history first grows to 64k and 28 turns never reach a summary: 0 calls in both arms on 2026-12-23).
`next_cut_budget.py` computes that threshold with the engine's planner and context builder (no model) and proves the
history leaves the window before turn 14 for any fixed prompt of 1-16k tokens (`trial_next_cut.py --preflight`;
checked before the run), then again on each copy's warm-up with the window and the fixed prompt the copy really sent
(the proxy reads them): a gate that fails stops the run at once, `not_measured`. Each chat runs in both arms on its own staging copy
(`trials-<date>-perf1c-off` / `-on`, port 8783, one at a time), temperature 0 and seed 4242 (a custom profile and the
turn's seed; the summary call keeps its own sampling), thinking off, `freeze_memory`. A loopback counting proxy
(`count_proxy.py`, a port the system picks) sits between the copy and Ollama: summary calls, all model calls, prompt
tokens read and tokens written, per chat and arm; after each turn the trial waits until no model request ran for 3 s.
Results: `<run>/perf-1c-next-cut/report.txt` and `report.json` (every answer of both arms). The rule, written before
any run: with at least 2 chats complete in both arms and a summary call OFF, switching it ON is **recommended** only if
recall ON >= OFF, failed turns ON <= OFF and summary calls ON < OFF (`trial_rule.py`); otherwise keep it OFF; no
summary call OFF is `not_measured` (trial_rule's baseline gate), never "passed". It
writes no verdict line and changes no setting: you decide. Without a model: `python scripts/trials/trial_next_cut.py
--dry-run`; tests (fakes only): `tests/tooling/test_trial_next_cut.py`.

Plans without starting anything: `python scripts/bench/runtime_campaign.py --dry-run --engines llamacpp,vllm,strata
--vllm-model <folder> --fit`, `python scripts/eval/reasoning_exposure.py --dry-run --assistant qwen3.5-0.8b
--assistant-threads 4 --assistant-timeout 6` and `python scripts/bench/exl3_vs_gguf.py --dry-run --check`; the helper
alone on the CPU in a few seconds: `python scripts/eval/small_helper.py --smoke`.

## Pause and resume, whenever you want

The run can be paused at any moment, for as long as you want (hours or days: no limit), without losing a result.
The runner keeps waiting meanwhile: nothing to launch again.

```bash
~/miniforge3/envs/chatbot_llm/bin/python scripts/trials/pause.py pause              # hold: the GPU trial waits
~/miniforge3/envs/chatbot_llm/bin/python scripts/trials/pause.py pause --free-gpu   # stop it and free the card
~/miniforge3/envs/chatbot_llm/bin/python scripts/trials/pause.py resume             # go on
~/miniforge3/envs/chatbot_llm/bin/python scripts/trials/pause.py status             # where the run is
```

- **`pause`**: the GPU trial in progress pauses exactly as for your chat, in its own way (`freeze`, `yield` or
  `self`, below), but with no time limit (the 3-hour limit of a busy GPU does not apply); its memory stays on the
  card. No new trial starts. A CPU trial in progress ends normally (it does not use the GPU); the next one waits.
- **`pause --free-gpu`**: the GPU trial in progress is stopped at once (SIGCONT, SIGTERM, 30 s, SIGKILL, as at a cap)
  and recorded `paused` (never failed, never not_measured: it writes no verdict); every trial already finished stays
  as it is. Then the GPU is freed: the shared staging copy, every process the GPU trials started (their own staging
  copies, llama-server: each carries `CARLEGID_TRIAL_RUN` / `CARLEGID_TRIAL_LANE=gpu` in its environment) and the
  run's models in Ollama (`qwen3.5:9b`, `qwen3.5:4b`, `qwen3-vl:8b`, `bge-m3`; other models are left alone) are
  stopped or unloaded. The command waits for the runner's answer (up to 3 minutes) and prints the GPU memory in use.
  `pause` then `pause --free-gpu` upgrades the pause; `--free-gpu` then `pause` keeps the GPU free.
- **`resume`**: the run goes on within a second. A trial stopped by `--free-gpu` runs again: from its start (its
  thrown-away time is given back to the 5 hours), or, for the four screens trials, from their checkpoint
  (`<trial>.checkpoint.json`: the runs of every staging copy already finished are kept, the copy in progress runs
  again whole; that time stays counted).
- **`status`**: running or paused (since when, which mode, whether the GPU was freed), the trials in progress, done
  and left, the trial time used of the 5 hours and the paused time.
- Paused time counts neither in a trial's cap nor in the 5 hours (the summary shows how much was yours).
- Safe at any moment: between two trials, during the preparation (the run then waits before its first trial), while
  a trial waits for a busy GPU or pauses itself for your chat, twice in a row, and with no runner alive (`pause
  --free-gpu` then frees what is left itself).
- The trials that pause themselves (`self`) see your pause as one of your chats: the runner names its control file in
  `CARLEGID_TRIALS_PAUSE_FILE` for its GPU trials, and `scripts/bench/live_chat_guard.py` and
  `scripts/training/lora_backend_bench.py` report it as a live chat (unset everywhere else: nothing changes there).
- **After a kill or a restart**: the same `run_all.py ... --resume` command keeps every finished trial, runs the
  paused or interrupted one again (its checkpoint kept) and continues the same 5 hours. A pause still in place holds
  it until `resume`.
- Files, in the run folder: `PAUSE.json` (present = paused), `RUN_STATE.json` (the runner's state, read by `status`).
  `pause.py` acts on the latest run of `data/trials/` (the one whose runner is alive), or on `--out DIR`.

Desktop launchers (templates, `scripts/trials/desktop/`): "Prove CarlEgid: pausa (libera la GPU)" (`pause
--free-gpu`), "Prove CarlEgid: riprendi" (`resume`) and "Prove CarlEgid: stato" (`status`), each answering with a
desktop notification (`--notify`, notify-send). To install them, fill in the checkout and the Python:

```bash
for f in scripts/trials/desktop/*.desktop; do
  sed -e "s|@REPO@|$PWD|g" -e "s|@PYTHON@|$HOME/miniforge3/envs/chatbot_llm/bin/python|g" "$f" \
    > "$(xdg-user-dir DESKTOP)/$(basename "$f")"   # or ~/.local/share/applications/ (then allow launching)
done
```

## Preparation and wall time (size a scheduler's cap with this)

Before the first trial the run prepares, outside the 5 hours of trial time, only the steps its trials read
(`trial_preparation.py`; each trial names them in `trial_plan.Trial.prepares`):

| Step | Read by | Time measured here |
|---|---|---|
| `samples` (documents, clips, synthetic voices; once per `--date`) | the four screens trials, GPU benches | ~7 min |
| `yarn_gguf` (the Qwen3-1.7B folder written as a 1.8 GB GGUF; once) | engine screens, llama.cpp self-calibration | ~1 min |
| `cpu_extra` (agent A's container images) | agent A's trials | ~1 min with the images here |

The runner itself (the preconditions, the plan, the locks) takes ~25 s (an `--only inf7-decode --dry-run`, timed
2026-12-23); it is counted as 1 min. Each step prints its real time, and RUN_STATE.json (`preparation`,
`preparation_s`) and SUMMARY.md keep it apart from the trial time. The dry run prints the total as "Wall time to allow
(a scheduler's cap)": the runner + the preparation + every trial to its cap (the "if time remains" block included,
never past the 5-hour hard stop), plus any time paused for your chats. A wrapper that caps the run must allow at least
that, plus a margin:

- `--only inf7-decode`: no preparation, no staging copy, no Ollama model; about 9 min (1 + 0 + the 8 min cap); allow
  10-12 min. On 2026-12-23 an 8-minute wrapper cap killed it in the preparation it did not need (7 min of samples and
  the GGUF); since then it prepares nothing.
- the whole plan: about 310 min (1 + 9 min of preparation + the 300 min hard stop); the samples and the GGUF are
  then reused by a `--resume` on the same `--date`, whose preparation takes seconds.
- a hot card: a trial whose bench waits for a cool GPU before each arm (`Trial.cool_c`: inf7-decode 65 C, pc51 60 C)
  is started only once the card is that cool, and that wait is a pause of the run, not trial time. On 2026-12-23
  (07:10) inf7-decode spent its whole 8-minute cap waiting for an 89 C card; the wrapper's own cap must still allow
  for the cooling (on a loaded laptop it can take tens of minutes).
- the trials waiting for the owner's go: no preparation; their own wall times are in their sections above.

## The plan

GPU lane at most 284 min with every trial to its cap (staging setup included), about 244 min (4.1 h) expected; the
CPU lane beside it (47 min expected, in a window of about 91 min); then the "if time remains" block (6 trials, about
55 min expected, 74 at most: with it about 299 min, just under 5 h); the 5-hour hard stop kept (`trial_plan.py` and agent A's
`plan_cpu_extra.py`, checked by tests). Nothing is left for later: `--dry-run` prints "Pending, later: none".

| # | Trial | Cap | How (reduced = shortened on purpose) | Switches |
|---|---|---|---|---|
| 1 | L2.2 latency | 8 | `trial_latency.py`: whole-request bench, light lane off vs auto, 3 runs a cell | 1 |
| 2 | engine screens | 14 | `trial_screens.py --group engine` (llama-server kept in two copies; YaRN) | 9 |
| 3 | PC-5.1 own techniques | 11 | `bench_pc51.py --rounds 1 --steps 20` | 4 |
| 4 | INF-7 + INF-8 decode | 8 | `inf7_decode_bench.py --rounds 1` (no preparation; alone: ~9 min wall) | 2 |
| 5 | GPU benches | 19 | `trial_gpu_benches.py`: NF4 keep, compile, Parakeet, speculation, frame labels | 5 |
| 6 | PC-2.4 editor clients | 4 | `trial_editor.py` (fake engine) | - |
| 7 | PC-2.4 editor live | 10 | `editor_first_token_live.py --reps 2` | 1 |
| 8 | PC-5.4 + PC-5.3 | 11 | `trial_guided.py --rows 120 --gate-prompts 8` (the CPU lane starts here) | - |
| 9 | PC-7.5 team vs single | 11 | `trial_team.py`: 1 task, single vs team, + the resume probe, budget x 0.25 | - |
| 10 | PC-7 + PC-8 A | 13 | `trial_project.py --slot-scale 0.53` | - |
| 11 | PC-3.2 batch | 7 | `trial_batch.py` | - |
| 12 | PC-3.4 SDK scenario 9 | 3 | `smoke_live.py --scenario 9` | - |
| 13 | PC-2.3 GitHub Action | 5 | `trial_action.py` | - |
| 14 | artifact list (agent A) | 15 | `trial_artifact_list.py` on the shared copy (`interface.artifact_list_guess=true` added to it) | 1 |
| 15 | judge validation | 5 | `trial_judges.py`: the screens' judge on 20 labelled answers; present-world judge | 1 |
| 16 | chat screens | 23 | `trial_screens.py --group chat` (7 staging copies) | 54 |
| 17 | media screens | 10 | `trial_screens.py --group media` (the camera route kept) | 14 |
| 18 | training switches | 13 | `trial_training_switches.py`: packing, GRPO rollout (after the CPU lane) | 2 |
| 19 | coding screens | 23 | `trial_screens.py --group code` (micro suite, 150 s a task) | 44 |
| 20 | PC-8 C proof, live | 15 | `trial_proof_live.py` (its own copy with the PC-8 C switches) | 1 |
| 21 | PC-1.3 OpenHands | 36 | `trial_openhands.py --plan ca0-trials4`: ca0-1h's 4 tasks at 240 s | - |
| 22 | image / video LoRA (agent A) | 15 | `trial_media_lora.py` (quiet: last of the lane, the CPU lane over) | 2 |
| | *if time remains* | | *after both lanes; each only when the trial time left is at least its cap* | |
| 23 | llama.cpp calibration | 10 | `trial_calibration.py`: the threads searched on the CPU, at natural starts | 1 |
| 24 | run model by reliability | 13 | `trial_reliability.py`: 10 measured tool steps per candidate, a delegation | 1 |
| 25 | engine selector | 14 | `trial_engine_selector.py`: its on_when part by part (colibrì, vLLM here) | 1 |
| 26 | lean coding mode (G2.1) | 20 | `trial_lean.py`: the lean arm on the same 4 tasks at 240 s, paired with the full arm of PC-1.3 | 1 |
| 27 | PC-8.8 reviewer | 6 | `review_seeded.py`: 2 tasks, 8 diffs | - |
| 28 | minimal loop | 11 | `trial_minimal.py`: the same 4 tasks through `minimal_loop.py`, 150 s each | - |
| 29 | PC-3.1 container (CPU) | 8 | `trial_container.py`: isolation (no network, only its workspace, none left) | - |
| 30 | Docker smoke (CPU) | 25 | `docker_smoke.sh`; skipped with `sudo apt install docker-compose-v2` if missing | - |
| 31 | PC-8.5 localization (CPU) | 10 | `localization_bench.py --suite micro` (no model) | - |

Then agent A's CPU trials (`plan_cpu_extra.py`, a guarded import: when it is not here the plan says so and goes on;
its preconditions and skip texts join the plan's, its `prepare()` runs in the preparation, its `cleanup()` at the end
and on an abort).
`--dry-run` prints, for each trial, what it checks, how it was reduced, what the reduced run cannot show and the
switches it judges, and the "if time remains" block apart with its totals.

**If time remains.** After the GPU lane and the CPU lane, in this order: the three switch trials, then the two
described-only measurements. Each starts only when the trial time left is at least its cap (the caps of the main
lane and the hard stop are untouched); otherwise it is recorded as skipped and its switches get not_measured "no time
left in the 5 h". With the expected times they all run.
- `trial_calibration.py` (`llamacpp.self_calibration`): the Qwen3-1.7B GGUF served by llama-server on the CPU only,
  the calibration on, a 5-second idle stop so that every three chat turns end in a natural start. The smallest search
  with its own verdict: `-tb` and `-ub` fixed in `llamacpp.extra_args` (never searched), only the generation threads
  searched (llama.cpp's default, then 3 candidates from the core counts), 3 samples each: at most 5 natural starts
  instead of 24. The search's own rules decide (adopt = settled on a candidate >= 5 % faster).
- `trial_reliability.py` (`agent.run_model_by_reliability`): tool turns until the engine's own
  `tool_reliability.json` holds 10 measured steps for each candidate (qwen3.5:4b, qwen3.5:9b), then a delegation; no
  "runs on ... instead of" line in the engine's log = no effect, keep_off; a change is compared with the switch off.
- `trial_engine_selector.py` (`engines.selector`): its on_when with the engines here (colibrì `~/colibri/c/coli` on
  the Inkling-2-Mini UD-IQ2_XXS import, port 8798; vLLM from `carlegid_vllm` on the Qwen3-1.7B folder, port 8799):
  Auto served by the same engine with the same start-up time and RSS as off, a manual colibrì and vLLM choice each
  starting its server and answering, a failed start (another program on colibrì's port) falling back with its
  status, the shutdown stopping what it started.

**YaRN without a download.** The preparation writes the Qwen3-1.7B folder (`--base-model`) as a qwen3 GGUF in the
trials' scratch folder (`hf_to_gguf.py`: our own writer on the `gguf` package, Q8_0 weights, the native 40,960
context unchanged; no llama.cpp build here has `convert_hf_to_gguf.py`, and a Python with `gguf` is looked for among
the conda environments, never installed). The engine screens serve it as a local llama-server model and seed a chat
of about 44,000 tokens; the trigger is the engine's own context decision (`yarn`).

## The switches: screens and verdicts

Every switch of the GPU lane (176, `eval/trials/coverage_gpu.yaml`) has one trial that writes its verdict, one line in
`data/trials/<date>/switch_verdicts.jsonl`: `{"switch", "trial", "verdict", "reason", "evidence", "value"}`, verdict
`adopt`, `keep_off` or `not_measured` (agent A's trials write theirs in `<trial>/switch_verdicts.jsonl`; the summary
reads both). At the end `scripts/trials/adopt.py <folder>` (agent A's; a dry run unless the owner adds `--apply`)
shows what would be switched on.

**One decision rule (OFF-Q, 2026-12-19).** No wrapper decides alone: every `adopt` / `keep_off` comes from
`trial_rule.py`, the lab's LAB-2c rule (`engine/agents/lab/decision_rule.py`): quality first (a loss or an error keeps
the switch off, whatever its gain), cost second; with paired pass counts, the full rule (pass rate not lower, the
one-sided 95 % Newcombe bound of the loss below 0.05, then more verified results per hour). Every reason starts with
the rule's line and its numbers. `verdicts.row` refuses a decided row whose reason is not the rule's, and
`tests/tooling/test_trials_rule.py` fails on an `"adopt"` / `"keep_off"` literal in a wrapper. `--dry-run` ends with
the measure queue (`measure_queue.py`): the trials with switches still waiting, ranked by value / expected minutes
(the value is a judgement written there, not a measurement).

- **Screens** (`screens.py`, `screens_chat / _code / _engine / _media.py`): for each switch a probe (the case that
  should trigger it) and a control (a case that must not change), both arms, on the smallest local model, each
  distinct set of settings on its own staging copy (started once, stopped after its runs). The rule, written in
  `screens.py` before any run: **adopt** when the probe's own check is better on than off, every control is not
  worse, and no run ended in an error; **keep_off** otherwise; **not_measured** only when the screen could not run
  (with why). A dependent switch runs with its prerequisite on in both arms. The coding copies are screened jointly
  (one task per arm cannot be split per switch): every switch of a copy gets the copy's verdict. Checks that need a
  judge count only if the judge passed its calibration (trial 15, kappa >= 0.6 on 20 labelled answers).
- **Benches** (trials 1, 3, 4, 5, 7, 18, 20, 22 and 23-25): each bench's own rule, written in its text before any run; a step that
  cannot run is not_measured with why.
- **Synthetic triggers** (`screen_triggers.py`): what a few turns cannot produce is built by the trial, through the
  app's own paths, on the screen's copy only: a long chat imported through the OpenAI-compatible endpoint on a
  4,096-token window (`virtual_context.situation_model`), a coding turn on that window that fills it twice
  (`agent.fresh_restart`), a project skill declared `context: fork` (`agent.forked_skills`), the side-step outcomes
  the engine wrote set to three useless in a row (`agent.side_step_learning`), llama-server kept behind two copies (`llamacpp.kv_unified`
  and, with a long turn racing a short one on another model, `server.light_lane_beside`), a frame of known content
  through the camera route (`interface.camera_highlight_boxes`) and two synthetic voices through the record-mode
  routes (`speech.record_speakers`, measured only where sherpa-onnx or pyannote is installed: opt-in by design), a
  chat beyond the native context of the converted Qwen3-1.7B GGUF (`agent.yarn`). Each screen names its trigger: when the run shows it did not happen, the verdict
  is not_measured, never a keep_off.
- **Not trialled, with why** (not_measured lines): the deployer's
  choices (a policy or a preference, not a gain to measure): `agent.ask_user_previews`, `memory.label_meanings`,
  `agent.trajectory_labels`, `agent.security_license_blocking`, `agent.project_patch_baseline`,
  `agent.agentless_require_named_test`, `router.network_uses_loaded_model`, `agent.run_model_may_evict`,
  `llamacpp.mlock`, `mlresearch.training_embedding_adopt`.

**Image and video LoRA (trial gpu-media-lora).** The image worker now also trains bases kept as ComfyUI single
files (`media_local.py`, `image_local.py`): Z-Image-Turbo with its transformer stored in fp8 and Wan2.2-TI2V-5B
with its Q8_0 GGUF kept, the configurations read from the files' headers, the fp8 / NVFP4 text encoders
dequantised on the CPU (nothing downloaded or converted on disk). `trial_media_lora.py` runs one capped tiny run
per family (256 px, rank 4, 10-12 steps; cap 15 min) and judges `mlresearch.training_image_transformer` and
`mlresearch.training_video` by its rule: the run exits, writes the adapter, the examples' loss falls and the
card keeps 256 MB free. FLUX-3-Image-Klein is refused by name (diffusers 0.43 cannot load its VAE from a single
file and has no LoRA recipe for the distilled checkpoint).

## Rules it keeps

- **Your chat first.** While you chat on CarlEgid (or ComfyUI works on the card), the GPU trial in progress pauses
  and goes on when the GPU is free (`supervise.py`). Paused time is not trial time, neither for a trial's cap nor for
  the 5 hours; the screens wait before each run and their slot does not count the wait. Your own pause
  (`pause.py`, above) works the same way, with no time limit.
- **Caps.** Each trial is stopped cleanly at its cap (a screen trial stops starting runs at its slot, a minute or more
  before, so its verdicts are written); the run stops at 5 hours of trial time, whatever happens (a `--resume`
  continues the same 5 hours). A trial skipped or stopped leaves not_measured lines for its switches.
- **Results.** `data/trials/<date>/<trial>.json` and `.txt` as each trial ends, its log beside them, the verdict lines,
  then `SUMMARY.md` with the switches in plain words. Reduced runs are indications, not claims for docs/CLAIMS.md.
- **Its own engines.** Every engine is a staging copy (`scripts/dev/staging.py`, ports 8783-8785) started from an
  EMPTY data folder: your chats and data are never read. The shared copy serves trials 7-13; the others start their
  own copies one at a time. Their folders stay in `~/CarlEgid_staging/`, the scratch work in
  `~/CarlEgid_staging/trials_work/<date>/`.
- **Never:** the source repositories, ports 8770-8779, a model download, a push.

Tests (fakes only): `python -m pytest tests/tooling/test_trials_runner.py tests/tooling/test_trials_screens.py
tests/tooling/test_trials_triggers.py tests/tooling/test_trials_project.py tests/tooling/test_trials_proof_live.py
tests/tooling/test_team_vs_single.py tests/tooling/test_trials_pause.py` (the pause: every moment a pause or a
resume can arrive).

## The CPU lane's extra trials, and what happens after the run

`plan_cpu_extra.py` gives `run_all.py` the CPU lane's other trials (`cpu_trials()`, `trial_plan.Trial` specs) and one
GPU trial (`gpu_trials()`: `gpu-artifact-list`, its staging engine with `STAGING_SETS`). No GPU, no model:

| Trial | Expected / cap | What |
|---|---|---|
| `cpu-switch-checks` | 1 / 5 min | three default-off switches measured off and on in the engine's code; adopt / keep_off |
| `cpu-opt-in-checks` | 2 / 8 min | every opt-in switch of the lane exercised by its tests and live checks (results written) |
| `cpu-matrix` | 2 / 5 min | the Matrix channel against a real Conduit homeserver |
| `cpu-ldap` | 2 / 5 min | LDAP sign-in against a real OpenLDAP (StartTLS with its own trial CA) |
| `cpu-oidc` | 3 / 8 min | OIDC sign-in against a real Keycloak, through its own login form |
| `cpu-ssh-remote` | 2 / 5 min | PC-3.3: a remote folder over SSH against a real OpenSSH server (instead of a second PC) |
| `cpu-container-ab` | 10 / 20 min | PC-3.1 reduced: the session container against bubblewrap, the agent's commands replayed |

The stand-ins are Podman containers on 127.0.0.1:8790-8796 only, labelled `carlegid.trial=1` and always removed. Their
images are pulled before the timed part, never by a trial:

```bash
~/miniforge3/envs/chatbot_llm/bin/python scripts/trials/plan_cpu_extra.py --prepare   # once (about 1.5 GB)
~/miniforge3/envs/chatbot_llm/bin/python scripts/trials/plan_cpu_extra.py --list      # specs, estimate, preconditions
```

Each trial that judges switches writes `<run>/<trial>/switch_verdicts.jsonl`. After the run:

```bash
~/miniforge3/envs/chatbot_llm/bin/python scripts/trials/adopt.py data/trials/<date>           # what would change
~/miniforge3/envs/chatbot_llm/bin/python scripts/trials/adopt.py data/trials/<date> --apply   # writes it
```

A switch with "no loss and a gain" is set on in `config/settings.yaml` (only its value; comments kept) and marked
"measured, adopted" in `eval/off_status.yaml`; one with a loss is "measured, not adopted"; opt-in, owner's and
dependency switches are never switched on. `docs/OFF_FEATURES.md` is generated again and `ADOPTION.md` written in the
run folder with the CHANGELOG lines. Coverage: `eval/trials/coverage_cpu.yaml` (+ the GPU lane's `coverage_gpu.yaml`).

Tests (fakes only): `python -m pytest tests/tooling/test_trials_cpu_extra.py tests/tooling/test_trials_adopt.py
tests/tooling/test_trials_coverage.py`.
