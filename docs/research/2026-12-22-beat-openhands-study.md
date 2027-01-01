# Beating OpenHands at coding: a step-by-step study of the night trial (2026-12-22)

Goal (owner, top priority): CarlEgid must beat OpenHands at coding with the same local model (qwen3.5:9b, 8 GB GPU)
on every axis: tasks resolved, wall time, tokens and regressions. The fixes must be general, never tuned to one task.

This study follows the forensics of the same trial (`docs/research/2026-12-21-ca0-new3arm-forensics.md`, fixes A-G).
That document measured where the time went. This one lines up each task's steps against OpenHands' steps and the
minimal loop's steps, and names the step where CarlEgid's path left the path that worked. It also names the general
mechanism behind that step.

No model ran for this study. Everything was read from the recorded files or replayed on the CPU.

## Sources

| Short name | File |
|---|---|
| campaign | `~/CarlEgid_staging/ca0-new3arm-r1/work/campaign.log` (228 lines) |
| forensics | `docs/research/2026-12-21-ca0-new3arm-forensics.md` (the per-task table is on lines 54-67) |
| run 1, run 2 | `work/bench/runs/20261220_021543` (CarlEgid v2/06-22) and `work/bench/runs/20261220_041718` (CarlEgid v2/02-18) |
| CALL n | the n-th row of type `call` in `<run>/v2/<task>/traces/*.jsonl`. Its time is the sum of the `durations_ns` before it. |
| REQ n | the n-th OpenHands request of the task in `work/proxy.jsonl`. The bodies are in `work/proxy_bodies.jsonl`. |
| OH source | `ghcr.io/openhands/agent-canvas:1.46.0` (SDK 1.64.1). The files were copied out with `docker create` + `docker cp`. They were read as ideas only, and nothing was copied. |

Results by arm (forensics line 32): CarlEgid resolved 4 of 12, OpenHands 5 of 12, and the minimal loop 3 of 12.

## 1. Task by task: where CarlEgid left the path that worked

| task | CarlEgid | OpenHands | the divergence step | the general mechanism |
|---|---|---|---|---|
| v2/18 monorepo_js_money | fail, cap (campaign 182) | **pass** at 230.7 s (campaign 133) | **The first prompt.** The request was a feature change: the new behaviour throws `RangeError`, and "perché" here means "so that". It was classified as a bug, so the turn got the debugging protocol and "Reproduction test first". At CALL 3 the model wrote a `Deno.test` reproduction in a Node project. CALL 4 then ran away: 7,833 tokens, unseen (forensics 67). OpenHands made its first `str_replace` on `money.js` at 44 s and updated the existing tests at REQ 25-26. | `is_bug_task` read an error **named as the new behaviour** ("-> RangeError", "must throw RangeError") as an error **reported**. Fixed (commit bf34eaf87). |
| v2/03 inventory_reservations | fail, cap (campaign 178) | **pass** with its last edit at 300 s (campaign 129) | **CALL 11 (154 s).** By this call CarlEgid had seen "Order A ID ORD-00001 = Order B ID ORD-00001", and the search had already shown `models.py:28: field(default=_next_id())`. At that same step the stuck counter fired. Probe #2 and the failing reproduction run had both counted as "no progress". The strategy reset then said "Step back ... do NOT try a variation". The model left the right lead and took a wrong one (exception rollback). The probe cap later refused exactly the `_next_id` probes (CALL 13 and 17). OpenHands first reached "IDs equal" only at REQ 13 (about 248 s), after a 144 s thinking step (REQ 7, 5,119 tokens). | Under the debugging protocol, a run that **confirms the reproduction** moves the protocol forward (REPRODUCE -> HYPOTHESIZE). The stuck counter still counted it as a step without progress. Fixed: a confirmed reproduction is progress (commit bf34eaf87). The other cost, the step-back while the investigation was varied but not repeated, is ranked below (item 7). |
| v2/15 perf_dedup | false done, 1 regression (campaign 15) | fail, cap | **The final answer.** The rewrite emits a pair twice when both e-mail and phone match. The end-of-turn probes ran ("2 probed, 0 findings") on `list[dict]` inputs like `{'abc': 3}`, which have none of the fields the code reads, so old and new agreed. The minimal loop broke the task the same way. | The probes' inputs come from types only, so a record-shaped parameter never meets **colliding fields**. Fixed behind `agent.kept_behaviour_check` (OFF; commit afa8bee7b). |
| v2/02 report_dates | pass, but 183.8 s, "stop: stuck" (campaign 176) | pass at 110.4 s (campaign 127) | **74.2 s (green).** The Intent Contract read "prints the right totals" as an expected output "print `the`". The final gate failed on it and started a review fix round (CALL 13-14). Two strategy resets followed (114.5 s and 143.7 s), then a repetition stop. The minimal loop passed at 64 s (campaign 138). | `commands_of` accepted an unquoted ordinary word after "prints" as an expected value. Fixed: an unquoted value counts only if it looks like a value (a digit, CAPS, true/false/none, punctuation) (commit bf34eaf87). The resets while green are item 4. |
| v2/17 monorepo_geo_units | pass at 124 s (campaign 19) | fail, cap | Misclassified as a bug ("raises ValueError" was the new behaviour). It passed anyway, but strategy resets fired at 78.3 s and 109.9 s, after it was green. | Same as v2/18 (fixed), and the resets while green (item 4). |
| v2/14 write_tests_js_validators | fail, cap (campaign 180) | fail, cap | Got the debugging protocol and reproduction-first because of "errore" in "messaggi di errore", although this is a test-writing task. The test file write cost 3,401 tokens (forensics 66). OpenHands' write cost 4,928, so test writing itself was not the gap. | Same mechanism as v2/18 ("error messages" is a subject, not a report). Fixed. |
| v2/06 shapes_refactor | pass, at the cap (campaign 9) | pass at 185.8 s (campaign 109) | The tests-first notes cost 5,326 tokens (TEST-edit 3,682 + TEST-write 1,644, forensics 56). | Already covered by fix D (no acceptance note for a refactor that keeps the behaviour). |
| v2/22 api_pagination | pass at 214.7 s (campaign 23) | pass, cap | A 2,671-token test file at CALL 2 (85 s). Green at 176.8 s. Started at ctx 40,960, grown during v2/20. | Test-first cost (fix E, OFF). Inherited context (fix A). |
| v2/11 failing_test_slug | false done at 127 s (campaign 11) | fail at 275.9 s | Started at ctx 36,864, inherited from v2/06's growth, which costs about 10% decode speed. No new divergence step was found beyond the forensics. | Fix A should make the growth rare. |
| v2/13 write_tests_ledger | fail, cap | fail, cap | Every arm failed. CarlEgid's test writes were 4,622 + 2,200 tokens (forensics 58). Started at ctx 36,864. | Test writing on a 9B within 300 s. No arm is ahead. |
| v2/20 js_emitter_once_off | fail, cap | fail, cap | Every arm failed. CarlEgid's test write was 4,023 tokens (forensics 62). OpenHands' v2/15-22 window ran at 2.5-3.5 tokens/s (fairness caveat, forensics "slow window"). | Not decidable from this run. |
| v2/16 perf_moving_median | fail, cap | fail, cap | 6,274 tokens of `run_python` drafts (forensics 60). | Fix C (probe_drafts), already released. |

**In short.** OpenHands won two tasks that CarlEgid lost (18 and 03). Each loss has one named step, and both come from
CarlEgid's own guidance firing at the wrong moment:

- on v2/18, the bug protocol on a feature;
- on v2/03, a strategy reset during a lead that was right.

The false done on v2/15 is a third general hole: the probes never fed colliding records. On v2/02 and v2/17 the extra
time comes from resets while the tests were green: 6 of the 8 "several steps in a row made no progress" resets fired
with the tests green and files modified (02 twice, 11 at 108.2 s, 17 twice, 22 at 180.4 s). The other 2 were in v2/03.

### Classification before and after (all 19 tasks of the plan, `is_bug_task`)

| | before | after |
|---|---|---|
| v2/17, v2/14, v2/18 | bug | not a bug |
| v2/11, v2/02, v2/03, v2/01 | bug | bug (unchanged, correct) |
| v2/24 "Trova il problema e correggilo" | not a bug | not a bug: a real miss, **deliberately left**. v2/24 is one of the 7 clean tasks of the rematch, and changing the detector for it would tune on the test set. |
| the other 12 | not a bug | not a bug |

Expected outputs read from the 48 bench prompts (`commands_of`): 1 before (v2/02 -> "the", false), 0 after.

## 2. OpenHands' design against CarlEgid's (read from the image)

**What OpenHands does that CarlEgid does not:**

- **Five tools only.** These are `terminal` (persistent, with a soft no-change timeout and C-c), `file_editor` (view
  with `cat -n`, create, `str_replace`, insert, `undo_edit`, and a snippet shown after each edit), `task_tracker`,
  `finish` and `switch_llm`. The system prompt is about 16k characters, and the first prompt about 6.8k tokens.
- **No imposed procedure.** There is no test-first rule, no debugging stages, no probe cap and no review round. A
  clear feature request goes straight to the edit (v2/18: 44 s).
- **Stuck detection on identical repeats only** (`openhands/sdk/conversation/stuck_detector.py`):
  - 4 identical action+observation pairs;
  - 3 identical errors, which gives one nudge;
  - 3 monologues in a row;
  - a 6-step alternating pattern.

  A varied investigation is never interrupted (v2/03).
- **Short inline probes** (`python3 -c ...`). CarlEgid's debug scripts on v2/03 were 1,400, 727 and 1,386 tokens.
- **A condenser** (LLMSummarizingCondenser, max 240 events, keeps the first 2). In 300 s it never triggered, so it
  is irrelevant at this budget.
- **Fewer prompt tokens per call:** about 11.0k, against CarlEgid's 13.7k (forensics 37). Prefill took 177.9 s
  against 254.9 s over 12 tasks (forensics 39), a difference of about 6 s per task.

**What CarlEgid does that OpenHands does not:**

- the test-first and acceptance notes;
- the debugging protocol;
- the Intent Contract with the final gate's command checks;
- the runtime probes (edge, complexity, old-vs-new);
- the review rounds;
- the step-back resets and the probe cap;
- the claim checker. Of the 4 done claims it judged, 2 were verified and passed, and 2 were verified and FAILED
  (campaign 218). OpenHands claimed done on 2 of 12 and none was a false done (campaign 221).

These guards are CarlEgid's edge on larger tasks. This trial shows their cost when they fire on the wrong kind of
request or at the wrong moment. The fixes below make them fire on the right requests. They remove none of the guards.

**Public ideas, compared:**

| idea | in CarlEgid already? | worth it on a 9B in 300 s? |
|---|---|---|
| SWE-agent's agent-computer interface: a windowed viewer, capped search, an edit refused when it breaks the syntax | yes: `engine/coding/analysis/edit_lint.py`, the capped search and read tools | nothing to add |
| Agentless: localize, sample several patches, filter them with a reproduction test, rank with the regression tests | yes: `engine/coding/strategies/agentless.py` | sampling means more model calls, too slow at about 25 tokens/s |
| Aider: a repository map, lint and tests after each edit, an architect/editor split | the map yes (`engine/coding/analysis/code_map.py`), lint and tests yes; the split costs a second call | no |
| OpenHands' condenser | yes, as a mid-turn task-state compaction (`engine/agents/loop/task_state_compactor.py`) | never reached in 300 s |
| OpenHands' stuck detector (identical repeats only) | CarlEgid counts any step with no new successful call | **yes, partly: item 7** |
| Rust / Triton / C for a hot path | — | not now. About two thirds of the wall time is the model's decode inside Ollama/llama.cpp (forensics 41: 1,998 s of decode). Python's own overhead is a few seconds per task. The only lever is fewer generated tokens and fewer wrong turns. |

## 3. The changes, ranked by expected resolved tasks per hour on a 9B

| # | change | evidence | cost | state |
|---|---|---|---|---|
| 1 | An error named as the new behaviour is a spec, not a bug report | v2/18 (an OpenHands-only pass), v2/14, v2/17 | none (a regex) | **done, on** (bf34eaf87) |
| 2 | A confirmed reproduction is progress for the stuck counter | v2/03 (an OpenHands-only pass): the reset at CALL 11 | none | **done, on** (bf34eaf87) |
| 3 | No expected output from prose after "prints" | v2/02: a false gate failure, a review round and 110 s of tail | none | **done, on** (bf34eaf87) |
| 4 | Finish when green instead of stepping back (`agent.finish_when_green`, existing) | 6 of 8 resets fired while green | none; one note | OFF. Its screen was confounded ("no gain" at a broken probe metric); it is an arm of the rematch |
| 5 | Colliding-record probes for speed-ups and refactors that keep the results (`agent.kept_behaviour_check`) | v2/15's false done and regression, in two arms | no model call; one fix round when a change is found | **done, OFF** (afa8bee7b), an arm of the rematch |
| 6 | One short acceptance test (`agent.acceptance_minimal`, fix E) | 15,653 test tokens on non-test tasks (forensics) | none | OFF, an arm of the rematch |
| 7 | Under the debugging protocol, hand the stuck decision to the probe counter (repeat-based, like OpenHands) instead of a step-back after 3 varied steps | v2/03 | none | candidate, not implemented: needs an A/B. Its only witness is v2/03, now partly covered by #2 |
| 8 | Skip the step-back reset whenever the tests are green, even with #4 off | the same 6 resets | none | wait for #4's rematch result: #4 covers it |
| 9 | Shrink the prompt (13.7k vs 11.0k tokens per call) | about 6 s per task of prefill | none | low |
| 10 | The think-budget redo (27.3 s on v2/03) | one task | none | low; needs more cases |
| 11 | Suggest the actual value for a failing assertion in test-writing tasks (v2/13, 14, 20) | three all-arm failures | **grows a tool's output contract** | STOPPED by the brief's rule: needs the owner's OK on schema tokens. It was not written, so there is no count. |
| 12 | Bug-pattern lint (ruff B/RUF) to catch `field(default=f())` | v2/03 | none | dropped: ruff 0.16.10 flagged nothing on the bench repos, not even v2/03's `field(default=_next_id())` |

## 4. What was implemented, and the offline measures

**Commit bf34eaf87 (bug fixes, on by default):**

- `engine/agents/modes/debug_mode/detection.py`. `SPEC_ERRORS` removes the errors named as the behaviour to build
  before the bug words are read:
  - "-> XError";
  - "must/should/deve raise XError";
  - "otherwise / any other / invalid ... raises XError";
  - "error messages", "messaggi di errore", "casi di errore", "every error case".

  Measure: on the 19 plan tasks, 17, 14 and 18 go from bug to not a bug. No other task changes.
- `engine/agents/modes/debug_mode/sessions.py`: when an observed call moves the protocol out of REPRODUCE, the step
  counts as progress (`loop._step_progress = True`). Covered by a unit test.
- `engine/agents/intent/detectors.py`: an unquoted value after "prints / should print" counts only if it looks like a
  value. Measure: expected outputs over the 48 bench prompts go from 1 (false) to 0. Quoted values and values like
  `PASSED`, `hello-world` and `True` are kept (tests).
- Tests: `tests/unit/agents/modes/test_bug_task_spec_errors.py` and new asserts in
  `tests/unit/agents/intent/test_intent_contract.py`.

**Commit afa8bee7b: `agent.kept_behaviour_check` (off | auto | on, default off):**

- `engine/coding/assist/probes/records.py` reads the constant keys the changed module takes from mappings
  (`x.get("k")`, `x["k"]`, at most 4). It builds 7-8 records from them, by field name (an e-mail looks like one, a
  phone like one, an id is an int):
  - two distinct records;
  - one record per field that collides with the first;
  - a full duplicate;
  - a record with a missing field;
  - a record whose value is re-spelt in capitals with spaces.

  Each `list[dict]` parameter gets one case with these records. A crash on them never blocks, because they are not
  typed inputs.
- `engine/coding/assist/probes/kept_behaviour.py`: when the setting is on, the request is a speed-up or a refactor
  that keeps the results, and it is not a bug report, an old -> new change blocks the final answer. The model must
  fix the code or say why the old result was wrong. Otherwise everything stays as before: typed crashes block, and
  behaviour changes are information.
- Offline replay of every recorded Python diff of the trial, with the record inputs off and then on:
  - CarlEgid's v2/15 diff: behaviour changes 0 -> 1 (`find_duplicates` on the 7 records emits `(0, 4)` twice);
  - the minimal loop's v2/15 diff: 0 -> 1;
  - every other diff (CarlEgid, minimal loop, OpenHands: 06, 11, 13, 17, 22, 02, 03): unchanged. Their existing
    changes (11, 22) are on requests that do not keep the behaviour, so they stay information.
- The requests that switch it on, among the bench tasks: v2/06, 07, 15 and 16, and the micro suite's 03 and 08.
- Registered in `eval/off_status.yaml`, `eval/trials/coverage_gpu.yaml`, `scripts/trials/screens_code.py` (judged by
  the rematch, not by the screens) and `docs/OFF_FEATURES.md`.
- Tests: `tests/unit/coding/assist/probes/test_kept_behaviour.py`. It covers the keys, the population, the cases and
  the activation, and runs a real differential probe on a v2/15-shaped rewrite: 0 changes without the records, 1 with
  them.

**Commit 39a1e1c52: the rematch plan `eval/plans/ca0-rematch.yaml` (NOT launched):**

- The run is CarlEgid against OpenHands on ca0-new3arm's 19 tasks, in the same order, with looks at 12 and 19.
- The settings under trial are written into the staging copy through the harness's new `frozen.carlegid_sets`:
  `agent.finish_when_green=true`, `agent.acceptance_minimal="auto"` and `agent.kept_behaviour_check="auto"`.
  "auto" means the small size class, which includes qwen3.5:9b.
- Honesty: the 12 tasks studied here are named as the tuning set. The 7 never-run tasks (05, 23, 08, 09, 24, 01, 04)
  are the clean test and are reported apart.
- Dry run (`python scripts/bench/coding_vs_openhands.py --plan ca0-rematch --dry-run`):
  - 3.2 h of caps;
  - **4.3 h at the very most**: 240 s to start + 19 x 2 x 300 s + 19 x (120 + 90) s of stop grace = 15,630 s;
  - look 1 is reached in 2.8 h at most;
  - it fits the owner's 5 h limit.
- The three-arm variant (with the minimal loop) would be 6.6 h, like ca0-new3arm, and does not fit.

No model-facing tool schema changed, no tool was added, and no protection or permission was weakened. Every file is
under 600 lines (`engine/coding/assist/loop_hooks.py`: 596).

## 5. What this does not settle

- Whether items 1-6 turn into resolved tasks needs the rematch on the GPU (owner's go). The offline measures show that
  the wrong turns no longer happen at the recorded steps, not that the model then takes the right one.
- The OFF settings' "off" reference in the rematch is the night trial's CarlEgid arm. It ran on the same tasks, model
  and cap, but not at the same time, so their verdict is evidence for the owner, not an automatic adoption.
- v2/24's bug wording is still not detected. It is left alone so that the clean test stays clean.
- The OpenHands slow window (2.5-3.5 tokens/s on v2/15-22) is still unexplained. The rematch's fairness line will show
  whether it repeats.

## 6. Follow-up: the decode diet

Decode was 69% of CarlEgid's wall time. `docs/research/2026-12-22-decode-diet.md` splits the generated tokens of the
same 12 tuning tasks by kind (`scripts/bench/decode_diet.py`). 7,099 tokens (18.8 s per task) were edit lines written
twice, and 1,071 tokens were one-line narration. Both are cut behind `agent.decode_diet` (OFF), which is judged by
`eval/plans/ca0-diet.yaml` (not launched).

## 7. Follow-up: prompt-prefix reuse

`docs/research/2026-12-22-prefix-reuse.md` (`scripts/bench/prefix_reuse.py`) checks what each step of the same 12
tuning tasks read again from the prompt cache. CarlEgid's requests were already a perfect prefix chain. But Ollama's
qwen3.5 renderer draws think blocks on the history only when the current request thinks, so 28 steps re-read 27,000
cached tokens after a thinking switch (20.3 s). One more step re-read the whole prompt after a reload (13.3 s). The
fix is behind `agent.stable_prefix` (OFF): a short note closes a thinking step's request. It saves about 1.7 s per
task and is judged by `eval/plans/ca0-prefix.yaml` (not launched). The four context reloads (83 s) were already fixed
by `performance.grow_when_needed`.
