"""
The accessibility tree of the focused window (Linux AT-SPI) for the desktop tools: take_screenshot(action="tree")
lists its elements with refs (a1, a2...), mouse_click(ref) and keyboard_type(ref) act on one of them; screenshots stay
for the visual checks.

  AccessibleNode    one element: role, name, states, bounds (screen pixels), actions, editable, the backend's handle
  TreeBackend       what the tools need from the platform: the focused window, an element's details and children, run
                    one of its actions, set or focus its text. AtspiBackend: the at-spi2 service through GObject
                    introspection (PyGObject + the system's Atspi typelib: an OPTIONAL dependency, detected, never
                    installed); without it get_backend() says how to install it
  snapshot_tree()   a compact, capped walk (MAX_NODES elements kept out of at most MAX_VISITS looked at, MAX_DEPTH
                    levels; hidden parts and unnamed containers skipped), remembered per chat so the refs of the last
                    tree stay valid for the next click / type (recall())
  commit_kind()     would a click send, submit, buy, pay, delete or log in? The browser agent's multilingual words on
                    the element's name, and any button of a window whose title says payment / login / checkout (when
                    unsure, ask)
  click / type      the element's own AT-SPI action (press, click, activate...) or text interface; otherwise the centre
                    of its bounds with the existing input backends, on X11 only (on Wayland AT-SPI positions are not
                    reliable screen positions, so that fallback is refused with a clear message)

The text of a password field (role "password text") is never read.
"""

from __future__ import annotations

import os
from abc import ABC, abstractmethod
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any

from engine.core.platform.os_support import LINUX, current_os
from engine.integrations.browser.safety import SENSITIVE_PAGE, commit_words

MAX_NODES = 120                  # elements listed in one tree
MAX_VISITS = 2500                # elements looked at (a huge document never blocks the turn)
MAX_DEPTH = 30
MAX_CHILDREN = 400
MAX_VALUE_CHARS = 120
MAX_CHATS = 16                   # chats whose last tree is remembered
TREE_TIMEOUT_S = 20.0

PASSWORD_ROLES = {"password text"}
CONTAINER_ROLES = {"panel", "filler", "frame", "window", "scroll pane", "viewport", "section", "layered pane",
                   "split pane", "redundant object", "unknown", "invalid", "tool bar", "menu bar", "page tab list",
                   "table", "tree table", "list", "tree", "form", "grouping", "document frame", "embedded",
                   "internal frame", "root pane", "glass pane", "option pane", "desktop frame", "application"}
BUTTON_ROLES = {"push button", "button", "toggle button", "menu item", "link", "check menu item", "radio menu item"}
CLICK_ACTIONS = ("click", "press", "activate", "jump", "toggle", "open", "select")

INSTALL_HINT = ("Install it in CarlEgid's Python environment: PyGObject (conda install -c conda-forge pygobject, or "
                "pip install PyGObject) with the system's AT-SPI typelib (Debian/Ubuntu: sudo apt install "
                "gir1.2-atspi-2.0 at-spi2-core). Until then take_screenshot and mouse_click with x, y still work.")
NO_WINDOW = ("no focused window was found through AT-SPI: accessibility may be off (GNOME and KDE have it on; "
             "elsewhere: gsettings set org.gnome.desktop.interface toolkit-accessibility true), or the focused program "
             "does not expose it (Chrome / Electron programs need --force-renderer-accessibility). Use "
             "take_screenshot and mouse_click with x, y.")


def wayland_session() -> bool:
    return bool(os.environ.get("WAYLAND_DISPLAY")) or os.environ.get("XDG_SESSION_TYPE") == "wayland"


# --------------------------------------------------------------------------- #
# Elements and the platform backend
# --------------------------------------------------------------------------- #

@dataclass
class AccessibleNode:
    ref: str
    role: str
    name: str = ""
    states: frozenset[str] = frozenset()
    bounds: tuple[int, int, int, int] | None = None      # x, y, width, height on the screen
    actions: list[str] = field(default_factory=list)
    editable: bool = False
    value: str = ""
    handle: Any = field(default=None, repr=False, compare=False)

    @property
    def secret(self) -> bool:
        return self.role in PASSWORD_ROLES

    @property
    def click_action(self) -> str | None:
        return next((name for name in self.actions if name.lower() in CLICK_ACTIONS), None)

    def centre(self) -> tuple[int, int] | None:
        if not self.bounds or self.bounds[2] <= 0 or self.bounds[3] <= 0:
            return None
        x, y, width, height = self.bounds
        return x + width // 2, y + height // 2


@dataclass
class TreeSnapshot:
    window: str = ""
    nodes: list[AccessibleNode] = field(default_factory=list)
    total: int = 0                 # elements worth listing that were found (the list may be capped)
    complete: bool = True          # False when the walk stopped at MAX_VISITS / MAX_DEPTH
    backend: Any = field(default=None, repr=False, compare=False)     # the backend whose handles the nodes hold
    # A window captured by take_screenshot(action="capture") (app_capture.py): its refs act only in the background
    # (background_input.py: the element's own action or text, never the pointer or the focus)
    background: bool = False

    def node(self, ref: str) -> AccessibleNode | None:
        return next((node for node in self.nodes if node.ref == ref), None)


class TreeBackend(ABC):
    """The platform's accessibility API. Handles are opaque; details() never returns a password field's text."""

    @abstractmethod
    def focused_window(self) -> Any | None: ...

    @abstractmethod
    def details(self, handle: Any) -> dict: ...

    @abstractmethod
    def children(self, handle: Any) -> list: ...

    @abstractmethod
    def do_action(self, handle: Any, action: str) -> bool: ...

    @abstractmethod
    def set_text(self, handle: Any, text: str) -> bool: ...

    @abstractmethod
    def focus(self, handle: Any) -> bool: ...


class AtspiBackend(TreeBackend):
    """at-spi2 through GObject introspection (gi.repository.Atspi): the interfaces are called on the element itself."""

    def __init__(self, atspi):
        self.atspi = atspi

    @staticmethod
    def _interfaces(handle) -> set[str]:
        return set(handle.get_interfaces() or ())

    def focused_window(self):
        desktop = self.atspi.get_desktop(0)
        for index in range(desktop.get_child_count()):
            application = desktop.get_child_at_index(index)
            if application is None:
                continue
            for position in range(application.get_child_count()):
                window = application.get_child_at_index(position)
                if window is not None and window.get_state_set().contains(self.atspi.StateType.ACTIVE):
                    return window
        return None

    def details(self, handle) -> dict:
        atspi, interfaces = self.atspi, self._interfaces(handle)
        role = handle.get_role_name() or ""
        states = {state.value_nick for state in handle.get_state_set().get_states()}
        info = {"role": role, "name": handle.get_name() or "", "states": states, "bounds": None, "actions": [],
                "editable": "editable" in states and "EditableText" in interfaces, "value": ""}
        if "Component" in interfaces:
            extents = atspi.Component.get_extents(handle, atspi.CoordType.SCREEN)
            info["bounds"] = (extents.x, extents.y, extents.width, extents.height)
        if "Action" in interfaces:
            names = (atspi.Action.get_action_name(handle, i) for i in range(atspi.Action.get_n_actions(handle)))
            info["actions"] = [name for name in names if name]
        if "Text" in interfaces and role not in PASSWORD_ROLES:     # a password field's text is never read
            count = atspi.Text.get_character_count(handle)
            info["value"] = atspi.Text.get_text(handle, 0, min(count, MAX_VALUE_CHARS)) or ""
        return info

    def children(self, handle) -> list:
        count = min(handle.get_child_count(), MAX_CHILDREN)
        return [child for child in (handle.get_child_at_index(i) for i in range(count)) if child is not None]

    def do_action(self, handle, action: str) -> bool:
        if "Action" not in self._interfaces(handle):
            return False
        names = [self.atspi.Action.get_action_name(handle, i) for i in range(self.atspi.Action.get_n_actions(handle))]
        return action in names and bool(self.atspi.Action.do_action(handle, names.index(action)))

    def set_text(self, handle, text: str) -> bool:
        return "EditableText" in self._interfaces(handle) and bool(self.atspi.EditableText.set_text_contents(handle, text))

    def focus(self, handle) -> bool:
        return "Component" in self._interfaces(handle) and bool(self.atspi.Component.grab_focus(handle))


def get_backend() -> TreeBackend | str:
    """The accessibility backend of this computer, or why there is none (with how to get it)."""
    if current_os() != LINUX:
        return ("the accessibility tree is read through AT-SPI, on Linux only: here use take_screenshot and mouse_click "
                "with x, y")
    try:
        import gi

        gi.require_version("Atspi", "2.0")
        from gi.repository import Atspi
    except (ImportError, ValueError) as exc:
        return f"AT-SPI is not available to CarlEgid ({exc}). {INSTALL_HINT}"
    return AtspiBackend(Atspi)


# --------------------------------------------------------------------------- #
# The capped walk, remembered per chat
# --------------------------------------------------------------------------- #

def _worth_listing(info: dict) -> bool:
    """Elements that act or take text; named or focusable ones that are not mere containers."""
    if info.get("actions") or info.get("editable"):
        return True
    if info.get("role") in CONTAINER_ROLES:
        return False
    return bool(info.get("name")) or "focusable" in info.get("states", ())


def snapshot_tree(backend: TreeBackend, max_nodes: int = MAX_NODES) -> TreeSnapshot | None:
    """The focused window's elements worth acting on or reading (None = no focused window)."""
    window = backend.focused_window()
    if window is None:
        return None
    root = backend.details(window)
    snapshot = TreeSnapshot(window=root.get("name") or root.get("role") or "", backend=backend)
    stack: list[tuple[Any, int]] = [(child, 1) for child in reversed(backend.children(window))]
    visits = 0
    while stack:
        handle, depth = stack.pop()
        visits += 1
        if visits > MAX_VISITS:
            snapshot.complete = False
            break
        info = backend.details(handle)
        states = set(info.get("states") or ())
        if states and "showing" not in states and "visible" not in states:
            continue                                     # hidden: its children are hidden too
        if _worth_listing(info):
            snapshot.total += 1
            if len(snapshot.nodes) < max_nodes:
                role = str(info.get("role") or "")
                snapshot.nodes.append(AccessibleNode(
                    ref=f"a{len(snapshot.nodes) + 1}", role=role, name=str(info.get("name") or "")[:100],
                    states=frozenset(states), bounds=info.get("bounds"), actions=list(info.get("actions") or []),
                    editable=bool(info.get("editable")),
                    value="" if role in PASSWORD_ROLES else str(info.get("value") or "")[:MAX_VALUE_CHARS],
                    handle=handle))
        if depth >= MAX_DEPTH:
            snapshot.complete = False
            continue
        stack.extend((child, depth + 1) for child in reversed(backend.children(handle)))
    return snapshot


_TREES: OrderedDict[str, TreeSnapshot] = OrderedDict()


def remember(conversation_id: str, snapshot: TreeSnapshot) -> None:
    _TREES[conversation_id] = snapshot
    _TREES.move_to_end(conversation_id)
    while len(_TREES) > MAX_CHATS:
        _TREES.popitem(last=False)


def recall(conversation_id: str) -> TreeSnapshot | None:
    return _TREES.get(conversation_id)


# --------------------------------------------------------------------------- #
# What a click commits; the tree as text for the model
# --------------------------------------------------------------------------- #

def commit_kind(node: AccessibleNode, window: str) -> str | None:
    """What clicking the element would commit (None = nothing): its name's words, or a button of a sensitive window."""
    if node.editable or node.secret:
        return None
    kind = commit_words(node.name)
    if kind:
        return kind
    if node.role in BUTTON_ROLES and SENSITIVE_PAGE.search(window or ""):
        return "submit"
    return None


def describe(node: AccessibleNode, window: str) -> str:
    parts = [f"[{node.ref}] {node.role}"]
    if node.name:
        parts.append(f'"{node.name}"')
    if node.value and not node.secret:
        parts.append(f'value="{" ".join(node.value.split())[:60]}"')
    flags = [flag for flag in ("focused", "checked", "selected", "expanded") if flag in node.states]
    if node.editable:
        flags.insert(0, "editable")
    if "enabled" not in node.states and "sensitive" not in node.states and node.states:
        flags.append("disabled")
    if flags:
        parts.append(f"({', '.join(flags)})")
    if node.actions:
        parts.append(f"actions: {', '.join(node.actions[:4])}")
    if node.bounds:
        x, y, width, height = node.bounds
        parts.append(f"@({x},{y} {width}x{height})")
    if node.secret:
        parts.append("[password: only a value the user gives]")
    kind = commit_kind(node, window)
    if kind:
        parts.append(f"[{kind}: asks the user's confirmation]")
    return " ".join(parts)


def format_tree(snapshot: TreeSnapshot) -> str:
    shown = len(snapshot.nodes)
    more = f" of {snapshot.total}" if snapshot.total > shown else ""
    lines = [f'Focused window: "{snapshot.window}"',
             f"Elements ({shown}{more}; refs a1... are valid until the next tree; act with mouse_click(ref) or "
             "keyboard_type(ref, text)):"]
    lines += [describe(node, snapshot.window) for node in snapshot.nodes] or ["(no element exposed by this window)"]
    if not snapshot.complete:
        lines.append("(the window is very large: only part of it was looked at)")
    if wayland_session():
        lines.append("Wayland session: the positions may not be screen positions; clicks use the element's own action.")
    return "\n".join(lines)
