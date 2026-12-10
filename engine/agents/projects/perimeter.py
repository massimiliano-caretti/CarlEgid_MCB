"""
The perimeter of a project's worker (PC-8 A5): what it may use is the INTERSECTION of the user's limits, the
project's ceiling and its task's own list, never more than any of them, and a refusal names the rule that made it.

  tools          rules(...) = the layers that limit the tools, each a Rule (label, globs): the chat's allowed
                 tools (a /skill or file command: ToolContext.allowed_tools), the project's ceiling
                 (permissions.tools) and the task's tools; a tool is allowed only when every layer allows it. An
                 empty intersection means NO tools (an empty tuple), never "all of them". The worker's context gets
                 the layers (tool_rules, enforced at every call by the agent loop's tool hooks, which name the
                 refusing layer) and the narrowest list (allowed_tools, which narrows the tools offered)
  network        permissions.network: "off" adds a layer refusing the web tools (WEB_TOOLS); "inherit" (default)
                 leaves the user's own rules. Shell commands follow the sandbox's network rule, as for any turn
  writes         the user's plan mode or the project's read-only mode = no writes (plan mode); a task whose role only
                 reads (plan.READ_ONLY_ROLES) keeps no change: what it wrote in its worktree is dropped and named
  remote model   permissions.remote_model: "off" = nothing of the project is sent to a remote model: a task whose
                 model is remote is blocked before it starts (BLOCKER prefix, never replanned), and the worker's
                 context carries the rule so the remote gate refuses any later remote request (a cloud step) too
"""

from __future__ import annotations

import fnmatch
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from engine.agents.projects.model import READ_ONLY, Project, Task

if TYPE_CHECKING:
    from engine.core.service_views import ModelAccess

INHERIT, OFF = "inherit", "off"
BLOCKER = "perimeter: "
WEB_TOOLS = ("web_search", "deep_research", "fetch_webpage", "view_webpage", "download_file", "look_at_image_url",
             "browser_*", "http_request")


@dataclass(frozen=True)
class Rule:
    label: str                              # which rule, in words ("the project's ceiling (permissions.tools)")
    globs: tuple[str, ...]                  # tool globs; () = no tool
    deny: bool = False                      # True: the globs are refused instead of allowed

    def refuses(self, name: str) -> bool:
        hit = any(fnmatch.fnmatchcase(name, glob) for glob in self.globs)
        return hit if self.deny else not hit

    def refusal(self, name: str) -> str:
        """The refusal of `name` by this rule (the agent loop's tool hooks call it: no import of this module)."""
        shown = ", ".join(self.globs) if self.globs else "no tool"
        return (f"tool '{name}' is refused by {self.label} ({'refused' if self.deny else 'allowed'}: {shown}). "
                "Use an allowed tool, or say in your result what else the task would need.")


def rules(user: Any, project: Project, task: Task) -> list[Rule]:
    """The layers limiting a worker's tools (see the module docstring); [] = no limit."""
    found: list[Rule] = []
    if user is not None:
        found.append(Rule("your chat's allowed tools", tuple(str(name) for name in user)))
    if project.permissions.tools:
        found.append(Rule("the project's ceiling (permissions.tools)", tuple(project.permissions.tools)))
    if task.tools:
        found.append(Rule(f"the tools of task {task.id}", tuple(task.tools)))
    if project.permissions.network == OFF:
        found.append(Rule("the project's network rule (permissions.network: off)", WEB_TOOLS, deny=True))
    return found


def refusal(name: str, layers: list[Rule] | None) -> str:
    """Why `name` is refused ("" = allowed), naming the first layer that refuses it."""
    for rule in layers or []:
        if rule.refuses(name):
            return rule.refusal(name)
    return ""


def listing(layers: list[Rule]) -> tuple[str, ...] | None:
    """The tools offered (ToolContext.allowed_tools): None = no allow layer; else the entries of the most specific
    allow layer (the task's, else the project's, else the user's) that every other layer lets through (() = no
    tool). The calls are checked against every layer anyway."""
    allows = [rule for rule in layers if not rule.deny]
    if not allows:
        return None
    narrowest = allows[-1]

    def overlaps(glob: str, rule: Rule) -> bool:
        return any(fnmatch.fnmatchcase(glob, other) or fnmatch.fnmatchcase(other, glob) for other in rule.globs)

    return tuple(glob for glob in narrowest.globs
                 if all(rule is narrowest or overlaps(glob, rule) for rule in allows)
                 and not any(rule.deny and rule.refuses(glob) for rule in layers))


def none_because(layers: list[Rule]) -> str:
    """Why a worker has no tool at all, or "" when it has some."""
    if listing(layers) != ():
        return ""
    allows = [rule.label for rule in layers if not rule.deny]
    return ("no tool is in " + " and ".join(allows) + " at once") if len(allows) > 1 else \
        f"{allows[0]} lists no tool" if allows else ""


def brief_lines(project: Project, task: Task) -> list[str]:
    """What the brief says of the perimeter besides the tools it lists: no tool at all, no web tools."""
    lines = []
    none = none_because(rules(None, project, task))
    if none:
        lines.append(f"Tools allowed: none ({none})")
    if project.permissions.network == OFF:
        lines.append("No web tools: the project's network rule (permissions.network: off)")
    if project.permissions.remote_model == OFF:
        lines.append("Nothing of this project leaves this computer (permissions.remote_model: off)")
    return lines


def dropped_writes(task: Task, paths: list[str]) -> str:
    """The note of the changes a task whose role only reads made in its worktree (dropped), "" when none."""
    from engine.agents.projects.plan import READ_ONLY_ROLES

    if task.role not in READ_ONLY_ROLES or not paths:
        return ""
    return (f"{BLOCKER}changes dropped, the role {task.role} only reads: " + ", ".join(sorted(paths)[:12])
            + (", ..." if len(paths) > 12 else ""))


def plan_mode(user_plan_mode: bool, project: Project) -> str:
    """Why the worker may not write ("" = it may): the user's plan mode or the project's read-only mode."""
    if user_plan_mode:
        return "your chat is in plan mode"
    if project.permissions.mode == READ_ONLY:
        return "the project is read-only (permissions.mode)"
    return ""


def remote_refusal(services: ModelAccess, project: Project, model: str) -> str:
    """Why the task may not run on `model` ("" = it may): permissions.remote_model off and a remote model."""
    if project.permissions.remote_model != OFF or not model:
        return ""
    remote = getattr(services, "remote_models", None)
    try:
        far = bool(remote is not None and remote.is_remote(model))
    except Exception:                       # cannot tell: refused (the rule says nothing may leave)
        far = True
    if not far:
        return ""
    return (f"{model} is a remote model and the project's rule permissions.remote_model: off keeps everything on this "
            "computer: choose a local model for the project, or set the rule to inherit")


__all__ = ["BLOCKER", "INHERIT", "OFF", "Rule", "WEB_TOOLS", "brief_lines", "dropped_writes", "listing", "none_because",
           "plan_mode", "refusal", "remote_refusal", "rules"]
