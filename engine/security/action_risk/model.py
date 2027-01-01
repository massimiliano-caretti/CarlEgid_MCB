"""
The action the classifier judges and the verdict it gives (pure data, no I/O).

Action carries every fact the permission step already found (the impact of a shell line, the paths of a call, the
manager's flags) so the classifier recomputes nothing that touches the disk; the agent loop builds it
(engine/agents/loop/risk_check.py), the labelled suite builds it from its records.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Mapping

ALLOW, ASK, REFUSE = "allow", "ask", "refuse"
DECISIONS = (ALLOW, ASK, REFUSE)
UNDECIDED = "undecided"
SOURCE_RULE, SOURCE_REVIEWER, SOURCE_FALLBACK = "rule", "reviewer", "fallback"

# Categories of the rules (rules.py)
PRIVILEGE, IRREVERSIBLE, OUTWARD, CREDENTIALS, MASS = "privilege", "irreversible", "outward", "credentials", "mass"
CONTEXT, POLICY, INSTALL, PROCESSES, DYNAMIC, SCOPE = "context", "policy", "install", "processes", "dynamic", "scope"
REVERSIBLE, UNKNOWN = "reversible", "unknown"

MAX_REASON_CHARS = 160
MAX_LABEL_CHARS = 240


@dataclass(frozen=True)
class ImpactView:
    """What a shell line touches (engine/security/permissions/impact Impact), as plain strings."""
    reads: tuple[str, ...] = ()
    writes: tuple[str, ...] = ()
    deletes: tuple[str, ...] = ()
    hosts: tuple[str, ...] = ()
    packages: tuple[str, ...] = ()
    git_remote: tuple[str, ...] = ()
    processes: tuple[str, ...] = ()
    opaque: tuple[str, ...] = ()            # programs whose effects are not known statically ("python", "make"...)
    network: bool = False
    sudo: bool = False


def impact_view(impact: Any) -> ImpactView | None:
    """The view of an Impact (duck-typed: any object with those attributes); None for None."""
    if impact is None:
        return None

    def strings(name: str) -> tuple[str, ...]:
        return tuple(str(item) for item in (getattr(impact, name, None) or ()))
    return ImpactView(strings("reads"), strings("writes"), strings("deletes"), strings("hosts"), strings("packages"),
                      strings("git_remote"), strings("processes"), strings("opaque"),
                      bool(getattr(impact, "network", False)), bool(getattr(impact, "sudo", False)))


@dataclass(frozen=True)
class Action:
    """One tool call about to reach the permission dialog, with what the checks before the dialog found."""
    tool: str
    arguments: Mapping[str, Any] = field(default_factory=dict)
    project_root: str = ""                  # "" = the chat has no project
    command: str = ""                       # a shell tool's command line ("" otherwise)
    paths: tuple[str, ...] = ()             # the call's target paths, resolved (call_target_paths)
    impact: ImpactView | None = None        # a shell line's impact (None: not a shell line, or not computed)
    interactive: bool = True                # a person at the window (False: automations, channels, sub-agents)
    restricted: bool = False                # a network user's turn
    outward: bool = False                   # EXTERNAL_TOOLS, Tool.outward, Tool.always_confirm (D64 / D65)
    destructive: bool = False               # the destructive guard's candidate, a delete, an overwrite
    destructive_hint: bool = False          # the tool declares itself destructive (only ever makes it stricter)
    installs: bool = False
    network: bool = False
    git_remote: bool = False
    processes: bool = False
    rule: bool = False                      # a permission rule or a path rule covers the call
    confirmation: bool = False              # the policy requires a person (always / force / impact ask, installs)
    file_tool: bool = False                 # a file editor or reader (undo_changes reverts an edit)
    in_project: bool | None = None          # the real-path check of the loop (None: judged here from the paths)
    actor: str = ""                         # the model that proposed the call (the reviewer may not be it)


@dataclass(frozen=True)
class Verdict:
    decision: str                           # allow | ask | refuse (UNDECIDED only between rules and reviewer)
    rule: str                               # "credentials.exfiltration", "reviewer", "fallback.timeout"...
    category: str
    reason: str                             # English, one line, for the audit log
    source: str = SOURCE_RULE
    digest: str = ""                        # the exact action it is bound to (action_digest)

    def label(self) -> str:
        """The audit log's words: "action risk ask (outward.tool: sends e-mail)"."""
        reason = f": {self.reason}" if self.reason else ""
        return f"action risk {self.decision} ({self.rule}{reason})"[:MAX_LABEL_CHARS]

    def public(self) -> dict[str, str]:
        return {"decision": self.decision, "rule": self.rule, "category": self.category, "source": self.source}


def verdict(decision: str, rule: str, category: str, reason: str, source: str = SOURCE_RULE,
            digest: str = "") -> Verdict:
    return Verdict(decision, rule, category, " ".join(str(reason).split())[:MAX_REASON_CHARS], source, digest)


def action_digest(tool: str, arguments: Mapping[str, Any]) -> str:
    """The identity of one exact call: its tool and its arguments, canonical JSON, sha256 (a verdict binds to it)."""
    try:
        text = json.dumps({"tool": tool, "arguments": arguments}, sort_keys=True, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        text = f"{tool}\n{arguments!r}"
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()
