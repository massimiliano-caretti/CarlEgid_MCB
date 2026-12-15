"""
The AT-SPI reads and element actions of the desktop app capture (app_capture.py, background_input.py), written so they
run in two places with the same code:

  - inside the engine, when its Python has PyGObject with the Atspi typelib (an OPTIONAL dependency, never installed);
  - as a script under this computer's own Python that already has them (/usr/bin/python3 on most Linux desktops):
    `python3 -I atspi_reader.py` reads ONE JSON request on stdin and writes ONE JSON answer on stdout. It imports only
    the standard library and gi, so it never needs the engine's packages.

Requests:
  {"op": "windows"}                                      every application window: app, pid, title, role, path
                                                         [app index, window index], active, showing
  {"op": "dump", "path": [a, w], "title": t}             the elements of that ONE window (hidden parts skipped,
                                                         capped): path, role, name, states, actions, editable, text
  {"op": "act", "path": [...], "title": t, "role": r, "name": n, "kind": "action" | "text", "action": a, "text": s}
                                                         one element's own AT-SPI action or text contents

Nothing here moves the pointer, sends a key or gives the focus to anything (no grab_focus, no synthetic input): an
element acts only through the interface its program exposes. Before acting, the window's title and the element's role
and name are compared with what the capture saw; a difference (the program changed, another window took the index)
refuses the action. The text of a password field (role "password text") is never read.
"""

from __future__ import annotations

import json
import sys

PASSWORD_ROLES = {"password text"}
MAX_CHILDREN = 400
MAX_DEPTH = 30
MAX_VISITS = 2500
MAX_NODE_TEXT = 4000            # characters read from one element
MAX_TEXT = 60000                # characters read from one window in all


def load_atspi():
    """gi.repository.Atspi (ImportError / ValueError when this Python does not have it)."""
    import gi

    gi.require_version("Atspi", "2.0")
    from gi.repository import Atspi

    return Atspi


def _count(handle) -> int:
    try:
        return max(0, min(int(handle.get_child_count() or 0), MAX_CHILDREN))
    except Exception:                                    # a program that went away meanwhile
        return 0


def _child(handle, index: int):
    try:
        return handle.get_child_at_index(index)
    except Exception:
        return None


def _children(handle):
    """(index, child) of the element's children that exist."""
    for index in range(_count(handle)):
        child = _child(handle, index)
        if child is not None:
            yield index, child


def _states(atspi, handle) -> set[str]:
    try:
        return {state.value_nick for state in handle.get_state_set().get_states()}
    except Exception:
        return set()


def windows(atspi) -> list[dict]:
    """Every window of every application on the accessibility bus (programs that cannot be read are skipped)."""
    desktop, found = atspi.get_desktop(0), []
    for app_index in range(_count(desktop)):
        application = _child(desktop, app_index)
        if application is None:
            continue
        try:
            app_name, pid = application.get_name() or "", int(application.get_process_id() or 0)
        except Exception:
            continue
        for window_index in range(_count(application)):
            window = _child(application, window_index)
            if window is None:
                continue
            try:
                states = _states(atspi, window)
                found.append({"app": app_name, "pid": pid, "title": window.get_name() or "",
                              "role": window.get_role_name() or "", "path": [app_index, window_index],
                              "active": "active" in states, "showing": "showing" in states or "visible" in states})
            except Exception:
                continue
    return found


def resolve(atspi, path: list[int]):
    """The element at the path of child indices from the desktop (None when it is gone)."""
    handle = atspi.get_desktop(0)
    for index in path:
        if handle is None or not isinstance(index, int) or index < 0:
            return None
        handle = _child(handle, index)
    return handle


def _same_window(atspi, path: list[int], title: str):
    window = resolve(atspi, list(path[:2]))
    if window is None:
        return None
    try:
        return window if (window.get_name() or "") == title else None
    except Exception:
        return None


def _record(atspi, handle, path: list[int], budget: list[int]) -> dict:
    interfaces = set(handle.get_interfaces() or ())
    role = handle.get_role_name() or ""
    states = _states(atspi, handle)
    record = {"path": path, "role": role, "name": handle.get_name() or "", "states": sorted(states), "actions": [],
              "editable": "editable" in states and "EditableText" in interfaces, "text": "", "chars": 0}
    if "Action" in interfaces:
        names = (atspi.Action.get_action_name(handle, i) for i in range(atspi.Action.get_n_actions(handle)))
        record["actions"] = [name for name in names if name]
    if "Text" in interfaces and role not in PASSWORD_ROLES and budget[0] > 0:   # a password's text is never read
        count = int(atspi.Text.get_character_count(handle) or 0)
        take = min(count, MAX_NODE_TEXT, budget[0])
        record["text"], record["chars"] = (atspi.Text.get_text(handle, 0, take) or "") if take else "", count
        budget[0] -= take
    return record


def dump(atspi, request: dict) -> dict:
    """The elements of ONE window, in reading order; nothing outside it is visited."""
    path, title = list(request.get("path") or [])[:2], str(request.get("title") or "")
    window = _same_window(atspi, path, title)
    if window is None:
        return {"error": "changed", "detail": "the window is gone or its title changed: capture again"}
    budget = [int(request.get("max_text") or MAX_TEXT)]
    nodes, visits, complete = [], 0, True
    stack = [(child, path + [i], 1) for i, child in reversed(list(_children(window)))]
    while stack:
        handle, child_path, depth = stack.pop()
        visits += 1
        if visits > int(request.get("max_visits") or MAX_VISITS):
            complete = False
            break
        try:
            record = _record(atspi, handle, child_path, budget)
        except Exception:                                # an element that vanished while being read
            continue
        states = set(record["states"])
        if states and "showing" not in states and "visible" not in states:
            continue                                     # hidden: its children are hidden too
        nodes.append(record)
        if depth >= MAX_DEPTH:
            complete = False
            continue
        stack.extend((child, child_path + [i], depth + 1) for i, child in reversed(list(_children(handle))))
    return {"title": title, "nodes": nodes, "complete": complete and budget[0] > 0}


def resolve_from(window, relative: list[int]):
    handle = window
    for index in relative:
        handle = _child(handle, index) if handle is not None else None
    return handle


def act(atspi, request: dict) -> dict:
    """One element's own action, or its text contents; never the pointer, the keyboard or the focus."""
    path = [int(index) for index in request.get("path") or []]
    window = _same_window(atspi, path, str(request.get("title") or ""))
    if window is None or len(path) < 3:
        return {"ok": False, "error": "changed", "detail": "the window is gone or its title changed: capture again"}
    handle = resolve_from(window, path[2:])
    if handle is None or (handle.get_role_name() or "") != request.get("role") \
            or (handle.get_name() or "") != request.get("name"):
        return {"ok": False, "error": "changed", "detail": "the element changed since the capture: capture again"}
    interfaces = set(handle.get_interfaces() or ())
    if request.get("kind") == "text":
        if "EditableText" not in interfaces:
            return {"ok": False, "error": "no_text", "detail": "the element takes no text through AT-SPI"}
        return {"ok": bool(atspi.EditableText.set_text_contents(handle, str(request.get("text") or "")))}
    if "Action" not in interfaces:
        return {"ok": False, "error": "no_action", "detail": "the element has no AT-SPI action"}
    names = [atspi.Action.get_action_name(handle, i) for i in range(atspi.Action.get_n_actions(handle))]
    action = str(request.get("action") or "")
    if action not in names:
        return {"ok": False, "error": "no_action", "detail": f"the element has no action {action}"}
    return {"ok": bool(atspi.Action.do_action(handle, names.index(action)))}


def handle_request(atspi, request: dict) -> dict:
    """One request, answered as a JSON-ready dict; an error of the bus becomes {"error": ...}."""
    operation = request.get("op")
    try:
        if operation == "windows":
            return {"windows": windows(atspi)}
        if operation == "dump":
            return dump(atspi, request)
        if operation == "act":
            return act(atspi, request)
    except Exception as exc:                             # the bus gone, a program that stopped answering
        return {"error": "bus", "detail": f"{type(exc).__name__}: {exc}"[:300]}
    return {"error": "request", "detail": f"unknown operation {operation!r}"}


def main() -> int:
    try:
        request = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        request = {}
    try:
        atspi = load_atspi()
    except (ImportError, ValueError) as exc:
        answer = {"error": "no_atspi", "detail": f"{type(exc).__name__}: {exc}"[:300]}
    else:
        answer = handle_request(atspi, request if isinstance(request, dict) else {})
    sys.stdout.write(json.dumps(answer, ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
