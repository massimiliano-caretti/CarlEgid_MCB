# Model Arena

UNS-6. One prompt goes to two local models, and their answers appear side by side, with measurements and a vote.
It is reached from **More > Model Arena** (the address `#/model-arena`), and only the owner sees it.

It is not the coding Arena. That one (`engine/coding/strategies/arena*`, `/api/arena`) compares coding attempts on a
single task. This page compares models, using its own routes (`/api/model-arena`) and its own code
(`engine/llm/model_arena/`).

## A run

1. **The question.** The owner writes the prompt and picks model A and model B: two different local chat models of
   Ollama, with no embedding or remote models. A few options apply to both models:
   - an optional system prompt;
   - the temperature (0 to 2, 0.7 by default);
   - the max tokens (1 to 8192, 512 by default);
   - "let the models reason first", sent only to models that can reason;
   - blind mode.
2. **Refusals before anything loads.** The run is refused when:
   - a chat turn is running for anyone (the same check as `/api/chat-active/all`);
   - a training run holds the GPU;
   - another arena run is in progress;
   - the two models are the same, or one is unknown;
   - Ollama is off.
3. **One answer after the other.** A answers first, then B, and each has the GPU to itself. Sharing the GPU would cut
   both speeds and spoil the comparison. Each answer takes a ticket in the model queue
   (`engine/llm/catalogue/model_queue.py`), as a chat turn does. The residency policy counts the run as a turn, so
   background jobs wait for it. How the memory is handled depends on whether the two models fit together:
   - **They fit together** (`residency.can_coexist` is true). Nothing is unloaded between the two answers.
   - **They do not fit, or it cannot be told** (a small GPU). The first model is unloaded before the second loads, so
     the two are never loaded at once. A model that would not fit beside the models already loaded gets room first:
     those models are unloaded, and the arena waits until they are gone. The model then loads whole, and its load
     time and VRAM are its own, not the cost of an eviction.
4. **Both models use the same context.** The context holds the prompt plus the max tokens, rounded up to 2048 tokens,
   with a minimum of 4096. A model that was already loaded with a larger context keeps it, because a different
   context would reload it. The context each model used is shown with its numbers.
5. **Restoration, whatever happens.** This runs after a normal end, a stop, an error or a closed page:
   - the arena's models that were not loaded before are unloaded;
   - every chat model that was loaded before and is missing now is loaded again, with the context it had;
   - the client's record of each model's context is put back.

   While a chat turn runs, nothing is loaded again, because that turn loads its own model. An embedding model that
   was unloaded to make room loads again the next time it is used, as after an image generation. The arena never
   writes a setting, so the chat's chosen model never changes.
6. **Yielding to the chat.** If a chat turn starts during a run, the answer in progress stops at its next update and
   the second answer does not start. The page says that the run stopped to leave the GPU to the chat.

## The numbers of each answer

| Field | What it measures |
|---|---|
| Time to first token | From the request to the first token, including the load ("already loaded" says whether the model was loaded before) |
| Tokens per second | Ollama's own `eval_count / eval_duration`. For a stopped answer, the tokens received divided by the time since the first one |
| Prompt and output tokens | `prompt_eval_count` and `eval_count` |
| Load time | Ollama's `load_duration` |
| VRAM planned | The memory planner's estimate of weights plus the KV cache at the run's context (`fit_estimate`; no decision is recorded) |
| Model in VRAM | The model's `/api/ps` size in VRAM after the answer, with its GPU share |
| GPU peak | The highest `nvidia-smi` reading while the model answered (sampled once a second, only during the answer; absent without nvidia-smi) |

## Blind mode and the vote

In blind mode the server randomly decides which model is A. The names and the numbers stay hidden, because a size or
a speed would give the model away. They appear with the vote.

The owner can vote "A is better", "Tie" or "B is better". A new vote on the same run replaces the old one, so a
misclick can be corrected.

The votes live in `<data>/model_arena/votes.sqlite3`, a small table of its own with one row per finished run. A row
holds the two models in their A and B places, whether the run was blind, the numbers and the vote. The prompt and
the answers are never kept.

The win table counts the voted runs per model pair, whichever model was A. It also gives, per model, the wins,
losses and ties, and a score that counts a tie as half a win.

## The leaderboard

Above the win table, the page shows one rating per model (`engine/llm/model_arena/ratings.py`, `GET
/api/model-arena/ratings`), built from the same votes. It is a Bradley-Terry maximum-likelihood fit of all the votes
at once, the method LMSYS Chatbot Arena moved to, rather than a sequential Elo, which gives different numbers for the
same votes cast in another order. It is shown on the familiar Elo scale: 400 points per factor 10 of strength, so 3
wins to 1 is about 191 points, with the mean of the rated models at 1000. A tie counts as half a win for each side.
Every model also plays one virtual tie against a fixed reference. This keeps a model that won every game finite, and
pulls a model with few votes toward the middle; its weight fades as the votes grow. Each rating has a 95% interval,
shown as "±N", from 200 bootstrap resamples of the votes with a fixed seed, so the numbers never change between page
loads. Models never compared with each other, directly or through a chain of other models, are rated apart, each
group with its own mean of 1000, because their ratings cannot be compared. There are no ratings below 10 voted runs,
or until two models have 3 votes each (`MIN_VOTES`, `MIN_VOTES_PER_MODEL`). Until then the page says how many more
votes are needed, and a model under 3 votes is listed but not rated. By default the ratings count only the blind
votes when those pass that gate on their own, and all the votes otherwise. The page says which, and the owner can
choose with `blind_only` (true or false). The result is cached until a vote is added or changed. The page fetches it
once it is drawn and again after each vote, never at start-up.

## API (owner only)

| Route | What it does |
|---|---|
| `GET /api/model-arena/catalog` | The local chat models, the defaults and limits, the win table, and whether a run is in progress |
| `POST /api/model-arena/run` | Takes `{prompt, model_a, model_b, system, temperature, max_tokens, think, blind}` and answers with Server-Sent Events |
| `POST /api/model-arena/runs/{run_id}/vote` | Takes `{choice: a, b or tie}` and answers with both names and both sets of numbers, plus the new win table |
| `GET /api/model-arena/wins` | The win table |
| `GET /api/model-arena/ratings` | The leaderboard. Takes an optional `blind_only` (true or false) and answers with `ready`, `votes_needed`, which votes were counted, and per model `rating`, `ci`, `ci_low`, `ci_high`, `votes` and `group` |

The run's events:

| Event | Fields |
|---|---|
| `start` | `run_id`, `blind`, `together`, `context`, and `models` (left out in blind mode) |
| `phase` | `slot` and `state`: `unloading`, `loading` or `answering` |
| `delta` | `slot`, `text` and `thinking`. The pieces are gathered and sent about 12 times a second at most, never once per token |
| `result` | `slot` and `metrics`. In blind mode, only `stopped` and `failed` |
| `error` | `slot` and `text`. That model failed, and the other one still answers |
| `yielded` | A chat turn started |
| `done` | `run_id`, `votable` and `restored` (`unloaded`, `reloaded`, `skipped`) |

The run works in a task of its own. When the page closes the stream, the stream only sets the stop flag, so a
cancelled connection can never skip the restoration.

## Cost

- **Nothing at start-up.** The page loads lazily: its module, its stylesheet (`css/model_arena_page.css`) and its
  translations (`i18n/pages/model_arena/`) load when the page first opens. The engine imports `engine/llm/model_arena`
  at the first call.
- **No polling.** Each action is one request, and each run is one stream.
- **No tool schema.** The arena is not a chat tool, so chat turns carry nothing new.

## Compared with Unsloth Studio's model comparison

These are design choices of this page. They have not been measured against Unsloth Studio.

- **Small GPUs.** The models never fight over VRAM: they run one after the other, and the room is made explicitly.
  The chat's model comes back afterwards with its own context.
- **Fair numbers.** Each answer has the GPU to itself, and both models use the same context. Each answer shows the
  load time, a TTFT that includes the load, and whether the model was already loaded.
- **The chat comes first.** A run is refused while a chat turn runs, and yields when one starts.
- **Blind mode hides the numbers too,** not only the names, and the server decides which model is A.
- **A local win table per model pair,** with nothing of the prompt or the answers kept.
- **A rating that does not depend on the order of the votes:** Bradley-Terry with a 95% interval and the votes behind
  each rating, held back until there are enough votes for it to mean something.
