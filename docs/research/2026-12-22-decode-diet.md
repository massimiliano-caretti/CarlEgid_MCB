# Decode diet: where CarlEgid's generated tokens go, and which ones can go (2026-12-22)

Goal (owner, top priority): beat OpenHands at coding with the same 9B model and the same 300 s cap. The study
`docs/research/2026-12-22-beat-openhands-study.md` and the forensics `docs/research/2026-12-21-ca0-new3arm-forensics.md`
found that decode (the tokens the model writes) was 69% of CarlEgid's wall time in the night trial. At about 30
tokens/s every useless token is a second out of the cap. This note measures what the tokens were, picks the cuts that
cannot hurt correctness, and puts them behind one setting, `agent.decode_diet` (off by default).

No model ran for this note. Everything comes from the recorded files, read by `scripts/bench/decode_diet.py`.

## Sources and method

- **Data:** the night trial `~/CarlEgid_staging/ca0-new3arm-r1/`, only the 12 TUNING tasks of
  `eval/plans/ca0-rematch.yaml` (v2/17, 11, 22, 06, 15, 13, 20, 16, 02, 14, 03, 18). The 7 clean tasks (05, 23, 08,
  09, 24, 01, 04) and `bench/heldout/` were not read.
- **CarlEgid:** every row of type `call` in `work/bench/runs/20261220_021543` and `20261220_041718`,
  `v2/<task>/traces/*.jsonl`. Each row has `eval_count`, `eval_duration`, `thinking_chars`, `content_chars` and the
  tool calls with their arguments. The `think` event before each call gives its reason.
- **OpenHands:** `work/proxy.jsonl` (generated tokens, `eval_s`, `thought_chars`) and `work/proxy_bodies.jsonl` (the
  reply: content and tool calls), 158 requests.
- **Minimal loop:** it kept no per-call record (forensics, "Sources"), so it appears as totals only (ledger lines
  159-167).
- **Splitting a call's tokens.** `eval_count` is split over the call's parts. Each tool call gets a fixed share for its
  tags, and the rest goes in proportion to the characters weighted by tokens per character. The weights are a
  least-squares fit of `eval_count` on the 155 CarlEgid calls (R² 0.99):
  - 31 tokens per tool call;
  - thinking 3.6 characters per token;
  - prose 3.3;
  - code and file text 4.0.

  Seconds are tokens at each call's own measured speed (`eval_count / eval_duration`).
- **Edits.** An edit's needed part is its changed lines on both sides, plus one unchanged anchor line on each side of
  each change. The rest of old_text and new_text is **re-sent**: lines copied from the file and written again unchanged
  (`engine/coding/assist/decode_diet.edit_cost`, the same code the setting uses).

## 1. What the tokens were (12 tuning tasks)

| kind | CarlEgid tokens | CarlEgid decode s | s per task | OpenHands tokens | what it is |
|---|---:|---:|---:|---:|---|
| new test files (write_file) | 15,190 | 464.1 | 38.7 | 8,022 | the model's own tests |
| thinking | 13,310 | 402.9 | 33.6 | 17,763 | reasoning before a step (by reason below) |
| **edit lines re-sent unchanged** | **7,099** | **225.1** | **18.8** | 4,224 | old_text copied from the file + the same lines again in new_text |
| scripts (run_python / shell) | 6,723 | 194.2 | 16.2 | 3,781 | v2/16's drafts 4,366 |
| prose, reasoning (≥ 200 characters) | 6,084 | 179.2 | 14.9 | 288 | plans, hypotheses and findings next to a tool call |
| edit lines needed | 5,220 | 168.1 | 14.0 | 6,396 | the change itself + 1 anchor line per side |
| tool-call tags | 4,991 | 152.5 | 12.7 | 4,898 | 31 tokens per call |
| whole-file rewrites | 3,414 | 100.8 | 8.4 | 0 | write_file over a file already read |
| answers | 1,702 | 53.4 | 4.4 | 0 | final reports, including the ones a gate sent back |
| other arguments | 1,119 | 33.9 | 2.8 | 5,357 | paths, test selections (OpenHands: the `summary` of every command) |
| **prose, narration (< 200 characters)** | **1,071** | **33.8** | **2.8** | 210 | "Now let me run the tests:" |
| new source files | 481 | 14.2 | 1.2 | 490 | |
| **total** | **66,403** | **2,021.9** | **168.5** | **51,430** | minimal loop: 51,385 tokens, 1,480.9 s (totals only) |

The CarlEgid total includes one call that the thinking budget stopped on v2/03 (814 tokens, about 24 s). The trace
records no `eval_count` for it, so its thinking is counted at the task's median speed. Without it the total is
65,589, as in the ledger. OpenHands' decode seconds are not compared here: its v2/15-22 window ran at 2.5-3.5
tokens/s (forensics, fairness caveat), so its tokens are the fair figure.

**Thinking by the reason adaptive thinking gave** (`engine/agents/loop/adaptive_thinking.py`):

| reason | tokens | decode s |
|---|---:|---:|
| after failing tests | 3,567 | 108.4 |
| after a strategy reset | 2,727 | 82.4 |
| no progress in the last steps | 2,510 | 76.5 |
| first step: localization and plan | 1,074 | 32.9 |
| stopped by the thinking budget (asked again without thinking) | 814 | 23.9 |
| final verification after the tests (green) | 787 | 23.0 |
| after a failed tool result | 1,173 | 36.5 |
| re-plan after 4 quick steps | 634 | 18.6 |
| verification / fix round | 23 | 0.8 |

**No step classed "mechanical" thought:** the 81 steps after a successful read, edit, write, script or search all
ran with thinking off. CarlEgid's thinking (13.3k tokens) is already lighter than OpenHands' (17.8k), and all of it sits on steps where a
decision is made.

**Per task (tokens):**

| task | CarlEgid tokens (decode s) | thinking | file writes | edit re-sent | edit needed | prose | answer | script | args + tags | OpenHands tokens |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| v2/02 report_dates | 5,348 (159) | 2,820 | 589 | 0 | 86 | 406 | 630 | 136 | 680 | 3,555 |
| v2/03 inventory_reservations | 8,705 (260) | 4,177 | 1,000 | 0 | 0 | 1,283 | 0 | 1,356 | 889 | 10,235 |
| v2/06 shapes_refactor | 7,660 (230) | 273 | 2,769 | **3,444** | 417 | 123 | 0 | 0 | 634 | 4,606 |
| v2/11 failing_test_slug | 3,188 (105) | 1,274 | 0 | 301 | 459 | 223 | 329 | 116 | 486 | 5,369 |
| v2/13 write_tests_ledger | 7,269 (245) | 165 | 4,479 | **1,230** | 431 | 412 | 0 | 0 | 552 | 7,562 |
| v2/14 write_tests_js_validators | 7,418 (235) | 266 | 3,052 | **1,480** | 1,319 | 867 | 0 | 0 | 434 | 8,984 |
| v2/15 perf_dedup | 3,981 (114) | 1,076 | 638 | 232 | 508 | 260 | 258 | 736 | 273 | 1,469 |
| v2/16 perf_moving_median | 6,392 (180) | 598 | 0 | 0 | 0 | 1,082 | 0 | 4,366 | 346 | 874 |
| v2/17 monorepo_geo_units | 3,586 (99) | 899 | 366 | 0 | 621 | 743 | 177 | 11 | 769 | 1,483 |
| v2/18 monorepo_js_money | 743 (24) + 7,833 unseen | 27 | 474 | 0 | 0 | 96 | 0 | 0 | 145 | 5,908 |
| v2/20 js_emitter_once_off | 6,674 (193) | 747 | 3,277 | 154 | 747 | 1,348 | 0 | 0 | 401 | 626 |
| v2/22 api_pagination | 5,439 (178) | 989 | 2,441 | 257 | 632 | 312 | 308 | 0 | 501 | 759 |

The single largest re-sent edit is v2/06 CALL 3. edit_file got the whole 198-line test file as old_text and again as
new_text, to change 48 characters: 3,212 tokens, 90.8 s, with the 300 s cap reached at the end of that task. In
v2/13 and v2/14 (writing tests), each fix of an assertion re-sent 6-16 lines around it, and v2/14's multi_edit re-sent
43 lines over 9 items.

## 2. The cuts, evaluated

| candidate | decode s per task at stake | verdict |
|---|---:|---|
| Test files the task did not ask for | 38.7 (15,190 tokens) | **already covered**: fix D (on) and `agent.acceptance_minimal` (fix E, OFF, an arm of the rematch) |
| v2/18's unseen runaway step | 7,833 tokens, about 260 s on one task | **already covered**: `agent.step_output_cap` (fix B, auto) |
| v2/16's draft scripts | 4,366 tokens | **already covered**: `agent.probe_drafts` (fix C, auto) |
| Thinking off on mechanical steps (reads, edits, writes) | 0 | **already in place**: adaptive thinking. The thinking left is on decision steps and is not cut. |
| Thinking capped on the green-tests step | 1.9 | not cut. It is the "am I done?" judgement, a false-done risk; `agent.finish_when_green` (an arm of the rematch) covers the tail. |
| A short final summary | 4.4 (all answers) | **already in place**: the coding method's rule 10 ("Final answer, SHORT"). The 8 answers average about 210 tokens, and some of them are answers a gate sent back. |
| Prose plans and hypotheses next to tool calls | 14.9 | **not cut**. This is the model's visible reasoning on steps that do not think, and the debugging protocol asks for written hypotheses. Removing it could hurt correctness. |
| Whole-file rewrites | 8.4 | not cut. These are mostly new content (v2/06's refactor rewrote every shape class). The block-format tip asks for them on small files, where an edit would cost old + new. |
| The final report's translation (v2/22, about 10 s, not a step call) | 0.8 | not cut: it is the person's language. |
| Tool-call tags | 12.7 | fixed: 31 tokens per call; only fewer calls reduce it |
| **Edit lines re-sent unchanged** | **18.8** | **cut: `agent.decode_diet`** (tip + note) |
| **One-line narration before a tool call** | **2.8** | **cut: `agent.decode_diet`** (the same sentence of the tip) |

## 3. The setting: `agent.decode_diet` (off | auto = small models | on; default off)

`engine/coding/assist/decode_diet.py`. No tool schema changes, no edit is refused or changed, and no protection is
touched.

- **The editing tip** (`engine/coding/assist/edit_format.py`). It is the model's sticky per-chat note, so the prompt
  prefix stays stable. It gets one sentence (about 80 tokens, read from the prefix cache after the first step):
  > Every token you write costs time: in edit_file / multi_edit, old_text = only the lines that change plus one
  > unique line next to them, never a whole file, and new_text = those same lines as they must become; do not narrate a
  > tool call before making it ("Now let me run the tests").

  The anchored form HEAD[upto]TAIL, which `edit_file` already supports, is deliberately **not** suggested.
  It replaces the whole span with new_text, so a lean new_text would delete the rest of the span. new_text always
  repeats the anchor lines, or the edit would delete them.
- **The edit-size note** (`after_call`, hooked in `engine/agents/loop/tools.py` next to `edit_claims.observe`). It is
  given after an edit_file or multi_edit that re-sent at least 8 unchanged lines (beyond the anchors) **and** at least
  150 tokens for them. A refused edit counts too, because the waste was already written. It is given at most twice per
  turn and is about 60 tokens. A `decode_diet` event goes to the trace:
  > [Edit size] Your last edit re-sent 193 unchanged lines (about 2,927 tokens written twice, in old_text and again in
  > new_text). Next edits: old_text = only the lines that change plus one unique line next to them, new_text = those
  > same lines as they must become.
- Registered in `config/settings.yaml`, `engine/core/settings/agent_coding.py`, `eval/off_status.yaml` ("waiting for
  its GPU run"), `eval/trials/coverage_gpu.yaml` and `scripts/trials/screens_code.py` (judged by
  `eval/plans/ca0-diet.yaml`, not by the screens). `docs/OFF_FEATURES.md` and `docs/DEPENDENCY_MAP.md` were
  regenerated, and the judged switches went from 175 to 176.

### Replay estimate (no model call: `python scripts/bench/decode_diet.py --carlegid RUN1 RUN2 --replay`)

The table gives the decode seconds saved if the model follows the diet.

- **edits, tip:** every edit is lean from the first one.
- **edits, note only:** only the edits after the first one that gets the note.
- **2 anchors:** the same, keeping two unchanged lines on each side instead of one (more conservative).

| task | decode s | edits, tip | (2 anchors) | edits, note only | (2 anchors) | narration |
|---|---:|---:|---:|---:|---:|---:|
| v2/02 | 158.7 | 0.0 | 0.0 | 0.0 | 0.0 | 1.3 |
| v2/03 | 259.6 | 0.0 | 0.0 | 0.0 | 0.0 | 2.4 |
| v2/06 | 229.7 | 101.2 | 96.2 | 13.3 | 10.3 | 3.6 |
| v2/11 | 104.6 | 9.9 | 5.9 | 0.0 | 0.0 | 0.0 |
| v2/13 | 245.2 | 42.4 | 35.0 | 31.7 | 26.5 | 6.0 |
| v2/14 | 235.5 | 52.1 | 38.8 | 20.0 | 15.5 | 3.2 |
| v2/15 | 114.1 | 6.7 | 1.8 | 0.0 | 0.0 | 3.4 |
| v2/16 | 180.3 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |
| v2/17 | 98.9 | 0.0 | 0.0 | 0.0 | 0.0 | 3.5 |
| v2/18 | 24.1 | 0.0 | 0.0 | 0.0 | 0.0 | 3.0 |
| v2/20 | 193.4 | 4.3 | 2.6 | 0.0 | 0.0 | 3.4 |
| v2/22 | 178.0 | 8.6 | 5.8 | 0.0 | 0.0 | 3.9 |
| **per task** | **168.5** | **18.8** | **15.5** | **5.4** | **4.4** | **2.8** |

**Reading it:**

- If the model follows the tip, the ceiling is about **21.6 s of decode per task**: 18.8 from edits plus 2.8 from
  narration, or 18.3 s with two anchor lines. That is about 13% of CarlEgid's decode.
- If it follows only the note, the floor is about **5 s per task**.
- The gain sits where the cap bites. v2/06 passed exactly at the cap, and the tip alone gives it back about 100 s.
  v2/13 and v2/14 failed at the cap, and get 30-50 s back.
- The note fires 8 times, on 5 of the 12 tasks (twice on v2/06, 13 and 14, once on v2/15 and 22), and never on a
  lean edit. v2/11's and v2/20's re-sends stay under 150 tokens.
- Shorter edits also shrink every later prompt a little (less history to prefill) and push the context growth
  further away. That is not counted here.

**Risks, and what the GPU run must show.**

- A shorter old_text can be ambiguous. edit_file then refuses it and lists the occurrences, which costs one more step
  of about 2-5 s.
- The plan therefore watches failed edits per task next to the edit tokens.
- The model may also over-apply "no narration" to its reasoning prose. The sentence names only narration of a tool
  call, and thinking and plans are not mentioned. Whether a 9B keeps that distinction is a GPU question.

## 4. The plan: `eval/plans/ca0-diet.yaml` (NOT launched)

- It is the rematch plus `agent.decode_diet="auto"`, built like `ca0-nbest` and `ca0-second`. The arms, tasks, order,
  looks, model, cap and grading are unchanged.
- It runs after the rematch, whose CarlEgid arm is its "off".
- Dry run: 3.2 h of caps, 4.3 h at the very most, so it fits the owner's 5 h limit.
- Its row is in `eval/REPRODUCE.md`, and `tests/tooling/test_bench_honest.py` checks that it equals the rematch except
  for the one setting.

## 5. What this does not settle

- Whether a 9B follows the tip and the note, and how often, needs the GPU run. The replay shows the ceiling and the
  floor, not the compliance.
- The re-sent edit tokens of OpenHands (4,224) show the same habit in the same model. A lean CarlEgid would be ahead
  there, but only the run can tell whether the seconds turn into resolved tasks.
- No hot path was rewritten in another language. The time is in the model's decode inside Ollama, and the replay's
  Python cost is milliseconds per edit (one `difflib` diff of the edit's own text).
