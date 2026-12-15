"""
A CodiCEBook's own "Run cells" switch (owner's request, 2026-12-15): the OWNER turns execution on and off for ONE
notebook from a switch in its header, so that a notebook he is not running loads nothing: no kernel process (Python,
Julia, R), no browser worker, no widget comms. It is the per-notebook permission record the `kernel` capability always
had (artifact_permissions, capability "kernel", ask.Permissions): switching on IS his consent for that notebook (no
second dialog), switching off revokes it. No new store, no migration: a record the previous version wrote still reads
the same ("allowed" = on; "denied" and no record = off), and the previous version reads this one's the same way.

  OFF by default, for every notebook new or old (no record = off). Off, every path that runs a cell refuses with
  SWITCHED_OFF: the page's Run (runtime/kernel.py check_allowed), a widget's message (kernel_widgets.py), the MCP tool
  notebook_run (integrations/mcp_notebooks.py), the browser kernel's records (browser_kernel.py record) and its start
  (the interface's artifact_browser_kernel.js reads state()["switch"]).
  Switched off while a kernel runs: it is shut down at once (its memory freed, its variables lost, said so), after its
  run recorder and its "write the unseen results" hook are detached, so nothing new is recorded or written in.

The global settings stay the master switches: with interface.notebook_kernel off and the browser kernel off
(interface.notebook_browser_kernel) the switch cannot be turned on (masters() says why, naming the setting); the page
shows it disabled with that reason, and with the reason of the notebook's language (interface.notebook_julia_r).

    is_on(services, artifact_id)        the notebook's switch
    describe(services, opened)          {"switch": {"on"}} for kernel.state (any viewer: the browser kernel follows it)
    masters(services)                   "" when a master switch is on, else why not (the setting named)
    switch(services, opened, on)        the owner's switch; off shuts down the running kernel (await)
"""

from __future__ import annotations

from typing import Any

from engine.assistant.artifacts.runtime import KERNEL
from engine.assistant.artifacts.runtime.access import Opened, RuntimeRefused, require
from engine.assistant.artifacts.runtime.ask import PERMISSION_ALLOWED, Permissions
from engine.core.i18n import mark, msg
from engine.core.service_views import ConversationStorage

SWITCHED_OFF = mark("Running cells is switched off for this CodiCEBook: its owner turns it on with the Run cells "
                    "switch in its header")
SHUT_DOWN = mark("Running cells was switched off: the kernel was shut down and its variables are lost")
MASTERS_OFF = mark("Running CodiCEBook cells is off on this CarlEgid (Settings: interface.notebook_kernel)")


def is_on(services: ConversationStorage, artifact_id: str) -> bool:
    """The notebook's switch: on only after its owner turned it on (no record, or "denied": off)."""
    return Permissions(services.database).state(artifact_id, KERNEL) == PERMISSION_ALLOWED


def describe(services: ConversationStorage, opened: Opened) -> dict[str, Any]:
    on = str(opened.artifact.get("kind") or "") == "notebook" and KERNEL in opened.declared \
        and is_on(services, opened.artifact_id)
    return {"switch": {"on": on}}


def masters(services: ConversationStorage) -> str:
    """"" when the machine kernel or the browser kernel may run cells here, else why not."""
    from engine.assistant.artifacts.runtime import browser_kernel, kernel as kernels
    if kernels.enabled(services) or browser_kernel.enabled(services):
        return ""
    return msg(MASTERS_OFF)


def check(services: ConversationStorage, opened: Opened) -> None:
    """RuntimeRefused unless this viewer may move the switch: a CodiCEBook, its owner, a master switch on."""
    require(opened, KERNEL)
    if str(opened.artifact.get("kind") or "") != "notebook":
        raise RuntimeRefused(403, msg("Only a CodiCEBook runs cells on this machine"))
    if not opened.viewer.is_owner:
        raise RuntimeRefused(403, msg("Only the owner runs this CodiCEBook, on the owner's own machine"))
    if reason := masters(services):
        raise RuntimeRefused(403, reason)


async def stop(artifact_id: str, reason: str) -> bool:
    """The notebook's machine kernel shut down now, recording and writing in nothing more (none running: False)."""
    from engine.assistant.artifacts.runtime import kernel as kernels
    module = kernels._loaded()                              # nothing imported while no notebook ever ran
    kernel = module.host().get(artifact_id) if module else None
    if kernel is None:
        return False
    kernel.on_event = None                                  # its run recorder (runtime/provenance.py) detached
    kernel.recorder = None
    kernel.on_unseen = None                                 # no engine write of its results (runtime/kernel_results.py)
    return await kernels.shut_down(artifact_id, reason)


async def switch(services: ConversationStorage, opened: Opened, on: bool) -> str:
    """The owner's switch for this notebook: "allowed" (on) or "denied" (off). Turning it off is always possible (a
    master switch off does not keep a notebook on); off, its running kernel is shut down at once."""
    if on:
        check(services, opened)
    else:
        require(opened, KERNEL)
        if not opened.viewer.is_owner:
            raise RuntimeRefused(403, msg("Only the owner runs this CodiCEBook, on the owner's own machine"))
    state = Permissions(services.database).decide(opened.artifact_id, bool(on), opened.viewer.author, KERNEL)
    if not on:
        await stop(opened.artifact_id, msg(SHUT_DOWN))
    return state


__all__ = ["SHUT_DOWN", "SWITCHED_OFF", "check", "describe", "is_on", "masters", "stop", "switch"]
