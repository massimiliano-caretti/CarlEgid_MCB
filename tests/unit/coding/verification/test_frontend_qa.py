"""
PC-8.14, frontend behaviour shown (engine/coding/verification/frontend_qa.py, app_check/user_path.py): a frontend
change is delivered with one user path (declared in CarlEgid.md, derived from the added lines, or proposed by the
Frontend QA role when nothing can be derived), followed in the browser on the old code (the red/green copy) and on the
new one, each with the steps' outcomes, the console errors and a screenshot. The browser and the role are fakes: no
browser is started or downloaded, no model is called.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

from engine.coding.verification import VerificationSession, delivery_evidence, frontend_qa
from engine.coding.verification.app_check import AppCheckResult
from engine.coding.verification.app_check.browser import PageReport
from engine.coding.verification.app_check import user_path

PAGE = "<html><body>\n<h1>Shop</h1>\n</body></html>\n"
WITH_BUTTON = "<html><body>\n<h1>Shop</h1>\n<button id=\"save\">Save cart</button>\n</body></html>\n"


def _write(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)


def _session(tmp_path: Path, before: dict[str, str], after: dict[str, str]) -> VerificationSession:
    root = tmp_path / "proj"
    _write(root, before)
    session = VerificationSession(root, python=sys.executable, store_dir=tmp_path / "store",
                                  work_dir=tmp_path / "work", level="standard",
                                  register_file=lambda path: {"name": path.name, "url": f"/files/{path.name}"})
    for relative, text in after.items():
        asyncio.run(session.before_edit([root / relative]))
        _write(root, {relative: text})
        session.note_edit(root / relative)
    return session


class FakeBrowser:
    """run_app_check's stand-in: the steps pass when the page has the button, the screenshot is a file."""

    def __init__(self, console: list[str] | None = None):
        self.calls: list[tuple[Path, list]] = []
        self.console = console or []

    async def __call__(self, root, *, screenshot_path=None, steps=None, **_kwargs):
        self.calls.append((Path(root), steps))
        html = (Path(root) / "index.html").read_text()
        page = PageReport(url="http://127.0.0.1:9/", console_errors=list(self.console), title="Shop")
        page.steps = [{**step, "ok": step["action"] == "open" or "save" in html,
                       "detail": "" if step["action"] == "open" or "save" in html else "not found: #save"}
                      for step in steps or []]
        screenshot_path.parent.mkdir(parents=True, exist_ok=True)
        screenshot_path.write_bytes(b"\x89PNG")
        page.screenshot = screenshot_path
        return AppCheckResult(kind="static", url="http://127.0.0.1:9/", started=True, page=page)


def test_paths_are_normalized_described_and_derived():
    steps = user_path.normalize([{"click": "#save"}, {"type": "#name", "text": "Ada"}, {"expect_text": "Saved"},
                                 {"press": "Enter"}, {"fly": "away"}, {"click": ""}])
    assert [s["action"] for s in steps] == ["click", "type", "expect_text", "press"]
    assert user_path.describe(steps) == 'click #save → type #name "Ada" → expect text "Saved" → press "Enter"'
    derived = user_path.derive({"index.html": (PAGE, WITH_BUTTON)})
    assert derived == [{"action": "open", "target": "/", "text": ""},
                       {"action": "click", "target": "#save", "text": ""},
                       {"action": "expect_text", "target": "", "text": "Save cart"}]
    assert not user_path.interactive(user_path.derive({"a.css": ("", "h1 { color: red }")}))


class FakeCdp:
    def __init__(self, values):
        self.values, self.methods = list(values), []

    async def call(self, method, params=None, session=None, timeout=15.0):
        self.methods.append(method)
        if method == "Runtime.evaluate":
            return {"result": {"value": self.values.pop(0)}}
        return {}


def test_a_path_stops_at_the_first_failing_step():
    steps = user_path.normalize([{"click": "#save"}, {"expect": "#done"}, {"expect_text": "Saved"}])
    user_path.EXPECT_S, saved = 0.0, user_path.EXPECT_S
    try:
        results = asyncio.run(user_path.play(FakeCdp(["ok", False]), "s", steps, "http://127.0.0.1:9/"))
    finally:
        user_path.EXPECT_S = saved
    assert [(r["ok"], r["detail"]) for r in results] == [(True, ""), (False, "#done not visible"), (False, "skipped")]


def test_the_change_is_shown_before_and_after_with_the_derived_path(tmp_path):
    session = _session(tmp_path, {"index.html": PAGE}, {"index.html": WITH_BUTTON})
    browser = FakeBrowser(console=["TypeError: x is undefined (app.js:3)"])
    try:
        context = SimpleNamespace(project_root=str(session.root))
        data = asyncio.run(frontend_qa.run(session, context, "add a save button", check=browser, role=None))
    finally:
        session.cleanup()
    assert data["source"] == "derived" and data["path"].startswith("open / → click #save")
    (before_root, _), (after_root, steps) = browser.calls
    assert before_root != session.root and after_root == session.root and steps == data["steps"]
    assert not data["before"]["ok"] and data["before"]["steps"][1]["detail"] == "not found: #save"
    assert data["after"]["ok"] and data["outcome"] == "passed"
    assert data["after"]["console_errors"] == ["TypeError: x is undefined (app.js:3)"]
    assert data["before"]["screenshot"]["name"].startswith("frontend_qa_before")
    assert data["after"]["screenshot"]["name"].startswith("frontend_qa_after")


def test_the_role_proposes_the_path_when_nothing_can_be_derived_and_a_declared_path_wins(tmp_path):
    calls = []

    async def role(name, task, context):
        calls.append(name)
        art = {"kind": "frontend_qa", "paths": ["/"], "steps": [{"open": "/"}, {"expect_text": "Shop"}],
               "screenshots": {"after": "-"}}
        return "```handoff-result\n" + json.dumps({"status": "done", "artifacts": [art],
                                                    "evidence": [{"kind": "note", "text": "x"}]}) + "\n```"

    session = _session(tmp_path, {"index.html": PAGE, "style.css": "h1 {}\n"}, {"style.css": "h1 { color: red }\n"})
    context = SimpleNamespace(project_root=str(session.root))
    try:
        data = asyncio.run(frontend_qa.run(session, context, "make the title red", check=FakeBrowser(), role=role))
        assert calls == ["frontend-qa"] and data["source"] == "frontend_qa"
        assert data["path"] == 'open / → expect text "Shop"'
        declared = "---\nverification:\n  app:\n    qa_path:\n      - expect_text: Shop\n---\n"
        _write(session.root, {"CarlEgid.md": declared})
        data = asyncio.run(frontend_qa.run(session, context, "", check=FakeBrowser(), role=role))
    finally:
        session.cleanup()
    assert data["source"] == "declared" and calls == ["frontend-qa"]


def test_a_failing_path_after_the_change_fails_and_no_app_is_not_run(tmp_path):
    session = _session(tmp_path, {"index.html": WITH_BUTTON}, {"index.html": PAGE.replace("Shop", "Store")})
    _write(session.root, {"CarlEgid.md": "---\nverification:\n  app:\n    qa_path:\n      - click: '#save'\n---\n"})
    try:
        data = asyncio.run(frontend_qa.run(session, SimpleNamespace(project_root=str(session.root)), "",
                                           check=FakeBrowser(), role=None))
    finally:
        session.cleanup()
    assert data["outcome"] == "failed" and data["before"]["ok"] and not data["after"]["ok"]
    session = _session(tmp_path / "b", {"lib/x.js": "a\n"}, {"lib/x.js": "b\n"})
    try:
        data = asyncio.run(frontend_qa.run(session, SimpleNamespace(project_root=str(session.root)), "",
                                           check=FakeBrowser(), role=None))
    finally:
        session.cleanup()
    assert data["outcome"] == "not_run" and data["not_run"] == "no web app recognised in the project"


def test_the_delivery_hook_is_off_by_default(tmp_path, monkeypatch):
    seen = []

    async def fake_run(session, context, request_text=""):
        seen.append(request_text)
        return {"outcome": "passed"}

    monkeypatch.setattr(frontend_qa, "run", fake_run)
    for on in (False, True):
        agent = SimpleNamespace(frontend_qa=on, bug_reproducer_first=False, targeted_checks=False,
                                tests_edited_notice=False)
        context = SimpleNamespace(services=SimpleNamespace(settings=SimpleNamespace(agent=agent)))
        card = {"proof": {}}
        asyncio.run(delivery_evidence.attach(card, None, context, SimpleNamespace(echo_request="add a button")))
        assert ("frontend_qa" in card["proof"]) is on
    assert seen == ["add a button"]
    from engine.core.settings.agent_coding import CodingReviewSettings
    assert CodingReviewSettings().frontend_qa is False
