# Coding failures of 2026-12-23/24: causes, counts and fixes

Date: 2026-12-24. Data, read only: the five dev nights `~/CarlEgid_staging/ca0-{prefix,promptdiet,testwrite,nbest,second}-d1223e`
(CarlEgid vs OpenHands Agent Canvas 1.46.0, qwen3.5:9b through Ollama, RTX 3070 Laptop 8 GB, 300 s per task, the 19 v2
dev tasks), raw per-call traces (`bench/runs/*/v2/*/traces/*.jsonl`), `results.jsonl` and OpenHands' proxy logs. The
held-out suites (`code-unseen16`, `bench/heldout`) were not opened. No GPU was used and no bench was run.

## 1. Where the 300 s go

| | CarlEgid (95 task runs) | OpenHands (95 task runs) |
|---|---:|---:|
| Model calls | 1,277 | 1,639 |
| Prompt tokens per call | 12,564 | 11,271 |
| New (non-cached) prompt tokens per call | 1,223 (90 % prefix-cache hits) | n/a |
| Generated tokens per call | 349 | 328 |
| Prompt reading, all calls | 1,425 s (1,096 tokens/s) | 1,552 s |
| Generation, all calls | 15,630 s (28.5 tokens/s) | 18,528 s (29.1 tokens/s) |
| Share of CarlEgid's wall time | prefill 6.8 %, generation 75 % | |

Prefill is not the bottleneck: the prefix cache already serves 90 % of every prompt, and the two agents send prompts of
the same size. Both are generation-bound, at the same speed. What decides a task is how many of the ~8,500 tokens a
task can generate in 300 s are wasted. Work on prompt size (prompt_diet, stable_prefix) can win a few seconds per task
at most. Cutting wasted generation is what pays.

The nights differ by much more than their settings did. The same configuration scored 7 to 12 of 19, and its median
decoding speed moved from about 22 to 38 tokens/s. On `promptdiet` and `second`, another resident model was loaded or
the GPU was shared (`gpu_busy`; one `slow_mode` event: "only 88 % of the model is in GPU memory", 9.5 tokens/s). Across
the five nights, CarlEgid and OpenHands resolved the same total: 47 of 95 each.

## 2. Failures by root cause (48 failed CarlEgid runs)

Each failure has one primary cause, picked by this priority: the first rule that matches its trace. "OH" counts the
runs where OpenHands resolved the same task on the same night.

| Primary cause | Fails | OH | Example | What the trace shows |
|---|---:|---:|---|---|
| One huge generation: a call cut at the output limit with no tool call, or a single call ≥ 90 s | 16 | 2 | v2/13 prefix: one write_file of a test file, 6,019 tokens / 170 s, cut, nothing kept; the generic nudge, then cut again at 2,390 tokens (79 s) | 12 failures and 0 passes have a call ≥ 90 s. Ollama streams no part of a tool call, so a cut call loses everything |
| Regressions from broad edits (other tests broken at the end) | 7 | 5 | v2/18 testwrite: 1 regression, budget stop | Whole-file rewrites late in the turn; OpenHands resolved 5 of these 7 |
| Safe-mode patch with no proof, anchoring a false done | 5 | 5 | v2/02, every night | No reproduction test kept, no named or failing test; "validated" only meant "breaks nothing"; the patch was in the wrong function every time (importer instead of `parse_date`); 74-150 s of sampling |
| Thinking-budget stops: the reasoning is thrown away | 5 | 0 | v2/03 prefix: 4 stops, 106 s; the retries re-read files | 20 stops in all (12 runs), 663 s; 11 of the 20 retries re-read a file already read |
| Visible tests green, hidden test fails (FALSE DONE) | 5 | 1 | v2/11 (all nights) | The model makes the visible failing test pass; the hidden test checks more cases. OpenHands fails v2/11 too |
| Out of time while iterating (no single sink) | 6 | 1 | v2/04 nbest: 21 steps, 17 target failures | Steady progress that is too slow |
| Other: a short wrong fix, nothing measurable to blame | 3 | 2 | v2/24 promptdiet: 18 s, 3 steps | |
| Slow GPU (median < 22 tokens/s) | 1 | 0 | v2/18 second: 12.4 tokens/s | Environment |

Secondary signals, counted over all runs (failed / passed): a call ≥ 90 s 12 / 0; a cut call 9 / 1; FALSE DONE 14 / 0;
regressions 12 / 0; debug-script nudges 10 / 6; embedding before step 1 ≥ 10 s 22 / 26 (2-21 s, 8.6 s on average);
strategy resets 19 / 6.

Where CarlEgid loses to OpenHands across the five nights: v2/02 (0 vs 5), v2/18 (1 vs 3), v2/13 (0 vs 2), v2/09
(2 vs 3), v2/24 (4 vs 5). Where it wins: v2/16 (1 vs 0), v2/15 (4 vs 2), v2/20 (2 vs 1), v2/04 (2 vs 1), v2/05,
v2/06, v2/14, v2/23.

## 3. Candidate general fixes, ranked by expected tasks won per cost

Gains are per 19-task night, from the runs each fix would have touched. They are estimates for the owner's A/B, not
results.

| # | Fix | Acts on (dev runs) | Expected gain | Cost | Built |
|---|---|---|---|---|---|
| 1 | Safe mode needs a proof (`agent.agentless_require_proof`) | 5 runs of v2/02, plus any bug turn with nothing failing | 50-125 s back and no wrong "validated" anchor; +0.3-0.6 tasks (OpenHands solves v2/02 every night) | ~40 lines, no model call, no prompt growth | yes |
| 2 | Carry the thinking past its budget (`agent.think_budget_carry`) | 20 stops, 663 s, 12 runs | the 3rd+ stops (127 s) never happen; retries act instead of re-reading; +0.2-0.5 tasks | ~110 lines; +~400 prompt tokens per stop, read once; no model call | yes |
| 3 | Tell the model its tool call was cut (`agent.cut_call_note`) | 14 cuts, 1,204 s, 9 runs | avoids a second cut where time is left (v2/13, v2/14); +0.1-0.3 tasks | ~100 lines, no model call | yes |
| 4 | Run the decode diet (`agent.decode_diet`, already built, plan ca0-diet) | narration before tool calls: 135,090 characters (~34k tokens, ~1,180 s); 4-7 KB edit_file arguments | likely the biggest single saving in seconds | nothing to build: run ca0-diet | already exists |
| 5 | Roll back to the best green state near the cap | 7 regression failures (OpenHands solved 5) | regressions to 0; the target test still has to pass, so the gain is uncertain | acts on the working copy under a deadline; the existing best-state code runs only at strategy resets | no |
| 6 | Skip or overlap the request embedding of a coding turn | 2-21 s before step 1 (8.6 s on average, 820 s in all) | ~3 % of the budget per task | needs a GPU-side check (a bge-m3 load next to the 9B in 8 GB VRAM?); the embedding feeds tool selection | no |
| 7 | Smaller test files / write in parts up front | v2/13, v2/14: 300-400-line test files in one call (OpenHands writes the same size) | unclear: OpenHands passes v2/13 2 of 5 with files just as large | needs a model-facing instruction for test-writing turns, which is close to a task-category hint; test_evidence already batches 8 tests | no |
| 8 | Stricter "done" when the visible tests pass (FALSE DONE) | v2/11 ×5, v2/09, v2/23 | unclear: OpenHands also fails v2/11 | needs more checks or extra model calls; the data does not show they pay | no |

## 4. The fixes built (all off by default)

Each fix sits behind its own setting. Each is listed in `eval/off_status.yaml` and `docs/OFF_FEATURES.md`
(`scripts/dev/off_features.py`) and in the trial coverage (`eval/trials/coverage_gpu.yaml`,
`scripts/trials/screens_code.py`). Each has its own plan: the rematch plus one setting, like ca0-prefix and ca0-nbest
(3.2 h of caps, 4.3 h at most). None grows a tool schema or a tool description, and none adds a model call.

**`agent.agentless_require_proof`** (bool; `engine/coding/strategies/agentless_checks.py` provable / proven / no_patch_note,
hooked in `agentless.py`). Plan `eval/plans/ca0-safeproof.yaml`. The safe mode samples patches only when a test fails
now: its reproduction test was kept, a test named in the request fails, or a related test fails. It applies a patch
only when such a test passes on it. Otherwise nothing changes, and a short note tells the model to start from a failing
test. On v2/02 this skips the 50-125 s of sampling and the wrong "validated" diff that every arm then accepted.

**`agent.think_budget_carry`** (off | auto | on, with `_chars` 1600 and `_stops` 2; `engine/agents/loop/think_carry.py`,
hooked in `thinking_budget.after_call` and `thinking._decide_think`). Plan `eval/plans/ca0-thinkcarry.yaml`. When the
thinking budget stops a step, the retry gets the end of the reasoning as a user note. The note is kept as a step note,
so the next request still extends this one. After 2 stops in a turn, the turn's later steps do not think.

**`agent.cut_call_note`** (off | auto | on; `engine/agents/loop/cut_call.py`, hooked in `agent_loop.py` and
`robustness._reject_truncated_calls`). Plan `eval/plans/ca0-cutnote.yaml`. A call counts as kept back by the server
when the answer stopped at the output limit with no call and no nameless call, wrote at least 400 tokens, at least
half of them are missing from its text and thinking, and the context was not full. Such an answer is rejected as a cut
call. The note names the limit and asks for pieces of half the next step's cap: for a long file, its first part with
write_file, then edits for the rest. On the recorded v2/13 cut, the next cap is 2,399 tokens, so the note asks for
pieces of about 1,199. Prose cut short (v2/03 second: 1,276 characters of text, 2,649 of thinking) keeps the old path.

## 5. Not built, and why

- **Decode diet**: already built (`agent.decode_diet`, plan `ca0-diet`) but not yet run. The data here says it is the
  largest untested saving: about 34k narration tokens on tool steps, and edit arguments of 4-7 KB.
- **Rollback at the cap**: the bench copies the working tree at the cap. A rollback would have to act before then,
  under a deadline, on files the model is still editing. It needs its own design, and the 7 regression failures do not
  show that the earlier green state passed the target test.
- **Embedding before step 1**: the 2-21 s vary from night to night. The likely cause is a model load in a full 8 GB
  VRAM, and only a GPU-side measurement can confirm that.
- **Test-file size, FALSE DONE checks**: OpenHands writes test files just as large and fails v2/11 too. A fix would
  need either a task-category instruction or extra model calls, and these logs do not show that either pays.
  (2026-12-26: a check without either was built for FALSE DONE, `agent.near_variant_checks`, off until a GPU trial:
  neighbours of the visible examples are run at the end of the turn. On the recorded diffs it speaks on the 10 distinct
  v2/11 fixes whose visible tests are green and on none of the passed runs.)
- **No tool schema or description was changed.** No fix here needed one.

## 6. How to read the coming trials

The dev set is no longer clean for these three settings: their design read the raw logs of all 19 tasks. Read each
plan's CarlEgid arm against the rematch's CarlEgid arm and against its own night's OpenHands arm, with each task's
median decoding speed next to the result. The clean verdict needs `code-unseen16` with the setting added.

The analysis scripts, rerunnable on the same folders, were kept outside the repository: one row per run, the per-call
traces, the classification rules of section 2.
