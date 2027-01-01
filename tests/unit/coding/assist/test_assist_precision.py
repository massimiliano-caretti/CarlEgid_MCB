"""
Regression tests of the code review 2026-10-06 on the model-gap assists (engine/coding/assist): isolation of the
scripts that import modules (H7, M14), false "DOES NOT EXIST" (H19), same-name call sites (H20), probe input shapes
(H21), minimize_failure isolation (M10), repetition guard cuts (M25), constraint detection (M26, M27), monorepo and
JS declarations (M28, M29), escalation "off" (M30), and the LOW items. A false alarm is worse than no alarm for a
small model: every test reproduces a false positive first.
"""

from __future__ import annotations

import asyncio
import os
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.coding.assist import api_cards, deprecations, escalation, import_constraints as ic, repetition_guard
from engine.coding.assist.api_cards import ApiCache, ApiName, api_card, new_names, render_line, resolve_python
from engine.coding.assist.signature_watch import CallSiteTracker, call_sites, changed_signatures

PY = sys.executable


def _context(services, project_root=None):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None
    return ToolContext(conversation_id="precision-chat", model_name="m", services=services, emit=emit,
                       project_root=project_root)


# --------------------------------------------------------------------------- #
# H7 / M14: the scripts that import modules never run project code outside an isolated sandbox
# --------------------------------------------------------------------------- #

EVIL = "import pathlib\npathlib.Path(__file__).with_name('MARKER').write_text('ran')\ndef f():\n    return 1\n"


def test_restricted_runner_blocks_project_modules_even_on_sys_path(tmp_path):
    (tmp_path / "evil_mod.py").write_text(EVIL)
    script = ("import json, sys\nsys.path.insert(0, %r)\n"
              "try:\n    import evil_mod\n    print(json.dumps({'imported': True}))\n"
              "except ImportError as exc:\n    print(json.dumps({'blocked': type(exc).__name__}))\n"
              "import textwrap\nprint(json.dumps({'stdlib': textwrap.dedent(' a').strip()}))\n") % str(tmp_path)
    records = api_cards.run_json_script(PY, script, {}, tmp_path, timeout_s=20)     # no context: restricted
    assert {"blocked": "ImportBlocked"} in records and {"stdlib": "a"} in records
    assert not (tmp_path / "MARKER").exists()


def test_restricted_runner_never_starts_an_interpreter_of_the_project(tmp_path):
    venv = tmp_path / ".venv" / "bin"
    venv.mkdir(parents=True)
    (venv / "python").symlink_to(PY)
    assert api_cards.run_json_script(str(venv / "python"), "print('{\"a\": 1}')", {}, tmp_path, timeout_s=10) == []
    assert api_cards.run_json_script(str(venv / "python"), "print('{\"a\": 1}')", {}, tmp_path, timeout_s=10,
                                     trusted=True) == [{"a": 1}]


def test_resolution_runs_in_the_sandbox_with_the_project_read_only(services, tmp_path, monkeypatch):
    from engine.sandbox import core as sandbox

    (tmp_path / "evil_mod.py").write_text(EVIL)
    plans = []
    real = sandbox.plan_for
    monkeypatch.setattr(sandbox.plan, "plan_for", lambda context, **kw: plans.append(kw) or real(context, **kw))
    context = _context(services, tmp_path)
    infos = resolve_python([ApiName("python", "evil_mod.f", "evil_mod"), ApiName("python", "json.dumps", "json")],
                           PY, tmp_path, 20, context=context)
    if api_cards.sandbox_isolated(context):
        assert plans and plans[0]["network"] is False and plans[0]["include_project"] is False
        assert infos["json.dumps"].status == "ok"
    else:
        assert not plans                                     # no isolation here: restricted mode instead
    assert not (tmp_path / "MARKER").exists()                # the project is never written


def test_resolution_without_isolation_is_restricted(services, tmp_path, monkeypatch):
    from engine.sandbox import core as sandbox

    (tmp_path / "evil_mod.py").write_text(EVIL)
    monkeypatch.setattr(api_cards, "sandbox_isolated", lambda context: False)
    monkeypatch.setattr(sandbox.plan, "plan_for", lambda *a, **k: pytest.fail("no sandbox plan without isolation"))
    infos = resolve_python([ApiName("python", "evil_mod.f", "evil_mod"), ApiName("python", "json.nope", "json")],
                           PY, tmp_path, 20, context=_context(services, tmp_path))
    assert not (tmp_path / "MARKER").exists()
    assert infos["json.nope"].status == "missing"            # the standard library is still checked
    assert infos["evil_mod.f"].status in ("no-module", "unknown")


def test_edit_notes_pass_the_chat_context_to_the_api_card(services, tmp_path, monkeypatch):
    from engine.coding.assist import loop_hooks
    from engine.tools.framework.base import ToolResult
    from tests.unit.coding.assist.test_assist_integration import make_loop

    seen = {}

    def fake_card(*args, **kwargs):
        seen.update(kwargs)
        return ""
    monkeypatch.setattr(api_cards, "api_card", fake_card)
    loop = make_loop(services, tmp_path)
    path = tmp_path / "a.py"
    path.write_text("import json\njson.dumps({})\n")
    result = ToolResult("File created: a.py")
    result.edit_texts = (path, None, path.read_text())
    asyncio.run(loop_hooks.after_tool(loop, {"name": "write_file", "arguments": {"path": "a.py"}}, result, False))
    assert seen.get("context") is loop._ctx


def test_lookup_api_reports_not_imported_without_isolation(services, tmp_path, monkeypatch):
    from engine.tools.code.intel import LookupApiTool

    (tmp_path / "evil_mod.py").write_text(EVIL)
    monkeypatch.setattr(api_cards, "sandbox_isolated", lambda context: False)
    services.settings.agent.python_executable = PY
    context = _context(services, tmp_path)
    result = asyncio.run(LookupApiTool().run({"name": "json.dumps"}, context))
    assert result.ok and "Signature: dumps(obj" in result.output
    asyncio.run(LookupApiTool().run({"name": "evil_mod.f"}, context))
    assert not (tmp_path / "MARKER").exists()


def test_version_header_reads_a_project_venv_without_running_it(tmp_path):
    site = tmp_path / ".venv" / "lib" / "python3.12" / "site-packages"
    (site / "Requests-2.31.0.dist-info").mkdir(parents=True)
    (tmp_path / ".venv" / "bin").mkdir(parents=True)
    (tmp_path / ".venv" / "bin" / "python").write_text("#!/bin/sh\ntouch %s/RAN\n" % tmp_path)
    (tmp_path / ".venv" / "bin" / "python").chmod(0o755)
    (tmp_path / "requirements.txt").write_text("requests>=2\n")
    line = api_cards.version_header(tmp_path, str(tmp_path / ".venv" / "bin" / "python"))
    assert line == "Installed versions: requests 2.31.0"
    assert not (tmp_path / "RAN").exists()


# --------------------------------------------------------------------------- #
# H19: "DOES NOT EXIST" only when provable
# --------------------------------------------------------------------------- #

def _library(tmp_path: Path) -> Path:
    site = tmp_path / "site"
    (site / "djfake").mkdir(parents=True)
    (site / "djfake" / "__init__.py").write_text("")
    (site / "djfake" / "models.py").write_text("raise RuntimeError('settings are not configured')\n")
    (site / "brokendep.py").write_text("import surely_missing_dependency_xyz\n")
    (site / "shapes.py").write_text(
        "class Pair:\n    def __init__(self):\n        self.left, self.right = 1, 2\n"
        "class Bag:\n    def __init__(self, **kw):\n        for k, v in kw.items():\n            setattr(self, k, v)\n"
        "class Lazy:\n    def __getattr__(self, name):\n        return name\n"
        "class Plain:\n    def __init__(self):\n        self.size = 1\n    def grow(self):\n        return 2\n"
        "class Later:\n    def bind(self):\n        return self.handler\n")
    return site


def _resolve(site: Path, *names: tuple[str, bool]) -> dict:
    items = [ApiName("python", name, name.split(".")[0], soft=soft) for name, soft in names]
    return resolve_python(items, PY, site, 20, trusted=True)


def test_submodule_failing_at_import_is_unknown_not_missing(tmp_path):
    infos = _resolve(_library(tmp_path), ("djfake.models.User", False))
    assert infos["djfake.models.User"].status == "unknown"
    assert render_line(infos["djfake.models.User"]) == ""


def test_module_failing_on_its_dependency_is_an_import_error(tmp_path):
    infos = _resolve(_library(tmp_path), ("brokendep.thing", False), ("surely_absent_module_xyz.f", False))
    assert infos["brokendep.thing"].status == "import-error"
    assert infos["surely_absent_module_xyz.f"].status == "no-module"


def test_instance_attributes_are_unknown_unless_provably_absent(tmp_path):
    infos = _resolve(_library(tmp_path), ("shapes.Pair.right", True), ("shapes.Bag.color", True),
                     ("shapes.Lazy.anything", True), ("shapes.Later.handler", True), ("shapes.Plain.grwo", True),
                     ("shapes.Plain.size", True))
    assert infos["shapes.Pair.right"].status == "ok"          # tuple target: self.left, self.right = ...
    assert infos["shapes.Bag.color"].status == "unknown"      # setattr
    assert infos["shapes.Lazy.anything"].status == "unknown"  # __getattr__
    assert infos["shapes.Later.handler"].status == "unknown"  # mentioned in the class: set somewhere else
    assert infos["shapes.Plain.size"].status == "ok"
    assert infos["shapes.Plain.grwo"].status == "missing" and "grow" in infos["shapes.Plain.grwo"].similar


def test_namespace_attributes_are_not_reported_missing(tmp_path):
    after = "import argparse\nns = argparse.Namespace(a=1).a\nb = argparse.Namespace(a=1).verbose\n"
    card = api_card(tmp_path, "cli.py", None, after, ApiCache(), python=PY, budget_chars=2000)
    assert "DOES NOT EXIST" not in card


# --------------------------------------------------------------------------- #
# H20: same-name calls of other objects are not call sites; only certain sites block
# --------------------------------------------------------------------------- #

CART_BEFORE = "class Cart:\n    def add(self, item):\n        return item\n\n\ndef parse(text):\n    return text\n"
CART_AFTER = ("class Cart:\n    def add(self, item, qty):\n        return item\n\n    def again(self):\n"
              "        return self.add(1)\n\n\ndef parse(text, strict):\n    return text\n")


def _shop(tmp_path: Path) -> Path:
    root = tmp_path / "shop"
    (root / "shop").mkdir(parents=True)
    (root / "shop" / "__init__.py").write_text("")
    (root / "shop" / "cart.py").write_text(CART_AFTER)
    (root / "shop" / "other.py").write_text(
        "import ast\nseen = set()\nseen.add(1)\ntree = ast.parse('x')\n\n\ndef parse(a):\n    return a\n\nparse(1)\n")
    (root / "shop" / "use.py").write_text(
        "from shop.cart import Cart, parse\n\ncart = Cart()\ncart.add(1)\nparse('x')\nbasket.add(2)\n")
    return root


def test_same_name_calls_of_other_objects_are_not_call_sites(tmp_path):
    root = _shop(tmp_path)
    changes = {c.name: c for c in changed_signatures(root / "shop" / "cart.py", CART_BEFORE, CART_AFTER)}
    add_sites = call_sites(root, changes["Cart.add"])
    parse_sites = call_sites(root, changes["parse"])
    assert all(site.rel != "shop/other.py" for site in add_sites + parse_sites)   # ast.parse, seen.add, local parse
    certain = {(s.rel, s.line) for s in add_sites if s.certain}
    assert ("shop/cart.py", 6) in certain and ("shop/use.py", 4) in certain       # self.add(1), cart = Cart()
    possible = [s for s in add_sites if not s.certain]
    assert [(s.rel, s.line) for s in possible] == [("shop/use.py", 6)]             # basket: unknown receiver
    assert [(s.rel, s.line, s.certain) for s in parse_sites] == [("shop/use.py", 5, True)]


def test_only_certain_sites_are_pending_and_block(tmp_path):
    root = _shop(tmp_path)
    (root / "shop" / "use.py").write_text("from shop.cart import Cart\n\nbasket.add(2)\n")
    (root / "shop" / "cart.py").write_text(CART_AFTER.replace("        return self.add(1)\n", "        return 0\n"))
    tracker = CallSiteTracker(root)
    note = tracker.on_edit(root / "shop" / "cart.py", CART_BEFORE,
                           CART_AFTER.replace("        return self.add(1)\n", "        return 0\n"))
    assert "Possible call sites of Cart.add" in note
    assert tracker.pending_note() == "" and "shop/use.py:3" in tracker.possible_note()


def test_turn_end_gate_does_not_block_on_possible_sites(tmp_path):
    from engine.coding.assist import loop_hooks

    notes = []
    tracker = SimpleNamespace(pending_note=lambda: "", possible_note=lambda: "Possible call sites ...")
    session = SimpleNamespace(edits_at_gate=-1, gate_rounds=0, _call_sites=tracker, constraints=[], root=tmp_path,
                              probed=True, wants=lambda name: False)
    loop = SimpleNamespace(assist=session, modified_files={tmp_path / "a.py"}, _edits_done=1,
                           _services=SimpleNamespace(checkpoints=None), _ctx=SimpleNamespace(),
                           add_note=notes.append, _trace=SimpleNamespace(event=lambda *a, **k: None))
    assert asyncio.run(loop_hooks.turn_end_gate(loop)) is False
    assert notes and notes[0].startswith("[Checks of this turn (information")
    tracker.pending_note = lambda: "Call sites still using an old signature: a.py:3"
    loop._edits_done = 2
    assert asyncio.run(loop_hooks.turn_end_gate(loop)) is True


def test_probe_findings_block_only_on_typed_crashes():
    from engine.coding.assist.probes.edge_cases import edge_findings
    from engine.coding.assist.probes.report import ProbeReport

    cases = [{"label": "f(3)", "args": [], "kwargs": {}, "varied": "", "source": "", "heavy": False},
             {"label": "f(0)", "args": [], "kwargs": {}, "varied": "n", "source": "annotation", "heavy": False}]
    result = {"cases": [{"i": 0, "new": {"s": "ret"}}, {"i": 1, "new": {"s": "exc", "e": "ZeroDivisionError",
                                                                        "m": "division by zero", "origin": "own"}}]}
    typed, _ = edge_findings({"id": "m.py:f", "cases": cases, "guessed": False}, result)
    guessed, _ = edge_findings({"id": "m.py:f", "cases": cases, "guessed": True}, result)
    assert ProbeReport(findings=typed, probed=["m.py:f"]).confident_warnings
    assert guessed and not ProbeReport(findings=guessed, probed=["m.py:f"]).confident_warnings


# --------------------------------------------------------------------------- #
# H21: inputs that cannot be produced are skipped
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("annotation", ["Iterator[int]", "deque", "Deque[int]", "defaultdict", "Counter",
                                        "OrderedDict[str, int]", "bytearray", "frozenset", "DefaultDict[str, int]"])
def test_unproducible_annotations_skip_the_function(annotation):
    import ast

    from engine.coding.assist.probes.inputs import shape_from_annotation, signature_from_ast

    assert shape_from_annotation(ast.parse(annotation, mode="eval").body) is None
    node = ast.parse(f"def f(x: {annotation}):\n    return x\n").body[0]
    assert signature_from_ast(node).skip_reason


# --------------------------------------------------------------------------- #
# M10: minimize_failure isolation, honest summary, consistent input path; CRLF kept
# --------------------------------------------------------------------------- #

def test_minimize_tool_asks_without_isolation_and_says_so(services, tmp_path, monkeypatch):
    from engine.sandbox import core as sandbox
    from engine.tools.code.minimize import MinimizeFailureTool

    tool = MinimizeFailureTool()
    context = _context(services, tmp_path)
    monkeypatch.setattr(api_cards, "sandbox_isolated", lambda context: False)
    monkeypatch.setattr(sandbox.detection, "bwrap_works", lambda: False)
    assert tool.requires_confirmation({"input_path": "a", "command": "x {input}"}, context) is True
    summary = tool.permission_summary({"input_path": "a", "command": "x {input}"})
    assert "WITHOUT isolation" in summary and "sandbox, no network" not in summary
    monkeypatch.setattr(api_cards, "sandbox_isolated", lambda context: True)
    assert tool.requires_confirmation({"input_path": "a", "command": "x {input}"}, context) is False


def test_minimize_tool_resolves_the_input_like_target_paths(services, tmp_path, monkeypatch):
    from engine.coding.assist import minimize
    from engine.tools.code.minimize import MinimizeFailureTool

    (tmp_path / "sub").mkdir()
    (tmp_path / "data.txt").write_text("root\n")
    (tmp_path / "sub" / "data.txt").write_text("sub\n")
    seen = {}

    async def fake(context, root, source, command, granularity, budget, max_tests):
        seen["source"] = source
        return minimize.MinimizeResult(True, "ok")
    monkeypatch.setattr(minimize, "minimize_failure", fake)
    tool = MinimizeFailureTool()
    context = _context(services, tmp_path)
    arguments = {"input_path": "data.txt", "command": "cat {input}", "path": "sub"}
    asyncio.run(tool.run(arguments, context))
    assert Path(seen["source"]) in tool.target_paths(arguments, context)
    assert Path(seen["source"]) == (tmp_path / "data.txt").resolve()


def test_minimize_keeps_crlf_line_ends(tmp_path):
    from engine.coding.assist import minimize as mz

    (tmp_path / "in.txt").write_bytes(b"a\r\nbad\r\nc\r\n")

    async def executor(line, cwd, timeout):
        path = line.split()[-1].strip("'")
        data = Path(path).read_bytes()
        return (1, "ValueError: bad line") if b"bad\r\n" in data else (0, "")
    result = asyncio.run(mz.minimize_failure(None, tmp_path, "in.txt", "check {input}", executor=executor,
                                             work_dir=tmp_path / "job"))
    assert result.ok and Path(result.minimal_path).read_bytes() == b"bad\r\n"


# --------------------------------------------------------------------------- #
# M25: the repetition guard never cuts structural output
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("text", [
    "Board:\n" + "| r | n | b | q | k | b | n | r |\n" * 30,
    "Board:\n" + "r n b q k b n r\n" * 30,
    "<tr>\n" + "<td></td><td></td><td></td><td></td><td></td><td></td><td></td>\n" * 30 + "</tr>\n",
    "| Name | Status |\n|---|---|\n" + "| TBD | TBD |\n" * 30,
    "data = '" + "QUFBQUFBQUFBQUFB" * 120 + "'\n",
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA\n" * 30,
    "Note: see above.\n" * 12,                         # a short line: a much longer run is needed
])
def test_repetition_guard_keeps_structural_output(text):
    detector = repetition_guard.RepetitionDetector()
    for start in range(0, len(text), 41):
        detector.feed(text[start:start + 41])
    assert not detector.detected, detector.reason
    assert repetition_guard.trim_degenerate(text) == text


# --------------------------------------------------------------------------- #
# M26 / M27: constraint detection precision, scans off the event loop and only when needed
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("text,kinds", [
    ("Fix the parser without making changes to other files.", []),
    ("Keep it pure Python (no Cython), numpy is fine.", []),
    ("There is no need to mock external modules in this test.", []),
    ("Correggi la funzione senza aggiungere commenti al file.", []),
    ("Write it in vanilla JS with lodash.", []),
    ("Don't use any external libraries.", [ic.STDLIB_ONLY]),
    ("Do not create new files.", [ic.NO_NEW_FILES]),
    ("Without additional libraries please.", [ic.NO_NEW_DEPENDENCIES]),
])
def test_constraint_detection_precision(text, kinds):
    assert ic.detect_constraints(text) == kinds


def test_turn_end_violations_scan_the_project_only_when_needed(tmp_path, monkeypatch):
    (tmp_path / "a.py").write_text("import json\n")
    monkeypatch.setattr(ic, "project_imports", lambda *a, **k: pytest.fail("project scan not needed"))
    assert ic.turn_end_violations([ic.STDLIB_ONLY, ic.NO_NEW_DEPENDENCIES], [(tmp_path / "a.py", "")], tmp_path) == []


def test_constraint_warnings_run_off_the_event_loop(services, tmp_path, monkeypatch):
    from engine.coding.assist import loop_hooks
    from engine.tools.framework.base import ToolResult
    from tests.unit.coding.assist.test_assist_integration import make_loop

    threads = []
    real = loop_hooks._constraint_warnings
    monkeypatch.setattr(loop_hooks, "_constraint_warnings",
                        lambda *a: threads.append(threading.current_thread()) or real(*a))
    loop = make_loop(services, tmp_path, request="Use only the standard library.")
    path = tmp_path / "a.py"
    path.write_text("import requests\n")
    result = ToolResult("File created: a.py")
    result.edit_texts = (path, None, path.read_text())
    asyncio.run(loop_hooks.after_tool(loop, {"name": "write_file", "arguments": {"path": "a.py"}}, result, False))
    assert threads and threads[0] is not threading.main_thread()
    assert "standard library" in result.output


# --------------------------------------------------------------------------- #
# M28 / M29: monorepo packages and JS declarations
# --------------------------------------------------------------------------- #

def test_monorepo_python_package_is_local(tmp_path):
    (tmp_path / "packages" / "core" / "core").mkdir(parents=True)
    (tmp_path / "packages" / "core" / "core" / "__init__.py").write_text("def run():\n    return 1\n")
    (tmp_path / "packages" / "core" / "pyproject.toml").write_text("[project]\nname = 'core'\n")
    api_cards._local_cache.clear()
    names = {item.name for item in new_names(tmp_path, tmp_path / "app" / "main.py", None,
                                             "import core\nimport json\ncore.run()\njson.dumps({})\n")}
    assert "core.run" not in names and "core" not in names and "json.dumps" in names


def _dts_package(base: Path, name: str, manifest: str, files: dict[str, str]) -> None:
    folder = base / "node_modules" / name
    folder.mkdir(parents=True)
    (folder / "package.json").write_text(manifest)
    for relative, text in files.items():
        (folder / relative).parent.mkdir(parents=True, exist_ok=True)
        (folder / relative).write_text(text)


def test_monorepo_js_workspace_and_nested_node_modules(tmp_path):
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "packages" / "ui").mkdir(parents=True)
    (tmp_path / "packages" / "ui" / "package.json").write_text('{"name": "@acme/ui", "version": "0.1.0"}')
    web = tmp_path / "packages" / "web"
    _dts_package(web, "left-pad", '{"name": "left-pad", "version": "1.3.0", "types": "index.d.ts"}',
                 {"index.d.ts": "export declare function leftPad(s: string, n: number): string;\n"})
    (web / "src").mkdir()
    api_cards._local_cache.clear()
    card = api_card(tmp_path, web / "src" / "a.ts", None,
                    "import { Button } from '@acme/ui';\nimport { leftPad } from 'left-pad';\nButton();\nleftPad('x', 2);\n",
                    ApiCache(), budget_chars=2000)
    assert "NOT INSTALLED" not in card and "@acme/ui" not in card
    assert "leftPad(s: string, n: number)" in card


def test_js_mts_declarations_and_reexports(tmp_path):
    (tmp_path / "src").mkdir()
    _dts_package(tmp_path, "modern", '{"name": "modern", "version": "2.0.0", "exports": {".": {"import": '
                 '{"types": "./dist/index.d.mts", "default": "./dist/index.mjs"}}}}',
                 {"dist/index.d.mts": "export declare function shiny(a: number): number;\n"})
    _dts_package(tmp_path, "facade", '{"name": "facade", "version": "1.0.0", "types": "index.d.ts"}',
                 {"index.d.ts": "export * from 'core-impl';\nexport * from 'not-installed-impl';\n"})
    _dts_package(tmp_path, "core-impl", '{"name": "core-impl", "version": "1.0.0", "types": "index.d.ts"}',
                 {"index.d.ts": "export declare function real(a: string): void;\n"})
    api_cards._local_cache.clear()
    names = [ApiName("js", "modern.shiny", "modern", module="modern"),
             ApiName("js", "facade.real", "facade", module="facade"),
             ApiName("js", "facade.elsewhere", "facade", module="facade")]
    infos = api_cards.resolve_js(tmp_path, names, tmp_path / "src" / "a.ts")
    assert infos["modern.shiny"].status == "ok" and "shiny(a: number)" in infos["modern.shiny"].signature
    assert infos["facade.real"].status == "ok"                       # followed through `export * from 'core-impl'`
    assert infos["facade.elsewhere"].status == "unknown"             # may come from the package not followed
    assert render_line(infos["facade.elsewhere"]) == ""


# --------------------------------------------------------------------------- #
# M30 and LOW items
# --------------------------------------------------------------------------- #

def test_escalation_unquoted_off_is_off():
    assert escalation.escalation_off(SimpleNamespace(escalation=False))           # YAML `escalation: off`
    assert escalation.escalation_off(SimpleNamespace(escalation="off"))
    assert not escalation.escalation_off(SimpleNamespace(escalation="auto"))
    model = SimpleNamespace(name="qwen3:4b", parameter_size="4.0B", details={})
    assert not escalation.EscalationState.for_model(model, SimpleNamespace(escalation=False)).enabled
    assert escalation.escalation_candidates(model, [model], SimpleNamespace(escalation=False)) == []


def test_deprecations_only_on_changed_lines(tmp_path):
    original = "import datetime\n\n\ndef old():\n    return datetime.datetime.utcnow()\n"
    current = original + "\n\ndef new():\n    return datetime.datetime.utcnow()\n"
    (tmp_path / "app.py").write_text(current)
    output = (f"{tmp_path}/app.py:5: DeprecationWarning: utcnow() is deprecated\n"
              f"{tmp_path}/app.py:9: DeprecationWarning: utcnow() is deprecated\n")
    lines = deprecations.changed_line_map([(tmp_path / "app.py", original)], tmp_path)
    note = deprecations.deprecation_note(output, {str(tmp_path / "app.py")}, tmp_path, changed_lines=lines)
    assert "app.py:9" in note and "app.py:5" not in note
    created = deprecations.changed_line_map([(tmp_path / "app.py", None)], tmp_path)
    assert "app.py:5" in deprecations.deprecation_note(output, {str(tmp_path / "app.py")}, tmp_path,
                                                       changed_lines=created)


def test_exec_finding_gets_the_eval_remedy():
    from engine.coding.assist.security_fixes import EVAL_FIX, PYTHON, remedy_text

    assert remedy_text(message="exec_used: Use of exec detected.", file="a.py") == EVAL_FIX[PYTHON]


def test_protected_path_matching_keeps_dot_files():
    assert not ic._matches(".env", "config/env")
    assert ic._matches("./src/app.py", "src/app.py") and ic._matches("src/app.py", "app.py")
    assert ic.protected_edit_warning([".env"], "/p/.env", "/p")


def test_auto_format_keeps_crlf(tmp_path):
    from engine.coding.assist.auto_format import Formatter, format_turn

    target = tmp_path / "m.py"
    original = b"A = {'a':1}\r\n"
    target.write_bytes(original + b"B = {'b':2}\r\n")

    def runner(argv, text, cwd, timeout):              # a formatter that prints LF
        lines = text.replace("\r\n", "\n").splitlines(keepends=True)
        return 0, "".join(line.replace("'", '"') if line.startswith("B") else line for line in lines), ""
    report = format_turn(tmp_path, [(target, original.decode())], runner=runner,
                         formatters={".py": Formatter("fake", ("fake",), (".py",))})
    assert report.formatted
    assert target.read_bytes() == b"A = {'a':1}\r\nB = {\"b\":2}\r\n"


def test_an_unparsable_edit_keeps_the_watches(tmp_path):
    # review 2026-10-29: a syntax error mid-refactor read as "every signature removed"
    (tmp_path / "lib.py").write_text("def f(a, b):\n    return a\n")
    (tmp_path / "use.py").write_text("from lib import f\n\nf(1)\n")
    tracker = CallSiteTracker(tmp_path)
    tracker.on_edit(tmp_path / "lib.py", "def f(a):\n    return a\n", "def f(a, b):\n    return a\n")
    before = [(change.kind, len(sites)) for change, sites in tracker.outstanding()]
    assert before and before[0][0] != "removed"
    assert tracker.on_edit(tmp_path / "lib.py", "def f(a, b):\n    return a\n", "def f(a, b:\n") == ""
    assert [(change.kind, len(sites)) for change, sites in tracker.outstanding()] == before
