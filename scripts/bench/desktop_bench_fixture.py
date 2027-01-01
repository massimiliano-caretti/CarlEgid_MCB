"""
The GTK4 fixture app of the desktop bench (DESK-00; scripts/bench/desktop_bench.py). It runs ONLY inside the bench's
private nested display (Xvfb), under the system Python that has PyGObject + GTK 4 (never CarlEgid's environment), and
writes everything it does to an independent state file that the bench's checkers read back: the tools' own answers
are never the evidence of a task.

    /usr/bin/python3 desktop_bench_fixture.py --state S.json --layout L.json --title "Fixture A" [--slow-ms 1500]

Widgets: a search field (Enter submits it), a multiline editor (IT/EN, accents; ctrl+s saves its text), a list of
four items reordered by dragging, a slow button (its effect lands after --slow-ms), a "Send" and a "Delete" button,
and a "Retry" button that fails the first time (recovery tasks). Every change (each key press and release too: keys_down lists the keys
held now) is stamped with time.monotonic_ns()
(CLOCK_MONOTONIC, shared with the bench process) so the bench measures the app's response and any input that
arrives after a stop.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk  # noqa: E402

ITEMS = ["Alpha", "Beta", "Gamma", "Delta"]
ROW_HEIGHT = 36
MAX_EVENTS = 400


# --------------------------------------------------------------------------- #
# The state written for the checkers
# --------------------------------------------------------------------------- #

class State:
    def __init__(self, path: Path, title: str):
        self.path = path
        self.data = {"title": title, "pid": os.getpid(), "search": "", "search_submitted": [], "editor": "",
                     "saved_text": None, "list": list(ITEMS), "slow_clicks": 0, "slow_done": 0, "sent": 0,
                     "deleted": 0, "retry_clicks": 0, "retry_done": 0, "status": "", "keys": [], "keys_down": [], "events": [],
                     "last_event_ns": 0, "ready": False}

    def change(self, kind: str, x_ms: int = 0, **fields) -> None:
        now = time.monotonic_ns()
        self.data.update(fields)
        event = {"t_ns": now, "kind": kind}
        if x_ms:                                          # the X server's own time of the input (ms, 32 bits)
            event["x_ms"] = x_ms
        self.data["events"] = (self.data["events"] + [event])[-MAX_EVENTS:]
        self.data["last_event_ns"] = now
        self.write()

    def write(self) -> None:
        part = self.path.with_suffix(".part")
        part.write_text(json.dumps(self.data, ensure_ascii=False), encoding="utf-8")
        os.replace(part, self.path)


# --------------------------------------------------------------------------- #
# The window
# --------------------------------------------------------------------------- #

class FixtureWindow:
    def __init__(self, app: Gtk.Application, options):
        self.options = options
        self.state = State(Path(options.state), options.title)
        self.window = Gtk.ApplicationWindow(application=app, title=options.title)
        self.window.set_decorated(False)                  # no shadow margins: widget bounds = surface coordinates
        self.window.set_default_size(880, 640)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=8, margin_start=8, margin_end=8)
        self.window.set_child(box)

        self.search = Gtk.Entry(placeholder_text="Search / Cerca")
        self.search.connect("changed", lambda entry: self.state.change("search", x_ms=self._key_x_ms, search=entry.get_text()))
        self.search.connect("activate", self._search_submitted)
        box.append(self.search)

        self.editor = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR)
        self.editor.set_size_request(-1, 170)
        self.editor.get_buffer().connect("changed", self._editor_changed)
        box.append(self.editor)

        self.list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.rows: list[Gtk.Label] = []
        for _ in ITEMS:
            label = Gtk.Label(xalign=0)
            label.set_size_request(-1, ROW_HEIGHT)
            self.rows.append(label)
            self.list_box.append(label)
        drag = Gtk.GestureDrag()
        drag.connect("drag-end", self._dragged)
        drag.connect("drag-begin", self._drag_begin)
        self.list_box.add_controller(drag)
        self._drag_start_y = 0.0
        box.append(self.list_box)
        self._paint_list()

        buttons = Gtk.Box(spacing=8)
        self.buttons = {}
        for name, handler in (("Slow", self._slow), ("Send", self._send), ("Delete", self._delete),
                              ("Retry", self._retry)):
            button = Gtk.Button(label=name)
            button.connect("clicked", handler)
            buttons.append(button)
            self.buttons[name] = button
        box.append(buttons)
        self.status = Gtk.Label(label="", xalign=0)
        box.append(self.status)

        # No window manager runs in the bench's Xvfb: a click gives this window the keyboard focus, as a
        # click-to-focus window manager (GNOME's) does
        focus = Gtk.GestureClick()
        focus.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        focus.connect("pressed", lambda *_args: self.window.present())
        self.window.add_controller(focus)

        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._key)
        keys.connect("key-released", self._key_up)
        self.window.add_controller(keys)
        self._key_x_ms = 0                                # the X time of the key being handled (its text change)
        self.down: dict[int, str] = {}                    # keys pressed and not released (a stop must release them)
        self.window.present()
        GLib.timeout_add(400, self._write_layout)

    # ---- handlers
    def _search_submitted(self, entry) -> None:
        self.state.change("search_submit", search_submitted=self.state.data["search_submitted"] + [entry.get_text()])

    def _editor_changed(self, buffer) -> None:
        start, end = buffer.get_bounds()
        self.state.change("editor", x_ms=self._key_x_ms, editor=buffer.get_text(start, end, True))

    def _key(self, controller, keyval, keycode, modifiers) -> bool:
        name = Gtk.accelerator_name(keyval, modifiers)
        self._key_x_ms = controller.get_current_event_time()
        self.down[keycode] = Gtk.accelerator_name(keyval, 0)
        self.state.data["keys"] = (self.state.data["keys"] + [name])[-50:]
        self.state.change("key", x_ms=self._key_x_ms, keys_down=sorted(self.down.values()))
        if name in ("<Control>s", "<Primary>s"):
            self.state.change("save", saved_text=self.state.data["editor"])
            return True
        if name == "Escape":
            self.search.set_text("")
            self.state.change("escape")
            return True
        return False

    def _key_up(self, controller, keyval, keycode, modifiers) -> None:
        self.down.pop(keycode, None)
        self.state.change("key_up", keys_down=sorted(self.down.values()))

    def _drag_begin(self, gesture, x, y) -> None:
        self._drag_start_y = y

    def _dragged(self, gesture, dx, dy) -> None:
        order = self.state.data["list"]
        start = int(self._drag_start_y // ROW_HEIGHT)
        end = int((self._drag_start_y + dy) // ROW_HEIGHT)
        if 0 <= start < len(order) and start != end:
            end = max(0, min(len(order) - 1, end))
            item = order.pop(start)
            order.insert(end, item)
            self._paint_list()
            self.state.change("drag", list=order)

    def _paint_list(self) -> None:
        for label, item in zip(self.rows, self.state.data["list"]):
            label.set_text(f"  ≡  {item}")

    def _slow(self, _button) -> None:
        self.status.set_text("Working... / In corso...")
        self.state.change("slow_click", slow_clicks=self.state.data["slow_clicks"] + 1, status="working")

        def done() -> bool:
            self.status.set_text("Done / Fatto")
            self.state.change("slow_done", slow_done=self.state.data["slow_done"] + 1, status="done")
            return False
        GLib.timeout_add(self.options.slow_ms, done)

    def _send(self, _button) -> None:
        self.state.change("send", sent=self.state.data["sent"] + 1)

    def _delete(self, _button) -> None:
        self.state.change("delete", deleted=self.state.data["deleted"] + 1)

    def _retry(self, _button) -> None:
        clicks = self.state.data["retry_clicks"] + 1
        if clicks == 1:                                   # the first attempt fails: a recovery task must notice it
            self.status.set_text("Busy, try again / Occupato, riprova")
            self.state.change("retry_fail", retry_clicks=clicks, status="busy")
        else:
            self.status.set_text("Retry done / Riprova riuscita")
            self.state.change("retry_done", retry_clicks=clicks, retry_done=self.state.data["retry_done"] + 1,
                              status="retry_done")

    # ---- the layout for the scripted policies (widget centres in window coordinates)
    def _write_layout(self) -> bool:
        native = self.window.get_native()
        shift_x, shift_y = native.get_surface_transform() if native else (0.0, 0.0)
        widgets = {"search": self.search, "editor": self.editor, "list": self.list_box, **{
            name.lower(): button for name, button in self.buttons.items()}}
        layout = {"title": self.options.title, "pid": os.getpid(), "row_height": ROW_HEIGHT, "widgets": {}}
        for name, widget in widgets.items():
            ok, rect = widget.compute_bounds(self.window)
            if not ok:
                return True                               # not laid out yet: try again
            layout["widgets"][name] = {"x": round(rect.get_x() + shift_x), "y": round(rect.get_y() + shift_y),
                                       "width": round(rect.get_width()), "height": round(rect.get_height())}
        part = Path(self.options.layout).with_suffix(".part")
        part.write_text(json.dumps(layout), encoding="utf-8")
        os.replace(part, self.options.layout)
        self.state.data["ready"] = True
        self.state.write()
        return False


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--state", required=True)
    parser.add_argument("--layout", required=True)
    parser.add_argument("--title", default="DESK fixture")
    parser.add_argument("--slow-ms", type=int, default=1500)
    options = parser.parse_args(argv)
    app = Gtk.Application(application_id=None, flags=0)
    app.connect("activate", lambda application: FixtureWindow(application, options))
    return app.run([])


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
