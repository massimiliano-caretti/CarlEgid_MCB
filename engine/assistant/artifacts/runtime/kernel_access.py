"""
What the OWNER of a CodiCEBook opens to its machine kernel, for that one notebook (runtime/kernel.py; the sandbox side
is engine/tools/code/notebook_sandbox.py). Both start closed and are decided only by him, from the notebook, in the
interface's own dialogs (artifact_kernel_bridge.js: a page can ask for the dialog, never decide or name a path):

  network   closed by default. Opened only by his approval, kept like `ask`'s decisions (artifact_permissions,
            capability "kernel:network", the "no" kept too); the kernel's sandbox then gets the network the way an
            approved python_session call gets it (plan_for network=True, its reason said; the WEB button still closes
            it). Revocable at any time: a kernel running with the network is shut down at once, the next one starts
            closed. Opening it while a kernel runs applies at the next start (the page offers Restart).
  folder    one data or project folder bound READ-ONLY, kept in the notebook's kernel settings
            (data/codicebook/<artifact id>.kernel.json: beside the kernel's writable folder, never inside it, so a cell
            cannot change it). Refused: a path that is not an existing folder, a hidden folder or one whose name looks
            like a secret (the file tools' own rule, engine/tools/files/files.py is_sensitive_path), the home itself,
            / and its direct children (grants.too_broad), CarlEgid's own data folder, inside it or holding it.
            Checked again at every start (a folder deleted or turned into a link meanwhile refuses the start, saying
            why). Removed or changed while a kernel reads the old one: that kernel is shut down at once.

    network_state(services, artifact_id) / decide_network(services, opened, allowed)
    folder_of_settings(services, artifact_id) / set_folder(services, opened, path)
    access_for(services, artifact_id)      the KernelAccess a start gets (RuntimeRefused: a folder no longer valid)
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from engine.assistant.artifacts.runtime.access import Opened, RuntimeRefused
from engine.assistant.artifacts.runtime.ask import PERMISSION_ALLOWED, PERMISSION_UNSET, Permissions
from engine.core.i18n import msg
from engine.core.ids import utc_now_iso
from engine.core.service_views import ConversationStorage

NETWORK = "kernel:network"
SETTINGS_SUFFIX = ".kernel.json"
MAX_PATH_CHARS = 4096


# --------------------------------------------------------------------------- #
# The network
# --------------------------------------------------------------------------- #

def network_state(services: ConversationStorage, artifact_id: str) -> str:
    """unset | allowed | denied: the owner's decision on this notebook's network (unset and denied: closed)."""
    return Permissions(services.database).state(artifact_id, NETWORK)


async def decide_network(services: ConversationStorage, opened: Opened, allowed: bool) -> dict[str, Any]:
    """The owner's decision; a "no" shuts down a kernel that runs with the network now."""
    from engine.assistant.artifacts.runtime import kernel as kernels
    kernels.check(services, opened)
    state = Permissions(services.database).decide(opened.artifact_id, bool(allowed), opened.viewer.author, NETWORK)
    closed = False
    if not allowed:
        running = kernels.running(opened.artifact_id)
        if running is not None and running.describe().get("network") != "off":
            closed = await kernels.shut_down(opened.artifact_id, msg("The owner closed the network: the kernel was "
                                                                     "shut down, the next one starts without it"))
    return {"capability": NETWORK, "state": state, "closed": closed}


# --------------------------------------------------------------------------- #
# The read-only folder
# --------------------------------------------------------------------------- #

def _settings_file(services: ConversationStorage, artifact_id: str) -> Path:
    from engine.assistant.artifacts.runtime.kernel import FOLDER
    return Path(services.settings.paths.data_dir) / FOLDER / f"{artifact_id}{SETTINGS_SUFFIX}"


def _settings(services: ConversationStorage, artifact_id: str) -> dict[str, Any]:
    try:
        found = json.loads(_settings_file(services, artifact_id).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def folder_of_settings(services: ConversationStorage, artifact_id: str) -> str:
    """The read-only folder the owner chose for this notebook ("" = none)."""
    return str(_settings(services, artifact_id).get("read_only_folder") or "")


def check_folder(services: ConversationStorage, raw: str) -> Path:
    """The real path of a folder a notebook may read, else RuntimeRefused(400) saying why."""
    from engine.security.permissions.grants import too_broad
    from engine.tools.files.files import is_sensitive_path

    text = os.path.expanduser(str(raw or "").strip())
    if not text or len(text) > MAX_PATH_CHARS or not os.path.isabs(text):
        raise RuntimeRefused(400, msg("Write the whole path of a folder, starting with / or ~"))
    real = Path(os.path.realpath(text))
    if not real.is_dir():
        raise RuntimeRefused(400, msg("Not a folder on this computer: {path}", path=text[:300]))
    if is_sensitive_path(text):
        raise RuntimeRefused(400, msg("A hidden folder, or one whose name looks like a secret, is never opened to a "
                                      "CodiCEBook"))
    if too_broad(real):
        raise RuntimeRefused(400, msg("Too broad: choose a folder inside your home, not the home itself, / or a "
                                      "system folder"))
    data = Path(os.path.realpath(services.settings.paths.data_dir))
    if real == data or real.is_relative_to(data) or data.is_relative_to(real):
        raise RuntimeRefused(400, msg("CarlEgid's own data folder is never opened to a CodiCEBook"))
    return real


async def set_folder(services: ConversationStorage, opened: Opened, raw: str) -> dict[str, Any]:
    """The owner's read-only folder for this notebook ("" removes it); a kernel reading another one is shut down."""
    from engine.assistant.artifacts.runtime import kernel as kernels
    from engine.core.atomic_write import atomic_write
    kernels.check(services, opened)
    chosen = str(check_folder(services, raw)) if str(raw or "").strip() else ""
    target = _settings_file(services, opened.artifact_id)
    target.parent.mkdir(parents=True, exist_ok=True)
    settings = {**_settings(services, opened.artifact_id), "read_only_folder": chosen, "decided_at": utc_now_iso(),
                "decided_by": opened.viewer.author}
    atomic_write(target, json.dumps(settings, ensure_ascii=False, indent=1))
    closed = False
    running = kernels.running(opened.artifact_id)
    if running is not None and running.describe().get("ro_folder") not in ("", chosen):
        closed = await kernels.shut_down(opened.artifact_id, msg("The owner changed the read-only folder: the kernel "
                                                                 "was shut down, the next one reads the new one"))
    return {"folder": chosen, "closed": closed}


# --------------------------------------------------------------------------- #
# What a start gets
# --------------------------------------------------------------------------- #

def access_for(services: ConversationStorage, artifact_id: str) -> Any:
    """The KernelAccess of a kernel starting now: the network only if allowed, the folder only if still valid."""
    from engine.tools.code.notebook_sandbox import KernelAccess
    chosen = folder_of_settings(services, artifact_id)
    folder = None
    if chosen:
        try:
            folder = check_folder(services, chosen)
        except RuntimeRefused as refusal:
            raise RuntimeRefused(409, msg("The read-only folder {path} cannot be opened now ({reason}): remove it or "
                                          "choose another", path=chosen[:300], reason=refusal.message)) from refusal
    return KernelAccess(network_state(services, artifact_id) == PERMISSION_ALLOWED, folder)


def describe(services: ConversationStorage, artifact_id: str) -> dict[str, Any]:
    """What the page shows of the owner's openings (the kernel says what it really has)."""
    state = network_state(services, artifact_id)
    return {"network": state if state else PERMISSION_UNSET, "ro_folder": folder_of_settings(services, artifact_id)}
