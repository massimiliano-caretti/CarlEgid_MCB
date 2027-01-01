# Tool choice of a live model with the real definitions (TM-7, 2026-12-01)

## Method

`scripts/eval/tool_choice_live_eval.py` on `eval/tool_choice/cases.jsonl` (80 cases fixed before the run: 40 natural,
15 ambiguous with two accepted tools, 15 needing no tool, 5 for the flat domain tools offered together, 5 naming a
tool with an operation catalogue). Each case: the tool list a chat turn starts with (ToolSelector.select with base,
keywords and semantic extras through the bge-m3 copy CarlEgid already held; the settings' tool variants; flat tools
made as a domain run makes them), sent through provider_tools to Ollama's /api/chat with a short fixed system prompt,
qwen3.5:4b (`ollama.default_model`), temperature 0, seed 7, num_ctx 16384, no thinking. Only the first reply is
scored. Run under the shared GPU lock after checking that no chat was in progress on CarlEgid (none), with no
engine started and no chat sent to it; 280 s of requests; the model was unloaded afterwards.

## Numbers

| Kind | Cases | Right tool | Valid arguments | Notes |
|---|---:|---:|---:|---|
| natural | 40 | 37 | 37 / 37 | tool offered in 39 of 40; one direct answer (remember not offered), read_file for an outline, git_status before a push |
| ambiguous | 15 | 14 | 14 / 14 | second accepted tool in 7; one explore |
| no tool | 15 | 14 direct answers | - | one false call (canvas_document) |
| flat | 5 | 4 | 4 / 4 | contacts_save instead of business_crm |
| catalogue | 5 | 4 | 4 / 4 | query_sqlite when sql_database was not offered |

Median latency 2,215 ms, p90 7,802 ms; 4,433 prompt tokens per request on average. No unknown tool name, no
malformed arguments, find_tools never called.

## Reading

The descriptions and the per-turn selection work for the default model: the misses are plausible neighbours, not
errors of format. Two selection gaps show up: "ricordati per sempre" does not bring `remember` into the lean core set
(keywords), and a request naming `sql_database` does not offer it (it was reached through query_sqlite instead).
The find_tools "<tool> <operation>" flow was not exercised by the model, because the tool was always in the list; a
case set where the tool is deliberately left out would measure it. One run, one model: the 9B model and thinking on
are not measured.
