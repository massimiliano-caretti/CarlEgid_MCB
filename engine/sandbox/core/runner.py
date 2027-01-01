"""Running a command in the sandbox: the run record, the call, the completion of home deletions."""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

if TYPE_CHECKING:
    from engine.tools.framework.base import ToolContext

from engine.sandbox.core.dependency_watch import dependency_changes, dependency_snapshot
from engine.sandbox.core.profiles import logger
from engine.sandbox.core.exits import _unit_result, classify_exit, exit_text, release_unit
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.sandbox.core.plan import SandboxPlan


RUN_LOG_NAME = ".sandbox_runs.jsonl"
# A name or host that could not be reached (Python / pip / curl / git; Italian glibc text included)
NO_NETWORK = re.compile(r"NameResolutionError|Failed to resolve|Temporary failure in name resolution|"
                        r"Errore temporaneo nella risoluzione|Could not resolve host|Name or service not known|"
                        r"getaddrinfo failed|Network is unreachable", re.I)
NETWORK_OFF_NOTE = ("no network in this run (the sandbox default, whatever the WEB button says): the failure to reach "
                    "a host comes from that, not from the Internet being down. To download, repeat the call with "
                    "network=true and network_reason (the user is asked); Python packages: install_package")


# ---------------------------------------------------------------------------
# Running
# ---------------------------------------------------------------------------

@dataclass
class SandboxRun:
    code: int
    output: str
    plan: SandboxPlan
    exit_reason: str = ""
    dependency_changes: list[str] = field(default_factory=list)
    seconds: float = 0.0
    deletion_note: str = ""                 # what the deletion snapshot put back (security/deletion_runtime.py)
    tmp_note: str = ""                      # what the chat's /tmp cap removed (chat_tmp.py)
    session_text: str | None = field(default=None, repr=False)     # the session container's note, made once

    def note(self) -> str:
        """Short line for the model (only when something is worth saying)."""
        parts = []
        if self.exit_reason:
            parts.append(exit_text(self.exit_reason, self.plan))
        if self.dependency_changes:
            parts.append("dependency changes: " + "; ".join(self.dependency_changes[:12]))
        # A script that downloads a model's weights ran with the network off (the default) and failed on 'Temporary
        # failure in name resolution'; the Internet was open, the model concluded twice that the Internet was blocked
        # and rewrote the program instead of asking for the network
        if self.code != 0 and not self.plan.network and not self.plan.limited_hosts and NO_NETWORK.search(
                self.output or ""):
            from engine.sandbox.core.plan import NET_BLOCKED_NOTE, NET_BLOCKED_REASON
            # the WEB button is red: say so (network=true cannot open it), not the sandbox's own default
            parts.append(NET_BLOCKED_NOTE if self.plan.network_reason == NET_BLOCKED_REASON else NETWORK_OFF_NOTE)
        if self.session_text is None:               # once per chat: why the session container was not used
            self.session_text = ""
            if getattr(self.plan, "session", None) is not None:
                from engine.sandbox.session.report import session_note
                self.session_text = session_note(self.plan)
        notes = "\n".join(text for text in (self.session_text, self.deletion_note, self.tmp_note) if text)
        if not parts:
            return notes
        network = f"network {self.plan.network_label}"
        text = f"[sandbox {self.plan.profile}, {network}: " + " | ".join(parts) + "]"
        return f"{text}\n{notes}" if notes else text


def record_run(workspace: Path | None, entry: dict[str, Any]) -> None:
    """Appends one run to <working folder>/logs/sandbox_runs.jsonl (never raises)."""
    logger.info("Sandbox run: %s", json.dumps(entry, ensure_ascii=False, default=str)[:2000])
    if workspace is None:
        return
    try:
        log = Path(workspace) / "logs" / RUN_LOG_NAME          # hidden name: never listed as a produced file
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
    except OSError as exc:
        logger.debug("Sandbox run log not written: %s", exc)


async def run_sandboxed(plan: SandboxPlan, command: list[str] | str, cwd: Path, timeout_s: float, *,
                        extra_env: dict[str, str] | None = None, workspace: Path | None = None,
                        dependency_root: Path | None = None, label: str = "",
                        on_output: Callable[[bytes], None] | None = None, warm: bool = False,
                        adopt: Callable[[Any, Any], bool] | None = None, idle_s: float = 0.0) -> SandboxRun:
    """
    Runs a command (argv, or a bash line when `command` is a string) under the plan; classifies the exit,
    detects the dependency changes of `dependency_root` and logs the run. on_output sees the output as it comes.
    warm (agent.warm_test_runner): a `python -m pytest` run may be answered by the warm runner (warm_tests.py) under
    the same plan; whatever it cannot answer exactly as a cold run would runs cold.
    adopt (run_process): may take the process over at the time limit, only on the plan's own prefix (never a container
    or the session container); once it did (its `adopted` is true) the run's scope is left to it, not released here.
    idle_s (idle.py, run_process): stopped once it has done nothing for so long; on the plan's own prefix only.
    """
    if plan.refusal:
        # The chosen container backend is not ready: nothing runs, the model gets what to tell the user
        record_run(workspace, {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "label": label[:200], **plan.describe(),
                               "exit_code": 126, "exit_reason": "refused: container backend not ready"})
        return SandboxRun(126, plan.refusal, plan, "", [], 0.0)
    before = await asyncio.to_thread(dependency_snapshot, dependency_root) if dependency_root else {}
    net = None
    if plan.net_context is not None and not plan.net_done:
        # A run without its own snapshot (tests, verification commands, hooks...): best-effort deletion snapshot
        from engine.security.guards.deletion_runtime import internal_refusal, open_internal
        plan.net_done = True
        refusal = await asyncio.to_thread(internal_refusal, plan.net_context, command, Path(cwd))
        if refusal:
            record_run(workspace, {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "label": label[:200], **plan.describe(),
                                   "exit_code": 126, "exit_reason": "refused by the deletion guard"})
            return SandboxRun(126, refusal, plan, "", [], 0.0)
        net = await asyncio.to_thread(open_internal, plan.net_context, plan)
        if net is not None:
            from engine.security.guards.deletion_runtime import runs_git
            net.git_command = runs_git(command)
    started = time.monotonic()
    # Stopped (the user cancelled the turn) or failed to start: the deletion snapshot is still settled (net_guard), so
    # what the command deleted without consent is put back and the snapshot does not stay registered for ever
    from engine.security.guards.deletion_runtime import net_guard
    served_warm = False
    async with net_guard(net):
        done = None
        if getattr(plan, "session", None) is not None:  # the chat's session container (sandbox.session_container)
            from engine.sandbox.session.runs import run_in_session
            done = await run_in_session(plan, command, cwd, timeout_s, extra_env, on_output)
        elif warm and on_output is None and not isinstance(command, str):
            from engine.sandbox.core import warm_tests
            answer = await warm_tests.run(plan, command, Path(cwd), timeout_s, extra_env)
            if answer is not None:
                done, served_warm = (answer[0], answer[1], ""), True
        code, output, run_id = done or await _run_plain(plan, command, cwd, timeout_s, extra_env, on_output,
                                                        workspace, adopt, idle_s)
    detached = bool(adopt is not None and getattr(adopt, "adopted", False))
    from engine.sandbox.core.run_cards import note_run
    note_run(plan)                                      # the tool card says which sandbox ran it
    seconds = time.monotonic() - started
    # a warm run's plan unit holds the warm server (or never ran anything): it is released when the server goes
    unit = plan.unit if not served_warm and not detached else None      # a detached process still runs in it
    unit_result = await asyncio.to_thread(_unit_result, unit) if unit and code not in (0, 1) else ""
    if unit:
        await asyncio.to_thread(release_unit, unit)                   # the plan may run another command after this one
    reason = "" if detached else classify_exit(code, output, plan, unit_result)
    after = await asyncio.to_thread(dependency_snapshot, dependency_root) if dependency_root else {}
    changes = dependency_changes(before, after)
    if changes and warm:
        from engine.sandbox.core import warm_tests
        warm_tests.POOL.discard_folder(Path(cwd))                     # new dependencies: its warm server starts again
    deletion_note = await net.settle() if net is not None else ""
    run = SandboxRun(code, output, plan, reason, changes, seconds, deletion_note)
    if getattr(plan, "tmp_dir", ""):                    # the chat's /tmp under its cap (checked every CHECK_EVERY_S)
        from engine.sandbox.core import chat_tmp
        if chat_tmp.due(Path(plan.tmp_dir)):
            run.tmp_note = await asyncio.to_thread(chat_tmp.prune, Path(plan.tmp_dir))
    record_run(workspace, {
        "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "label": label[:200], **plan.describe(), "exit_code": code,
        "exit_reason": "background" if detached else reason or "exit", "seconds": round(seconds, 2),
        "dependency_changes": changes,
        **({"container_run": run_id} if run_id else {}), **({"warm": True} if served_warm else {}),
    })
    return run


async def _run_plain(plan: SandboxPlan, command: list[str] | str, cwd: Path, timeout_s: float,
                     extra_env: dict[str, str] | None,
                     on_output: Callable[[bytes], None] | None,
                     workspace: Path | None = None,
                     adopt: Callable[[Any, Any], bool] | None = None, idle_s: float = 0.0) -> tuple[int, str, str]:
    """
    The command under the plan's own prefix (bubblewrap, a container of its own, limits): code, output, run id.
    A Flatpak or AppImage program runs the way bubblewrap allows (packaged.py: Flatpak's own sandbox with the plan's
    rules, an AppImage unpacked in the run's /tmp).
    """
    from engine.sandbox.core.process import run_process

    if isinstance(command, str):
        wrapped = plan.wrap_shell(command)
        shell = isinstance(wrapped, str)
    else:
        from engine.sandbox.core.packaged import adapt

        adapted = await asyncio.to_thread(adapt, plan, command, workspace, Path(cwd))
        if adapted is not None:
            wrapped, packaged_env = adapted
            extra_env = {**(extra_env or {}), **packaged_env} if packaged_env else extra_env
        else:
            wrapped = plan.wrap(command)
        shell = False
    run_id = ""
    if plan.container_engine and not shell:
        # Container backend: this run's own carlegid.run label (removed by it after a timeout or a Stop) and the
        # caller's variables passed into the container (the engine's client never forwards its environment)
        from engine.sandbox.core.container import new_run_id, with_run

        run_id = new_run_id()
        wrapped = with_run(wrapped, plan.container_engine, run_id, extra_env)
    try:
        live = {"on_output": on_output} if on_output is not None else {}
        if adopt is not None and not plan.container_engine:     # a container's run is removed at its limit
            live["adopt"] = adopt
        if idle_s > 0 and not plan.container_engine:            # a container's work is not in this process
            live["idle_s"] = idle_s
        code, output = await run_process(wrapped, cwd, timeout_s, shell=shell, extra_env=extra_env,
                                         base_env=plan.environment(), **live)
    except BaseException:
        if run_id:                                  # Stop / failure: the container never outlives its run
            from engine.sandbox.core.container import remove_containers
            await asyncio.shield(asyncio.to_thread(remove_containers, plan.container_engine, run_id))
        raise
    if run_id and code == -1 and output.startswith("Timed out"):
        # Killing the engine's client does not stop the container: remove it by its label
        from engine.sandbox.core.container import remove_containers
        removed = await asyncio.to_thread(remove_containers, plan.container_engine, run_id)
        logger.info("Container sandbox: run %s timed out, %d container(s) removed", run_id, removed)
    return code, output, run_id


# ---------------------------------------------------------------------------
# Approved impacts (permissions/impact.py) -> binds and isolation of one call
# ---------------------------------------------------------------------------

@dataclass
class CallSandbox:
    """How an impact-aware call (run_shell, run_python) runs: extra binds, network, isolation."""
    writable: list[Path] = field(default_factory=list)
    readable: list[Path] = field(default_factory=list)
    network: bool | None = None             # None = the policy of the purpose / project
    isolate: bool = True
    network_reason: str = ""
    host_reasons: list[str] = field(default_factory=list)   # why it needs the host (git_remote, package_install, ...)
    home_entries: list[Path] = field(default_factory=list)  # approved deletes directly in HOME (complete_home_deletes)


def complete_home_deletes(opened: CallSandbox, output: str, plan: SandboxPlan | None = None) -> str:
    """
    Completes the approved deletes of entries directly in HOME (only the entry is bound, not HOME).
    Inside the sandbox such an entry is a mount point (or absent, for a symbolic link): `rm` / os.remove fail on it
    ("Device or resource busy" / "No such file"), and every such error names the path. An entry the command's output
    names (its full path, or its name in quotes) and that still exists is removed here, on the host; an entry the
    command never mentioned is left alone (the command did not try to delete it). Commands run without isolation
    (no bubblewrap, host plans) deleted it themselves. Returns a note for the model ("" = nothing done).
    """
    if not opened.home_entries or (plan is not None and not plan.isolated):
        return ""
    # Deletion guard: only what the user EXPLICITLY confirmed deleting (the destructive confirmation, not the normal
    # impact dialog: the source of a failed move is never deleted here), and into the trash, not for good
    approved = getattr(plan, "net_approved", None) if plan is not None else None
    context = getattr(plan, "net_context", None) if plan is not None else None
    guarded = context is not None or approved is not None
    done, failed, unconfirmed = [], [], []
    for path in opened.home_entries:
        if not os.path.lexists(path):
            continue
        quoted = (f"'{path.name}'", f"‘{path.name}’", f'"{path.name}"', f"`{path.name}'")
        if str(path) not in output and not any(text in output for text in quoted):
            continue
        if guarded and (approved is None or not approved.covers(Path(os.path.abspath(path)))):
            unconfirmed.append(str(path))
            continue
        try:
            if context is not None:
                from engine.storage.trash import Trash
                kept = Trash.for_services(context.services).keep(path, reason="approved delete in HOME",
                                                                  conversation_id=context.conversation_id,
                                                                  source=plan.purpose)
                if kept is None:
                    raise OSError("it could not be kept in the trash")
            elif path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
            else:
                path.unlink()
            done.append(str(path))
        except OSError as exc:
            failed.append(f"{path} ({exc})")
    notes = []
    if done:
        notes.append("[approved delete completed by CarlEgid on the host: " + ", ".join(done) + ". The sandbox binds an "
                     "entry of HOME alone, so the command's own delete of it fails ('busy' / 'no such file'): the error "
                     "above is expected, the entry is gone now]")
    if failed:
        notes.append("[approved delete NOT completed: " + ", ".join(failed) + "]")
    if unconfirmed:
        notes.append("[delete NOT completed, the user did not explicitly confirm deleting it: " + ", ".join(unconfirmed) + "]")
    return "\n".join(notes)


def _under_any(path: Path, roots: list[Path]) -> bool:
    return any(path == root or path.is_relative_to(root) for root in roots)


def call_sandbox(context: "ToolContext", tool_name: str, arguments: dict, impact: Any = None) -> CallSandbox:
    """
    What the sandbox opens for this call: exactly what the user approved (permission_manager.take_approval).
    A call that did not go through the permission step (no approval) gets the default: contained, no extra paths.
    """
    from engine.security.permissions.impact import zone_for

    permissions = getattr(context.services, "permissions", None)
    approval = permissions.take_approval(context.conversation_id, tool_name, arguments) \
        if permissions is not None and hasattr(permissions, "take_approval") else None
    result = CallSandbox()
    if approval is None:
        return result                       # never went through a permission step: contained
    # The impact the user approved; the caller's, or the call as written, when the approval had no impact step
    impact = approval.impact or impact
    if impact is None:                      # approved without the impact step (direct callers): the call as written
        from engine.security.permissions.impact import impact_for_call
        try:
            impact = impact_for_call(tool_name, arguments, context)
        except Exception:
            impact = None
        if impact is None:
            return result
    zone = zone_for(context)
    outside = impact.outside(zone)
    # Existing paths of the shared temp folders named explicitly by the call are the real ones (the chat's own /tmp
    # of the sandbox, chat_tmp.py, is for everything else)
    shared_tmp = [Path("/tmp"), Path("/var/tmp")]
    named_tmp = lambda paths: [p for p in paths if any(p != t and p.is_relative_to(t) for t in shared_tmp)  # noqa: E731
                               and not _under_any(p, zone.writable_roots)]
    outside["writes"] = [*outside["writes"], *named_tmp(impact.writes)]
    outside["deletes"] = [*outside["deletes"], *named_tmp(impact.deletes)]
    outside["reads"] = [*outside["reads"], *[p for p in named_tmp(impact.reads) if p.exists()]]
    home = Path(os.path.realpath(Path.home()))
    for path in outside["writes"]:
        # Narrowest bind: an existing folder or FILE itself; a file still to create needs its folder, never HOME
        # itself (the file is created first and bound alone)
        target = path if path.exists() else path.parent
        if not path.exists() and Path(os.path.realpath(target)) == home:
            try:
                path.touch(exist_ok=True)
                target = path
            except OSError as exc:
                logger.warning("Sandbox: cannot create %s to bind it alone (HOME stays hidden): %s", path, exc)
                continue
        if target.exists() and target != Path(target.anchor) and target not in shared_tmp and target not in result.writable:
            result.writable.append(target)
    for path in outside["deletes"]:                 # a deleted path is never a mount point itself: its folder is bound
        folder = path.parent
        real, real_folder = Path(os.path.realpath(path)), Path(os.path.realpath(folder))
        if real == home or home.is_relative_to(real) or (real_folder != home and home.is_relative_to(real_folder)):
            # HOME itself, a folder holding it (`rm -rf ~`, `rm ~/..`, a link to either) or an entry beside HOME (its
            # folder holds HOME): binding that folder would open all of HOME, so the delete stays contained (D8, the
            # T14 fuzz)
            continue
        if real_folder == home:
            # An entry directly in HOME: only that entry is bound (as writes), never the whole HOME.
            # The kernel refuses to unlink a mount point, so the approved delete is completed on the host after the
            # command (complete_home_deletes); a symbolic link is not bound at all (a bind would expose its target)
            if os.path.lexists(path) and path not in result.home_entries:
                result.home_entries.append(path)
                if path.exists() and not path.is_symlink() and path not in result.writable:
                    result.writable.append(path)
            continue
        if folder.exists() and folder != Path(folder.anchor) and folder not in shared_tmp and folder not in result.writable:
            result.writable.append(folder)
    for path in outside["reads"]:
        target = path if path.exists() else path.parent
        if Path(os.path.realpath(target)) == home:
            continue                                # a missing ~/x.txt: never all of HOME (~/.ssh...) read-only
        if target.exists() and target != Path(target.anchor) and target not in result.readable:
            result.readable.append(target)
    if impact.network:
        result.network = True
        result.network_reason = impact.network_reason or ("hosts: " + ", ".join(impact.hosts[:5]) if impact.hosts else "approved")
    if impact.needs_host():
        result.isolate = False              # approved git remote / system package / process control / sudo
        result.host_reasons = [reason for reason, needed in (("git_remote", impact.git_remote),
                                                             ("package_install", impact.system_install),
                                                             ("process_control", impact.processes), ("sudo", impact.sudo))
                               if needed]
    return result
