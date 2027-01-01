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
                                                         capped): path, role, name, states, actions, editable, text;
                                                         "bounds": true adds each element's box relative to its
                                                         window [x, y, width, height] (DESK-07: GTK 4 gives no screen
                                                         positions, the window's own origin comes from X11)
  {"op": "act", "path": [...], "title": t, "role": r, "name": n, "kind": "action" | "text", "action": a, "text": s}
                                                         one element's own AT-SPI action or text contents; "kind":
                                                         "insert" inserts the text at the caret (or "offset") instead
                                                         of replacing it (DESK-08's verified direct write)
  {"op": "at", "path": [a, w], "title": t, "x": x, "y": y}
                                                         the elements whose boxes hold that point of the window
                                                         (window coordinates), from the window down to the innermost:
                                                         only the branches holding the point are visited (DESK-07)
  {"op": "focus", "path": [a, w], "title": t}            the element of that window holding the keyboard focus (its
                                                         states are the only thing read on the way)
  {"op": "read", "path": [...], "title": t, "role": r, "name": n}
                                                         one element's text, states and caret now (never a password
                                                         field's text): the read-back that verifies an action

`python3 -I atspi_reader.py --serve [idle seconds]` answers one JSON request per line until its input closes or it
stays idle that long (DESK-07: one reading program per desktop session instead of one per request).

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


def _bounds(atspi, handle) -> list[int] | None:
    """The element's box relative to its window (WINDOW coordinates: what GTK 4 and Wayland programs report)."""
    try:
        box = atspi.Component.get_extents(handle, atspi.CoordType.WINDOW)
        return [int(box.x), int(box.y), int(box.width), int(box.height)]
    except Exception:                                    # no Component interface, an element that went away
        return None


def _record(atspi, handle, path: list[int], budget: list[int], bounds: bool = False) -> dict:
    interfaces = set(handle.get_interfaces() or ())
    role = handle.get_role_name() or ""
    states = _states(atspi, handle)
    record = {"path": path, "role": role, "name": handle.get_name() or "", "states": sorted(states), "actions": [],
              "editable": "editable" in states and "EditableText" in interfaces, "text": "", "chars": 0}
    if bounds and "Component" in interfaces:
        record["bounds"] = _bounds(atspi, handle)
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
    with_bounds = bool(request.get("bounds"))
    try:
        window.clear_cache()                             # a long-lived reader sees the states as they are now
    except Exception:
        pass
    nodes, visits, complete = [], 0, True
    stack = [(child, path + [i], 1) for i, child in reversed(list(_children(window)))]
    while stack:
        handle, child_path, depth = stack.pop()
        visits += 1
        if visits > int(request.get("max_visits") or MAX_VISITS):
            complete = False
            break
        try:
            record = _record(atspi, handle, child_path, budget, with_bounds)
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


def _holds(atspi, handle, x: int, y: int) -> bool:
    box = _bounds(atspi, handle)
    return bool(box) and box[2] > 0 and box[3] > 0 and box[0] <= x < box[0] + box[2] and box[1] <= y < box[1] + box[3]


def at(atspi, request: dict) -> dict:
    """The chain of elements holding a point of the window, outermost first: only the branches holding it are read."""
    path, title = list(request.get("path") or [])[:2], str(request.get("title") or "")
    window = _same_window(atspi, path, title)
    if window is None:
        return {"error": "changed", "detail": "the window is gone or its title changed: capture again"}
    try:
        window.clear_cache()
    except Exception:
        pass
    x, y = int(request.get("x", -1)), int(request.get("y", -1))
    budget, nodes, visits = [MAX_NODE_TEXT], [], 0
    level = [(child, path + [index]) for index, child in _children(window)]
    for _depth in range(MAX_DEPTH):
        inside = []
        for handle, child_path in level:
            visits += 1
            if visits > MAX_VISITS:
                break
            if not _holds(atspi, handle, x, y):          # the box first: one call for every branch left out
                continue
            states = _states(atspi, handle)
            if states and "showing" not in states and "visible" not in states:
                continue
            inside.append((handle, child_path))
        if not inside:
            break
        for handle, child_path in inside:
            try:
                nodes.append(_record(atspi, handle, child_path, budget, True))
            except Exception:
                continue
        level = [(child, child_path + [index]) for handle, child_path in inside for index, child in _children(handle)]
    return {"title": title, "nodes": nodes}


def focus(atspi, request: dict) -> dict:
    """The window's element that holds the keyboard focus (states only on the way; its own record in full)."""
    path, title = list(request.get("path") or [])[:2], str(request.get("title") or "")
    window = _same_window(atspi, path, title)
    if window is None:
        return {"error": "changed", "detail": "the window is gone or its title changed: capture again"}
    try:
        window.clear_cache()
    except Exception:
        pass
    stack, visits, found = [(child, path + [index]) for index, child in _children(window)], 0, None
    while stack and visits < MAX_VISITS:
        handle, child_path = stack.pop()
        visits += 1
        states = _states(atspi, handle)
        if states and "showing" not in states and "visible" not in states:
            continue
        if "focused" in states:
            found = (handle, child_path)                 # the deepest focused element wins
        if len(child_path) - 2 < MAX_DEPTH:
            stack.extend((child, child_path + [index]) for index, child in _children(handle))
    if found is None:
        return {"title": title, "nodes": []}
    return {"title": title, "nodes": [_record(atspi, found[0], found[1], [MAX_NODE_TEXT], True)]}


def resolve_from(window, relative: list[int]):
    handle = window
    for index in relative:
        handle = _child(handle, index) if handle is not None else None
    return handle


def _element(atspi, request: dict):
    """(the element the request names, None) or (None, the refusal): the window's title, the element's role and name
    must be what the capture saw."""
    path = [int(index) for index in request.get("path") or []]
    window = _same_window(atspi, path, str(request.get("title") or ""))
    if window is None or len(path) < 3:
        return None, {"ok": False, "error": "changed", "detail": "the window is gone or its title changed: capture again"}
    handle = resolve_from(window, path[2:])
    if handle is None or (handle.get_role_name() or "") != request.get("role") \
            or (handle.get_name() or "") != request.get("name"):
        return None, {"ok": False, "error": "changed", "detail": "the element changed since the capture: capture again"}
    return handle, None


def _caret(atspi, handle) -> int:
    try:
        return int(atspi.Text.get_caret_offset(handle))
    except Exception:
        return -1


def act(atspi, request: dict) -> dict:
    """One element's own action, or its text contents; never the pointer, the keyboard or the focus."""
    handle, refusal = _element(atspi, request)
    if refusal:
        return refusal
    interfaces = set(handle.get_interfaces() or ())
    if request.get("kind") in ("text", "insert"):
        if "EditableText" not in interfaces:
            return {"ok": False, "error": "no_text", "detail": "the element takes no text through AT-SPI"}
        text = str(request.get("text") or "")
        if request.get("kind") == "text":
            return {"ok": bool(atspi.EditableText.set_text_contents(handle, text))}
        offset = request.get("offset")
        if not isinstance(offset, int) or offset < 0:
            offset = _caret(atspi, handle)
        if offset < 0:
            offset = int(atspi.Text.get_character_count(handle) or 0) if "Text" in interfaces else 0
        return {"ok": bool(atspi.EditableText.insert_text(handle, offset, text, len(text.encode("utf-8")))),
                "offset": offset}
    if "Action" not in interfaces:
        return {"ok": False, "error": "no_action", "detail": "the element has no AT-SPI action"}
    names = [atspi.Action.get_action_name(handle, i) for i in range(atspi.Action.get_n_actions(handle))]
    action = str(request.get("action") or "")
    if action not in names:
        return {"ok": False, "error": "no_action", "detail": f"the element has no action {action}"}
    return {"ok": bool(atspi.Action.do_action(handle, names.index(action)))}


def read(atspi, request: dict) -> dict:
    """One element's text (never a password field's), states and caret: the read-back of a verified action."""
    handle, refusal = _element(atspi, request)
    if refusal:
        return refusal
    try:
        handle.clear_cache()
    except Exception:
        pass
    role = handle.get_role_name() or ""
    interfaces = set(handle.get_interfaces() or ())
    text, count = "", 0
    if "Text" in interfaces and role not in PASSWORD_ROLES:
        count = int(atspi.Text.get_character_count(handle) or 0)
        text = atspi.Text.get_text(handle, 0, min(count, MAX_NODE_TEXT)) or ""
    return {"ok": True, "text": text, "chars": count, "states": sorted(_states(atspi, handle)),
            "caret": _caret(atspi, handle) if "Text" in interfaces else -1}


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
        if operation == "read":
            return read(atspi, request)
        if operation == "at":
            return at(atspi, request)
        if operation == "focus":
            return focus(atspi, request)
    except Exception as exc:                             # the bus gone, a program that stopped answering
        return {"error": "bus", "detail": f"{type(exc).__name__}: {exc}"[:300]}
    return {"error": "request", "detail": f"unknown operation {operation!r}"}


def serve(atspi, idle_s: float, stdin=None, stdout=None) -> int:
    """One answer line per request line, until the input closes or nothing comes for idle_s seconds."""
    import select

    stdin, stdout = stdin or sys.stdin, stdout or sys.stdout
    while True:
        ready, _, _ = select.select([stdin], [], [], idle_s)
        if not ready:
            return 0                                     # idle: never left running after its session
        line = stdin.readline()
        if not line:
            return 0                                     # the engine closed the pipe (or died)
        try:
            request = json.loads(line)
        except ValueError:
            request = {}
        if atspi is None:
            answer = {"error": "no_atspi", "detail": "this Python has no PyGObject with the Atspi typelib"}
        else:
            answer = handle_request(atspi, request if isinstance(request, dict) else {})
        stdout.write(json.dumps(answer, ensure_ascii=False) + "\n")
        stdout.flush()


def main() -> int:
    try:
        atspi = load_atspi()
        missing = ""
    except (ImportError, ValueError) as exc:
        atspi, missing = None, f"{type(exc).__name__}: {exc}"[:300]
    if len(sys.argv) > 1 and sys.argv[1] == "--serve":
        idle = float(sys.argv[2]) if len(sys.argv) > 2 else 60.0
        return serve(atspi, idle)
    try:
        request = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        request = {}
    if atspi is None:
        answer = {"error": "no_atspi", "detail": missing}
    else:
        answer = handle_request(atspi, request if isinstance(request, dict) else {})
    sys.stdout.write(json.dumps(answer, ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
