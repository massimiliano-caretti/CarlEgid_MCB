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
| 3 | PC-7.5 team vs single | 60 min | `trial_team.py`: 2 tasks x 3 arms + 1 resume probe, half budgets (reduced) |
| 4 | PC-7 real project | 12 min | `trial_project.py`: `carlegid project new ... --run`, apply refused then accepted |
| 5 | PC-2.4 editor clients | 5 min | `trial_editor.py`: `editor_first_token.py`, JetBrains render before / after |
| 6 | PC-2.4 editor live | 20 min | `editor_first_token_live.py`: cold vs pre-warm on the staging engine |
| 7 | PC-3.2 batch | 15 min | `trial_batch.py`: `carlegid batch`, two prompts, a scratch repository |
| 8 | PC-3.4 SDK scenario 9 | 5 min | `smoke_live.py --scenario 9` |
| 9 | PC-2.3 GitHub Action | 8 min | `trial_action.py`: both example steps, no hidden folder; v1 tag checked |
| 10 | PC-3.1 container (CPU) | 15 min | `trial_container.py`: image + pytest when missing, the real-container test |
| 11 | Docker smoke (CPU) | 25 min | `docker_smoke.sh`; skipped with `sudo apt install docker-compose-v2` if missing |

Trial 4 is the owner's command as written: `carlegid project new "add slugify(text) with a test" --folder <scratch
repo> --budget-seconds 900 --run`. Trial 9 never tags or pushes: when v1 is missing it prints the tag command.

Optional, only with `--only inf7-decode` (never in the default run): INF-7 + INF-8, the PyTorch worker's own decode
loop and its INT4 GEMV on Qwen3-1.7B (`scripts/bench/inf7_decode_bench.py`, cap 15 min, about 6 min; needs
`--base-model` and the training Python). With it the plan's maximum stays under the 5 hours.

The GPU trials (1-9) run one at a time; the CPU trials (10-11) run beside them from trial 3 on, never beside a trial
that measures times. PC-2.3 runs model turns, so it is on the GPU lane. Not in the plan: the cloud step A/B (skipped)
and, pending for later, the OpenHands pilot, SSH on the second PC and the cloud step.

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

Tests (fakes only): `python -m pytest tests/tooling/test_trials_runner.py`.
