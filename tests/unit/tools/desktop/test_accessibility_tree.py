"""
Computer use with the accessibility tree (engine/tools/desktop/accessibility.py, accessible_actions.py) against a fake
AT-SPI tree: the capped snapshot and its refs, hidden parts and containers left out, password text never read, a click
by the element's own action or by the centre of its bounds (X11; refused on Wayland), typing, the explicit confirmation
before sending / submitting / buying / logging in through the real permission step, the messages where AT-SPI is
missing, and network users.
"""

from __future__ import annotations

import asyncio

import pytest

from engine.security.permissions.permission_manager import ALLOW_ONCE, CONFIRM_DESTRUCTIVE, DENY
from engine.tools.desktop import accessibility, accessible_actions
from engine.tools.desktop import backends as desktop_backends
from engine.tools.framework.base import ToolContext

SHOWING = {"showing", "visible", "enabled", "sensitive"}


def node(role, name="", children=(), states=SHOWING, actions=(), bounds=(10, 20, 100, 30), editable=False, value=""):
    return {"role": role, "name": name, "children": list(children), "states": set(states), "actions": list(actions),
            "bounds": bounds, "editable": editable, "value": value}


class FakeTree(accessibility.TreeBackend):
    """A scripted window; records the actions and refuses to give a password field's text."""

    def __init__(self, window):
        self.window = window
        self.done: list[tuple] = []
        self.read_secret = False

    def focused_window(self):
        return self.window

    def details(self, handle):
        info = {key: value for key, value in handle.items() if key != "children"}
        if handle["role"] == "password text":
            info["value"] = ""
        return info

    def children(self, handle):
        return handle["children"]

    def do_action(self, handle, action):
        self.done.append(("action", handle["name"], action))
        return True

    def set_text(self, handle, text):
        self.done.append(("text", handle["name"], text))
        handle["value"] = text
        return True

    def focus(self, handle):
        self.done.append(("focus", handle["name"]))
        return True


def mail_window():
    return node("frame", "Write: Hello - Mail", children=[
        node("panel", children=[
            node("text", "To", editable=True, value="bob@example.org", actions=["activate"]),
            node("text", "Subject", editable=True, value="Hello"),
            node("password text", "Password", editable=True, value="hunter2"),
            node("push button", "Send", actions=["press"]),
            node("push button", "Attach", actions=[]),
            node("label", "Draft saved"),
            node("panel", "Hidden part", states={"enabled"}, children=[node("push button", "Secret button", actions=["press"])]),
        ]),
        node("filler"),
    ])


@pytest.fixture()
def tree(monkeypatch):
    backend = FakeTree(mail_window())
    monkeypatch.setattr(accessibility, "get_backend", lambda: backend)
    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    accessibility._TREES.clear()
    return backend


class Harness:
    def __init__(self, services, answer=lambda event: ALLOW_ONCE, user_text="", **options):
        from engine.agents.loop.tools import ToolExecutionMixin

        self.events: list = []
        self.answer = answer
        self.conversation_id = services.conversations.create_conversation()["id"]
        if user_text:
            services.conversations.add_message(self.conversation_id, "user", user_text)

        async def emit(event):
            self.events.append(event)
            if event.type == "permission_request":
                services.permissions.resolve(event.data["request_id"], self.answer(event))

        self.context = ToolContext(conversation_id=self.conversation_id, model_name="m", services=services, emit=emit,
                                   computer_access=options.pop("computer_access", True), **options)
        names = ("take_screenshot", "mouse_click", "keyboard_type")

        class Loop(ToolExecutionMixin):
            pass

        self.loop = Loop()
        self.loop._services, self.loop._ctx = services, self.context
        self.loop._tools, self.loop._hidden_tools = {name: services.tools.get(name) for name in names}, {}
        self.loop.completed_actions, self.loop.unknown_outcome_actions, self.loop.task_recorder = set(), set(), None

    def call(self, name, **arguments):
        self.events.clear()
        result, _ = asyncio.run(self.loop._run_tool_safely({"id": "c1", "name": name, "arguments": arguments}))
        return result

    @property
    def requests(self):
        return [e for e in self.events if e.type == "permission_request"]


@pytest.fixture()
def harness(services):
    return lambda **options: Harness(services, **options)


# --------------------------------------------------------------------------- #
# The snapshot
# --------------------------------------------------------------------------- #

def test_snapshot_lists_elements_with_refs_skips_hidden_and_containers_and_never_reads_passwords(tree):
    snapshot = accessibility.snapshot_tree(tree)
    assert [(n.ref, n.role, n.name) for n in snapshot.nodes] == [
        ("a1", "text", "To"), ("a2", "text", "Subject"), ("a3", "password text", "Password"),
        ("a4", "push button", "Send"), ("a5", "push button", "Attach"), ("a6", "label", "Draft saved")]
    assert snapshot.window == "Write: Hello - Mail" and snapshot.total == 6
    text = accessibility.format_tree(snapshot)
    assert '[a1] text "To" value="bob@example.org" (editable)' in text
    assert "hunter2" not in text and "[password: only a value the user gives]" in text
    assert '[a4] push button "Send" actions: press @(10,20 100x30) [send: asks the user\'s confirmation]' in text
    assert "Secret button" not in text                     # inside a part that is not showing


def test_snapshot_is_capped(tree):
    many = node("frame", "Big", children=[node("push button", f"B{i}", actions=["press"]) for i in range(500)])
    tree.window = many
    snapshot = accessibility.snapshot_tree(tree, max_nodes=50)
    assert len(snapshot.nodes) == 50 and snapshot.total == 500 and snapshot.nodes[-1].ref == "a50"
    assert "Elements (50 of 500;" in accessibility.format_tree(snapshot)
    deep = node("push button", "leaf", actions=["press"])
    for _ in range(accessibility.MAX_DEPTH + 5):
        deep = node("panel", children=[deep])
    tree.window = node("frame", "Deep", children=[deep])
    assert accessibility.snapshot_tree(tree).complete is False


def test_tree_through_the_tool_and_refs_remembered_per_chat(harness, tree):
    h = harness()
    result = h.call("take_screenshot", action="tree")
    assert result.ok and '[a4] push button "Send"' in result.output
    assert len(h.requests) == 1 and "accessibility tree" in h.requests[0].data["summary"]
    assert accessibility.recall(h.conversation_id).node("a4").name == "Send"


# --------------------------------------------------------------------------- #
# Click and type
# --------------------------------------------------------------------------- #

def test_click_ref_uses_the_elements_action(harness, tree):
    h = harness()
    h.call("take_screenshot", action="tree")
    result = h.call("mouse_click", ref="a1")
    assert result.ok and ("action", "To", "activate") in tree.done
    assert "Click text \"To\"" in h.requests[0].data["summary"]


def test_click_ref_falls_back_to_the_bounds_centre_on_x11_and_refuses_it_on_wayland(harness, tree, monkeypatch):
    clicks = []

    async def click(x, y, button, double, timeout):
        clicks.append((x, y, button))
        return 0, ""
    monkeypatch.setattr(desktop_backends, "click", click)
    h = harness()
    h.call("take_screenshot", action="tree")
    result = h.call("mouse_click", ref="a5")                # Attach: no AT-SPI action
    assert result.ok and clicks == [(60, 35, "1")] and "centre (60, 35)" in result.output
    monkeypatch.setenv("XDG_SESSION_TYPE", "wayland")
    refused = h.call("mouse_click", ref="a5")
    assert not refused.ok and "Wayland" in refused.output and len(clicks) == 1
    # an element whose own action fails is never clicked again by position (the first attempt may have acted)
    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
    monkeypatch.setattr(tree, "do_action", lambda handle, action: False)
    failed = h.call("mouse_click", ref="a1")
    assert not failed.ok and "did not run" in failed.output and len(clicks) == 1


def test_send_submit_buy_and_login_ask_the_explicit_confirmation_first(harness, tree, services):
    h = harness(answer=lambda e: DENY if e.data.get("destructive") else ALLOW_ONCE)
    h.call("take_screenshot", action="tree")
    services.permissions.set_full_access(h.conversation_id, True)
    refused = h.call("mouse_click", ref="a4")
    assert not refused.ok and "did NOT confirm" in refused.output and not tree.done
    assert len(h.requests) == 1 and h.requests[0].data["destructive"]["kind"] == "desktop"
    services.permissions.set_full_access(h.conversation_id, False)
    h.answer = lambda e: CONFIRM_DESTRUCTIVE if e.data.get("destructive") else ALLOW_ONCE
    done = h.call("mouse_click", ref="a4")
    assert done.ok and "The user confirmed: send" in done.output and ("action", "Send", "press") in tree.done
    # a button of a payment / login window asks too, whatever its name ("when unsure, ask")
    ok_button = accessibility.AccessibleNode("a1", "push button", "OK")
    assert accessibility.commit_kind(ok_button, "Sign in - Bank") == "submit"
    assert accessibility.commit_kind(ok_button, "Notes") is None


def test_type_ref_sets_the_text_and_secrets_need_the_users_value_and_their_own_dialog(harness, tree, services):
    h = harness(answer=lambda e: ALLOW_ONCE, user_text="my password is Tr0ub4dor&3")
    h.call("take_screenshot", action="tree")
    assert h.call("keyboard_type", ref="a2", text="Meeting").ok and ("text", "Subject", "Meeting") in tree.done
    refused = h.call("keyboard_type", ref="a3", text="guessed")
    assert not refused.ok and "only when the user wrote" in refused.output
    services.permissions.set_full_access(h.conversation_id, True)
    typed = h.call("keyboard_type", ref="a3", text="Tr0ub4dor&3")
    assert typed.ok and ("text", "Password", "Tr0ub4dor&3") in tree.done
    assert len(h.requests) == 1 and "Tr0ub4dor&3" not in str(h.requests[0].data)        # asked, value hidden
    services.permissions.set_full_access(h.conversation_id, False)
    assert not h.call("keyboard_type", ref="a4", text="x").ok                           # a button is no text field


def test_refs_need_a_tree_first(harness, tree):
    h = harness()
    result = h.call("mouse_click", ref="a9")
    assert not result.ok and "take_screenshot(action=\"tree\") first" in result.output and not h.requests


# --------------------------------------------------------------------------- #
# Where AT-SPI is missing; who may use it
# --------------------------------------------------------------------------- #

def test_missing_atspi_gives_a_clear_message(harness, monkeypatch):
    import builtins

    real_import = builtins.__import__

    def no_gi(name, *args, **kwargs):
        if name == "gi" or name.startswith("gi."):
            raise ImportError("No module named 'gi'")
        return real_import(name, *args, **kwargs)
    monkeypatch.setattr(accessibility, "current_os", lambda: "linux")
    monkeypatch.setattr(builtins, "__import__", no_gi)
    reason = accessibility.get_backend()
    assert isinstance(reason, str) and "PyGObject" in reason and "gir1.2-atspi-2.0" in reason
    monkeypatch.setattr(builtins, "__import__", real_import)
    monkeypatch.setattr(accessibility, "current_os", lambda: "windows")
    assert "Linux only" in accessibility.get_backend()
    monkeypatch.setattr(accessibility, "get_backend", lambda: "AT-SPI is not available to CarlEgid (test)")
    result = harness().call("take_screenshot", action="tree")
    assert not result.ok and "not available" in result.output


def test_no_focused_window_and_network_users(harness, tree):
    tree.window = None
    result = harness().call("take_screenshot", action="tree")
    assert not result.ok and "toolkit-accessibility" in result.output
    tree.window = mail_window()
    context = ToolContext(conversation_id="c", model_name="m", services=None, emit=None, restricted=True,
                          computer_access=True)
    assert not asyncio.run(accessible_actions.run_tree(context)).ok
    assert not asyncio.run(accessible_actions.run_click("mouse_click", {"ref": "a1"}, context)).ok
