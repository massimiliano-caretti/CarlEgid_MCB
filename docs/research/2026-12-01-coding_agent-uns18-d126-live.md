# UNS-18 live run and the D126 plan check (2026-12-01)

Two "to verify" items of the coding-agent area, checked on a staging copy of CarlEgid (its own copied data folder,
engine on 8783, artifacts on 8785, no interface), never on the live instance. Everything that touched the GPU ran in
one slot of the shared GPU lock (06:21-06:45, 24 minutes), with the live engine's chat check
(`/api/chat-active/all` empty) before every step.

## Method

- Staging: `scripts/dev/staging.py` (the staging tool of the parallel wave, used from a scratch copy), created from
  the live data folder (read only, 8 MB, 0.35 s) and the live settings, chat model `qwen3.5:4b`, engine only.
- The CLI from this worktree (`python -m carlegid_cli`) with the staging environment (`CARLEGID_ENGINE_URL`,
  `CARLEGID_CLI_CONFIG`, `CARLEGID_CONFIG` of the copy), so the owner's `~/.config/carlegid/cli.json` was not used.
- Consent prompts on a real pseudo-terminal: `script -qec "<command>" /dev/null` with the answer piped in, and
  `ollama` removed from `PATH` as a second guard, so that even a wrong "yes" could not download anything.
- Base model for training: the scratch Qwen3-1.7B; dataset: 12 chat rows (`{"messages": [...]}`) in one JSONL file.

## UNS-18: the CLI commands, live

| command (staging engine) | exit | time | what happened |
|---|---|---|---|
| `carlegid train --catalog` | 0 | <1 s | base models, datasets, hyperparameters listed |
| `carlegid train --base-model qwen3-1.7b --data tiny --plan` | 0 | 8.5 s | plan: LoRA bf16, 5736 MB of 5959 MB, 2 steps, notes "only 12 examples", "no validation" |
| `carlegid list-checkpoints` | 0 | 0.34 s | "No fine-tuning runs yet." |
| `carlegid train ...` without a terminal, without `--yes` | 2 | <1 s | "not confirmed: add --yes, or run it in a terminal to be asked"; nothing started |
| `carlegid train ...` on a terminal, answer `n` | 2 | 8 s | "Start this fine-tuning run? [y/N] n" then "not confirmed: nothing was started" (after the fix below) |
| `carlegid train ... --yes` (GPU slot) | 1 | 11.5 s / 6.9 s | refused twice, see "Training start refused" below |
| `carlegid run qwen3:1.7b 'reply OK'` (not installed), terminal, answer `no` | 2 | 3 s | size 1.4 GB, licence Apache-2.0, fit "whole on the GPU, context up to 65536", free disk; "Download it? Type yes to agree: no" then "nothing downloaded"; `ollama list` unchanged (after the fix below) |
| same without a terminal | 2 | <1 s | the consent text, then "nothing downloaded: the download is agreed only on a terminal" |
| `carlegid run nosuchmodel:1b x` | 2 | <1 s | consent text with size / licence / fit "unknown"; nothing downloaded |
| `carlegid run qwen3.5:4b "Reply with the single word OK."` | 0 | 25.3 s | "OK"; the installed model reused (no consent text), model load included |
| `carlegid start claude --model qwen3.5:4b -- -p "Reply with the single word OK."` | 0 | 13.5 s | "OK" (Claude Code 2.1.197 through the engine's Anthropic Messages endpoint) |
| `carlegid start pi --model qwen3.5:4b -- -p --no-session "..."` | 0 | 15.1 s | "OK" (pi 1.6.0, CarlEgid's own pi folder) |
| `carlegid start opencode --model qwen3.5:4b -- run "..."` | 0 / timeout | 240 s, 183 s | "OK" printed, but the run ends only minutes later, see "OpenCode is slow to end" |

`carlegid export HANDLE` (plan only) was not run: no run could be trained (below), so there was no handle; its code
path is the same `POST /api/training/runs/{handle}/export` the Training page uses and stays covered by
`tests/unit/app/test_cli_training.py`. The real `run NAME:TAG` download stays out (owner decision 25: every download is
asked each time).

### Bug found and fixed: consent questions never reached a real terminal

`carlegid_cli.turn.tty_prompter` opened `/dev/tty` with `open("/dev/tty", "r+")`. A terminal cannot seek, and Python
refuses a text-mode `r+` file on a non-seekable device (`io.UnsupportedOperation: File or stream is not seekable`,
which is an `OSError`): the function returned `None` on every real terminal. Effect: `carlegid run` on a missing model
always said "the download is agreed only on a terminal", `carlegid train` / `export --run` always said "add --yes",
and the chat / ask turn's permission questions were answered as if no terminal were there. Safe (nothing ran without
consent), but the prompts were dead. Reproduced with Python 3.12.14 (the engine environment) and 3.13.12.

Fix: the terminal is opened twice, once to read and once to write. Test:
`tests/unit/app/test_cli_model_run.py::test_tty_prompter_reads_a_real_terminal` drives the prompter through a real
pseudo-terminal (`os.openpty`), the case that failed. After the fix the live prompts above asked and honoured "no".

### Training start refused on the 8 GB GPU (not fixed here: training area)

Two refusals, both correct by the rules, one of them a mismatch worth a follow-up:

1. First try (11.5 s after the lock): "not enough VRAM: even 4-bit QLoRA with 512 tokens needs about 2352 MB, 1518 MB
   usable": the previous GPU job was still releasing its memory (226 MB used a minute later).
2. Second try, GPU empty (7615 MB free): "the run needs about 10627 MB, 6854 MB of VRAM are usable now ... (with 4126
   MB kept for the chat model qwen3.5:4b, not loaded now)". The admission (`tools/lora.py start`) adds the chat
   model's room (`lease_keeper.chat_room_mb`) to the plan's estimate, but the plan (`train --plan`, `plan_training`)
   chooses the method without that room: it proposes bf16 LoRA at 5736 MB of a 5959 MB budget, which the start then
   refuses. QLoRA (about 2352 MB + 4126 MB = 6478 MB) would have fitted, but the CLI has no way to ask for it.

   Proposal for the training area: give the planner the same budget the admission uses (free VRAM minus the chat
   model's room when it is not loaded), so `--plan` picks QLoRA here and `train` starts what `--plan` showed.
   Until then, on an 8 GB GPU with a 4B chat model, `carlegid train` on a 1.7B base is refused.

### OpenCode is slow to end (not fixed: one sample per variant)

Claude Code and pi answered and exited in 13-15 s; OpenCode printed "OK" but its run lasted 240 s (killed by the step
timeout) and 183 s on a second try (exit 0). OpenCode's log: the title request (`agent=title`, `small=true`) goes out
first, the build request 3 s later, and the build request's answer arrives ~170 s later (2050 input, 375 output tokens).
The engine itself streams and closes a comparable request in 5.5 s (`[DONE]` at once), so the time is spent before or
around the model call, not in the stream. One experiment, OpenCode launched exactly as `carlegid start opencode` does
plus a `small_model` with `reasoning_effort: none` for the title: 109 s instead of 183 s. One sample each, so nothing
is switched on; the remaining ~100 s is unexplained. Next step: one run with the staging engine's debug log, to see
whether the two concurrent requests are serialised behind the title's thinking or the model is reloaded between them
(different `num_ctx`).

### Staging note

The staging engine first waited 300 s before every model load (`residency.external_wait_s`): the live engine keeps an
idle keep-alive connection to the shared Ollama, which `ollama_clients.foreign_requests` counts as "another program
using Ollama" by design. With `external_wait_s: 0` in the staging configuration the same steps ran at once. The staging
tool could set it in its overlay.

## D126: the plan check for the next seed

`harness_ab.py --arms A,L --today-model qwen3.5:9b --big-model qwen3.5:9b --no-adapters --calibrate-only --label
lean-9b --engine http://127.0.0.1:8783` (30 s): guard passed, the engine's ChatBody takes `tool_dialect`,
`tool_dialect_standard_only` and `harness` (no arm dropped), calibration of qwen3.5:9b: generation 41.2 tok/s,
prefill 111 tok/s (1254-token probe, 11.3 s warm: a pessimistic prefill, it probably includes thinking), plan: 16 of
18 tasks x arms A, L in 180 min, about 165 min, about 5.1 min per task and arm.

So the run the task text estimated at 70-80 min does NOT cover all 18 tasks: A and L on all 18 need about 185 min.
The minimal set comparable with the 2026-11-13 seed (micro suite, 8 tasks) is the micro tasks of the harness manifest
(7 of the 8: m01, m02, m04, m05, m06, m07, m08), about 7 x 2 x 5.1 = 72 min, over the 45-minute cap of this wave:
**needs_long_run**.

Command (staging engine started first, inside the GPU lock, with the live-chat check before the start):

    python scripts/eval/harness_ab.py --arms A,L --task micro --today-model qwen3.5:9b --big-model qwen3.5:9b \
        --no-adapters --budget-minutes 85 --label lean-9b-micro --engine http://127.0.0.1:8783

Caveat for that run: the harness guard pauses for chats on the engine it is given (the staging copy); a chat on the
live CarlEgid does not pause it, so the long run must be started when the owner is not chatting (at night), as the
owner's GPU rule asks.

The D126 proposal (tool exposure policy) is written after that run, from its summary.md "Lean verdict" together with
the 2026-11-13 seed (qwen3-coder:30b, micro suite: lean 5/8 vs full 6/8, median 167 s vs 264 s, tokens -40 %, false
done 1 vs 0). The two seeds use different models (30B coder vs 9B general) and different runners (the coding bench vs
the harness A/B), so they are not strictly comparable: the proposal will say so, and will treat agreement in direction
(lean cheaper, not worse on solved tasks) as the signal, never pool the two seeds into one count.
