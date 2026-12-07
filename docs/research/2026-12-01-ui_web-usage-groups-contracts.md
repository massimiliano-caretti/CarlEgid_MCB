# 2026-12-01 - ui_web: usage by group (FEAT-21) and the untyped web operations (AR-13)

## FEAT-21: the usage dashboard by group

### What was already there

The per-group view had landed before this wave (commit "Usage dashboard by group", FEAT-21): `per_group` and
`groups` in `UsageStats.summary`, the `group` filter of `GET /api/stats?scope=all`, the Groups table and the group
filter in More > Statistics, the groups in the CSV, the i18n in every language, and tests on a temporary database
(`tests/unit/maintenance/test_usage_dashboard.py`, `tests/interface/test_stats_panel_groups.py`). An account in
several groups counts in each of them (`shared_members`, the note under the table).

The plan asked for "one SQL query" per group. The code does better: it reads `turn_stats` no further time. The
per-account rows the owner's view already computes (one aggregate per account and model, priced per model) are summed
over each group's members. The members come from the two small group tables.

### What this wave added: the price editor

No screen let the owner set the prices, `integrations.usage_prices.models`. The only way was to edit
`config/settings.local.yaml` by hand. Now More > Statistics has an owner-only section, "Prices of remote models".
It opens collapsed and asks for nothing until it is opened. Each line holds a model name or pattern and the USD per
million tokens read and written. It is saved with `PUT /api/stats/prices`:

- `checked_prices` refuses each wrong entry with a reason: an empty name, a name over 120 characters, a control
  character, anything but two numbers from 0 to 100,000, a boolean, or more than 100 lines. Nothing is dropped
  silently.
- The prices are written as text into `config/settings.local.yaml` by `engine/core/settings/local_edit.py`, the same
  editor the llama.cpp switches and the providers use. Only the changed key's lines are touched, and the owner's
  comments and other lines stay byte for byte. The old file is kept first in
  `data/settings_backups/settings.local.yaml.<stamp>.before-usage-prices`.
- The new prices apply at once: the next statistics are priced with them, with no restart.
- `GET /api/stats/prices` gives back only the entries `price_of` actually uses (`valid_prices`).
- Both routes are owner only (403 for another account) and typed (`UsagePrices`).

Tests:
- `test_the_prices_are_checked` covers the validation.
- `test_the_owner_sets_the_prices_and_the_figures_follow` runs on the test's own settings. It checks the YAML is
  written with the owner's lines kept, the backup is made, the cost goes from null to 4.5 USD right after saving, a
  wrong entry is refused with the file untouched, an empty map removes the prices, and a network account is refused.
- `test_the_owner_edits_the_prices_of_remote_models` (node, fake DOM) checks the section asks nothing before it is
  opened, loads once, leaves out an empty line, saves, prices the figures again, and shows the engine's error.

### Measurement: does the by-group view slow the statistics down?

Method: `UsageStats.summary(all_users=True)` before (HEAD~1 `usage_stats.py`, no groups) and after (HEAD), on a
temporary database. The data:
- 50,000 turns spread over the last ~347 days;
- 50 accounts, 900 chats, 5 models;
- 10 groups of 8 accounts, 80 memberships, overlapping so that some accounts are in two groups.

The two versions were called interleaved, 21 pairs after 2 warm-ups. The machine was heavily loaded during the run
(load average ~55 on 20 threads, with the other agents' runs). Wall time was therefore noisy, so the comparison uses
process CPU time and the median of the paired ratios.

| period | CPU before (no groups) | CPU after (10 groups) | paired ratio after/before | one group's filter (8 of 50 accounts) |
|---|---|---|---|---|
| 7 days | 19.3 ms | 19.4 ms | 1.009 | 2.1 ms (0.11x) |
| 30 days | 34.1 ms | 34.4 ms | 1.008 | 5.6 ms (0.15x) |
| 365 days | 543.1 ms | 537.8 ms | 0.995 | 136.5 ms (0.25x) |

Result: no regression. The by-group rows cost under 1% (within noise), and filtering by one group makes the
dashboard 4-9x cheaper because every query keeps only that group's members. The script was a temporary one in the
scratchpad. It rebuilt the database above and compared the two `UsageStats` classes in one process.

### What is left for the owner (a step for the guided page)

This step is optional, and only for the owner. If you use a remote model (Claude, GPT, Gemini, OpenRouter...), open
More > Statistics. Then open "Prices of remote models" and add one line per model: its name, or a pattern ending in
`*`, then the USD per million tokens read and written, from your provider's price list. Press "Save prices". The
estimated costs appear at once. A local model needs no price. CarlEgid has no built-in prices on purpose, because the
providers change them.

## AR-13: the untyped web operations

The item expected some of the 26 entries in `tests/support/untyped_web_operations.json` to be plain JSON that could
be typed. Possible candidates were `POST /api/arena/{id}/apply`, `GET .../task-state`, `POST .../terminal/run`,
`POST /api/model-arena/run`, `GET /api/knowledge/open` and `GET /api/record/{id}/transcript`. Each handler was read,
and the route table was walked to see what each endpoint returns. None of them is plain JSON:

| operation | what it returns |
|---|---|
| POST /api/arena/{arena_id}/apply | Server-Sent Events: the permission dialog, then `arena_update` and `done` |
| POST /api/chat/{id}/terminal/run | Server-Sent Events: the permission dialog, then `terminal_result` and `done` |
| POST /api/model-arena/run | Server-Sent Events: the two models' answers as they stream |
| GET /api/runs/.../task-state | a JSON *file* (`Content-Disposition: attachment`), read back by `POST /api/runs/import` |
| GET /api/knowledge/open | a file: the indexed document, served inline for the citations |
| GET /api/record/{id}/transcript | a Markdown file download |

The other 20 are the downloads and streams the item already named: exports, bundles, WAV/GLB/PNG files, SSE, MJPEG,
the cache-cleanup sizes over SSE, and the speech WAV. No entry is about `/api/personality`. The contracts package
says files and SSE are out of scope for a JSON response model (`engine/api/contracts/__init__.py`), so typing them
would describe a body the client never parses as the route's answer. For that reason no entry was removed.

What changed:
- The list now carries its reason: `{operation: reason}`. Each reason starts with "a file (", "Server-Sent Events" or
  "a stream (".
- `test_web_only_untyped_operations_only_shrink` refuses any entry whose reason is not a file or a stream. A plain
  JSON route can no longer hide in the list: it must be typed.
- The two stale descriptions were corrected: `engine/api/contracts/__init__.py` and `docs/DEVELOPMENT_RULES.md` no
  longer say "/api/personality".

Suggested item text: "26 left, all downloads or streams (each with its reason in
tests/support/untyped_web_operations.json; the test refuses a JSON one)".
