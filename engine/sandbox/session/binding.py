"""
How a sandbox plan (engine/sandbox/core/plan.py) uses the chat's session container.

plan_for builds the plan as before (bubblewrap) and attach() gives it a SessionBinding when the run belongs to a
coding session the container can serve:
  - sandbox.session_container on; the task profile, an isolated run (an approved host call keeps the host), no
    container-task environment, not a temporary chat, not a remote (SSH) chat
  - a coding session: the chat has an open project, and the run is tests, a script, a shell command or the persistent
    terminal (app checks, hooks and installs keep their own sandbox)
  - what the run needs is in the container: its writable and readable folders and its starting folder inside the
    project, the chat's folder or the /add-dir folders; no GPU; no limited network (bubblewrap enforces its allowlist)
A run the container cannot serve keeps its bubblewrap plan, and its tool card says why (the binding's reason).

prepare(plan, command, cwd) is awaited by whoever starts the process (run_sandboxed, the persistent terminal, a
background process): the container is made sure to run (started in a worker thread the first time) and the plan's
prefix becomes `<engine> exec ... <container>`. A failure (no runtime, image missing, setup failed...) leaves the plan
on bubblewrap with its reason, and the turn says it once per chat (report.session_note) with the command that would
get the image.

A project whose .carlegid/sandbox.yaml says `setup_network: true` gets its setup commands run with the network only
after the user's OK (PC-3.1, owner 2026-12-10): prepare() asks once per chat and declaration, before the container
starts (the permission dialog, forced: full access does not skip it; nobody to ask = no). A no keeps the chat in
bubblewrap with the reason, and it is not asked again in this chat until the declaration changes.
"""

from __future__ import annotations

import asyncio
import os
import re
import uuid
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from engine.core.i18n import msg
from engine.core.service_views import SettingsView
from engine.sandbox.core.mounts import SECRET_ENV
from engine.sandbox.core.profiles import PROFILE_TASK, PURPOSE_SCRIPT, PURPOSE_SESSION, PURPOSE_SHELL, PURPOSE_TESTS
from engine.sandbox.session import commands
from engine.sandbox.session.manager import MANAGER, NO_RUNTIME, SETUP_FAILED, SETUP_NOT_ALLOWED, SessionContainer, \
    Wanted

SESSION_PURPOSES = frozenset({PURPOSE_TESTS, PURPOSE_SCRIPT, PURPOSE_SHELL, PURPOSE_SESSION})
# Why a run stays in bubblewrap although the session container is on (besides the manager's own reasons)
NEEDS_PATHS, GPU, LIMITED_NETWORK, HOST_PROGRAM, NO_BASH = "needs_paths", "gpu", "limited_network", "host_program", \
    "no_bash"
# The engine's client could not reach the container (removed by hand, the engine restarted...): the command never ran
SETUP_PERMISSION_TOOL = "session_setup"    # the name the permission dialog shows (not a model tool)
_SETUP_ANSWERS: dict[tuple[str, str, str], bool] = {}     # (chat, declaration, project) -> the user's answer
GONE = re.compile(r"^\s*Error[^\n]*(no such container|not running|state improper|no container with)", re.IGNORECASE)


def enabled(settings: Any) -> bool:
    return bool(getattr(getattr(settings, "sandbox", None), "session_container", False))


@dataclass
class SessionBinding:
    wanted: Wanted | None
    cwd: Path
    chat: str = ""
    mark: str = ""                          # CARLEGID_EXEC of the plan's own process (a persistent shell)
    reason: str = ""                        # "" = in the container (once prepared)
    detail: str = ""
    container: SessionContainer | None = None
    fallback: tuple = field(default=(), repr=False)
    context: Any = field(default=None, repr=False, compare=False)   # the tool's context: who is asked for the setup

    @property
    def active(self) -> bool:
        return self.container is not None and not self.reason

    @property
    def image(self) -> str:
        return self.wanted.declaration.image if self.wanted is not None else ""

    def describe(self) -> dict[str, Any]:
        """What the tool card and the run log say about the session container for this run."""
        if self.active:
            spec = self.container.spec
            return {"kind": "container", "session": True, "runtime": Path(spec.engine).name, "image": spec.image,
                    "container": spec.name}
        described: dict[str, Any] = {"session_reason": self.reason}
        if self.detail:
            described["session_detail"] = self.detail[:300]
        if self.image:
            described["session_image"] = self.image
        return described


def _inside(path: Path, roots: list[Path]) -> bool:
    real = Path(os.path.realpath(path))
    return any(real == root or real.is_relative_to(root) for root in roots)


def attach(plan: Any, context: Any, cwd: Path) -> None:
    """Gives the plan its session binding (or leaves it without one: not a session run). Never starts anything."""
    from engine.core import temporary_scope

    if plan.profile != PROFILE_TASK or plan.refusal or plan.environment_name or plan.purpose not in SESSION_PURPOSES:
        return
    project = getattr(context, "project_root", None)
    if project is None or temporary_scope.active() or getattr(context, "remote", None) is not None:
        return
    services: SettingsView = context.services
    agent, sandbox = services.settings.agent, getattr(services.settings, "sandbox", None)
    project = Path(os.path.realpath(project))
    workspace = Path(os.path.realpath(context.workspace))
    extra = tuple(Path(os.path.realpath(path)) for path in (getattr(context, "extra_roots", None) or ()))
    roots = [project, workspace, *extra]
    binding = SessionBinding(None, Path(os.path.realpath(cwd)), str(context.conversation_id), context=context)
    plan.session = binding
    if plan.gpu:
        binding.reason = GPU
    elif plan.limited_hosts:
        binding.reason = LIMITED_NETWORK
    elif not all(_inside(Path(path), roots) for path in [*plan.writable, *plan.readable, binding.cwd]):
        binding.reason = NEEDS_PATHS
    if binding.reason:
        return
    from engine.sandbox.core.container import engine_for, image_of
    from engine.sandbox.session.declared import declaration

    engine = engine_for(agent)
    if not engine:
        binding.reason, binding.detail = NO_RUNTIME, "neither podman nor docker is installed"
        return
    if not MANAGER.instance:                    # switched on while the engine runs: its identity is set now
        MANAGER.configure(services.settings.paths.data_dir)

    def toolchains() -> list[Path]:
        from engine.sandbox.core.mounts import home_toolchains
        return home_toolchains(getattr(agent, "python_executable", None),
                               list(getattr(agent, "sandbox_toolchains", None) or []))

    declared = declaration(project, image_of(agent), toolchains, Path(engine).name)
    binding.wanted = Wanted(str(context.conversation_id), project, workspace, extra, declared, bool(plan.network),
                            engine, limits=plan.limits,
                            setup_timeout_s=float(getattr(sandbox, "container_setup_timeout_s", 600) or 600))
    binding.mark = uuid.uuid4().hex[:16]


# --------------------------------------------------------------------------- #
# Switching a plan to its container
# --------------------------------------------------------------------------- #

def _switch(plan: Any, binding: SessionBinding, container: SessionContainer, cwd: Path) -> None:
    if not binding.fallback:
        binding.fallback = (plan.prefix, plan.mechanisms, plan.unit, plan.isolated, plan.shell_program)
    spec = container.spec
    binding.container, binding.reason, binding.detail = container, "", ""
    plan.prefix = commands.exec_prefix(spec.engine, spec.name, cwd, binding.mark)
    plan.mechanisms = [f"session-container:{Path(spec.engine).name}"]
    plan.unit, plan.isolated, plan.shell_program = None, True, container.shell
    plan.container_engine, plan.container_image, plan.container_run = spec.engine, spec.image, ""


def restore(plan: Any, reason: str = "", detail: str = "") -> None:
    """Back to the plan's own sandbox (bubblewrap), with the reason."""
    binding = plan.session
    if binding is None:
        return
    if binding.fallback:
        plan.prefix, plan.mechanisms, plan.unit, plan.isolated, plan.shell_program = binding.fallback
        plan.container_engine = plan.container_image = ""
    binding.container, binding.reason, binding.detail = None, reason or binding.reason, detail or binding.detail


async def prepare(plan: Any, command: list[str] | str | None = None, cwd: Path | None = None, *,
                  needs_bash: bool = False) -> list[str] | str | None:
    """
    Switches the plan to the chat's session container when it can (starting it the first time) and returns the
    command as the container runs it (a Python of this computer becomes the image's python3). Otherwise the plan
    stays as it is, with the reason on its binding, and the command is returned unchanged.
    """
    binding = getattr(plan, "session", None)
    if binding is None or binding.wanted is None:          # not a session run, or a reason known at plan time
        return command
    start = Path(os.path.realpath(cwd)) if cwd is not None else binding.cwd
    wanted = binding.wanted
    if MANAGER.setup_pending(wanted):
        if not await setup_allowed(binding.context, wanted):
            restore(plan, SETUP_FAILED, SETUP_NOT_ALLOWED)
            return command
        wanted = replace(wanted, setup_online=True)
    outcome = await asyncio.to_thread(MANAGER.ensure, wanted)
    if outcome.container is None:
        restore(plan, outcome.reason, outcome.detail)
        return command
    spec = outcome.container.spec
    if not spec.covers(start):
        restore(plan, NEEDS_PATHS, str(start))
        return command
    translated = commands.translated_program(command, spec) if isinstance(command, list) else command
    if isinstance(command, list) and translated is None:          # a program of this computer the image lacks
        restore(plan, HOST_PROGRAM, str(command[0]))
        return command
    if needs_bash and outcome.container.shell != "/bin/bash":
        restore(plan, NO_BASH, spec.image)
        return command
    _switch(plan, binding, outcome.container, start)
    return translated


async def setup_allowed(context: Any, wanted: Wanted) -> bool:
    """The user's OK for the networked setup of this chat's container (asked once per chat and declaration)."""
    declaration = wanted.declaration
    key = (wanted.chat, declaration.digest(), str(wanted.project))
    if key in _SETUP_ANSWERS:
        return _SETUP_ANSWERS[key]
    permissions = getattr(getattr(context, "services", None), "permissions", None)
    if (permissions is None or not hasattr(permissions, "request") or getattr(context, "restricted", False)
            or not getattr(context, "interactive", False)):
        return False
    commands_text = "\n".join(f"  {line[:300]}" for line in declaration.setup)
    summary = msg("Run the setup commands of {project} with the Internet, once, in a short container of {image}? "
                  "The project's .carlegid/sandbox.yaml asks for it (setup_network: true); they can write only the "
                  "project and its cache. Commands:\n{commands}", project=wanted.project.name,
                  image=declaration.image, commands=commands_text)
    report: dict = {}
    allowed = bool(await permissions.request(
        wanted.chat, SETUP_PERMISSION_TOOL, {"project": str(wanted.project), "image": declaration.image,
                                             "setup": list(declaration.setup)},
        summary, context.emit, force_ask=True, report=report))
    if report.get("answered", True):                # expired or stopped: asked again next time
        _SETUP_ANSWERS[key] = allowed
    return allowed


def run_argv(plan: Any, argv: list[str], mark: str, extra_env: dict[str, str] | None) -> list[str]:
    """The exec of one run: its own mark and the caller's variables (never PATH: the image has its own)."""
    marked = commands.with_mark(argv, mark)
    at = next((index + 1 for index, part in enumerate(marked) if part.startswith(f"{commands.EXEC_MARK}=")),
              len(marked))                      # right after the mark: before the container's name
    extra = [item for key, value in (extra_env or {}).items() if key != "PATH" and not SECRET_ENV.search(key)
             for item in ("-e", f"{key}={value}")]
    return [*marked[:at], *extra, *marked[at:]]


def container_gone(code: int, output: str) -> bool:
    return code != 0 and bool(GONE.search((output or "")[:400]))


async def stop_run(plan: Any, mark: str) -> None:
    """A run stopped or timed out: its processes in the container are killed (the client's death does not do it)."""
    binding = getattr(plan, "session", None)
    if binding is not None and binding.active:
        await asyncio.shield(asyncio.to_thread(MANAGER.kill_marked, binding.container, mark))


def release_marked(plan: Any) -> int:
    """SandboxPlan.release_container of a session plan: its own processes (a closed persistent shell) killed."""
    binding = getattr(plan, "session", None)
    if binding is None or not binding.active:
        return 0
    return int(MANAGER.kill_marked(binding.container, binding.mark))


__all__ = ["SESSION_PURPOSES", "SessionBinding", "attach", "container_gone", "enabled", "prepare", "release_marked",
           "restore", "run_argv", "setup_allowed", "stop_run"]
