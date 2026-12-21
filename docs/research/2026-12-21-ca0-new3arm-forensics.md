# Night trial 2026-12-20 (ca0-new3arm, first 12 tasks): where CarlEgid's time went

Plan `eval/plans/ca0-new3arm.yaml`, the first 12 of 19 unseen v2 tasks, qwen3.5:9b on Ollama, 300 s per task,
harness `scripts/bench/coding_vs_openhands.py`, staging clone at commit a7ba927fd (0764; the coding code is the same
as 0765). No model was run for this study: every number below comes from the recorded files, and the fixes were
measured by replaying the recorded steps offline.

## Sources (read only)

All paths are under `~/CarlEgid_staging/ca0-new3arm-r1/`.

| Short name | File |
|---|---|
| ledger | `src/eval/results/ca0-new3arm/new3arm-r1.json` (the `descriptive` block, lines 120-207) |
| campaign | `work/campaign.log` (228 lines) |
| run 1 | `work/bench/runs/20261220_021543` (CarlEgid block 1: v2/06, 11, 13, 15, 16, 17, 20, 22) |
| run 2 | `work/bench/runs/20261220_041718` (CarlEgid block 2: v2/02, 03, 14, 18) |
| trace | `<run>/v2/<task>/traces/*.jsonl`. "CALL n" is the n-th row of type `call`, with `durations_ns`, `prompt_eval_count`, `eval_count` and `prefill_new_tokens` |
| phases | the last row of type `phases` in a trace (`decode_s`, `prefill_s`, `waiting_s` = GPU/admission/model load, `tools_s`, `overhead_s`) |
| waste | `<run>/waste.md` |
| proxy | `work/proxy.jsonl` (the 159 OpenHands calls only) |
| journal | `journalctl -u snap.ollama.listener.service`, 2026-12-20 (llama.cpp slot timings) |

The minimal loop and OpenHands runs keep only `changes.diff` and `check.txt` per task. So the minimal loop can be
compared only through campaign and ledger totals, not call by call (the proxy recorded OpenHands' calls, not the
minimal loop's).

## Headline

| | CarlEgid | OpenHands | minimal loop | source |
|---|---:|---:|---:|---|
| resolved | 4/12 | 5/12 | 3/12 | ledger 145, 203, 173 |
| hit the 300 s cap | 7 | 8 (stop "budget") | 2 | ledger 150, 207-209, 178 |
| median s | 300.0 | 300.8 | 142.5 | ledger 146, 204, 174 |
| model calls | 155 | 159 | 207 | ledger 129, 188, 159 |
| prompt tokens sent | 2,121,476 | 1,742,091 | 794,251 | ledger 139, 197, 167 |
| prompt tokens per call | 13,687 | 10,957 | 3,837 | the two rows above |
| prompt tokens actually read (not from the prefix cache) | 293,369 | n/a | n/a | campaign 54 (186,195) + 210 (107,174) |
| prefill s | 254.9 | 177.9 | 62.8 | ledger 138, 196, 166 |
| generated tokens | 65,589 | 51,430 | 51,385 | ledger 131, 190, 161 |
| decode s | 1,998.0 | 2,890.4 | 1,480.9 | ledger 130, 189, 160 |
| regressions | 2 | 1 | 2 | ledger 144, 202, 172 |

**The headline in one sentence:** CarlEgid's 300 s went to *writing*, not to reading. Decode was 1,998 of 2,892 s
(69%). Prefill was only 254.9 s, because the prefix cache served 86% of the prompt tokens. The extra writing was
mostly the model's own test files and throw-away scripts. On top of that, one runaway step (v2/18) and four context
reloads cost about 340 s.

## Time per task (CarlEgid)

From each task's phases row and its trace (token sinks: sum of `eval_count` per call, grouped by the first tool of
the call; TEST = a path under tests/ or named test_* / *.test.*).

| task | result | wall s | calls | decode s | prefill s (of it reload) | other s | generated | biggest token sinks | min loop | OpenHands |
|---|---|---:|---:|---:|---:|---:|---:|---|---|---|
| 06 shapes_refactor | pass, cap | 300.0 | 16 | 229.7 | 41.8 (17.6) | waiting 53.0 | 7,660 | TEST-edit 3,682, TEST-write 1,644, SRC-write 1,615 | fail 136 s | pass 185.8 s |
| 11 failing_test_slug | false done | 127.4 | 15 | 104.7 | 13.0 | 7.5 | 3,188 | SRC-edit 1,542, answer 815 | fail 133 s | fail 275.9 s |
| 13 write_tests_ledger | fail, cap | 300.0 | 14 | 245.2 | 41.8 (23.1) | 6.4 | 7,269 | TEST-write 4,622, TEST-edit 2,200 | fail 237 s | fail, cap |
| 15 perf_dedup | false done, regression | 142.4 | 9 | 114.1 | 12.2 | 4.7 | 3,981 | SRC-edit 1,639, run_python 894 | fail, regression | fail, cap |
| 16 perf_moving_median | fail, cap | 300.0 | 10 | 180.3 | 10.2 | tools 36.7, in flight 72.9 | 6,392 | run_python 6,274 | fail, 330 s | fail, cap |
| 17 monorepo_geo_units | pass | 124.0 | 17 | 98.9 | 15.7 | 6.9 | 3,586 | SRC-edit 922, read 684 | pass 166 s | fail, cap |
| 20 js_emitter_once_off | fail, cap | 300.0 | 10 | 193.4 | 17.1 | in flight 87.7 | 6,674 | TEST-write 4,023, SRC-edit 1,058 | fail 212 s | fail, cap |
| 22 api_pagination | pass | 214.7 | 13 | 178.0 | 17.8 | 16.6 | 5,439 | TEST-write 2,671, SRC-edit 1,466 | pass 46 s | pass, cap |
| 02 report_dates | pass | 183.8 | 19 | 158.7 | 15.5 | 6.9 | 5,348 | answer 1,467, run_tests 1,166 | pass 64 s | pass 110.4 s |
| 03 inventory_reservations | fail, cap | 300.0 | 17 | 235.7 | 15.2 | 20.0 | 7,891 | run_python 4,550, read 1,416, TEST-write 1,160 | fail, 330 s | **pass**, cap |
| 14 write_tests_js_validators | fail, cap | 300.0 | 12 | 235.5 | 48.0 (42.4) | waiting 9.4 | 7,418 | TEST-write 3,401, TEST-multi_edit 1,831, TEST-edit 1,696 | fail 119 s | fail, cap |
| 18 monorepo_js_money | fail, cap, "regression" | 300.0 | 3 | 24.1 | 6.9 | in flight 268.9 | 743 (+7,833 unseen) | one runaway step | fail 68 s | **pass** 230.7 s |

The pass/fail columns of the other arms come from campaign 61-76 and 137-144 (minimal loop) and 108-132
(OpenHands). Over the 12 tasks, generation went to: test files 29,403 tokens (TEST-write_file 19,517, TEST-edit_file
8,055, TEST-multi_edit 1,831), run_python 12,075, source edits 11,095 (SRC-edit_file 7,816, SRC-write_file 3,279),
read_file 5,302, answers 3,544 and run_tests 2,446. waste (run 1) lines 1-20 has the same picture for block 1:
write_file 38% of the generation time and edit_file 31%.

Solved by another arm and not by CarlEgid: v2/03 and v2/18 (OpenHands). The minimal loop solved nothing that CarlEgid
did not (its 17, 22 and 02 are CarlEgid passes too). CarlEgid alone solved v2/17 against OpenHands and v2/06 against
the minimal loop.

## Causes, by cost

### 1. Tests the task did not ask for (about 480 s of generation)

The acceptance-tests-first note (`engine/coding/verification/acceptance.py`) reached v2/06, 13, 14, 20, 22, 02 and 03
(their first prompts in the traces). The model then wrote full test files: every case of every requirement.

- In the 10 tasks that are not test-writing tasks (all except 13 and 14), 15,653 generated tokens (about 480 s at the
  measured 32.8 tokens/s) went to the model's own test files.
- v2/06 spent 5,326 of its 7,660 tokens on tests (table above). v2/20 spent 4,023 tokens (CALL 2: 1,434 tokens and
  CALL 10: 2,589 tokens, the second at 215.4 s with the cap 85 s away). v2/22 spent 2,830, and its first green test
  run came only at 176.8 s.
- For v2/13 and v2/14 (the request is "write tests for the existing code, the tests must pass on the current code")
  the note told the model to write tests that fail on the current code first, which contradicts the request.

The minimal loop has no such note. It wrote 14,204 fewer tokens in total (ledger 131 vs 161).

### 2. One runaway step: v2/18 (about 260 s)

The fourth step generated 7,833 tokens in 4 min 20 s. In the journal it is task 1654, which started at
04:31:21 and ended at `04:35:41 ... 4m20s POST "/api/chat"`, `stop processing: n_tokens = 17937`, at about 29.5
tokens/s (`print_timing` lines). The 300 s budget ended inside that step (campaign 182: "4 steps ... TIMEOUT").

- Ollama does not stream a tool call's body, so the loop saw 38 tokens and nothing it could judge.
- The steps send no `num_predict`, so nothing stopped the generation either.
- The minimal loop's two timeouts (v2/16 and v2/03, both 330 s with "1 stream errors", campaign 70 and 140) look
  like the same failure: 4 steps and 9,423 / 3,536 tokens in 330 s. The minimal loop has no traces to prove it.

The "regression" of v2/18 is the hidden shop test that expects the new € format. It is incomplete work at the cap,
not broken code: changes.diff holds only the repro test the model wrote first, a test that also used `Deno.test` in
a Node project.

### 3. Context growth reloads (83.1 s measured, about 20 s more in flight)

Six context growths are recorded (`context_grown` events): v2/06 at CALL 10 (32k to 36k), v2/13 twice (36k to 40k
at CALL 12, then 40k to 45k at the end), v2/14 twice (32k to 36k at CALL 8, 36k to 40k at CALL 12) and v2/20 once
(32k to 40k at 215.6 s).

- Each growth changes `num_ctx`, so Ollama reloads the model and reads the whole prompt again: 17.6, 23.1, 19.4 and
  23.0 s for the four measured ones (`load_duration + prompt_eval_duration` of the call after the growth). v2/20's
  growth was for a call still in flight at the cap, about 20.5 s before its first token.
- None of them was needed. The largest real prompt + output of any step in the trial was 26,171 tokens, below
  32,768. For example, v2/06 grew to 36,864 with a real prompt of 18,945 tokens (replay below).
- The cause: the growth trigger (`context_growth.fit`, `required_context(fixed, reply)`) adds the 5,000-token
  working room on every check and also counts the reply reserve that `fixed` already includes. So it grows whenever
  the prompt passes about 32,768 - 5,000 - 2 x reserve.
- Decode speed fell slightly as the context grew: median 34.3 tokens/s at 32k, 30.4 at 36k and 29.7 at 40k (per-call
  `eval_count / eval_duration`). This is a correlation only.

### 4. Draft scripts in place of edits: v2/16 (about 290 s)

v2/16 made 8 run_python calls, 7 of which drafted the requested `moving_median` function inside a script: 6,274
generated tokens (about 180 s of decode) and about 110 s of runs (tools 36.7 s plus the last script in flight).
`sensors/stats.py` was never edited, and changes.diff is empty.

The probe counter (`engine/coding/strategies/probe_scripts.py`, nudge at 2, cap at 3) counts only scripts that
*call* project code. A script that *defines* the function the request names was not a probe for it, so neither the
nudge nor the cap ever fired.

### 5. v2/03: investigation without an edit (OpenHands solved it with a one-line fix)

OpenHands fixed the bug by changing the field to `default_factory=_next_id`. CarlEgid's 17 calls went to 6 file reads,
a repro test (1,160 tokens), 3 debug scripts (run_python 4,550 tokens in total) and 15,360 thinking characters, the
most of any task.

- CALL 10 passed the thinking budget and was asked again with thinking off: 27.3 s lost.
- Two probes were refused after the model had generated 328 and 709 tokens for them (the cap at the 3rd probe).
- The source was never edited.

The probe cap worked as designed. The missing piece is an earlier move from investigating to editing, which is a
strategy question for a GPU A/B, not a fix that can be proven offline.

### 6. The two real failures of judgement

- **v2/15 (a real semantic regression).** The dedup rewrite emits duplicate pairs when both e-mail and phone match.
  The runtime probes ran (2 probed, 0 findings) but never fed a record with both keys equal. The model claimed done:
  "FALSE DONE", campaign 15. The minimal loop also regressed here (campaign 68).
- **v2/11 (false done).** The slug of the Œ ligature edge case was not handled. No arm solved it.

### 7. Smaller items

- **The tail after the first green run.**
  - v2/02: first green at 74.2 s, end at 183.8 s, after a review fix round ended by repetition ("stop: stuck",
    campaign 176).
  - v2/17: 69.9 to 124 s.
  - v2/15: 94.5 to 142 s.
  - v2/22: 176.8 to 214 s, including about 10 s of final_rewrite translation.
- **Thinking is not the difference.** CarlEgid thought on 76 calls: 1,024 s, 49,122 characters. OpenHands thought on
  143 calls with 62,463 characters (proxy `thought_chars`).
- **Prompt content.**
  - The first prompt is 7.4-9.2k tokens (CALL 1 `prompt_eval_count`, e.g. 7,909 in v2/20).
  - The refactor task got a code-review playbook it did not need.
  - v2/06's first prompt carried about 3,000 characters of the user's open to-do items, with sudo commands and the
    staging path. It was the only one of the 12 CarlEgid traces with it, because the reminder is shown once a day.
  - An "[Editing tip] rewrite a small file whole with write_file" note contradicts "write_file only for new files".

## Fairness caveat on the OpenHands arm

From 03:25 to 03:51 Ollama decoded at 2.5-3.5 tokens/s. In the journal: `03:28:14 ... eval time = 70155.46 ms / 182
tokens ... 2.58 tokens per second`, then 2.65, 3.15, 3.18, 3.45, 3.19, 3.10 up to 03:32:54, all on the same slot
with no reload. At 03:25:02 it was still 34.26.

That window holds OpenHands' v2/15, 16, 17, 20 and 22, which ran at 7.1, 3.2, 3.3, 3.0 and 2.9 tokens/s (proxy
`generated / eval_s`) against 22.0-36.4 for its other seven tasks (median of its 12: 25.3). Their completion
tokens in campaign 115-123 are 1,221, 523, 794, 305 and 152, against 3,555-9,981 for the other OpenHands tasks.

The cause is not determined; a CPU-heavy leftover in the OpenHands sandbox is one possibility. Speed came back after
the 03:51 grading. CarlEgid's one win over OpenHands (v2/17) is inside that window, so **5 vs 4 is not a clean
comparison in either direction**. The summary now flags this (fix F below).

## Fixes (branch `coding-forensics-new3arm`)

All fixes add no model call, change no model-facing tool schema, and keep every protection. Each was measured
offline on the recorded steps.

| | fix | setting (default) | offline measure, before -> after |
|---|---|---|---|
| A | The context grows only when the prompt plus the whole reply would not fit. When it does grow, the working room is added; the reply reserve is no longer counted twice. | `performance.grow_when_needed` (true) | Replay of the 143 recorded steps that have a measured prompt: steps whose context grows 4 -> 0. A simulation starting every task at 32,768 gives 1 growth (v2/13, call 14). Measured cost of the 4 avoided reloads: 83.1 s. The old trigger is kept with the setting off. |
| B | Under a real deadline (the caller's time budget: bench, automation, delegated runs), one step writes at most its share of the time left at the measured speed: `num_predict = max(1024, s left x share x tokens/s)`. A cut step takes the existing truncated-call path. | `agent.step_output_cap` (auto = small models), `agent.step_output_time_share` (0.6) | Replay of all 155 steps at 0.6: 0 completed steps would be cut (the closest, v2/13's 4,622-token test file with 290 s left, used 80% of its cap; at 0.5 it would use 96%, too close). v2/18's step would stop at about 4,919 tokens (about 170 s) with about 95 s of budget left, instead of 7,833 tokens and 0 s left. No deadline: options unchanged. |
| C | A script that defines a function the request names (`moving_median`, `def moving_median_v2`) counts as a probe. | `agent.probe_drafts` (auto = small models) | Replay of the tool calls: v2/16 is nudged at tool #3, closed at #4, and #5-#8 are refused (before: no nudge, 8 scripts). No other task changes; v2/03 keeps its recorded nudge, cap and refusals (#9, #10; #11, #15). |
| D | The acceptance-tests-first note is not shown when the request says the new tests must pass on the current code, or asks for a refactor that keeps the behaviour (the existing tests are the criterion). | (always; part of the note's own rules) | The note is skipped for v2/13, v2/14 and v2/06's request text. It is kept for v2/03, v2/20 and a refactor that adds a feature (unit tests). |
| E | **Off, needs a GPU trial:** the note asks for ONE short test of the main behaviour and shows one example. | `agent.acceptance_minimal` (off) | Text only. The 15,653 test tokens of the non-test tasks are the ceiling of the saving. Only a paired run can show the pass rate holds. Listed in `eval/off_status.yaml` as "waiting for its GPU run". |
| F | The bench summary flags the tasks whose decode speed was under half the campaign median (`fairness.slow_decode`), and the log prints a FAIRNESS line. | (reporting only) | Run on this trial's proxy rows (OpenHands only, median 25.3 tokens/s) it flags v2/15, 16, 17, 20 and 22 and nothing else. |
| G | A coding turn gets the to-do reminder only when the user asks what is left. | `agent.coding_no_personal_context` (true) | v2/06's first prompt loses about 3,000 characters. Nothing is marked as mentioned, so the next ordinary chat still reminds the user. |

Large models: B, C and E are `auto` / off, so a large model behaves as before. A changes only when the context
grows, and it applies to every model, because a needless reload costs the same on any model; the old rule stays
behind the setting. D applies to every model, because the old note contradicted the request on any model.

## What this does not settle

- Whether A-D turn into resolved tasks needs a paired GPU run (eval/plans/ca0-new3arm.yaml again, owner's go). The
  offline replays show the time saved, not the outcome.
- The tail after the first green run (v2/02 110 s), the investigation-to-edit switch (v2/03), the probe inputs that
  missed v2/15's case, the think-budget redo (27.3 s in v2/03) and the contradictory editing tip are open. Each one
  is a strategy change to A/B, not a measured bug.
- The minimal loop had no per-call record. A call-by-call comparison with it needs its calls in the proxy next time.
