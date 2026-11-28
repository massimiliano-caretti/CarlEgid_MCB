# Implementing TODO items — rules for every implementer

You work in an ISOLATED git worktree of the CarlEgid repository (the Agent tool created it for you; your current
directory is its root). Commit your work on your branch at the end (one or more commits; author is fine as configured;
end messages with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`). The coordinator merges the branches.

Python: `/home/user/miniforge3/envs/chatbot_llm/bin/python` ($PY). Tests: `$PY -m pytest tests/<files> -q -p no:cacheprovider`.
Lint: `$PY -m ruff check <files>`. JS: `node --check <file>`; VS Code extension tests: `node --test integrations/vscode-carlegid/test`.
Read the item texts in TODO.md (section "2. To implement") — they are the specification, with the constraints at the
top of the file. Also respect the project rules already followed by the code: English source text (Italian only as a UI
translation), hardware-agnostic (thresholds measured or relative), prompt-cache contract (the stable prompt and the turn
note are byte-identical between the requests of a turn, earlier messages are never edited, nothing extra in the
tool-call dicts sent back to the model), no model downloads ever, no `pip install` of new packages (optional-if-installed
only), and the FUNDAMENTAL rule: CarlEgid never deletes or empties a user file/folder without the user's explicit consent.

## Non-regression rules (mandatory)
1. A new behaviour that changes what an existing user sees or what is sent to a model is behind a setting and OFF by
   default unless the TODO item says it is safe on by default; with it off, prompts are byte-identical (write a test
   for that). New UI controls that only add an option are fine.
2. Never weaken a safety mechanism: sandbox, permission policies, explicit confirmations for destructive/external
   actions, protected paths, the network gate, secret masking, owner-only routes. New routes: decide owner-only vs
   per-user explicitly and test the access rule (a network user must not reach another user's data).
3. Every item gets tests: behaviour tests (and a multi-turn ChatRunner test when the item touches the agent loop) + an
   "off = unchanged" test where applicable. New test files: tests/unit/<engine path of the code>/test_<subject>.py (the item code goes in the docstring,
   never in the file name; tests/test_structure.py checks the layout).
4. Before finishing: run your new tests AND every existing test file that imports the modules you changed (find them
   with grep), ruff on touched Python files, node --check on touched JS. All green. If something cannot be made green
   without a design decision, leave that part out and report it.
5. Settings: add new keys to engine/core/settings.py AND config/settings.yaml (documented with a comment).
6. Translations: DO NOT edit interface/i18n/*.json, integrations/vscode-carlegid/l10n/*.json or package.nls*.json.
   Use t("...") / mark("...") / msg("...") for new user-visible strings as the code already does, and list EVERY new
   string in /tmp/claude-1000/-home-user-PYTHON-CODE-CarlEgid-MCB/9fa582a6-da3f-4e2c-8d04-cc4c6d8ceefd/scratchpad/i18n_<group>.json
   as {"web": [...], "vscode": [...]}.
7. TODO.md: do not edit it.
8. Keep the style of the surrounding code: comment density, naming, module docstrings that explain the mechanism. No
   internal planning codes (I61, D4...) in code comments.

## Shared environment
- A real CarlEgid instance may run on ports 8780/8781: never stop, restart or call it; never run start/stop scripts
  or smoke_live.py; never load Ollama models (mock them as the existing tests do).
- Do not run the full test suite (the coordinator does); run the relevant files.
- Other groups edit other areas in parallel. Shared files (engine/core/settings.py, config/settings.yaml,
  engine/tools/framework/registry.py, engine/agents/tool_choice/tool_selector.py, engine/tools/files/inspect.py,
  engine/tools/media/understanding.py, engine/api/routes/files/files.py (upload_describers list), engine/agents/strategy/expert_call.py):
  keep your edits small and localised (append a block next to the existing ones).

## Report (final message)
Per item: DONE / PARTIAL / NOT DONE, what was built (files, settings with defaults, routes, UI), what stays off by
default, the tests and their results, commands run, branch and commits, anything left for a decision.
