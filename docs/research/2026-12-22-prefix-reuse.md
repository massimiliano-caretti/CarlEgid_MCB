# Prompt-prefix reuse: what CarlEgid's steps read again, and why (2026-12-22)

Goal (owner, top priority): beat OpenHands at coding with the same 9B model and the same 300 s cap. Decode is about
69% of CarlEgid's wall time (`docs/research/2026-12-22-decode-diet.md`). Prompt reading ("prefill") is a good part
of the rest. Every model call sends the whole prompt again. Ollama/llama.cpp only reuses the KV cache for the part of
the prompt that is unchanged from the previous request. If anything near the start changes, the whole prompt is read
again. This note measures what each step really read, finds what made it read cached tokens again, and fixes the cause
behind one setting, `agent.stable_prefix` (off by default).

No model ran for this note. Everything comes from the recorded files, read by `scripts/bench/prefix_reuse.py`.

## Sources and method

- **Data:** the night trial `~/CarlEgid_staging/ca0-new3arm-r1/`. Only the 12 TUNING tasks of
  `eval/plans/ca0-rematch.yaml` were read: the first look of its task order (v2/17, 11, 22, 06, 15, 13, 20, 16, 02,
  14, 03, 18). The 7 clean tasks (05, 23, 08, 09, 24, 01, 04) and `bench/heldout/` were not read.
- **CarlEgid:** every row of type `call` in `work/bench/runs/20261220_021543` and `20261220_041718`,
  `v2/<task>/traces/*.jsonl`. Each row has:
  - `prompt_eval_count`: the WHOLE prompt. Ollama 0.40 counts cached tokens too: call 2 of v2/11 reports 8,083 tokens
    read in 0.36 s, about 22,000 tokens/s, which is impossible.
  - `durations_ns.prompt_eval_duration`: the time for the part it really read.
  - `load_duration` and `options.num_ctx`.
  - `think`, the flag adaptive thinking chose.
  - `tools_hash`.
  - the request as a diff of the previous one: `shared_prefix` plus the new `messages`.
- **OpenHands:** `work/proxy.jsonl` (`prompt_tokens`, `prompt_s`, `load_s`, `num_ctx`) and `work/proxy_bodies.jsonl`
  (the messages, as a diff from `messages_from`), 158 requests.
- **Minimal loop:** it kept no per-call record, so it appears as totals only: 62.8 s of prefill over 207 calls of
  3.8k tokens.
- **The renderer:** Ollama runs qwen3.5:9b with its built-in Go renderer `qwen3.5`. The manifest says `"renderer":
  "qwen3.5"` and `"runner": "llamacpp"`, and the template is only `{{ .Prompt }}`. The source is
  `model/renderers/qwen35.go`, read from the public repository:
  - the tool definitions come first in the system turn, then the system message;
  - `lastQueryIndex` is the last `user` message that is not a `<tool_response>`;
  - an assistant message gets `<think>\n…\n</think>\n\n` before its content only if
    `isThinking && i > lastQueryIndex`. **`isThinking` is the flag of the CURRENT request.**
- **Speed and excess.** Each call's `delta` is its prompt tokens minus the previous call's: what is new if the previous
  prompt was cached. Reading time is fitted on the "clean" calls (no cause below) as seconds = A + delta / V:
  - CarlEgid: A = 0.07 s, V = 1,335 tokens/s.
  - OpenHands: A = 0.17 s, V = 1,349 tokens/s.

  The rest of a call's measured `prompt_eval_duration` is EXCESS: cached tokens read again.

## 1. The request is already stable; the rendered prompt is not

At the message level, CarlEgid's steps are already a perfect prefix chain:

- on **all 141** non-first step calls, `shared_prefix` equals the previous request's message count;
- the tool list (`tools_hash`) never changes inside a turn;
- the system message never changes inside a turn;
- volatile notes are already appended after the history, as step notes kept in place;
- the tool order is already stable: 17 core tools in a fixed order, then the request's extras, then `recall_context`;
- no per-step timestamp sits early in the prompt. The only clock is the request's own `[Sun 20/12/2026 02:28]`, which
  is fixed for the turn.

So there was nothing to reorder. All the excess comes from three causes the message diff does not show.

## 2. Measured: what each step read (12 tuning tasks)

`python scripts/bench/prefix_reuse.py --carlegid RUN1 RUN2 --openhands WORK --plan ca0-rematch --replay --calls`.

Column meanings:
- **first call s:** the turn's first, cold read.
- **reload s:** a reload, which reads the whole prompt; the load time itself is not counted.
- **after reload:** a render break right after a reload.
- **render s (n):** the think-block render breaks; n is the number of calls.

| task | calls | prompt tokens sent | prompt read s | first call s | reload s (n) | after reload s | render s (n) |
|---|---:|---:|---:|---:|---:|---:|---:|
| v2/06 shapes_refactor | 15 | 256,591 | 41.8 | 5.3 | 13.2 (1) | 13.3 | 0.3 (1) |
| v2/11 failing_test_slug | 15 | 173,413 | 13.0 | 5.2 | 0 | 0 | 1.3 (4) |
| v2/13 write_tests_ledger | 14 | 255,894 | 41.8 | 5.4 | 18.6 (1) | 0 | 4.8 (4) |
| v2/15 perf_dedup | 9 | 94,673 | 12.2 | 4.9 | 0 | 0 | 2.3 (2) |
| v2/16 perf_moving_median | 10 | 107,797 | 10.2 | 4.8 | 0 | 0 | 0.4 (1) |
| v2/17 monorepo_geo_units | 17 | 253,571 | 15.7 | 5.2 | 0 | 0 | 1.3 (4) |
| v2/20 js_emitter_once_off | 10 | 129,847 | 17.1 | 5.1 | 0 | 0 | 3.7 (2) |
| v2/22 api_pagination | 13 | 174,490 | 17.8 | 5.5 | 0 | 0 | 3.6 (4) |
| v2/02 report_dates | 19 | 255,951 | 15.5 | 5.9 | 0 | 0 | 1.1 (3) |
| v2/03 inventory_reservations | 16 | 191,506 | 15.2 | 4.8 | 0 | 0 | 1.5 (3) |
| v2/14 write_tests_js_validators | 12 | 200,528 | 48.0 | 5.8 | 33.0 (2) | 0 | 0 |
| v2/18 monorepo_js_money | 3 | 27,215 | 6.9 | 6.2 | 0 | 0 | 0 |
| **CarlEgid total** | 153 | 2,121,476 | 254.9 | 64.0 | 64.8 (4) | 13.3 | 20.3 (28) |
| **OpenHands total** | 158 | 1,742,091 | 177.9 | 53.6 | 42.5 (2) | 0 | 0 |

These totals are the forensics' own: 2,121,476 prompt tokens and 254.9 s for CarlEgid, 1,742,091 tokens and 177.9 s
for OpenHands.

The 108 clean CarlEgid calls read what was new and nothing more:
- none has more than 0.5 s of excess;
- the median excess is 19 tokens.

OpenHands' only excesses are its two context growths (32,768 → 65,536, about 20-22 s each). On v2/15-22 it also has a
steady 500-1,000 tokens of excess per call. That is the slow-GPU window the forensics already flagged (decode at
2.5-3.5 tokens/s), not a prefix cause.

### Cause A: the thinking switch re-renders the history (28 steps, 20.3 s; new)

Adaptive thinking switches `think` per step: 78 switches in the 12 tasks. The `adaptive_thinking.py` docstring said
the flag "only changes the generation prompt after the last message". That is **false** for qwen3.5. The renderer
draws an (empty) think block before every assistant message after the last user message, but only when the current
request thinks. Two things therefore rewrite every assistant message since the last user message:

- a switch of the flag;
- a user note appended in a thinking step, which moves `lastQueryIndex`.

The backend then reads from the first such message again. qwen3.5 is a hybrid model (most layers are recurrent). Its
cache cannot cut at an arbitrary token. It goes back to a checkpoint taken at the end of an earlier prompt, so the
re-read starts at the end of the prompt that preceded that message.

**The rule predicts the measure.** On the 28 calls it flags, the predicted re-read is 25,285 tokens and the measured
excess is 27,079 tokens (correlation 0.99). On the 22 calls with a predicted re-read of 300+ tokens: 24,308 predicted,
25,751 measured. Examples:

| call | think | new tokens | read s (expected) | predicted re-read | measured excess |
|---|---|---:|---:|---:|---:|
| v2/15 CALL 7 | off → on | 57 | 1.26 (0.12) | 1,577 | 1,520 |
| v2/15 CALL 8 | on → off | 375 | 1.56 (0.36) | 1,634 | 1,600 |
| v2/20 CALL 4 | off → on | 398 | 2.08 (0.37) | 2,313 | 2,280 |
| v2/20 CALL 5 | on → off | 1,812 | 3.40 (1.43) | 2,711 | 2,620 |
| v2/13 CALL 9 | on → off | 2,028 | 3.66 (1.59) | 2,369 | 2,750 |
| v2/22 CALL 9 | on → on, a note appended | 254 | 1.88 (0.27) | 1,925 | 2,160 |

The size of each break is the length of the stretch since the last user-role note. When CarlEgid's own notes (the
recitation every 4 steps, the debugging stages, the turn budget) land often, the break is small. After a few quiet
steps it is 1,500-2,700 tokens.

OpenHands never switches (`think` is unset: the renderer's default, thinking) and sends no user message mid-turn, so
its history renders the same at every step: zero render breaks.

### Cause B: context growth reloads (4 steps, 64.8 s + 18.4 s of loading; already fixed)

Four growths happened: 32,768 → 36,864 on v2/06 and v2/14, and 36,864 → 40,960 on v2/13 and v2/14. Each one reloads
the model (about 4.6 s) and reads the whole prompt again (13-18.6 s).

The candidate tree already fixes this with `performance.grow_when_needed` (on). A step grows only when prompt + tools +
the whole reply would not fit, and then to the size with working room. Its replay on these steps: 4 growths → 0
(`engine/agents/loop/context_growth.py`). Nothing to add here.

### Cause C: a render break right after a reload (1 step, 13.3 s)

v2/06 CALL 11 read all 19,435 tokens again (13.75 s) with no reload of its own. CALL 10 had just reloaded the model
for its growth and was a thinking step. CALL 11 did not think, so Cause A applied. After a fresh load there is no
older checkpoint to go back to, so the backend read everything. It is Cause A again, made 25 times larger by the
reload. With cause B fixed it should not recur, but any genuine growth would repeat it.

### The first call of a turn (64.0 s, 5.3 s per task; not a prefix problem)

CarlEgid's first prompt is 7.4-9.2k tokens, against 6.8k for OpenHands. Across tasks the rendered prompts share their
first ~11,800 characters: the 17 core tools, identical byte for byte. But no first call reused them, and OpenHands' do
not either, although their system prompt and tools are the same in every task.

On the hybrid model a cached prefix that DIVERGES part-way can only be reused up to a checkpoint. Checkpoints sit at
the ends of earlier prompts (7k+ tokens), never at 3k. So reordering the tools cannot help this model across turns:
only a whole previous prompt is reusable. The lever for the first call is a shorter first prompt (item 9 of the
beat-OpenHands study), not reordering.

The same fact matters for real multi-turn chats on qwen3.5. A tool list that changes between turns
(`performance.sticky_extra_tools`) costs a re-read of the WHOLE chat on this model, not only of the part after the
change.

## 3. The fix: `agent.stable_prefix` (off | auto = coding turns | on = every turn; default off)

`engine/agents/loop/stable_prefix.py`, called in `model_call._call_model` right after the step's think flag is known.

When it acts:
- the step thinks;
- its request has an assistant message after its last user message.

What it does: it appends one short user note and keeps it as a step note (`_persist_note`, so every later request
renders it in the same place):

> [Next step] Decide what to do next: another action, or the final answer if the task is done.

Why it works:
- After the note, the last user message is the request's last message, so the renderer draws no think block on any
  history message, whatever the flag.
- Every assistant message is then always rendered bare. The only thing that differs from the cache is the previous
  call's own generated text, at the very end, where a checkpoint exists. This is the cheap case already seen in the
  data: a thinking call that happened to end with a note was followed by clean calls (v2/11 CALL 6, v2/17 CALL 5).

What it does not change:
- No tool schema, no order, no other message.
- The note is sent only when the request does not already end with a user message.
- Without a transcript that keeps step notes (where the note would be dropped at the next step), nothing is done.

The note is model-visible content, about 25 tokens. It is worded to be neutral about finishing ("another action, or
the final answer"), because it lands on the "am I done?" steps too.

Registered like `agent.decode_diet`:
- `config/settings.yaml` and `engine/core/settings/agent_coding.py`;
- `eval/off_status.yaml` ("waiting for its GPU run");
- `eval/trials/coverage_gpu.yaml` and `scripts/trials/screens_code.py` (judged by `eval/plans/ca0-prefix.yaml`, not by
  the screens).

`docs/OFF_FEATURES.md` and `docs/DEPENDENCY_MAP.md` were regenerated, and the judged switches went from 176 to 177.

The false prefix-cache claim in the `adaptive_thinking.py` docstring is corrected. This is documentation only.

## 4. Replay estimate (no model call: `prefix_reuse.py --replay`)

The seconds of prompt reading saved if the note closes every thinking request that needs it. The render and
after-reload excess goes; the notes cost their tokens once at the fitted speed.

| task | prompt read s | render breaks s | after reload s | notes | notes' cost s | net saved s |
|---|---:|---:|---:|---:|---:|---:|
| v2/06 | 41.8 | 0.3 | 13.3 | 3 | 0.1 | 13.5 |
| v2/11 | 13.0 | 1.3 | 0 | 4 | 0.1 | 1.2 |
| v2/13 | 41.8 | 4.8 | 0 | 3 | 0.1 | 4.8 |
| v2/15 | 12.2 | 2.3 | 0 | 1 | 0.0 | 2.3 |
| v2/16 | 10.2 | 0.4 | 0 | 2 | 0.0 | 0.3 |
| v2/17 | 15.7 | 1.3 | 0 | 3 | 0.1 | 1.2 |
| v2/20 | 17.1 | 3.7 | 0 | 1 | 0.0 | 3.7 |
| v2/22 | 17.8 | 3.6 | 0 | 3 | 0.1 | 3.5 |
| v2/02 | 15.5 | 1.1 | 0 | 6 | 0.1 | 1.0 |
| v2/03 | 15.2 | 1.5 | 0 | 2 | 0.0 | 1.5 |
| v2/14 | 48.0 | 0 | 0 | 1 | 0.0 | 0 |
| v2/18 | 6.9 | 0 | 0 | 0 | 0 | 0 |
| **total** | 254.9 | 20.3 | 13.3 | 29 | 0.5 | **33.1** |
| **per task** | 21.2 | 1.7 | 1.1 | 2.4 | 0.0 | **2.8** |

**Estimate:**
- With `performance.grow_when_needed` already removing the reloads, the setting saves about **1.7 s of prompt reading
  per task**: 19.8 s net over 12 tasks.
- It saves 2.8 s per task wherever a context growth still happens, because the reload case (v2/06, 13.3 s) goes too.
- Cause B, already fixed in the tree, is worth about 7 s per task on its own: 83 s of loading and re-reading over the
  12 tasks.

The gain is real, because the mechanism predicts each break to within a few hundred tokens. But it is small: about 1%
of a 300 s cap. It also adds model-visible text on 29 steps, so only a GPU run can say that it does not change
behaviour. The model is a 9B, and a user-role line could nudge it to keep going or to stop. The note's wording is
neutral on that.

Recommendation: run it together with another night's plan, never alone for its own sake.

## 5. The paired plan

`eval/plans/ca0-prefix.yaml` is the rematch plus `agent.stable_prefix="auto"`. It is a separate, optional plan with
the rematch's CarlEgid arm as its "off" and no model call added. It has a REPRODUCE row and a test that it equals the
rematch except for the one setting (`tests/tooling/test_bench_honest.py`). It is NOT LAUNCHED: it runs only on the
owner's word (3.2 h of caps, 4.3 h at the very most). `eval/plans/ca0-ablations.yaml` does not exist in this tree.

Success criteria for the paired run:
- no render breaks in `prefix_reuse.py`;
- no fewer resolved tasks;
- no new false done;
- no more steps per task.

## 6. What this does not settle

- **Checkpoints.** The placement of the llama.cpp runner's checkpoints is inferred from the measures: the re-read
  starts exactly at the end of the prompt that preceded the first re-rendered message. Ollama's runner code was not
  read.
- **Other models.** The rule is the qwen3.5 renderer's. Ollama's other renderers and llama.cpp's Jinja templates
  (llama-server) may draw history think blocks differently. On those the note is harmless, but it may also be useless.
- **The tracker's count.** `PrefillTracker` (`engine/llm/residency/prefill_cache.py`) assumes a full reuse when the
  messages extend. It counts a render break as only `delta` new tokens. On those 28 calls it under-reports the tokens
  read and teaches a too-slow reading speed (v2/15 CALL 7: 57 "new" tokens in 1.26 s). With the setting on the cause
  disappears. A guard for too-slow reads was not added: legitimate CPU-only reads can be that slow.
