"""
The sandbox of a CodiCEBook's machine kernel (engine/tools/code/notebook_kernel.py): python_session's plan (plan_for,
purpose "script") for a kernel working in the notebook's own folder, plus what its OWNER opened for that one notebook
(engine/assistant/artifacts/runtime/kernel_access.py), nothing else:

    network   off by default; on only after the owner's approval for this notebook, through plan_for's network
              exactly as an approved python_session call opens it (call_sandbox -> plan_for(network=True,
              network_reason)): the WEB button (net_block) still closes it, the "limited network" allowlist does not
              apply to an approved call
    folder    a data or project folder bound READ-ONLY (bubblewrap --ro-bind, plan_for's readable): its hidden entries
              and the names that look like secrets inside it are masked (an empty read-only tmpfs over a folder,
              /dev/null over a file: listed, never readable), as the rest of CarlEgid never reads them unasked. It needs
              bubblewrap: without it (the sandbox off, limits only, a container backend) the plan is refused.
    environment   the notebook's own environment (interface.notebook_environments; runtime/kernel_env.py): its cache
                  folder bound READ-ONLY, its venv first on the PATH (VIRTUAL_ENV); the kernel's interpreter is that
                  venv's. Nothing installs into it at run time, and the agent's environment stays read-only under it.
    language      a Julia or R kernel (interface.notebook_julia_r; notebook_languages.py): its program, its kernel
                  package's folder and Julia's depot bound READ-ONLY, nothing else of it; every rule above unchanged.
    widgets       a Python kernel with interface.notebook_widgets on: the folder holding ipywidgets
                  (interface.notebook_widgets_path, CarlEgid's own, never a shared environment) bound READ-ONLY and
                  named to the helper (CODICEBOOK_WIDGETS), which puts it on the kernel's PYTHONPATH; off: neither.

    sandbox_plan(services, folder, limits, user_id, code, access, language)   the plan (plan.refusal: nothing starts)
    masks_of(folder)              the entries to mask, or None when the folder is too large to check
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from engine.core.i18n import msg

if TYPE_CHECKING:
    from engine.core.service_views import SettingsView

CPU_WINDOW_S = 24 * 3600                # the CPU-time limit of a kernel sized for a day of work (times the CPUs)
NETWORK_REASON = "approved by the owner for this CodiCEBook"
MAX_SCANNED = 200_000                   # entries of a read-only folder checked for hidden and secret names
MAX_MASKS = 2000
# the names the file tools never read without asking (engine/tools/files/files.py SENSITIVE_NAME_PATTERN, copied so
# that opening a kernel imports nothing of the file tools; tests/unit/tools/code/test_notebook_access.py keeps both
# the same)
SECRET_NAME = re.compile(
    r"(id_rsa|id_ed25519|\.pem$|\.key$|\.p12$|\.pfx$|\.env$|\.netrc|credential|secret|passw|token|\.kdbx$|keyring|wallet)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class KernelAccess:
    """What the owner opened for one notebook's kernel: the network, a folder read-only (None = none); environment:
    the cache folder of the notebook's own environment (None = the agent's environment, read-only)."""
    network: bool = False
    folder: Path | None = None
    environment: Path | None = None


# --------------------------------------------------------------------------- #
# The plan: python_session's, in the notebook's folder, with the owner's openings
# --------------------------------------------------------------------------- #

def sandbox_plan(services: SettingsView, folder: Path, limits: Any, user_id: str | None, code: str = "",
                 access: KernelAccess | None = None, language: Any = None) -> Any:
    """python_session's plan (purpose "script") for a kernel working in `folder`: that folder the only writable one
    besides the sandbox's own /tmp, the agent's environment read-only, the memory limit the notebook's own; the
    network and a read-only folder only as `access` says. No chat: the folder stands for the working folder of one."""
    from engine.sandbox.core import PURPOSE_SCRIPT, gpu_wanted, plan_for
    from engine.tools.code.notebook_kernel import HELPER
    from engine.tools.code.python_session import python_prefix

    access = access or KernelAccess()
    settings = services.settings
    agent = replace(settings.agent, sandbox_memory_mb=limits.memory_mb,
                    sandbox_cpu_s=int(CPU_WINDOW_S * (os.cpu_count() or 2)))
    view = _PlanServices(_PlanSettings(agent, getattr(settings, "sandbox", None)))
    context = _PlanContext(view, folder, user_id)
    python = Path(os.path.expanduser(str(settings.agent.python_executable)))
    widgets = widgets_folder(settings) if language is None else None
    readable = [python_prefix(python), HELPER.parent, *([access.folder] if access.folder else []),
                *([access.environment] if access.environment else []), *([widgets] if widgets else []),
                *(getattr(language, "readable", None) or ())]
    plan = plan_for(context, purpose=PURPOSE_SCRIPT, writable=[folder], readable=readable, cwd=folder,
                    network=bool(access.network), network_reason=NETWORK_REASON if access.network else "",
                    gpu=gpu_wanted(agent, None, code), timeout_s=CPU_WINDOW_S, include_project=False)
    if access.environment is not None:
        from engine.sandbox.environments.runtime import runtime_variables
        plan = replace(plan, injected_env={**plan.injected_env, **runtime_variables(access.environment)})
    if widgets is not None:
        plan = replace(plan, injected_env={**plan.injected_env, "CODICEBOOK_WIDGETS": str(widgets)})
    if access.folder is None or getattr(plan, "refusal", ""):
        return plan
    return _with_masks(plan, access.folder)


def widgets_folder(settings: Any) -> Path | None:
    """The folder holding ipywidgets for the kernels, when interface.notebook_widgets is on and it exists."""
    interface = getattr(settings, "interface", None)
    value = str(getattr(interface, "notebook_widgets_path", "") or "").strip()
    if not getattr(interface, "notebook_widgets", False) or not value:
        return None
    folder = Path(os.path.expanduser(value))
    return folder.resolve() if folder.is_absolute() and str(folder.resolve()) != "/" and folder.is_dir() else None


def _with_masks(plan: Any, folder: Path) -> Any:
    """The plan with the hidden and secret-looking entries of the read-only folder masked, after every bind and
    before the namespaces are made (later mounts cover earlier ones); refused without bubblewrap."""
    prefix = list(plan.prefix)
    start = next((at for at, part in enumerate(prefix) if Path(str(part)).name.startswith("bwrap")), -1)   # or its seccomp wrapper
    end = next((at for at in range(start + 1, len(prefix)) if prefix[at] in ("--unshare-net", "--unshare-pid")),
               -1) if start >= 0 else -1
    if not plan.isolated or end < 0:
        return replace(plan, refusal=msg("A read-only folder needs bubblewrap on this computer: remove the folder "
                                         "from this CodiCEBook, or install bubblewrap"))
    found = masks_of(folder)
    if found is None:
        return replace(plan, refusal=msg("The read-only folder holds more than {count} entries: CarlEgid cannot "
                                         "check it for hidden files; choose a smaller folder", count=MAX_SCANNED))
    arguments: list[str] = []
    for path in found:
        if path.is_dir():
            arguments += ["--tmpfs", str(path), "--remount-ro", str(path)]
        else:
            arguments += ["--ro-bind", "/dev/null", str(path)]
    return replace(plan, prefix=prefix[:end] + arguments + prefix[end:])


def masks_of(folder: Path) -> list[Path] | None:
    """The hidden entries and the secret-looking names inside `folder` (a masked folder is not entered); symbolic
    links are left alone (their targets in HOME are hidden by the sandbox already). None: too many entries."""
    found: list[Path] = []
    scanned = 0
    for directory, dirs, files in os.walk(folder, followlinks=False):
        scanned += len(dirs) + len(files)
        if scanned > MAX_SCANNED:
            return None
        for name in list(dirs):
            path = Path(directory, name)
            if not path.is_symlink() and _secret(name):
                found.append(path)
                dirs.remove(name)
        found += [Path(directory, name) for name in files
                  if _secret(name) and not Path(directory, name).is_symlink()]
        if len(found) > MAX_MASKS:
            return None
    return found


def _secret(name: str) -> bool:
    return name.startswith(".") or bool(SECRET_NAME.search(name))


# --------------------------------------------------------------------------- #
# What plan_for reads of a chat's tool context, for a notebook
# --------------------------------------------------------------------------- #

@dataclass
class _PlanSettings:
    agent: Any
    sandbox: Any


@dataclass
class _PlanServices:
    settings: _PlanSettings
    sandbox_environment: Any = None


@dataclass
class _PlanContext:
    """What plan_for reads of a chat's tool context, for a notebook (no chat, no project, no conversation)."""
    services: _PlanServices
    workspace: Path
    user_id: str | None = None
    project_root: Path | None = None
    extra_roots: tuple = ()

    @property
    def code_root(self) -> Path:
        return self.workspace
