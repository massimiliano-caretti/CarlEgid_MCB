# The trials, in one command

All the trials left (owner's list of 2026-12-10), in a fixed order, within a hard 5 hours of trial time. You launch
it; nothing starts it by itself.

```bash
# first: what will run, how long, what is skipped and why, what is missing
~/miniforge3/envs/chatbot_llm/bin/python scripts/trials/run_all.py --dry-run --base-model <Qwen3-1.7B folder>

# the run (from the main checkout, when you do not need the GPU for a while)
~/miniforge3/envs/chatbot_llm/bin/python scripts/trials/run_all.py --base-model <Qwen3-1.7B folder>

# after a stop: the same command with --resume skips the trials already passed or failed
~/miniforge3/envs/chatbot_llm/bin/python scripts/trials/run_all.py --base-model <Qwen3-1.7B folder> --resume
```

Other options: `--training-python` (default `~/miniforge3/bin/python`, for PC-5.1), `--model` (default
`qwen3.5:9b`), `--editor-model` (default `qwen3.5:4b`, a model the live CarlEgid is not keeping loaded),
`--gpu-lock` / `--staging-lock` (or `CARLEGID_GPU_LOCK` / `CARLEGID_STAGING_LOCK`: taken GPU first), `--rerun TRIAL`
with `--resume`, `--only TRIAL`, `--date` (the results folder).

## The plan

| # | Trial | Cap | How (reduced = shortened on purpose) |
|---|---|---|---|
| 1 | PC-5.1 own techniques | 25 min | `bench_pc51.py --rounds 1` (reduced: one round of two) |
| 2 | PC-5.4 + PC-5.3 | 45 min | `trial_guided.py`: guided path, ~100-step QLoRA run, then its gate (reduced) |
| 3 | PC-7.5 team vs single | 65 min | `trial_team.py`: 2 tasks x 3 arms + 1 resume probe, half budgets (reduced) |
| 4 | PC-7 + PC-8 A project | 25 min | `trial_project.py`: the owner's `project new ... --run`, then D, A + B, C |
| 5 | PC-2.4 editor clients | 5 min | `trial_editor.py`: `editor_first_token.py`, JetBrains render before / after |
| 6 | PC-2.4 editor live | 20 min | `editor_first_token_live.py`: cold vs pre-warm on the staging engine |
| 7 | PC-3.2 batch | 15 min | `trial_batch.py`: `carlegid batch`, two prompts, a scratch repository |
| 8 | PC-3.4 SDK scenario 9 | 5 min | `smoke_live.py --scenario 9` |
| 9 | PC-2.3 GitHub Action | 8 min | `trial_action.py`: both example steps, no hidden folder; v1 tag checked |
| 10 | PC-8.8 reviewer, seeded defects | 12 min | `review_seeded.py --reviewer model`: 3 tasks, 12 diffs (reduced) |
| 11 | PC-8 C proof, live | 15 min | `trial_proof_live.py`: a bug task and a visual task, their proof (reduced) |
| 12 | PC-8.17 OpenHands pilot | 35 min | `trial_openhands.py`: `coding_vs_openhands.py --plan ca0-pilot2` (reduced) |
| 13 | PC-3.1 container (CPU) | 15 min | `trial_container.py`: image + pytest when missing, the real-container test |
| 14 | Docker smoke (CPU) | 25 min | `docker_smoke.sh`; skipped with `sudo apt install docker-compose-v2` if missing |
| 15 | PC-8.5 localization (CPU) | 10 min | `localization_bench.py --suite micro`: no model, held-out tasks (reduced) |

Trial 3's team arm is the persistent project coordinator (a project with an explore, fix, test plan and the run's
budget); its resume probe restarts the trials' staging engine, then resumes the same project. Every run's time to the
first valid patch comes from checkpoints registered during the run (the working copy as it changes, the team's done
tasks) and verified after it by the same hidden checks; the end-of-run time stays the upper bound.

Trial 4 starts with the owner's command as written: `carlegid project new "add slugify(text) with a test" --folder
<scratch repo> --budget-seconds 900 --run` (apply refused, then accepted). Then PC-8 part A on scratch `calc`
repositories (add returns a - b, three tests that do not cover add, an uncommitted README.md and an untracked
notes.txt): D, the perimeter with no model (`--tools "read_*"` gives "Tools allowed: none"; `--local-only` with a
remote model name blocks the task, never replanned: the staging copy has a `trial-remote` endpoint on a loopback port
where nothing listens); A, bug reproducer -> implementer -> tester with a commit and a branch switch in the folder
meanwhile (every brief on the base commit, the checks verified red -> green, outcome reproduced and fixed, the patch
applied, then stale after a hand edit); B inside A (the tester stopped mid-run runs again from the same base, the
checks interrupted say checks missing); C, two tasks that clash on calc.py, then a rebase whose rerun has no token
budget left (blocked, partial or failed, never verified). Each part has a slot of working time; one facts JSON with
every assertion (pass / fail / not measured) and the seconds of each part. Trial 9 never tags or pushes: when v1 is
missing it prints the tag command.

Trial 11 is PC-8 part C live (cap 15 min, about 12): a scratch `shop` repository (`pricing/cart.py` with
`apply_discount(200, 10)` returning 190 instead of 180, `pricing/report.py` calling it, passing tests, `index.html` +
`app.js` listing the cart, `CarlEgid.md` declaring the user path click `#clear-cart`, expect "Cart is empty"), then
two tasks with `carlegid run`: A, the bug (slot 7 min): the proof's reproduction fixed, failing before with 190 and
passing after (fixed without a failing before fails the trial), `pricing/report.py` among the targeted checks'
callers, every edited test with a reason; B, a Clear cart button (slot 6 min): the declared path passed, failing before
and passing after, two screenshots, the console errors listed (no headless browser here: "not measured", nothing is
downloaded). The proofs come from the Run API; the facts, the two proofs and the screenshots are written in the
results folder. Its switches (`agent.bug_reproducer_first`, `agent.targeted_checks`, `agent.frontend_qa`) cannot be
changed on a running engine (no settings route writes them) and the runner's staging settings are set once for every
trial, so this trial starts its own staging copy with them on and stops it at its end, also on a failure: no other
trial runs with them.

Optional, only with `--only inf7-decode` (never in the default run): INF-7 + INF-8, the PyTorch worker's own decode
loop and its INT4 GEMV on Qwen3-1.7B (`scripts/bench/inf7_decode_bench.py`, cap 15 min, about 6 min; needs
`--base-model` and the training Python). With it the plan's maximum stays within the 5 hours: every trial, the
optional one included, fits in them (owner 2026-12-10; `TOTAL_CAP_MIN` in `trial_plan.py`, checked by a test). The
caps: 285 minutes for the plan (the GPU lane and the staging setup), 300 with the optional trial, exactly the 5 hours
(PC-8 part C uses the 15 minutes that were kept for it); expected about 3.4 h, 3.5 h with the optional trial.

The GPU trials (1-12) run one at a time; the CPU trials (13-15) run beside them from trial 3 on, never beside a trial
that measures times. PC-2.3 runs model turns, so it is on the GPU lane. Trials 11 and 12 come last because each starts
its own staging copy on the same ports, so the runner stops its own copy before them. Trial 12, the last, starts its
copy with the plan's settings through its harness. It needs the OpenHands image already
here (`ghcr.io/openhands/agent-canvas:1.46.0`): the runner never pulls it. Not in the plan: the cloud step A/B
(skipped) and, pending for later, the full OpenHands comparison (ca0-1h, ca0-reduced), SSH on the second PC and the
cloud step.

## Rules it keeps

- **Your chat first.** While you chat on CarlEgid (or ComfyUI works on the card), the GPU trial in progress pauses
  and goes on when the GPU is free (`supervise.py`: the same busy rule the training benches wait on). Paused time is
  not trial time, neither for a trial's cap nor for the 5 hours.
- **Caps.** Each trial is stopped cleanly at its cap; the run stops at 5 hours of trial time, whatever happens (a
  `--resume` continues the same 5 hours).
- **Results.** `data/trials/<date>/<trial>.json` and `.txt` as each trial ends, its log beside them, then
  `SUMMARY.md`: each trial's status (passed / failed / skipped / stopped), "reduced" where it was shortened, its key
  numbers and plain words. Reduced runs are indications, not claims for docs/CLAIMS.md.
- **Its own engine.** The trials that need an engine use their own staging copy (`scripts/dev/staging.py`, ports
  8783-8785) started from an EMPTY data folder: your chats and data are never read. It is stopped at the end; its
  folder stays in `~/CarlEgid_staging/`, the scratch repositories in `~/CarlEgid_staging/trials_work/<date>/`.
- **Never:** the source repositories, ports 8770-8779, a model download, a push.

Tests (fakes only): `python -m pytest tests/tooling/test_trials_runner.py tests/tooling/test_trials_project.py
tests/tooling/test_trials_proof_live.py tests/tooling/test_team_vs_single.py`.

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
