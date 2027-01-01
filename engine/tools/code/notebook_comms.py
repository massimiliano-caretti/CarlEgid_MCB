"""
The widgets of a CodiCEBook's machine kernel (CodiCEBook phase 8, interface.notebook_widgets, off by default): the
comms of the Jupyter protocol (comm_open, comm_msg, comm_close) between the kernel's ipywidgets and the page's own
renderer (assets/notebook_widgets.js), carried by the kernel host (notebook_kernel.py) and the interface's bridge.

The helper (engine/sandbox/helpers/notebook_kernel.py) relays the kernel's comms as "comm" events and the outputs an
Output widget captured as updates of its `outputs`; the engine keeps every widget model's state here (the kernel's
updates and the page's own), so a page opened again while the kernel lives gets them back with its resync, and the
notebook can save them as Jupyter writes them (metadata.widgets[STATE_MIME]).

The page may only send a message to a comm the KERNEL opened as a widget (target jupyter.widget) and still open, of
the methods a widget front end sends (update, custom, request_state), within MAX_MESSAGE_CHARS, an update naming only
traits the model already has (never its _model / _view identity): it never opens a comm, never reaches another target
and never grows a model's state. Only the owner's page of his running kernel reaches here (runtime/kernel_widgets.py).

    comm_event(kernel, kind, event)   a helper event -> the page's event (the state kept)
    widget_state(kernel)              the models as Jupyter saves them, or None (no widget, or the switch off)
    send(kernel, comm, data)          the page's message, checked, to the kernel (KernelRefused when refused)
"""

from __future__ import annotations

import json
import time
from typing import Any

from engine.core.i18n import msg

COMM_EVENTS = ("comm", "comm_output")
WIDGET_TARGET = "jupyter.widget"
STATE_MIME = "application/vnd.jupyter.widget-state+json"
VIEW_MIME = "application/vnd.jupyter.widget-view+json"
PAGE_METHODS = ("update", "custom", "request_state")
MAX_MODELS = 5000                       # models kept per kernel (the oldest closed ones would go first: none closes)
MAX_MESSAGE_CHARS = 256 * 1024          # one message of the page, as JSON
MAX_STATE_KEYS = 200


class CommState:
    """The open comms of one kernel: comm id -> {target, state, buffers: {json path: base64}}."""

    def __init__(self) -> None:
        self.models: dict[str, dict[str, Any]] = {}

    def kernel(self, event: dict) -> dict[str, Any]:
        """A helper "comm" event applied; the page's event."""
        op, comm = str(event.get("op", "")), str(event.get("comm", ""))
        data = event.get("data") if isinstance(event.get("data"), dict) else {}
        buffers = [str(part) for part in (event.get("buffers") or [])]
        if op == "open" and len(self.models) < MAX_MODELS:
            self.models[comm] = {"target": str(event.get("target", "")), "state": {}, "buffers": {}}
        model = self.models.get(comm)
        if model is not None and op in ("open", "msg") and data.get("method", "update") in ("update", "echo_update"):
            self._merge(model, data.get("state"), data.get("buffer_paths"), buffers)
        if op == "close":
            self.models.pop(comm, None)
        return {"kind": "comm", "op": op, "comm": comm, "target": str(event.get("target", "")), "data": data,
                "buffers": buffers, "origin_run": str(event.get("run", ""))}

    @staticmethod
    def _merge(model: dict, state: Any, paths: Any, buffers: list[str]) -> None:
        if isinstance(state, dict):
            model["state"].update(state)
        for at, path in enumerate(paths if isinstance(paths, list) else []):
            if at < len(buffers) and isinstance(path, list):
                model["buffers"][json.dumps(path)] = buffers[at]

    def page(self, comm: str, data: Any) -> dict[str, Any]:
        """The page's message, checked (ValueError with the reason): to an open widget comm, a known method."""
        model = self.models.get(comm)
        if model is None or model["target"] != WIDGET_TARGET:
            raise ValueError(msg("That widget is no longer in the kernel: run its cell again"))
        if not isinstance(data, dict) or data.get("method") not in PAGE_METHODS:
            raise ValueError(msg("Not a widget message"))
        if len(json.dumps(data, default=str)) > MAX_MESSAGE_CHARS:
            raise ValueError(msg("The widget's message is too large"))
        clean: dict[str, Any] = {"method": data["method"]}
        if data["method"] == "update":
            state = data.get("state")             # only the traits the kernel's model has, never its identity (_*)
            if not isinstance(state, dict) or len(state) > MAX_STATE_KEYS or any(
                    str(key).startswith("_") or key not in model["state"] for key in state):
                raise ValueError(msg("Not a widget message"))
            clean.update(state=state, buffer_paths=[])
            model["state"].update(state)
        elif data["method"] == "custom":
            clean["content"] = data.get("content") if isinstance(data.get("content"), dict) else {}
        return clean

    def snapshot(self) -> dict[str, Any]:
        """The models as Jupyter saves them in a notebook (metadata.widgets[STATE_MIME])."""
        state: dict[str, Any] = {}
        for comm, model in self.models.items():
            values = model["state"]
            if model["target"] != WIDGET_TARGET or not values.get("_model_name"):
                continue
            entry = {"model_name": values.get("_model_name"), "model_module": values.get("_model_module", ""),
                     "model_module_version": values.get("_model_module_version", ""), "state": dict(values)}
            if model["buffers"]:
                entry["buffers"] = [{"path": json.loads(path), "data": data, "encoding": "base64"}
                                    for path, data in model["buffers"].items()]
            state[comm] = entry
        return {"version_major": 2, "version_minor": 0, "state": state}


def comms_of(kernel: Any) -> CommState:
    found = getattr(kernel, "comms", None)
    if found is None:
        found = kernel.comms = CommState()
    return found


def comm_event(kernel: Any, kind: str, event: dict) -> dict[str, Any]:
    """A helper event of COMM_EVENTS as the page's event (a "comm" applied to the kernel's models first)."""
    if kind == "comm":
        return comms_of(kernel).kernel(event)
    output = event.get("output") if isinstance(event.get("output"), dict) else {}
    return {"kind": "comm_output", "comm": str(event.get("comm", "")), "output": output}


def widget_state(kernel: Any) -> dict[str, Any] | None:
    found = getattr(kernel, "comms", None)
    return found.snapshot() if found is not None and found.models else None


async def send(kernel: Any, comm: str, data: Any) -> None:
    """The page's message to one of the kernel's widgets (KernelRefused: not a widget, too large, no kernel)."""
    from engine.tools.code.notebook_kernel import KernelRefused
    try:
        clean = comms_of(kernel).page(str(comm)[:200], data)
    except ValueError as refused:
        raise KernelRefused(409, str(refused)) from refused
    kernel.last_active = time.monotonic()              # a control in use keeps its kernel, as a run does
    await kernel._send({"op": "comm", "comm": str(comm)[:200], "data": clean})


__all__ = ["COMM_EVENTS", "STATE_MIME", "VIEW_MIME", "CommState", "comm_event", "send", "widget_state"]
