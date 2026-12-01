# T33: browser smoke of the new features' web interface (2026-12-01)

## Method

`tests/interface/test_new_features_smoke.py` opens the real interface in headless Chromium (Playwright) against a
throwaway CarlEgid built by `tests/interface/smoke_app.py`:

- the export tree (`scripts/dev/sync_export.py`'s files, working-tree content) copied into a temporary folder, so the
  engine's `data/` is that folder's; the live app (8780-8782) and its data are never touched;
- the versioned `config/settings.yaml` with only the ports (free ones, never 8770-8789) and Ollama's address changed;
  a new empty HOME; `CARLEGID_PROGRAM_AUTODETECT=0`;
- the engine started as its own process by `smoke_engine_child.py`, offline (the fresh-install guard refuses every
  connection but loopback), and `interface/serve_interface.py` forwarding `/api/` to it;
- the fake Ollama of the fresh-install check in the test process (no GPU, no model loaded); `chat_installed = False`
  leaves only the embedding model, the first-run guide's case;
- the owner signed up through the API; the browser gets the session token, as after signing in.

Each test opens a new page, drives the controls with real clicks and typing, and fails on any console error, page
exception, 4xx / 5xx on a GET or 5xx on anything. Screenshots: `$CARLEGID_SMOKE_SHOTS`.

## Numbers (this laptop, engine Python; two complete green runs)

| | |
|---|---|
| tests | 11 (first-run guide + appearance step, Health / model guide, coding clients, API keys, webhooks + packages, share dialog, project toolbox, Try N approaches, document inspector + query test, library agents + @name, prompts + recipes) |
| whole file | 90 s and 78 s (the second while tests/tooling ran beside it) |
| throwaway app up (copy + engine + page server + sign-up) | 16-27 s |
| GPU | none used (the fake Ollama answers; the memory planner only reads nvidia-smi) |

## What it found

- With only the default embedding model pulled (bge-m3), `GET /api/models` listed bge-m3: the first-run model guide
  never opened (its list was not empty) and the model selector offered a model nobody can chat with. The route left
  out only names containing "embed". Fixed: `ModelInfo.embedding_only` also reads Ollama's capabilities
  (embedding without completion); `tests/unit/llm/catalogue/test_embedding_only_models.py`.
- Everything else opened, rendered and worked with no console error and no failed request.
