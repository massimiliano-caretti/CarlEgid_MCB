# Coding A/B switches: tool extras, best-of-N budget, standard mutation sample (2026-12-01)

Three TODO items could not be measured because the switch they compare did not exist. This change adds the three
switches, off by default (every default keeps today's behaviour and prompts byte for byte), the bench flags that set
them per turn, and one script that runs the queued A/Bs on a staging copy of CarlEgid.

| Item | Switch (setting, default) | Per turn | Bench / eval flag |
|---|---|---|---|
| I217 M0 e | `agent.tool_extras: full` (`core` = the base tool set alone) | `tool_extras` in the chat body | `--tool-extras full\|core`; `tool_choice_live_eval.py --extras core\|full` |
| F113b | `agent.best_of_n_budget: full` (`split` = N attempts share one attempt's budget) | `best_of_n` (0, 2-4), `best_of_n_budget` | `--best-of-n off\|2`, `--best-of-n-budget full\|split` |
| F111b | `agent.mutation_standard_mutants: 6`, `agent.mutation_standard_max_s: 60` | (setting only) | the staging overlay of `coding_ab_plans.py --plan f111b` |

## What each switch does

**Tool extras (I217 M0 e).** `ToolSelector.select(extras="core")` offers the base set of the mode (the core tools,
or the coding tools in a coding turn) and nothing else: no keyword extra, no semantic extra, and no embedding request.
The rest of the tools stay reachable through `find_tools`. The chat's list stays sticky as before, and the artifact
rule still applies. With `full`, the default, the call is exactly the old one (`_extras_switch` adds no argument).

**Best-of-N budget (F113b).** `split` is decided when the turn starts (`best_of_n.split_plan`, called from
`turn_phases/loop_run.py`), and only for a coding turn where best-of-N is wanted (the request's `best_of_n`, or the
setting) and allowed. It is not used for fast, lean, plan, restricted or no-project turns, or when tree search is
on. The single attempt's budget is the turn's steps (after the effort) and its time (the request's `time_budget_s`,
else `arena_attempt_timeout_s`). `strategy_budget.split_budget` divides it by N, and the result never adds up to
more than the single budget (unit test over a grid). The turn itself is attempt 1: it runs with steps/N and stops at
the next step boundary after time/N (`chat_budget.must_close`; the time a user spends in a dialog is added back, as
for the turn's own clock). The extra attempts get steps/N and at most time/N each, out of what the turn left of the
whole time. Fewer attempts run when less than 30 s each is left. With `full`, the default, the end-of-turn path is
the old one. A request `best_of_n: 2` runs exactly two attempts, with no adaptive N and no estimate, because an A/B
arm needs a fixed N. Limits of split, which the A/B has to show: a turn that changes no file still ran with steps/N,
and no extra attempt follows it. Scoring the attempts is not part of their budget. On the bench, the client's stop
at the task budget cancels the whole turn, best-of-N included (the grace after it only lets the stream close), so
the best-of-N arms use `--stop-margin-s`: the client stops later, and the engine's `time_budget_s` is unchanged.
Without a GPU, split does not cap N at 2 the way the full path does: the attempts share one budget, so a larger N
adds no cost.

**Standard mutation sample (F111b).** The cheap mutation sample at verification level `standard` (when the turn
added tests and they pass) used to be hard-wired to 6 mutants and 60 s (`NEW_TESTS_MUTANTS`,
`NEW_TESTS_MUTATION_S`). It now reads `agent.mutation_standard_mutants` and `agent.mutation_standard_max_s`
(through `loop_hooks.security_options`, then `VerificationSession`). Their defaults are those same constants. A unit
test checks that the final check asks for (6, 60) by default and with an older settings object, and for (20, 240)
with the override.

## Measurement: tool_choice_live_eval, core vs full (I217 M0 e, gpu_short)

Not measured yet. The four arms (qwen3.5:4b and qwen3.5:9b, full and core) were queued at 16:29 under the shared
GPU lock, which was free of chats but already had 16 to 23 other jobs waiting. After 50 minutes none of the four arms
had started, so they were withdrawn and are queued as a separate run. Each arm runs on its own: 80 cases, about 5 min
on 4b and an estimated 8-10 min on 9b, so about 30 min in all:

    cd <repo> && for spec in "qwen3.5:4b full 9" "qwen3.5:4b core 9" "qwen3.5:9b full 14" "qwen3.5:9b core 14"; do
      set -- $spec
      flock <gpu.lock> ~/miniforge3/envs/chatbot_llm/bin/python scripts/eval/tool_choice_live_eval.py --model "$1" \
        --extras "$2" --max-minutes "$3" --embeddings-cache data/cache/tool_embeddings.npz \
        --json <scratch>/i217_tc/$(echo "$1-$2" | tr ':' '_').json
    done

The comparison to read: the right-tool rate and the valid arguments per kind, the false calls on the 15 no-tool cases,
the `find_tools` calls (core should make some: the natural cases whose tool is not in the base set), and the prompt
tokens per request. The 4b full arm has a reference from the same morning (TM-7,
`2026-12-01-tools_formats-tool-choice-live.md`): 37/40 natural, 14/15 ambiguous, 1 false call, 4,433 prompt tokens.
Its numbers must come back when the full arm is run again, because full is byte-identical.

## Queued long runs (not run here)

`scripts/bench/coding_ab_plans.py` runs each arm on its own staging engine. Each engine gets a fresh data folder under
`--stage`, ports 8783 (engine) and 8784 (interface), and the artifacts port, channels, router and llama-server off.
The script then runs the coding bench against that engine and stops it. Before each arm, and every 20 s while an
arm runs, it checks the live `/api/chat-active/all`. If a chat starts, it stops the arm (bench terminated, engine
stopped) and exits with code 3. Finished arms are kept in `<stage>/<plan>/state.json`, so the same command resumes
after them. When all arms are done, it writes `<stage>/<plan>/summary.json`: tasks, passed, median and total
seconds, and false done per arm. `--dry-run` checks each arm's bench arguments (`--list`) and overlay, then starts
and stops one staging engine.

| Plan | Item | Minimal set | Arms | Estimate |
|---|---|---|---|---|
| `i217` | I217 M0 e | micro suite, 8 tasks, qwen3.5:9b, 1 seed | full (extras full, harness full) / lean (harness lean) / core (extras core, harness full) | ~90 min |
| `f113b` | F113b | v2 02, 03, 11, 12, 19, 24, 28, 30 (bugfix_multi / failing_test), qwen3.5:9b, 1 seed | one (best-of-N off) / n2full (2 attempts, Arena budget per extra, the client's stop 1200 s later so the extra and the pick can finish) / n2split (2 attempts sharing one attempt's budget, the client's stop 300 s later for the scoring) | ~150 min |
| `f111b` | F111b | micro m08 + v2 13, 01, 04, verification standard, qwen3.5:9b, 1 seed | A (6 / 60 s) / B (20 mutants / 240 s, overlay) | ~70 min |

    flock <staging.lock> flock <gpu.lock> ~/miniforge3/envs/chatbot_llm/bin/python -u scripts/bench/coding_ab_plans.py \
        --plan <i217|f113b|f111b> --stage <scratch>/staging_ab

What to read in each result:
- i217: pass rate, median time and tokens for core against full and lean. Core should lower prompt tokens per call.
  Watch for find_tools calls and wrong-tool steps in the traces.
- f113b: solve rate against total wall time. n2split must stay within the single attempt's wall time plus the
  scoring; n2full costs about twice that.
- f111b: the pass rate on tests the turn wrote (`13`, `m08`) and the extra wall time of the wider sample. Switch the
  wider sample on only if B gains with no regression.

Dry run: every arm's bench arguments were checked with `--list`. i217 selects 8 tasks per arm, f113b selects 8,
and f111b selects m08 plus 3 v2 tasks. Every arm's staging settings were built and checked: ports 8783 / 8784,
artifacts port 0, and the f111b B overlay of 20 mutants against 6 for A. The lifecycle of the staging engine (start,
ready, stopped after the block and after a failure) and the resume after a live chat are tested with a stub server
in `tests/tooling/test_coding_ab_plans.py`. A dry run with the real engine on ports 8783 / 8784 waited 45 minutes for the
staging lock, which other agents held (16-20 waiting), and was withdrawn. The queued runs start with it
(`--dry-run`, about 1-2 min).

## Tests

`tests/unit/agents/tool_choice/test_coding_base.py` (core arm: the base set alone, no embedding call, a sticky list,
the switch from the request or the setting), `tests/unit/coding/strategies/test_arena_isolated_selection.py` (split
never exceeds the single budget, plan conditions, the extras' share, an exact N from the request, full unchanged,
the attempt deadline at a step boundary, an extra attempt run with the plan's steps), `tests/unit/coding/verification/
test_check_outcomes.py` (6 / 60 by default, the override honoured), `tests/tooling/test_bench_ab_turn_fields.py` (the
bench flags reach the turn body; without them the body is unchanged), `tests/tooling/test_tool_choice_live_eval.py`
(the core arm of the eval), and `tests/tooling/test_coding_ab_plans.py` (plans, staging ports and data, the live-chat
refusal, the summary). `docs/openapi.json` and `interface/js/types/api.d.ts` were regenerated for the three new chat
body fields.
