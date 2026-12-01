# The long bench runs, made ready for the free GPU (L5.2, L6.3, T8, L2.1, L3.2, L2.3, 44, T5)

None of these runs was started: each one takes longer than 30 minutes of GPU. This note gives what was changed so
they can run unattended on a staging engine, how that was checked without a GPU, and the queue, with the smallest
honest set and the estimated minutes of each run.

## What changed

**The live chat guard.** `scripts/bench/live_chat_guard.py` puts the owner's GPU rule (decisions of 2026-12-01: never
while someone chats on the live CarlEgid, give way when a chat starts) into the benches:

- a bench that writes chats (`whole_request_bench.py`, `area_paths.py`, `soak.py`) **refuses the live engine**
  (ports 8780 / 8781, or `CARLEGID_LIVE_ENGINE`) with exit code 2, unless `--allow-live` is given;
- before each run it **waits** while the live engine has a turn running (`GET /api/chat-active/all`, read only;
  an engine that does not answer has no chats). Each wait is recorded (`pauses`, `paused_s`);
- a thread checks the live engine every 10 s. When a live chat starts **during** a run, the guard stops the
  **staging** engine's turns (`POST /api/chat-active/all/stop` on the staging URL, never on the live one), so the GPU
  goes to the live chat within about 10 s;
- a run that a live chat overlapped is **never counted**, also in the minimal loop and `--raw`, which talk to
  Ollama directly: there is no staging turn to stop, so such a run keeps the GPU until its current call ends,
  but it is rerun like the others (otherwise arm (b) of L3.2 would count overlapped tasks that arm (a) reruns).
  The latency and area benches discard it and run it again; the eval reruns the case. The coding bench writes the row as `skipped` with `live_yielded: true`, so the gate and
  `harness_compare.py` leave it out, then runs the same attempt again in a folder of its own (`__y1`, `__y2`, at
  most 3 times). The soak counts it as `yielded`, not `failed`, and adds the paused time to its deadline;
- SIGTERM or Ctrl+C ends the latency benches cleanly: the temporary chats are deleted and the runs done so far are
  recorded as `<run>-partial` (exit code 130);
- with no live app (`CARLEGID_LIVE_ENGINE=off`, which the tests set), when grading another tool's answers, or on
  the live engine itself (also a latency bench given `--allow-live`, whose own turns would otherwise look like
  live chats and be rerun for ever), the guard does nothing (`NoGuard`). So `run_eval.py` and `run_coding_bench.py` run
  against the live engine exactly as before.

**Per item:**

- L6.3: `soak.py` records under a new pre-registered plan `eval/plans/l6-soak-v2.yaml`. Its MIX v2 replaces
  `agent_task`, which needs the domain agents (off), with `tool_task`, a computation through the calculator. The
  plan `l6-soak` (MIX v1) is kept as it was, since it was never run.
- L2.1 / L2.3: `whole_request_bench.py` leaves out `agent_task` when the engine's profile has no `agents` feature
  and reports it as "not in profile". It also deletes the chat of the `coding_busy` load, which was left behind
  before.
- L5.2: `area_paths.py` has `--dry-run`. The `agents` area is reported as "not in profile", as planned.
- T8 / T5: `run_eval.py` has `--engine`, and `release_gate.py` passes `--engine` to both the eval and the coding
  bench, so the whole gate can point at a staging engine.
- All three latency benches have `--dry-run`: it reads the profile (and the doctor for the area paths), the model
  digest and the live chats now, lists the cells or paths, and sends nothing.

## How it was checked (no GPU, no model, no live write)

- Unit tests with fakes, no engine: `tests/tooling/test_live_chat_guard.py` covers refusing the live engine,
  waiting and recording a pause, stopping the staging turns once per run, the discard-and-rerun, a coding task
  that is yielded, then skipped and rerun at most 3 times, and `NoGuard`. `tests/tooling/test_launch_benches.py`
  covers the soak's MIX v2 and plan, `agent_task` "not in profile", and the three benches refusing the live engine.
- The bench test files that touch these scripts all pass (445 passed, 41 skipped), as do ruff and
  `tests/test_structure.py`. `run_coding_bench.py` stays at its 600-line limit.
- Dry runs against a small fake engine on 127.0.0.1:18783 (features, doctor, chats, a 1 s SSE turn; started and
  stopped by me). The live engine was only read, for its active chats (0):
  - `area_paths.py --model qwen3.5:4b --runs 20 --plan v2 --dry-run`: 10 paths, 200 requests, and
    `agents not in profile (full: no agents)`. Exit code 0.
  - `whole_request_bench.py --runs 10 --classes one_line,light_code,coding_task,agent_task --loads
    idle,coding_busy,two_chats --dry-run`: 9 cells, 90 requests, and `agent_task not in profile`. Exit code 0.
  - `soak.py --hours 72 --dry-run`: 864 samples planned, MIX v2, one /proc sample. Exit code 0.
  - The same benches pointed at `https://127.0.0.1:8780` refuse with exit code 2.
  - Short real runs against the fake: `soak.py` stopped by SIGTERM after 6 s recorded `soak-…-partial` with
    4 requests ok and `stopped_early: true`. `whole_request_bench.py --runs 3` ran to the end and deleted its chats.
    The ledger files these runs wrote were removed from the worktree.
  - `release_gate.py … --engine http://127.0.0.1:8783 --dry-run` prints the three commands, now with `--engine`
    on the eval too. `run_eval.py --suite all --validate-cases`: 63 cases, 0 problems. `run_coding_bench.py
    --suite v2 --list`: 32 tasks, 4 skipped for a missing toolchain (go: 25, 26; tsc: 31, 32).
  - `harness_compare.py --dir <scratch> plan --name l32 --suite v2 --model qwen3.5:9b --seeds 1 --arms
    full,minimal`: 16 dev and 16 held-out tasks. 15 of the held-out tasks can run (25_go_lru_cache has no go),
    with time budgets of 330 min per arm. The plan's seed is **1**, not 0.

## Before any run: the staging copy

- Run each bench **from a checkout of the code under test** (a worktree of `carlegid-main`), not from the live
  folder. The ledger writes to `<checkout>/eval/results` and `<checkout>/data/results`, and the coding bench, the
  eval and the release gate write to `<checkout>/data/bench`. That is never the live `data/`.
- Start the staging engine on 8783 with its own data folder, holding `staging.lock`, and run everything inside
  `gpu.lock`. Set `CARLEGID_ENGINE` to its URL. The staging helper the other items used serves plain
  `http://127.0.0.1:8783`, which needs no `CARLEGID_AUTHORITY`. With https, set
  `CARLEGID_AUTHORITY=<staging>/data/tls/authority/authority.pem`.
- That helper switches `automations` off in the staging profile. For L5.2, switch it back on in the staging
  settings, otherwise the `automations` path is reported as "not in profile" instead of being measured.
- L2.1 needs one staging start with `server.light_lane: auto` and one with `off`, set in the staging
  `settings.local.yaml`. Name the two runs with `--run lane_on-…` / `--run lane_off-…`.

## The queue (smallest honest sets)

Shared runs save about 4 hours. The default `constrained_recovery_models: []` means recovery is off, so one coding
v2 run labelled `baseline-0620` with `--constrained-recovery off` serves at once as T1 (item 44), as T10's "off" arm
and as T8's coding baseline.

| # | Item | Command (from the staging checkout, inside `gpu.lock` and `staging.lock`) | Minimal set | Min |
|---|---|---|---|---|
| 1 | 44 (T1) + T8 coding + T10 off | `python scripts/bench/run_coding_bench.py --suite v2 --model qwen3.5:9b --label baseline-0620 --constrained-recovery off --engine http://127.0.0.1:8783` | v2 once: 28 tasks that can run | 225-300 |
| 2 | T5 + T8 eval | `python scripts/eval/run_eval.py --suite all --model qwen3.5:9b --label baseline-0620 --engine http://127.0.0.1:8783`, then the same with `--model qwen3.5:4b --label t5-0620` | 63 cases, default profile, one pass per model | 60-70 |
| 3 | T8 rag | `python scripts/release/release_gate.py --label baseline-0620 --baseline baseline-0620 --only rag` (offline embedder; exit code 2 "no baseline" is expected) | the RAG fixtures | 15 |
| 4 | L3.2 (a)+(b) | `harness_compare.py --dir data/bench/compare plan --name l32 --suite v2 --model qwen3.5:9b --seeds 1 --arms full,minimal`, `… freeze --name l32`, then the two held-out commands it prints, each with `--engine http://127.0.0.1:8783` added, then `… report --name l32 --split heldout` | held-out only, 15 tasks x 2 arms, seed 1 | 200-260 (worst 660) |
| 5 | L2.1 | `CARLEGID_ENGINE=http://127.0.0.1:8783 python bench/latency/whole_request_bench.py --model qwen3.5:4b --runs 10 --classes one_line,light_code,coding_task --loads idle,coding_busy,two_chats --run lane_on-4b`, then a staging restart with the lane off and `--run lane_off-4b` | 9 cells x 10 runs x 2 conditions | 120 |
| 6 | L5.2 | `CARLEGID_ENGINE=http://127.0.0.1:8783 python bench/latency/area_paths.py --model qwen3.5:4b --runs 20 --plan v2` | full profile only, 10 paths x 20 runs (`agents` not in profile) | 200-220 |
| 7 | L2.3 | none now: its baseline is run 5's `lane_on-4b`. For each latency fix, rerun only the cells it touches with the same `--runs` and model, then write "met / missed" with the p90 interval in `docs/CLAIMS.md` | the touched cells | per fix |
| 8 | L6.3 | `CARLEGID_ENGINE=http://127.0.0.1:8783 python bench/latency/soak.py --model qwen3.5:4b --hours 72 --pid <staging engine pid>` | the plan: 72 h, 864 samples | 4320 + pauses |

Notes:

- The minutes assume that nobody chats on the live CarlEgid. Every live chat adds its own length, and a coding
  task it stops runs again from the start.
- Run 8 holds `staging.lock` and the GPU for 3 days. A shorter soak needs a new pre-registered plan (for example
  24 h) that the owner approves. It is not cut down silently.
- L3.2 (c), the OpenHands Agent Canvas image (several GB), waits for the owner's OK to download it, and no aider
  is installed. (d), the frontier reference, waits for the owner's choice of an account. Both are still to do,
  and neither was skipped without saying so.
- If `run_coding_bench.py` stops with "GPU busy" because of the live engine's own Ollama, check
  `nvidia-smi` first. Pass `--allow-busy-gpu` only when the only process there is that idle Ollama.
