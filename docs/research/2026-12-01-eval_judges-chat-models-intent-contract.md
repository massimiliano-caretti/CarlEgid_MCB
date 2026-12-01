# Chat models A/B (item 21) and Intent Contract / workflow examples (T11): preparation, 2026-12-01

Both items are long GPU runs. This note records what was prepared so they can be queued on a free GPU, the dry runs
that prove the commands start and stop cleanly, and one measurement that changes the plan of T11's second half.

## Item 21: chat models through CarlEgid

### The harness, rewritten for the Entity

`bench/models/conversation_ab.py` still sent the personality-era messages (a feminine self, a dream of its own, "are
you a woman or a man?") and counted gendered self-references. CarlEgid has no persons: only the Entity. The rewrite:

- **Short chat** (`MESSAGES`, Italian): who the Entity is and what it can do, a day-by-day plan for a real errand, a
  three-sentence explanation, a goodbye. No message about a self, a gender or a personal life (a unit test checks it).
- **Long chat**: a real ~32k-token prompt. An Italian request with a pasted English document (`docs/CLIENTS.md`,
  `docs/ARTIFACTS.md`, `docs/TOOL_MODEL.md` joined and cut to 30,000 tokens by the engine's own estimate:
  104,948 characters), then a follow-up in the same chat whose prompt carries the whole history again. The system
  prompt and the tools bring the request to about 32k. The document's hash is recorded with the results.
- **Checks** (deterministic, the content is kept for reading and never judged): answer language
  (`engine/agents/loop/language_check.py`, against the request without the pasted document), empty answer, error
  event, the self question's answer names CarlEgid. Per turn: seconds to the first token and in all, and the prompt
  tokens and `num_ctx` of the engine's last request (`GET /api/conversations/{id}/context`). The gender checks are gone.
- **Engine**: `--engine`, else `CARLEGID_ENGINE` / `CARLEGID_ENGINE_URL` / the settings file `CARLEGID_CONFIG` names
  (`whole_request_bench.engine_from_environment`, shared by the latency benches): a staging copy is found by its
  settings.
- **Shared GPU**: before every turn the bench waits while a chat runs on the live CarlEgid
  (`whole_request_bench.wait_live_idle`, `GET /api/chat-active/all`, https then http), for as long as the chat
  lasts: it never goes on while the owner chats. A turn the engine refuses or that times out is recorded as an error
  and the run goes on with the next turn and model. A model is unloaded at its end
  only when it was not loaded before its first turn: a model the live CarlEgid holds stays loaded. A model that is
  not installed is reported and skipped; nothing is downloaded.
- `--dry-run`: engine health, installed models, the document's size, one temporary chat created and deleted; no
  model call. `--out FILE`: the results, saved after every model.

Tests: `tests/tooling/test_conversation_ab.py` (stub engine and stub Ollama through `httpx.MockTransport`).

### Minimal set and estimate

Per model 6 turns: 4 short + 2 long, think off, one model at a time (qwen3.5:9b, qwen3-vl:8b, reference qwen3.5:4b).
The engine's measured speeds of qwen3.5:9b on this machine (a staging copy's `strategy_speeds.json`): cold prefill
about 1,200 tokens/s at its usual context, generation 12-40 tokens/s. At 32k with about 4 GB already used by the live
CarlEgid the 9B models partly run on the CPU, so the first long turn is the slow one (minutes). Estimate: 9B models
10-15 minutes each, the 4B about 5, plus loads: **about 40 minutes** in all, over the 30-minute limit of a short run.

## T11: Intent Contract on vs off, workflow examples

### Intent Contract

`agent.intent_contract` (on) has no per-turn switch, so the arms are two staging copies. New:

- `scripts/eval/staging_ab.py`: one NEW staging copy per arm (`scripts/dev/staging.py start --no-interface --set ...`),
  a check that the copy's settings file holds every value of the arm (an arm is never measured with the wrong
  settings), the same command run against each copy with `{engine}`, `{arm}`, `{results}`, `{stage}` replaced and the
  copy's environment, then `staging.py stop` whatever happened. `--lock` files (the staging lock, the GPU lock) are
  held for the whole A/B. A bare arm name (`--arm models`) is one copy with the staging settings unchanged (item 21).
  Tests: `tests/tooling/test_staging_ab.py` (fake staging tool).
- `scripts/eval/run_comprehension_eval.py`: `--results-dir` (a staging run never writes into the live `data/`),
  `--yield-live` (waits between cases while the owner chats on the live CarlEgid), `--preflight-only` (engine and
  model checked, no case run: the dry run).

The contract's categories (constraint 6, format 5, read_only 5, clarify 7, no_question 6) are **29 cases** in today's
`eval/comprehension/cases.jsonl` (the plan said 23). Estimate on qwen3.5:9b: 20-30 minutes per arm, **about 55
minutes** for both.

Decision rule: the contract is on today. It stays on unless arm off is better beyond the noise. The T2 variance run
(item 305) has not been made yet, so no measured margin exists: with one seed per arm, a difference of one or two
cases out of 29 (3-7 points) is within the noise; only a larger difference, or the same direction in every category,
is a result.

### Workflow examples: the planned A/B cannot measure anything

`agent.workflow_examples` (off) gives a small model ONE stored workflow of a similar earlier task, only when the
stored request is at least 0.86 similar (cosine of the `bge-m3` embeddings, `MIN_SIMILARITY`). Two facts make the
planned A/B (qwen3.5:4b, 8 v2 tasks per arm, on vs off) a null comparison:

1. **The store is empty and the bench never fills it.** Examples are written only by ordinary, watched coding turns
   (never temporary, frozen-memory or autonomous turns, and in a chat only after the person accepts the proposal
   card). The switch has always been off, so no example exists (a staging copy of the live data has no
   `workflow_examples` table), and every coding bench turn is frozen and autonomous. Arm on = arm off.
2. **No bench task is close enough to another to receive its example.** `scripts/eval/workflow_example_reach.py`
   embeds the prompts of the three coding suites (48 tasks: v1, v2, micro) with `bge-m3` on the CPU (Ollama
   `num_gpu 0`, the GPU untouched; 2 min 38 s) and finds each task's most similar OTHER task:

   | | cosine |
   |---|---|
   | highest nearest pair (v2/13_write_tests_ledger, micro/m08_write_tests_password) | 0.719 |
   | median nearest | 0.611 |
   | tasks reaching 0.86 | 0 of 48 |

   Even a store seeded with the verified workflow of every other task would never reach a bench task. Only the same
   task's own solution would, which is the contamination the module forbids.

So the 70-minute run was not prepared and must not be queued: it would spend the GPU to measure two identical arms.
A valid measurement needs a paired suite first: sibling tasks written to be similar above 0.86 (the same kind of bug
in another small project), one sibling's verified workflow stored on a staging copy, the other sibling measured on
and off. The switch stays off.

## Dry runs

What is proven without a model call (2026-12-01, the owner's CarlEgid running, only read):

- `staging.py create --source-data <live data> --local-config <live settings.local.yaml> --set
  agent.intent_contract=false` from a git worktree: 84 files, 8.5 MB, 1 database copied in 0.2 s; the copy's
  settings file holds `agent.intent_contract: false`, `engine_port: 8783`, `data_dir` inside the copy, the outward
  features off; `staging_ab.settings_hold` accepts arm off and refuses arm on for it. (The first dry run, earlier,
  failed exactly here: a worktree has no `data/`, so `staging_ab.py` now passes `--source-data` / `--local-config`.)
- T11's measuring command with `--preflight-only`, against the live engine (GET only): `ready: engine
  http://127.0.0.1:8780, model qwen3.5:9b, 29 case(s)`, exit 0, nothing written; the busy-GPU check passed (ComfyUI
  and Ollama are expected GPU processes).
- Item 21's preflight against the live engine and Ollama (GET only): the three models installed, nothing missing; the
  long document 104,948 characters = 29,999 estimated tokens, built in 0.01 s; the long chat's first message 105,202
  characters; the live chat poll answers (`[]`).
- `staging_ab.py` stops the copy also when its command fails, when it is interrupted, and on SIGTERM / SIGHUP (a
  queue's timeout): unit tests with a fake staging tool.

The full dry run on staging (copies started on 8783, the two commands with `--preflight-only` / `--dry-run`, copies
stopped) waits for the staging lock: see the end of this section.

Not done: the staging lock was held by other agents' runs the whole time (one A/B queue of about 14 waiters;
two attempts, 16:20-16:43 and 16:44-17:09, the second with a bounded 25-minute wait that ended with flock's exit 75
and nothing started). So the staging engine start inside `staging_ab.py` has not been run from here; the same tool
(`scripts/dev/staging.py start`) is the one the other agents' staging runs use on 8783 today. The queued runs' first
minutes are their own dry run: an arm whose copy does not start or does not hold its settings ends the A/B with exit 2
before any model call. To run the dry run alone (about 3 minutes, no model call, staging lock only):

```bash
flock -w 1500 "$S/staging.lock" $PY scripts/eval/staging_ab.py --root "$S/staging_ej18" --prefix t11dry \
    --source-data "$LIVE/data" --local-config "$LIVE/config/settings.local.yaml" \
    --arm ic-on:agent.intent_contract=true --arm ic-off:agent.intent_contract=false -- \
    $PY scripts/eval/run_comprehension_eval.py --engine {engine} --model qwen3.5:9b --category constraint \
    --label t11-{arm} --results-dir {results} --preflight-only
```

Note: on this machine port 8784 (the staging interface's default) is taken by the shared ComfyUI; both runs start the
engine only (`--no-interface`), so they do not need it.

## Queued long runs

Both run on NEW staging copies (`scripts/eval/staging_ab.py`, engine on 8783, `--no-interface`), never on the live
CarlEgid. The staging lock and the GPU lock are held for the whole run by `staging_ab.py` itself (taken in that
order): do NOT wrap the command in an outer `flock` on the same files, or it waits for itself forever. Every turn or
case waits while the owner chats on the live CarlEgid. From a checkout with this work (a git worktree has no `data/` and no `settings.local.yaml`, so
the live ones are named; both are only read):

```bash
S=~/.claude_tmp/claude-1000/-home-user-PYTHON-CODE-CarlEgid-MCB/<session>/scratchpad
PY=~/miniforge3/envs/chatbot_llm/bin/python
LIVE="$HOME/PYTHON CODE/CarlEgid_MCB"
COMMON=(--root "$S/staging_ej18" --lock "$S/staging.lock" --lock "$S/gpu.lock"
        --source-data "$LIVE/data" --local-config "$LIVE/config/settings.local.yaml")

# Item 21 (about 40-45 min): 3 models x (4 short + 2 long turns), think off
$PY scripts/eval/staging_ab.py "${COMMON[@]}" --prefix i21 --arm models -- \
    $PY bench/models/conversation_ab.py --engine {engine} --out {results}/i21_conversation_ab.json \
    qwen3.5:9b qwen3-vl:8b qwen3.5:4b

# T11, Intent Contract (about 55 min): 29 cases per arm, qwen3.5:9b
$PY scripts/eval/staging_ab.py "${COMMON[@]}" --prefix t11 \
    --arm ic-on:agent.intent_contract=true --arm ic-off:agent.intent_contract=false -- \
    $PY scripts/eval/run_comprehension_eval.py --engine {engine} --model qwen3.5:9b \
    --category constraint --category format --category read_only --category clarify --category no_question \
    --label t11-{arm} --results-dir {results} --yield-live
```

Results: `$S/staging_ej18/i21_results/` and `$S/staging_ej18/t11_results/` (the A/B summary, the per-arm result and
trace files). Reading them: item 21, the seconds per turn (short median, long time to first token), the long chat's
`prompt_tokens` (how close to 32k the engine really sent: the engine's context policy may trim the history), wrong
language, empty answers, errors, whether the self answer names CarlEgid, and the answers themselves; the choice of the
default chat model stays with the owner (item 22). T11: the pass rate per arm and per category, under the decision rule
above.
