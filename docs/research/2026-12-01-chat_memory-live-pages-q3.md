# Q3: live page reading on the real network (2026-12-01)

What a chat turn that asks for a live fact costs on the real network, and which pages refuse. No owner, no live chat:
a staging engine answered the questions.

## Method

- `scripts/bench/live_pages_bench.py`: a STAGING engine (the evolve harness's `StagingBenchRunner`: own ports, a
  fresh data folder in the scratch area, `CARLEGID_STAGING=1`, channels off), overlay `agent.live_page_reading: true`,
  `agent.chat_search_limit: 3`, `agent.trace: always`, router off, no llama-server, artifacts port off, and
  `residency.external_wait_s: 0`. Without that last setting, the staging engine waited 300 s before loading its model.
  It read the live engine's idle keep-alive connection to the shared Ollama as another program using Ollama (first
  attempt, 05:13). That wait is not part of a turn.
- Model `qwen3.5:4b` (installed, Ollama), think off, effort normal, one new chat per question, English. The live
  engine got no chat. The bench checked that nobody was chatting (`/api/chat-active/all`, the check of
  `lora_backend_bench.py`) before the run and before each question. The run held the GPU lock and lasted under 10
  minutes (05:53-06:02, engine start included).
- Questions, all neutral, covered opening hours, a train timetable and fare, an exchange rate, a product price,
  sports tickets and a software release with its price. A news control without a live-fact word was cut by the
  budget.
- Time split per turn: `trace_stats.split`, also available as `trace_stats.py --split`. It counts the wall time
  covered by the model calls (every kind), by `web_search`, by `fetch_webpage` / `view_webpage` and by other tools.
  Calls that run side by side count once. The trace's live_pages event shows the pages CarlEgid opened itself.
- Refusals: every page read in the chat (API messages, tool result matched to its call) was classified as ok, no text
  (a JavaScript shell under 300 characters), paywall, HTTP code, timeout or error.
- Permission dialogs in the staging engine: web tools were allowed once and everything else was denied. Two
  `read_file` calls and one `list_directory` call were denied (see the findings).

## Numbers (6 turns)

| part of a turn | p50 | p90 |
|---|---|---|
| whole turn (client wall) | 95.9 s | 159.1 s |
| model calls | 80.5 s | 114.9 s |
| web_search | 2.3 s | 9.5 s |
| page reads (fetch / view) | 2.5 s | 35.5 s |
| other tools | 0.0 s | 0.1 s |

| turn | wall | model | search | pages | CarlEgid read pages | page outcomes |
|---|---|---|---|---|---|---|
| opening hours | 50.5 s | 33.8 | 9.5 | 0 | no | (none read) |
| timetable + fare | 159.1 s | 114.9 | 2.3 | 35.5 | yes (3 in parallel, 5.35 s) | ok, ok, HTTP 403 (omio.it), ok (PDF 13.8 s), ok (PDF 16.4 s) |
| exchange rate | 53.1 s | 35.7 | 1.7 | 12.7 | no (the model read) | ok, HTTP 403 (poundsterlinglive.com) |
| product price | 119.3 s | 114.2 | 1.1 | 1.2 | no (the model read) | ok, ok |
| sports tickets | 49.4 s | 41.2 | 2.0 | 2.5 | yes | ok, ok |
| software release | 95.9 s (stopped at the budget) | 80.5 | 6.4 | 2.1 | no (the model read) | no text (jetbrains.com/pycharm/buy), ok, HTTP 403 (g2.com), ok |

- Page reads: 15. Results: 11 ok, 3 HTTP 403, 1 no text. Refusal rate 4 / 15 = 27 %. There were 0 timeouts, 0
  paywalls and 0 other errors. One `web_search` failed (news, 5.2 s), and the other search in the same step worked.
- The network is a small part of a turn: search plus pages took a median of about 9 s per turn. The model took 420 of
  the 527 s of the six turns (80 %). The slowest page reads were two regional-timetable PDFs from trenitalia.com
  (14-16 s each).
- Caveat on model time: the GPU was shared with other jobs. The engine logged `slow_mode`: qwen3.5:4b wrote at
  16-17 tokens/s, against its usual 42-45 tokens/s, with other Python processes on the GPU. On an idle GPU, model time
  should be about 2.5 times shorter. The search and page times do not depend on the GPU.

## Refusals: handled as designed

- CarlEgid's own round (timetable turn) recorded the 403 from omio.it as "Could not read: ... (HTTP 403)". The other
  pages of the round were useful, so no browser attempt was needed. This is correct (live_pages `_browser_call` runs
  only when no page of the round was useful).
- The other 403 pages and the JavaScript shell were read by the model itself, not by CarlEgid's round. The tool
  answered "try view_webpage or another source", and the model went on with other sources. No refusal was mishandled,
  so the live_pages code is unchanged.

## Findings for later (not changed here: behaviour changes, to be measured first)

1. Route parsing: "to Bologna this evening" became the place "Bologna this". `NOT_PLACE` in
   `engine/agents/loop/search_guard.py` has "evening" but not "this" / "next" / "questa" / "questo" / "prossimo".
   Because of this, `search_query_fixed` appended "Bologna this" to every query of the turn, three times. Adding those
   words to `NOT_PLACE` fixes it, with a unit test on `route_endpoints`.
2. The aggregator list is matched by exact host: `AGGREGATORS` has omio.com, but CarlEgid opened omio.it as a
   first-choice page, and it answered 403. National domains of the same aggregators (omio.it / .de, trainline.it ...)
   could be added.
3. A live fact that is not about transport (opening hours, prices) never reaches `FIT_NOW` at the first search:
   `OFFICIAL` lists only transport operators, and there are no route places. CarlEgid then opens pages only at the
   second search. In the opening-hours turn the model searched once, and the answer's values were then marked "not
   verified". A lower first-search threshold for non-route facts would be a behaviour change: it needs a switch and an
   A/B.
4. The model reads back the full page that `fetch_webpage` saved, with `read_file` / `list_directory` on the chat's
   own folder, and that asked for permission in a fresh data folder. If the live app asks too, a read of the chat's own
   saved pages could be allowed without a dialog.

## Reproduce

    flock <gpu.lock> ~/miniforge3/envs/chatbot_llm/bin/python -u scripts/bench/live_pages_bench.py \
        --stage <scratch folder> --model qwen3.5:4b --budget-s 560 --out <result.json>
    python scripts/bench/trace_stats.py --root <staging data>/traces --days 0 --split
