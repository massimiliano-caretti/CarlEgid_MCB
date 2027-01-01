# Plan: CarlEgid beats OpenHands at coding (2026-12-13)

Owner's goal: CarlEgid must surpass OpenHands on its own ground and come as close as possible to perfect coding;
it must never regress (never break what worked) and never touch code it should not.

## Baseline (trial 2026-12-12, qwen3.5:9b on an 8 GB GPU, 240 s per task, v2 tasks 19 / 07 / 12 / 10)

| | resolved | median s | notes |
|---|---|---|---|
| CarlEgid | 1/4 | 240 | 3 timeouts, 1 out-of-scope file (its own CarlEgid.md), 1 protected test written, 0 false "done" |
| OpenHands | 3/4 | 168 | 1 budget stop, 1 regression (deleted a public helper) |

Ledger: `eval/results/ca0-trials4/trials-20261212_140503.json` (under `data`). The model is the same: the loss comes
from CarlEgid's own machinery.

## Measured causes (forensics of every step, and a design comparison with OpenHands' source, read for ideas only)

1. Test-first note forced even when the request says "do not touch the tests" (`engine/coding/verification/
   acceptance.py` `acceptance_first` / `ACCEPTANCE_NOTE`; copied into the analysis plan, `coding_method` rule 4).
   Task 12: a test written in protected `tests/`; task 19: 2 minutes chasing its own wrong tests. `failure_reproduced`
   stayed False because the failing-test pre-fetch and spectrum localization hit PermissionError in a temporary chat.
2. Deletion guard: `rm crm/customer.py` refused three times with "do not retry it in another form"; the `refactor`
   move action was never suggested. Task 07 lost on that alone. The same guard refused a read-only `node -e`.
3. Context 49,152 puts 15 % of the 9B model on the CPU: 31.9 tok/s against 42.5; largest prompt 21k. ~40 s a task.
4. ~45 s before the first agent step: a requirements model call (16-18 s), a no-tool analysis call (10-15 s),
   localization, and up to 40 s untimed in `turn_phases/context.py` (embedding swap and/or 46 domain-agent manifests;
   the "teacher" agent offered on every coding task, never used).
5. Task 10: wrong up-front plan, a failing project script after the last edit ignored, requirement marked "met"
   with invented evidence; probes and the independent review missed it.
6. Thinking unbounded on a 9B: one 81 s step (2,571 tokens) renamed a project function for debugging and broke it.
7. `edit_file` exact match failed twice on blank-line drift (~45 s).
8. Model-based end chain (final rewrite, self-review, claims check, independent review): 30-45 s a task; on 07 its
   unrelated-hunks note made the model revert a correct README edit (a guard caused a regression). Flaky re-runs of
   deterministic import failures. 29-30 tools offered (18 of 27 base tools never used, ~5k tokens of schemas).
9. `CarlEgid.md` written into the project by `engine/coding/knowledge/auto_init.py` during the turn.

Not the problem: prefix reuse is already 94-96 %; tool run times are small (mostly pytest); Triton kernels do not
apply (the coding loop runs on Ollama / llama.cpp).

Keep (CarlEgid is better there): evidence-checked completion (0 false done), baseline vs regression distinction,
red/green and mutation proofs, sandbox, git snapshot and undo card, write-time syntax refusal (it would have stopped
OpenHands' broken file), cache-aware stable/dynamic prompt, thinking off on mechanical steps.

## Group 1: quick fixes (each with its tests; no regression of the existing suites)

- G1.1 Test-first only when it makes sense: never when the request forbids test edits or the task's protected paths
  cover the tests, never when the request names an existing failing test; `failure_reproduced` from the baseline run;
  pre-fetch and spectrum write to a temp folder in temporary chats; analysis prompt and coding_method rule 4 respect
  protected paths.
- G1.2 Context chosen so the model stays fully on the GPU (`memory_planner/planner.py` `options_for`,
  `turn_context._planned_context`): the largest context that keeps 100 % on the GPU, never below what the turn needs.
- G1.3 No pre-loop model calls for models <= 14B: requirements listed deterministically (or folded into step 1),
  the no-tool analysis call dropped (`engine/agents/loop/prompting.py` `prepare_requirements`, `_initial_analysis`).
- G1.4 No domain-agent offers and no GPU embedding swap on coding turns (`engine/domains/framework/on_demand.py`,
  `agent_gate.py`, `_embed_turn_text`); `_timed` around the awaits of `turn_phases/context.py`.
- G1.5 Deterministic final gate for models <= 14B in place of the model chain: it blocks only on a test that passed
  at baseline and now fails, a project script / command that failed after the last edit, changed files outside the
  request's scope (listed "revert or justify", never auto-reverted), old names still present after a rename,
  protected paths touched. No unrelated-hunks revert prompt.
- G1.6 Protections from the request: "do not touch the tests" (and similar, in the request's language) becomes a
  protected glob the write tools refuse.
- G1.7 `CarlEgid.md` never written into the project during a turn: a proposal card instead.
- G1.8 Edit matching tolerant to blank-line and trailing-space drift when the block is unique (`edit_match.py`).
- G1.9 Thinking budget for models <= 14B (about 800 tokens a step, then resample with thinking off); debug notes
  never rename or instrument project functions; `trace_execution` path fix.
- G1.10 Fewer automatic test runs: no flaky re-run of a deterministic failure (ImportError, SyntaxError), at most one
  impact run per step after its last edit.
- G1.11 Lean tool base for models <= 14B (`agent.coding_lean_tools` behaviour by model size).
- G1.12 Deletes and moves (owner, 2026-12-13): allowed for a git-tracked, clean file of the open project covered by
  the turn's snapshot, listed on the undo card; "rm after writing the same content elsewhere" is a move; `git mv`
  allowed; the refusal text points to `refactor(action='move')`; `node -e` judged by its content. Outside the
  project nothing changes.

## Group 2: deeper work

- G2.1 Lean mode for <= 14B as the default: one persistent shell, a str_replace editor, finish, wrapped in CarlEgid's
  deterministic guards (snapshot, protected paths, baseline/impact tests, scope). Paired A/B: lean vs full vs
  OpenHands (a November A/B already showed a minimal harness 4/4 at 179 s vs full 2/4 at 421 s on the same 9B).
  Built 2026-12-13, off until the A/B: `agent.coding_lean_mode` (off | auto | on; the request's `coding_lean_mode`
  for one turn), `engine/agents/loop/lean_mode.py`, the tool set in `engine/tools/dialects/lean.py`, the method in
  `engine/agents/prompts/lean_coding.py` (about 410 prompt tokens instead of 1,650; 3 tools and 610 schema tokens
  instead of 17 and 3,130, Qwen3 tokenizer), the stuck watch in `lean_watch.py`; the A/B is
  `eval/plans/ca0-lean3.yaml` (not run), the trials' reduced arm is trial `lean-mode`.
- G2.2 Requirements turned into checks (a rename: no old name left; a move: old path gone; "UTC": a probe).
- G2.3 Warm test runner (forkserver), done (`agent.warm_test_runner`). Measured 2026-12-13 on suite v2's
  10_utcnow_migration, the bench's interpreter and sandbox (systemd scope, prlimit, bubblewrap), CPU only: a cold
  run_tests 1.11 s, of which the pytest process 1.09 s and everything around it (test plan, sandbox plan,
  deletion snapshot, dependency snapshots, run log, JUnit summary) about 0.02 s; warm 0.14 s from the second run
  (the first starts the server: 1.1 s). The "3.5 s a run" of the 12-12 traces was three runs in one turn
  (`by_tool`: run_tests, 3 calls, 3.58 s), so there was no hidden 2 s to remove. The turn's real overhead is
  elsewhere: `overhead_s` 39 of 72 s and 81 of 124 s in those traces (localization before the first step,
  the review fix round, mutation testing at the end).
- G2.4 Speculative decoding (llama.cpp / Strata, 0.8B drafter) for code-writing calls: needs a GPU trial.
- G2.5 Bench fairness: same context for both arms, no grading of writes after the cap, request bodies kept,
  per-call prompt-reading time stored, and a larger task set than 4 before any claim.

## Work outside the model (2026-12-13)

In the 2026-12-12 bench the work a turn did outside model calls (`overhead_s`) was 39 s of 72 s and 81 s of 124 s.
`scripts/bench/coding_turn_overhead.py` measures it with the current code: a scripted fake 9B (`qwen3.5:9b`, size
class small) runs whole coding turns through the real ChatRunner on a small Python project (a discount applied
twice), on the CPU, with no GPU and no network. It times every phase (before step 1, between the steps, after the
final answer) and counts the model calls the turn adds beyond the script (extra steps, side questions), priced at
8 s a step and 10 s a side question for a real 9B. Scenarios: `fix` (read, edit, run the tests, answer) and
`test_first` (read, write a regression test, run it, edit, run the tests, answer). Run it with
`python scripts/bench/coding_turn_overhead.py [--step-s 2] [--setting agent.x=y]`.

`scripts/bench/perfect_model.py` asks the opposite question: does CarlEgid stand in the way of a model that makes no
mistake? Each development task is written exactly as its reference solution, in eight ways of working (`--way`), and
graded: whatever fails, is refused or needs an extra step is a defect of CarlEgid, not of the model. The held-out
suites are refused.

Measured before the change (median of 3 turns after 3 warm-up turns, 0-s model steps):

| | fix | test_first |
|---|---|---|
| total (CPU) | 4.4 s | 11.3 s |
| after the final answer | 0.84 s | 6.81 s (mutation sample 4.35 s, red/green 1.67 s, final security 0.59 s) |
| model calls beyond the script | 1 step + 3 side questions (about +38 s on a real 9B) | 2 side questions (about +20 s) |

Where the model calls came from: the localization picks before step 1 (1 side question), the requirements judge
after the loop (1-2), and a fix round started only by non-blocking ripple items ("0 problems, 0 blocking findings, 0
unmet requirements, ripple items"). The automatic baseline ran at the first edit, after the model had already read.

Changed (every guard kept: final gate, claims check, no-change gate, protected paths, sandbox, deletion guard,
syntax refusal):

- Direct start (`agent.coding_direct_start`, auto = models up to 14B): the localization before step 1 asks the
  model nothing (no picks, no spec inference); the deterministic ranking (mentions, index) stays
  (`engine/coding/analysis/localization/turn.py`, `engine/coding/verification/small_turn.py`).
- The deterministic final gate (`agent.coding_final_gate`, auto = up to 14B) replaces the requirements judge and the
  ripple judge (the deterministic requirement checks and the ripple list stay) and the fix round for ripple items
  that are not required; required ripple items still start it (`engine/agents/review/coordinator.py`).
- `agent.mutation_small_models` (new, auto): for models up to 14B the mutation sample on new tests runs only when
  the request asks about the tests' quality (mutants, "do the tests catch it", coverage); `on` = as before. Large
  models and the "thorough" level: unchanged.
- `agent.verification_early_baseline` (new, auto = up to 14B): a whole-suite baseline starts in the background
  just before the first model call, on the unchanged project; reads do not wait for it, any other tool call (and a
  delegated harness) waits; a selected baseline still runs at the first edit; it is cancelled at the end of the
  loop (`engine/coding/verification/early_baseline.py`). The model's first step hides its cost.
- `agent.verification_parallel_final` (new, true): the final static, security and test-integrity checks run beside
  the framework detection and the related tests; their findings keep the same place in the report, a failing test
  run cancels them, and an original copy of the project is never built while they run.

After (same harness, same settings as shipped):

| | fix | test_first |
|---|---|---|
| total (CPU) | 4.5 s | 7.5 s |
| after the final answer | 0.81 s | 2.81 s (red/green 1.91 s, final security 0.65 s) |
| model calls beyond the script | none (about -38 s on a real 9B) | none (about -20 s) |

With 2-s model steps (`--step-s 2`, where the early baseline can hide): fix 14.3 -> 10.9 s (work between the steps
3.3 -> 1.8 s, the baseline under the first step), test_first 23.3 -> 17.7 s; side questions still not counted in
those totals.

Not changed, to decide: agentless safe mode (`agent.agentless_mode`) runs 5 side model calls before step 1 on bug
fixes while a small model's tool reliability is not yet measured (about 2.3 s on the CPU and 5 side questions, about
+50 s, on a real 9B); it stops once the model is measured. The runtime probes of the assist gate cost about 0.12 s.

## Ollama (owner, 2026-12-13)

Flash attention and the q8_0 KV cache on the shared Ollama (a systemd drop-in for `snap.ollama.listener`, run by the
owner with sudo). Measure tokens/s and context before and after.
