"""
A CodiCEBook's widgets (CodiCEBook phase 8, interface.notebook_widgets, off by default): ipywidgets in the owner's
machine kernel, drawn by the page's own controls (kinds/assets/notebook_widgets.js) over the Jupyter comms
(engine/tools/code/notebook_comms.py). ipywidgets is not in the shared environments: it lives in CarlEgid's own folder
(interface.notebook_widgets_path, `pip install --target`), bound read-only into the kernel's sandbox and put on its
PYTHONPATH only with the switch on (engine/tools/code/notebook_sandbox.py).

    enabled(services)            the switch
    describe(services, owner)    {widgets, widgets_reason}: for the page (the reason, the owner only: what is missing)
    comm(services, opened, comm, data)   the page's message to a widget of the owner's running kernel

A message from the page reaches only a comm the kernel opened as a widget, for the owner who allowed this notebook,
while its kernel runs (the same checks as a run: runtime/kernel.py check_allowed), within COMM_PER_MINUTE: a slider
dragged sends a few dozen a second at most (the page throttles it). Nothing here runs code: a widget's callback is
the kernel's own code, written by a cell the owner ran.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from engine.assistant.artifacts.runtime.access import Opened, RuntimeRefused
from engine.assistant.artifacts.runtime.ask import AskLimiter
from engine.core.i18n import mark, msg
from engine.core.service_views import ConversationStorage

COMM_PER_MINUTE, COMM_PER_HOUR = 1800, 40000
COMM_LIMITER = AskLimiter(COMM_PER_MINUTE, COMM_PER_HOUR)
WIDGETS_OFF = mark("CodiCEBook widgets are off on this CarlEgid (Settings: interface.notebook_widgets)")


def _interface(services: ConversationStorage) -> Any:
    return getattr(services.settings, "interface", None)


def enabled(services: ConversationStorage) -> bool:
    """interface.notebook_widgets, with interface.notebook_kernel (widgets come only from the machine kernel)."""
    interface = _interface(services)
    return bool(getattr(interface, "notebook_widgets", False)) and bool(getattr(interface, "notebook_kernel", False))


def missing(services: ConversationStorage) -> str:
    """"" when ipywidgets is in its folder, else what is missing and what to do (the owner reads it in the page)."""
    value = str(getattr(_interface(services), "notebook_widgets_path", "") or "").strip()
    folder = Path(os.path.expanduser(value)) if value else None
    if folder is not None and folder.is_absolute() and (folder / "ipywidgets" / "__init__.py").is_file():
        return ""
    return msg("ipywidgets is not in {folder}: install it there with pip install --target (docs/manual/codicebook.md, "
               "widgets); the controls cannot reach the kernel until then", folder=value or "?")


def describe(services: ConversationStorage, owner: bool) -> dict[str, Any]:
    on = enabled(services)
    return {"widgets": on, "widgets_reason": missing(services) if on and owner else ""}


async def comm(services: ConversationStorage, opened: Opened, comm_id: Any, data: Any) -> dict[str, Any]:
    from engine.assistant.artifacts.runtime import kernel as kernels
    kernels.check_allowed(services, opened)
    if not enabled(services):
        raise RuntimeRefused(403, msg(WIDGETS_OFF))
    kernel = kernels.running(opened.artifact_id)
    if kernel is None:
        raise RuntimeRefused(409, msg("The kernel is not running: run the cell again to start it"))
    if not COMM_LIMITER.take(opened.artifact_id, opened.viewer.key):
        raise RuntimeRefused(429, msg("Too many widget messages from this CodiCEBook: try again in a minute"))
    from engine.tools.code.notebook_comms import send
    from engine.tools.code.notebook_kernel import KernelRefused
    try:
        await send(kernel, str(comm_id or ""), data)
    except KernelRefused as refused:
        raise RuntimeRefused(refused.status, refused.message) from refused
    return {"sent": True}
