# The trials, in one command

Every trial left (the owner's list of 2026-12-10, plus every switch still waiting for a measure, 2026-12-11), in a
fixed order, within a hard 5 hours of trial time. You launch it; nothing starts it by itself.

```bash
# first: what will run, how long, the switches each trial judges, what is skipped and why, what is missing
~/miniforge3/envs/chatbot_llm/bin/python scripts/trials/run_all.py --dry-run --base-model <Qwen3-1.7B folder>

# optional, any time before: the preparation alone (the screens' sample files, agent A's container images, the
# models checked; a missing model is never pulled). The run does it too, before its 5 hours start.
~/miniforge3/envs/chatbot_llm/bin/python scripts/trials/run_all.py --prepare --base-model <Qwen3-1.7B folder>

# the run (from the main checkout, when you do not need the GPU for a while)
~/miniforge3/envs/chatbot_llm/bin/python scripts/trials/run_all.py --base-model <Qwen3-1.7B folder>

# after a stop: the same command with --resume skips the trials already passed or failed
~/miniforge3/envs/chatbot_llm/bin/python scripts/trials/run_all.py --base-model <Qwen3-1.7B folder> --resume
```

Other options: `--training-python` (default `~/miniforge3/bin/python`), `--model` (default `qwen3.5:9b`, the coding
trials and the judge), `--editor-model` (default `qwen3.5:4b`: PC-2.4 live and the chat, media and engine screens),
`--samples` (the screens' sample folder), `--gpu-lock` / `--staging-lock` (or `CARLEGID_GPU_LOCK` /
`CARLEGID_STAGING_LOCK`: taken GPU first), `--rerun TRIAL` with `--resume`, `--only TRIAL`, `--date`.

## The plan

GPU lane at most 284 min with every trial to its cap (staging setup included), about 245 min (4.1 h) expected; the
CPU lane beside it (47 min expected, in a window of about 96 min); the 5-hour hard stop kept (`trial_plan.py` and
agent A's `plan_cpu_extra.py`, checked by tests). Nothing is left for later: `--dry-run` prints "Pending, later: none".

| # | Trial | Cap | How (reduced = shortened on purpose) | Switches |
|---|---|---|---|---|
| 1 | L2.2 latency | 8 | `trial_latency.py`: whole-request bench, light lane off vs auto, 3 runs a cell | 1 |
| 2 | engine screens | 11 | `trial_screens.py --group engine` (llama-server kept in two copies) | 10 |
| 3 | PC-5.1 own techniques | 11 | `bench_pc51.py --rounds 1 --steps 20` | 4 |
| 4 | INF-7 + INF-8 decode | 8 | `inf7_decode_bench.py --rounds 1` | 2 |
| 5 | GPU benches | 19 | `trial_gpu_benches.py`: NF4 keep, compile, Parakeet, speculation, frame labels | 5 |
| 6 | PC-2.4 editor clients | 4 | `trial_editor.py` (fake engine) | - |
| 7 | PC-2.4 editor live | 10 | `editor_first_token_live.py --reps 2` | 1 |
| 8 | PC-5.4 + PC-5.3 | 11 | `trial_guided.py --rows 120 --gate-prompts 8` (the CPU lane starts here) | - |
| 9 | PC-7.5 team vs single | 11 | `trial_team.py`: 1 task, single vs team, + the resume probe, budget x 0.25 | - |
| 10 | PC-7 + PC-8 A | 13 | `trial_project.py --slot-scale 0.53` | - |
| 11 | PC-3.2 batch | 7 | `trial_batch.py` | - |
| 12 | PC-3.4 SDK scenario 9 | 3 | `smoke_live.py --scenario 9` | - |
| 13 | PC-2.3 GitHub Action | 6 | `trial_action.py` | - |
| 14 | artifact list (agent A) | 15 | `trial_artifact_list.py` on the shared copy (`interface.artifact_list_guess=true` added to it) | 1 |
| 15 | PC-8.8 reviewer | 6 | `review_seeded.py`: 2 tasks, 8 diffs | - |
| 16 | judge validation | 5 | `trial_judges.py`: the screens' judge on 20 labelled answers; present-world judge | 1 |
| 17 | chat screens | 23 | `trial_screens.py --group chat` (7 staging copies) | 46 |
| 18 | media screens | 10 | `trial_screens.py --group media` (the camera route kept) | 12 |
| 19 | training switches | 13 | `trial_training_switches.py`: packing, GRPO rollout (after the CPU lane) | 4 |
| 20 | coding screens | 23 | `trial_screens.py --group code` (micro suite, 150 s a task) | 37 |
| 21 | PC-8 C proof, live | 15 | `trial_proof_live.py` (its own copy with the PC-8 C switches) | 1 |
| 22 | PC-1.3 OpenHands | 36 | `trial_openhands.py --plan ca0-trials4`: ca0-1h's 4 tasks at 240 s | - |
| 23 | minimal loop | 11 | `trial_minimal.py`: the same 4 tasks through `minimal_loop.py`, 150 s each | - |
| 24 | PC-3.1 container (CPU) | 8 | `trial_container.py`: isolation (no network, only its workspace, none left) | - |
| 25 | Docker smoke (CPU) | 25 | `docker_smoke.sh`; skipped with `sudo apt install docker-compose-v2` if missing | - |
| 26 | PC-8.5 localization (CPU) | 10 | `localization_bench.py --suite micro` (no model) | - |

Then agent A's CPU trials (`plan_cpu_extra.py`, a guarded import: when it is not here the plan says so and goes on;
its preconditions and skip texts join the plan's, its `prepare()` runs in the preparation, its `cleanup()` at the end
and on an abort).
`--dry-run` prints, for each trial, what it checks, how it was reduced, what the reduced run cannot show and the
switches it judges.

## The switches: screens and verdicts

Every switch of the GPU lane (124, `eval/trials/coverage_gpu.yaml`) has one trial that writes its verdict, one line in
`data/trials/<date>/switch_verdicts.jsonl`: `{"switch", "trial", "verdict", "reason", "evidence", "value"}`, verdict
`adopt`, `keep_off` or `not_measured` (agent A's trials write theirs in `<trial>/switch_verdicts.jsonl`; the summary
reads both). At the end `scripts/trials/adopt.py <folder>` (agent A's; a dry run unless the owner adds `--apply`)
shows what would be switched on.

- **Screens** (`screens.py`, `screens_chat / _code / _engine / _media.py`): for each switch a probe (the case that
  should trigger it) and a control (a case that must not change), both arms, on the smallest local model, each
  distinct set of settings on its own staging copy (started once, stopped after its runs). The rule, written in
  `screens.py` before any run: **adopt** when the probe's own check is better on than off, every control is not
  worse, and no run ended in an error; **keep_off** otherwise; **not_measured** only when the screen could not run
  (with why). A dependent switch runs with its prerequisite on in both arms. The coding copies are screened jointly
  (one task per arm cannot be split per switch): every switch of a copy gets the copy's verdict. Checks that need a
  judge count only if the judge passed its calibration (trial 15, kappa >= 0.6 on 20 labelled answers).
- **Benches** (trials 1, 3, 4, 5, 7, 18, 20): each bench's own rule, written in its text before any run; a step that
  cannot run is not_measured with why.
- **Synthetic triggers** (`screen_triggers.py`): what a few turns cannot produce is built by the trial, through the
  app's own paths, on the screen's copy only: a long chat imported through the OpenAI-compatible endpoint on a
  4,096-token window (`virtual_context.situation_model`), a coding turn on that window that fills it twice
  (`agent.fresh_restart`), a project skill declared `context: fork` (`agent.forked_skills`), the side-step outcomes
  the engine wrote set to three useless in a row (`agent.side_step_learning`), a non-person name in the `user-name`
  memory and a wish that repeats it (`agent.addressee_fix`), llama-server kept behind two copies (`llamacpp.kv_unified`
  and, with a long turn racing a short one on another model, `server.light_lane_beside`), a frame of known content
  through the camera route (`interface.camera_highlight_boxes`) and two synthetic voices through the record-mode
  routes (`speech.record_speakers`). Each screen names its trigger: when the run shows it did not happen, the verdict
  is not_measured, never a keep_off.
- **Not trialled, with why** (not_measured lines): retired switches (no persons in CarlEgid); three with an exact
  reason: `agent.yarn` (no qwen2 / qwen3 non-vision chat model on this computer: a download), `llamacpp.self_calibration`
  (its verdict is a search of up to 24 starts, a run of its own), `agent.run_model_by_reliability` (two models with
  measured tool steps, about 10 more GPU minutes); and the deployer's choices (a policy or a preference, not a gain to measure): `agent.ask_user_previews`,
  `memory.label_meanings`, `agent.trajectory_labels`, `agent.security_license_blocking`,
  `agent.project_patch_baseline`, `agent.agentless_require_named_test`, `router.network_uses_loaded_model`,
  `agent.run_model_may_evict`, `llamacpp.mlock`, `engines.selector`, `mlresearch.training_embedding_adopt`.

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
  the 5 hours; the screens wait before each run and their slot does not count the wait.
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
tests/tooling/test_team_vs_single.py`.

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
