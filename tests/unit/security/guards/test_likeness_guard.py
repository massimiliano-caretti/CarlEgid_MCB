"""
The likeness guard (engine/security/guards/likeness_guard.py, TODO_LIST OBJ-4) through the real PermissionManager:

  - no face: admitted without a dialog;
  - a face, or a photo that cannot be checked: refused by default, the dialog asks with the reason; Allow once
    admits THIS request only;
  - the confirmation is never remembered: "always allow" clicked, full access on, the same photo again: every request
    shows the dialog again, and nothing is stored in the chat's grants;
  - the dialog offers no "always allow" (once_only) and carries the strongest warning;
  - only a person's click counts: a script's answer, a denial, a timeout and a turn nobody can answer are refusals.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.security.guards import face_detection as fd
from engine.security.guards import likeness_guard as guard
from engine.security.permissions.permission_manager import ALLOW_ALWAYS, ALLOW_ONCE, DENY, PermissionManager


class User:
    """The person at the window: answers each dialog with the next decision (and who answered)."""

    def __init__(self, manager: PermissionManager, *answers):
        self.manager, self.answers, self.shown = manager, list(answers), []

    async def __call__(self, event):
        if event.type == "permission_request":
            self.shown.append(event.data)
            decision, by = self.answers.pop(0) if self.answers else (DENY, "user")
            self.manager.resolve(event.data["request_id"], decision, by=by)


def _context(manager, user, interactive=True, models_dir="/nowhere"):
    settings = SimpleNamespace(paths=SimpleNamespace(models_dir=Path(models_dir)))
    services = SimpleNamespace(settings=settings, permissions=manager)

    async def status(text):
        return None
    return SimpleNamespace(services=services, conversation_id="chat-1", emit=user, interactive=interactive,
                           status=status)


def _found(status, faces=0, kind=""):
    def check(photo, model):
        return fd.FaceCheck(status, faces=faces, kind=kind, views=4, largest_px=90,
                            reason="the face detector is missing" if status == fd.UNCHECKED else "")
    return check


def _admit(context, photo="portrait.png"):
    return asyncio.run(guard.admit_photo(context, Path(photo)))


def test_no_face_is_admitted_without_a_dialog(monkeypatch):
    monkeypatch.setattr(fd, "check", _found(fd.NONE))
    manager = PermissionManager({})
    user = User(manager)
    admission = _admit(_context(manager, user))
    assert admission.allowed and not admission.confirmed and user.shown == []
    assert "no face found" in admission.text


@pytest.mark.parametrize("status, kind", [(fd.FACES, ""), (fd.UNCHECKED, fd.NO_DETECTOR), (fd.UNCHECKED, fd.UNREADABLE)])
def test_a_face_or_no_check_asks_and_allow_once_admits_this_request(monkeypatch, status, kind):
    monkeypatch.setattr(fd, "check", _found(status, faces=1 if status == fd.FACES else 0, kind=kind))
    manager = PermissionManager({})
    user = User(manager, (ALLOW_ONCE, "user"))
    admission = _admit(_context(manager, user))
    assert admission.allowed and admission.confirmed and "THIS request only" in admission.text
    shown = user.shown[0]
    assert shown["tool"] == guard.PERMISSION_TOOL and shown["once_only"] is True
    assert shown["arguments"]["check"] == status and shown["arguments"]["photo"] == "portrait.png"
    assert "invented geometry, not a measurement" in shown["warning"]
    assert "Nothing is remembered" in shown["summary"]
    expected = {fd.FACES: "shows 1 face(s)", fd.NO_DETECTOR: "face detector is not available",
                fd.UNREADABLE: "image cannot be read"}[kind or status]
    assert expected in shown["summary"]
    assert shown.get("summary_key") and shown["summary_params"]["photo"] == "portrait.png"   # translated in the page


def test_the_confirmation_is_never_remembered(monkeypatch):
    monkeypatch.setattr(fd, "check", _found(fd.FACES, faces=2))
    manager = PermissionManager({})
    user = User(manager, (ALLOW_ALWAYS, "user"), (ALLOW_ONCE, "user"), (DENY, "user"))
    context = _context(manager, user)
    first = _admit(context)                            # "always allow" clicked: still this request only
    manager.set_full_access("chat-1", True)            # full access on: it still asks
    second = _admit(context)                           # the same photo again: asked again
    third = _admit(context)                            # and again: denied this time
    assert len(user.shown) == 3
    assert first.allowed and second.allowed and not third.allowed
    assert guard.PERMISSION_TOOL not in manager._chat_grants.get("chat-1", set())
    assert "REFUSED by the likeness guard" in third.text and "did not confirm" in third.text


@pytest.mark.parametrize("answer, reason", [((ALLOW_ONCE, "script"), "not answered by the user"),
                                            ((DENY, "user"), "did not confirm")])
def test_only_a_persons_click_admits(monkeypatch, answer, reason):
    monkeypatch.setattr(fd, "check", _found(fd.FACES, faces=1))
    manager = PermissionManager({})
    admission = _admit(_context(manager, User(manager, answer)))
    assert not admission.allowed and reason in admission.text and "Nothing was built" in admission.text


def test_nobody_at_the_window_is_refused_without_a_dialog(monkeypatch):
    monkeypatch.setattr(fd, "check", _found(fd.FACES, faces=1))
    manager = PermissionManager({})
    user = User(manager, (ALLOW_ONCE, "user"))
    admission = _admit(_context(manager, user, interactive=False))
    assert not admission.allowed and user.shown == [] and "Nobody at the CarlEgid window" in admission.text


def test_a_broken_check_or_dialog_is_a_refusal(monkeypatch):
    def broken(photo, model):
        raise RuntimeError("boom")
    monkeypatch.setattr(fd, "check", broken)
    manager = PermissionManager({})
    admission = _admit(_context(manager, User(manager, (DENY, "user"))))
    assert not admission.allowed and admission.check.status == fd.UNCHECKED

    monkeypatch.setattr(fd, "check", _found(fd.FACES, faces=1))

    class Broken:
        async def request(self, *args, **kwargs):
            raise RuntimeError("no dialog")
    admission = _admit(_context(Broken(), User(manager)))
    assert not admission.allowed and "not answered" in admission.text


def test_the_real_detector_path_is_the_bundled_copy_else_the_models_folder(monkeypatch, tmp_path):
    seen = []

    def check(photo, model):
        seen.append(Path(model))
        return fd.FaceCheck(fd.NONE, views=4)
    monkeypatch.setattr(fd, "check", check)
    manager = PermissionManager({})
    _admit(_context(manager, User(manager), models_dir=tmp_path))
    monkeypatch.setattr(fd, "BUNDLED", tmp_path / "no-vendor" / fd.MODEL_FILE)
    _admit(_context(manager, User(manager), models_dir=tmp_path))
    bundled = Path(__file__).resolve().parents[4] / "engine" / "security" / "guards" / "vendor" / fd.MODEL_FILE
    assert seen == [bundled, tmp_path / fd.MODEL_FOLDER / fd.MODEL_FILE]


@pytest.mark.skipif(__import__("shutil").which("node") is None, reason="node not available")
def test_the_dialog_offers_no_always_allow_for_a_once_only_request():
    from tests.interface.test_review_interface import run_node

    out = run_node("""
mount("dialog-layer"); mount("toast-layer");
const { PermissionDialog } = await import("__JS__/components/permission_dialog.js");
const sent = [];
const dialogs = new PermissionDialog({ resolvePermission: async (...args) => { sent.push(args); } });
const buttons = () => walk(document.body).filter((n) => n.tagName === "BUTTON").map((n) => n.textContent);
dialogs.show({ request_id: "p1", tool: "photo_likeness", summary: "s", warning: "w", folder: "/x", once_only: true,
  scope: { key: "k", label: "site" }, impact: { grants: ["allow_turn", "allow_hour"] } });
const once = buttons();
const hint = document.body.textContent.includes("This confirmation covers this request only");
buttonWithText(document.body, "Allow once").click();
await tick();
dialogs.show({ request_id: "p2", tool: "run_shell", summary: "s", warning: "", folder: "" });
console.log(JSON.stringify({ once, hint, sent, normal: buttons() }));
""")
    assert out["once"] == ["Deny", "Allow once"] and out["hint"] and out["sent"] == [["p1", "allow_once"]]
    assert "Always allow in this chat" in out["normal"]
