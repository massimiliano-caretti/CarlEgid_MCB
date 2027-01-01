# I205 — splitting the files over 1 000 lines

The restructure moves files (`restructure.py`); this document is about the second half: splitting the large
modules by responsibility. Every split is its own commit and its own verification. Two kinds:

* **Scripted** — `split_module.py` does it from a spec in `splits.py` (a list of top-level names per new module).
  `split_module.py split-all` runs every scripted split that is not done yet, one commit each.
* **Documented** — a person does it (a class to cut into phases, a cross-package move, a model-facing library, a
  JavaScript file). The steps and the checks of each are below.

## How a scripted split keeps the behaviour

`split_module.py split <name>` (see its docstring):

1. the module `x.py` becomes a package `x/`: `git mv x.py x/__init__.py` (history follows), then each part
   `x/<part>.py` receives its top-level statements verbatim, with the comments above them; the old imports are
   copied and pruned with ruff; names of other parts are imported (runtime) or imported under `TYPE_CHECKING`
   (annotations, quoted forward references); a part that calls `globals()` imports every name;
2. `x/__init__.py` keeps the docstring, the old imports and re-exports every top-level name: every
   `from x import y` keeps working, including private names;
3. **patched names** — names that a test patches (`monkeypatch.setattr(mod, "y", …)`, `mod.y = …`,
   `patch("x.y")`, `patch.object(mod, "y")`) stay ONE module global: the patch sites are repointed to the defining
   part (`mod.part`), the other parts read the name as `_part_module.y` at call time, and the facade serves it
   through `__getattr__` (so `from x import y` inside a function sees the patch, as before);
4. loggers keep the old module's name (`getLogger("x")`), so log filters and `caplog` do not change;
5. the runtime import graph of the parts must be acyclic (else the split stops and prints the part -> part edges),
   a `global` statement naming another part's name blocks the split, a part reading a patched name that it also
   binds locally blocks the split;
6. checks: every definition of the old module is in exactly one part with the same AST size, ruff F401 / F811 /
   F821 clean on the parts, the structure ratchet's allow-list shrinks (`tests/test_structure.py --shrink`).
   A split that fails a check is rolled back (`x.py` is back, untouched).

Verification of each split (the commit of `split-all`): `verify.py imports`, `verify.py ruff`, the tests that
import the module (`grep -rl "<module>" tests`), and at the end of the series `verify.py all`.

## Status (rehearsal of 2026-10-11)

### Done by script in the rehearsal (20 modules, `split_module.py split-all`)

| Was (lines) | Now | Patch sites handled |
|---|---|---|
| engine/core/settings.py (2 239) | `core/settings/{config_files, root, agent, models, data, safety, voice, integrations, formats, science_engineering, everyday, loading}.py` | `get_settings` (2, via the facade) |
| engine/sandbox/core.py (1 313) | `sandbox/core/{profiles, detection, limits, mounts, plan, exits, dependency_watch, runner}.py` | 57 sites on 9 names (`bwrap_*`, `container_*`, `_probe_cache`, `limits_prefix`, `plan_for`, `sandbox_prefix`, `run_sandboxed`) |
| engine/llm/backends/llamacpp.py (1 174) | `llamacpp/{common, profile, server_args, openai_bridge, process, backend}.py` | 4 sites on 2 names |
| engine/formats/finance/bank.py (1 231) | `bank/{model, common, camt, pain, mt940, ofx, qif, cbi, matching, pain001_writer, describe, reading}.py` | — |
| engine/knowledge/loaders/documents.py (1 045) | `documents/{model, text, pdf, office, odf, ebook, mail, rtf, registry}.py` | — |
| engine/formats/cad/kicad.py (1 063) | `kicad/{detect, symbols, schematic, board, describe}.py` | — |
| engine/formats/legal_documents/docx_revisions.py (1 260) | `docx_revisions/{package, revisions, report, edits, redline}.py` | — |
| engine/coding/repo_index/extractors.py (1 255) | `extractors/{facts, python, tree_sitter_js, tree_sitter_generic, regex, extract}.py` | 1 |
| engine/coding/analysis/localization.py (1 108) | `localization/{model, frames, ranking, skeleton, picks, turn}.py` | 3 |
| engine/coding/analysis/ripple.py (1 012) | `ripple/{model, surface, items_tests_docs, items_i18n_config, items_dependencies, turn}.py` | 3 |
| 10 domain `tools.py` (film 1 228, mlresearch 1 359, electronics 1 306, academic 1 149, fabrication 1 110, social_science 1 046, music 1 040, garmin 1 036, graphics 1 032, homeassistant 1 014) | `tools/` package: one module per tool class (+ its own helpers), `common.py`, `catalog.py` (AGENT_TOOLS…) — automatic spec `split_module.tools_spec` | electronics 7, academic 1, fabrication 1, music 1, mlresearch 1 |

Tool names, schemas, descriptions and role prompts are byte-identical (`verify.py snapshot-compare`: 567 tool
schemas, 44 agents, both orchestrator prompts).

### Documented steps (still over 1 000 lines, or a 650-line function)

Each is one branch-sized step after the restructure, in this order of benefit / risk.

1. **`ChatRunner._run_turn`** (`agents/chat/runner.py`, 853 lines, one method of 691 lines). Not a top-level
   split. Extract the phases as functions over the existing `agents/chat/turn_context.py` `TurnContext`, one
   phase per commit: `chat/admission.py` (rate, permission, budget, side questions), `chat/setup.py` (model,
   effort, harness profile, tool set), `chat/execution.py` (loop, retries, best-of-N / tree search),
   `chat/finish.py` (post-turn hooks, title, follow-ups, journal). Goal: `_run_turn` ≤ 60 lines.
   Check per commit: `tests/unit/llm/context/test_prefix_stability.py`, `test_turn_prefix_extension.py`,
   `tests/unit/coding/workspace/test_layers_chat_notes.py` (I128 layering), every test under
   `tests/unit/agents/chat/` and `tests/unit/agents/loop/`, `verify.py snapshot` before / after; at the end the
   owner's live smoke (restart, `scripts/release/smoke_live.py`, log scan, stop).
2. **`VerificationSession`** (`coding/verification/session.py`, one class of 1 040 lines). Move the phases into
   `verification/phases/{baseline, static, tests, intent, report}.py` as functions over a `SessionState`
   dataclass; `Budget` and `VerificationReport` to `verification/report.py`; the class stays as the coordinator.
   Check: `tests/unit/coding/verification/`, `tests/unit/agents/review/`.
3. **`KnowledgeIndex`** (`knowledge/knowledge_index.py`, one class of 1 026 lines). `knowledge/index/{store,
   indexing, watching, search, formatting}.py`, `KnowledgeIndex` a facade composing them. `MAX_FILE_BYTES` is
   patched by a test: keep it in the module that reads it. Check: `tests/unit/knowledge/`, `test_document_rag.py`.
4. **`tools/files/inspect.py`** (1 426: the archive library + `InspectFileTool` / `ExtractArchiveTool` + format
   sniffers). Two scripted steps: (a) a spec in `splits.py` (`archives_kinds, archives_limits, archives_backends,
   archives_extract, archives_listing, sniffers, tools`) — 6 object patch sites (`_module`, `backends_for`,
   `check_listing`, `safe_extract`), handled by the splitter; (b) move the library parts to
   `formats/archives/` with `restructure.py` (add their FILE_MOVES, `plan`, `move`, `rewrite`); the sniffers go to
   `formats/common/describe.py` with the 19 `describe_*_upload` of `api/routes/files/files.py`.
   Check: `tests/unit/tools/files/`, `test_document_rag.py`, the archive tests.
5. **`tools/code/refactor.py`** (`RefactorTool` 527 lines). Top-level helpers with the splitter (spec:
   `rename` (jedi plans, references, leftovers), `signature` (Signature, CallSite, insertion / removal), `move`
   (`_python_move_plan`, `_module_leftovers`), `edits` (`_apply_edits`, `_body_end_line`)); then the class's own
   methods by hand. The jedi tests hang on some machines: run them with a timeout.
6. **`sandbox/helpers/pylib/carlegid_astro.py`** (1 928) and **`carlegid_data.py`** (1 048): libraries offered
   to the model inside the sandbox (`import carlegid_astro`): a package with an `__init__` re-exporting
   everything, as `carlegid_math/` already does. The splitter's audit does not see their tests (they import the
   module by path through `sys.path`): audit `monkeypatch` on them by hand. Check: `tests/unit/sandbox/helpers/`,
   the astronomy and statistics tests.
7. **`scripts/bench/run_coding_bench.py`** (2 079) → `scripts/bench/coding/{environment, history, tasks, workspace,
   runner, __main__}.py` with `scripts/bench/run_coding_bench.py` as a 5-line launcher; **`run_eval.py`** (1 065),
   **`run_comprehension_eval.py`** (1 044) → shared `scripts/eval_kit/` (load / validate / select cases,
   summaries, argument parsing); **`evolve_harness.py`** (1 009). Their tests import them by bare name
   (`importlib.import_module("run_coding_bench")`) and patch the module object: audit by hand.
   Check: `tests/tooling/`.
8. **JavaScript**: `integrations/vscode-carlegid/media/chat.js` (1 850) → `media/chat/{state, render, stream,
   commands, attachments, main}.js`; `interface/js/chat_controller.js` (1 015) → send / stream, attachments,
   slash commands, turn state. Check: `node --check`, `scripts/dev/check_ui.sh`, the node-driven tests in
   `tests/interface/`, `node --test integrations/vscode-carlegid/test`.
9. **Tests**: `tests/unit/domains/framework/test_domain_routing_corpus.py` (1 455: mostly the case table — move
   the cases to a JSON file next to it), `tests/unit/coding/verification/test_build_adapters.py` (1 108),
   `tests/unit/agents/review/test_reliability_fixes.py` (1 038, a grab-bag: split by subject). Check: the
   collected test count is unchanged (`pytest --collect-only -q | tail -1`).
10. **`formats/diagrams/layout.py`** (1 009, one layered-layout algorithm): keep (a single algorithm; the plan's
    "K" class); it stays on the allow-list.
