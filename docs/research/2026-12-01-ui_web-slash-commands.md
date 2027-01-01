# T47: the "/" commands and the 2026-10-09 features in the real interface (2026-12-01)

## Method

Two opt-in test modules in `tests/interface/live/` drive the real web interface with a scripted headless Chromium
(Playwright) on a **staging copy** of CarlEgid (`staging_app.py`):

- built the way `tests/interface/smoke_app.py` builds its throwaway app: the export tree copied into a folder of
  its own, so the engine's `data/` is new and empty; a new empty HOME; the engine offline (the fresh-install guard
  lets only loopback through); the owner signed up through the API;
- on the staging ports **8783-8785**, started only while holding the **staging lock** (`CARLEGID_STAGING_LOCK`), and
  refused when something already listens there; stopped at the end of the module;
- Ollama behind `OllamaFront`, a small loopback proxy: it offers only `qwen3.5:4b` and `bge-m3`, answers the
  embeddings itself (no embedding model loaded), can report the chat model as loaded with a chosen expiry
  (`/api/ps`, for the memory clock) or with a tiny context (`/api/show`, for the /compact fallback), keeps the chat
  payloads for the checks, and refuses pulls, deletes, copies, creations and any unload (`keep_alive: 0`): the
  shared Ollama is never changed by a test;
- a small git repository in the staging HOME is the code project (a module, a notebook, a docs folder; for the
  reviews a `feature` branch with a correctness bug and a `shell=True` injection, and an uncommitted off-by-one on
  `main`); the agent's Python is the shared `chatbot_agent` environment (only run, as on the live app), so the math
  tool has SymPy;
- `interface.status_line_command` set to a one-line `echo` script.

`test_slash_commands_staging.py` uses the fake Ollama of the fresh-install check (scripted tool calls by marker):
no model, no GPU. `test_slash_commands_model.py` points the proxy at the real Ollama with `qwen3.5:4b` (installed),
holds the **GPU lock** for the module (taken together with the staging lock: while one is busy neither is kept, so
the run never sits on the staging copy waiting for the GPU), waits while someone chats on the live CarlEgid (`/api/chat-active/all`,
read only), checks again before each step and skips the steps that would start after 25 minutes; at the end it
unloads `qwen3.5:4b` only if this run loaded it and nobody chats. `CARLEGID_STAGING_MODEL_DRY=1` runs the model
steps against the fake (proves the commands start and stop cleanly without a GPU).

Each run writes `results.md` / `results.json` (the pass / fail table) and the screenshots to
`$CARLEGID_STAGING_SHOTS`; a failed step also saves the page as it was.

    CARLEGID_TESTS_STAGING=1 CARLEGID_STAGING_LOCK=<staging.lock> python -m pytest -q tests/interface/live/test_slash_commands_staging.py
    CARLEGID_TESTS_STAGING_MODEL=1 CARLEGID_STAGING_LOCK=<staging.lock> CARLEGID_GPU_LOCK=<gpu.lock> \
        python -m pytest -q tests/interface/live/test_slash_commands_model.py

Both are skipped in the default run, which writes no results table.

## What it found (fixed)

- **/review, /review-branch and /security-review did not work on a chat left on Auto** (the default of the model
  selector). The chat stores `model: "auto"`; `review_on_demand.py` and `review_panel.py` used that string as the
  model name, so every reviewer failed with "no model with tool support for the reviewer" (the dialog showed
  `RuntimeError` per reviewer and only the deterministic security gate's finding). Now both resolve the chat's model
  as /compact already did (`compaction.main_model`: the model that wrote the last answer, else the default).
  Regression test: `tests/unit/coding/strategies/test_review_panel.py::test_a_chat_on_auto_is_reviewed_with_a_real_model`
  (fails before the fix with `['auto', 'auto']`).
- **The /context dialog drew the word "null"** under the table whenever the model's tokenizer factor was 1 (almost
  always): `body.append(..., cond ? el(...) : null)` appends the text "null". The optional line is now appended only
  when there is one.

## Results

Measured on this laptop with the engine Python, in the development mode of the modules
(`CARLEGID_STAGING_SCRATCH=1`: the free scratch ports of the interface smoke and no staging lock, exactly like
`tests/interface/test_new_features_smoke.py`; same code, same data folder, same proxy). The recorded run on the
staging ports 8783-8785 under the staging lock could not start on 2026-12-01: the lock was held for more than 25
minutes by other runs of the queue (one of them holding the staging lock while waiting for the GPU lock), so it is
queued with the qwen3.5:4b run (commands above).

Fake model, `test_slash_commands_staging.py`: **19 / 19 passed in 66 s** (copy + engine + page server + sign-up
about 20 s; the memory clock check waits 19 s for the countdown by design). No GPU.

| Check | Result |
|---|---|
| /rename: the typed name in the sidebar and the engine | pass |
| /context: the breakdown by part, total, window, no "null" | pass |
| /status: engine running, Ollama ok | pass |
| /doctor: the health checks run at once | pass |
| /export: the Markdown file downloaded with the messages | pass |
| /fork: a new chat up to the last answer, the source unchanged | pass |
| /style explanatory: the directive in the next system prompt | pass |
| /init: the CarlEgid.md draft (diff), written on "Write it" | pass |
| @file:calc.py and @folder:docs from the menu: their text reaches the model | pass |
| /rewind: "Undo the files from here" removes the turn's file; "Restart from here" edits that message | pass |
| edit_notebook on a real .ipynb (after read_file): the cell replaced, nbformat 4 kept | pass |
| math: SymPy solves x^2 = 4 (-2, 2); `$$...$$` and `$...$` drawn by KaTeX | pass |
| /add-dir: a second folder listed, then removed | pass |
| /worktree: Start, a file written in the copy only, Merge and close: the file in the project | pass |
| /worktree: Start, a file written in the copy only, Discard: never in the project, worktree inactive | pass |
| memory clock: the unload countdown goes down second by second (59s, 56s...) | pass |
| status line: model, "⎇ main" and the owner's script line | pass |
| vim mode: Esc, 0dw, x, A! on "hello brave world" | pass |
| rebound shortcut: new chat on Ctrl+Alt+N, Ctrl+Shift+O does nothing any more | pass |
| no JavaScript error, nothing refused by the Ollama proxy | pass |

Model steps against the fake (`CARLEGID_STAGING_MODEL_DRY=1`): **5 / 5 passed in 26 s** — /compact (toast +
summary dialog, messages kept, compacted point saved), /compact fallback (context forced to 256 tokens: "nothing was
compacted", the compacted point unchanged), /review (model named: `qwen3.5:4b`, not "auto"), /review-branch feature
and /security-review feature (every reviewer ran; the deterministic security gate flags the `shell=True` injection
in `backup.py:5`). The quality of qwen3.5:4b's summaries and findings is what the queued real run measures.

## Notes

- The fake model writes each scripted answer once per call, and the engine calls it again after a tool error or for
  the independent reviewer: a duplicated sentence in a fake-model screenshot is the fake's, not the interface's.
- The /compact fallback after an earlier /compact still shows the earlier summary (the one the next turns start
  from) with the "nothing was compacted" notice as an error toast; the compacted point does not move.
