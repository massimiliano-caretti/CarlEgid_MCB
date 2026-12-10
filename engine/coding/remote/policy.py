"""
The sandbox of ONE remote command (run_shell, run_tests, shell_session run / start), decided like a local run's
(engine/sandbox/core/plan.py plan_for) on what the remote host has (isolation.py):

  isolation  the host's probe (once per host) and the local decision on it; the chat's settings (agent.sandbox,
             sandbox_backend, sandbox_container, sandbox_container_engine, sandbox_container_image) are the local ones
  network    off in the task profile unless the call asked for it and the user approved it (the permission step's
             approval, permission_manager.take_approval, as call_sandbox does); on in the workspace / off profiles
             and for an approved host call; ALWAYS off while the user's WEB button is red
  host       an approved call that needs the host (git remote, system packages, process control, sudo: the impact the
             user approved) runs without the sandbox, like a local host plan
The plan's card() is the tool card's badge (the same "sandbox" attachment as a local run, with the remote host).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from engine.coding.remote import isolation
from engine.core.service_views import PermissionsSandbox, SettingsView
from engine.sandbox.core.profiles import PROFILE_TASK, normalize_profile


@dataclass
class RunPlan:
    choice: isolation.Choice
    network: bool
    task_profile: bool
    host: str
    name: str                                  # the container's name (a container run)

    @property
    def refusal(self) -> str:
        return self.choice.reason if self.choice.kind == isolation.REFUSED else ""

    def prefix(self) -> str:
        return isolation.prefix(self.choice, self.network, self.name, self.task_profile)

    def card(self) -> dict[str, Any]:
        return isolation.card(self.choice, self.network, self.host)

    def container(self) -> tuple[str, str] | None:
        return (self.choice.runtime, self.name) if self.choice.kind == isolation.CONTAINER else None

    def note(self) -> str:
        """The result's line for the model (only when the run was not isolated, or refused)."""
        if self.choice.kind in (isolation.NONE, isolation.OFF):
            return (f"[remote sandbox: none on {self.host} (no bubblewrap, firejail or container with the image): the "
                    "command ran without isolation" + (", secret variables removed" if self.task_profile else "") + "]")
        if self.choice.kind == isolation.HOST:
            return "[remote sandbox: not isolated, as approved for this command (it needs the host)]"
        return ""


def _approved(context: Any, tool_name: str, arguments: dict) -> tuple[bool, bool]:
    """(network approved, host approved) for this call from the permission step (once; nothing = contained)."""
    services: PermissionsSandbox = context.services
    permissions = getattr(services, "permissions", None)
    take = getattr(permissions, "take_approval", None)
    approval = take(context.conversation_id, tool_name, arguments) if callable(take) else None
    if approval is None:
        return False, False
    impact = getattr(approval, "impact", None)
    if impact is None:                         # approved as written: what the call asked for
        asked = arguments.get("network") in (True, "true", "yes", 1) or bool(arguments.get("network_reason"))
        return asked, False
    needs_host = getattr(impact, "needs_host", None)
    return bool(getattr(impact, "network", False)), bool(callable(needs_host) and needs_host())


async def plan_for(workspace: Any, context: Any, tool_name: str, arguments: dict) -> RunPlan:
    """The sandbox of one remote command (RemoteTransportError when the host cannot be probed)."""
    from engine.core.platform import net_block

    services: SettingsView = context.services
    agent = services.settings.agent
    profile = normalize_profile(getattr(agent, "sandbox", PROFILE_TASK))
    tools = await isolation.host_tools(workspace.transport, workspace.address, agent)
    network_ok, needs_host = _approved(context, tool_name, arguments)
    blocked = net_block.blocked_for(getattr(context, "user_id", None))
    choice = isolation.for_run(isolation.choose(agent, tools), tools, blocked, needs_host)
    network = not blocked and (profile != PROFILE_TASK or needs_host or network_ok)
    return RunPlan(choice, network, profile == PROFILE_TASK and not needs_host, workspace.address.target,
                   f"carlegid-run-{uuid.uuid4().hex[:12]}")


def with_card(result: Any, plan: RunPlan) -> Any:
    """The tool result with its sandbox badge (the local run cards' attachment)."""
    from engine.sandbox.core.run_cards import attach_card

    return attach_card(result, [plan.card()])
