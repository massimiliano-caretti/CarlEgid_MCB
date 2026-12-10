"""
CarlEgidOptions: the options of a query or a session, and the chat-request fields they become (POST /api/chat,
engine/api/routes/chat/chat.py ChatBody).

    model, effort                 the turn's model ("auto": CarlEgid chooses) and effort (fast | normal | deep | heavy)
    permission_mode               ask (default) | accept_edits | plan | full (the engine's named modes)
    allowed_tools / disallowed_tools  rules of this request: tool names or Claude Code rules ("Bash(git status:*)",
                                  "Read(src/**)", "mcp__calc__add"), applied by the ENGINE (request_rules.py): they
                                  only restrict, or allow within the policy; never past a dialog that always asks
    policy                        Policy(allow, deny, otherwise): the same rules, plus what happens to the rest
    system_prompt / append_system_prompt  appended to CarlEgid's system prompt for this chat (never replacing it)
    max_turns                     at most N agent steps per turn (only lowers the engine's limit)
    cwd                           the chat's code folder (a folder of this computer)
    resume / continue_conversation  continue the chat with this id / the most recent chat
    can_use_tool, permission_fallback  the permission callback (permissions.py) and, without one, "ask" or "deny"
    mcp_servers                   {name: SdkMcpServer | {"url", "headers"}}: tools of this chat only (tools.py)
    include_partial_messages      also TextDelta messages for every streamed fragment
    extra                         any other ChatBody field as it is (arena_attempts, tree_search, verification,
                                  harness, freeze_memory, autonomous, agent, temporary, time_budget_s...)
    base_url, token, timeout      the engine (CARLEGID_URL / CARLEGID_TOKEN / this computer's engine by default)

Old forms (compat.py; versioning: README "Versioning"): the chat request's own spellings max_steps and
system_prompt_append are accepted for max_turns / append_system_prompt with a DeprecationWarning until 2.0.0.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any

from carlegid_sdk.compat import accept_renamed, renamed, translate
from carlegid_sdk.permissions import FALLBACKS, CanUseTool

PERMISSION_MODES = ("ask", "accept_edits", "plan", "full")
EFFORTS = ("auto", "fast", "normal", "deep", "heavy")
MAX_PROMPT_CHARS = 20_000                                 # the engine's limit of system_prompt_append
MAX_RULES = 200
RENAMED_OPTIONS = {entry.old: entry for entry in (
    renamed("max_steps", "max_turns", since="0.4.0", removed_in="2.0.0"),
    renamed("system_prompt_append", "append_system_prompt", since="0.4.0", removed_in="2.0.0"))}


@dataclass(frozen=True)
class Policy:
    """Rules given by the script, applied by the engine; `otherwise`: "ask_me" (the owner) or "deny" (unattended)."""
    allow: tuple[str, ...] | list[str] = ()
    deny: tuple[str, ...] | list[str] = ()
    otherwise: str = "ask_me"


@dataclass
class CarlEgidOptions:                                     # also the old option names: accept_renamed() below
    model: str | None = None
    effort: str = "normal"
    permission_mode: str = "ask"
    allowed_tools: list[str] = field(default_factory=list)
    disallowed_tools: list[str] = field(default_factory=list)
    policy: Policy | None = None
    system_prompt: str | None = None
    append_system_prompt: str | None = None
    max_turns: int | None = None
    cwd: str | None = None
    resume: str | None = None
    continue_conversation: bool = False
    can_use_tool: CanUseTool | None = None
    permission_fallback: str = "ask"
    mcp_servers: dict[str, Any] = field(default_factory=dict)
    computer_access: bool = True
    include_partial_messages: bool = False
    extra: dict[str, Any] = field(default_factory=dict)
    base_url: str | None = None
    token: str | None = None
    timeout: float = 30.0

    def copy(self, **changes: Any) -> "CarlEgidOptions":
        return replace(self, **translate(changes, RENAMED_OPTIONS, "CarlEgidOptions"))

    # -- checks -------------------------------------------------------------

    def validate(self) -> None:
        """ValueError naming the first wrong value (before anything is sent)."""
        if self.permission_mode not in PERMISSION_MODES:
            raise ValueError(f"permission_mode must be one of {', '.join(PERMISSION_MODES)}")
        if self.effort not in EFFORTS:
            raise ValueError(f"effort must be one of {', '.join(EFFORTS)}")
        if self.max_turns is not None and self.max_turns < 1:
            raise ValueError("max_turns must be at least 1")
        if self.fallback() not in FALLBACKS:
            raise ValueError("permission_fallback must be 'ask' or 'deny'")
        if len(self.instructions()) > MAX_PROMPT_CHARS:
            raise ValueError(f"system_prompt + append_system_prompt: at most {MAX_PROMPT_CHARS} characters")
        if self.policy is not None and self.policy.otherwise not in ("ask_me", "deny"):
            raise ValueError("Policy.otherwise must be 'ask_me' or 'deny'")

    # -- what is sent -------------------------------------------------------

    def fallback(self) -> str:
        if self.policy is not None and self.policy.otherwise == "deny":
            return "deny"
        return self.permission_fallback

    def instructions(self) -> str:
        texts = [str(text).strip() for text in (self.system_prompt, self.append_system_prompt) if text and str(text).strip()]
        return "\n\n".join(texts)

    def rules(self) -> dict[str, list[str]] | None:
        allow = list(self.allowed_tools) + list(self.policy.allow if self.policy else ())
        deny = list(self.disallowed_tools) + list(self.policy.deny if self.policy else ())
        allow, deny = list(dict.fromkeys(allow))[:MAX_RULES], list(dict.fromkeys(deny))[:MAX_RULES]
        return {"allow": allow, "deny": deny} if allow or deny else None

    def body(self, message: str, conversation_id: str | None, mcp_servers: dict[str, dict] | None = None) -> dict:
        """The POST /api/chat body of one turn (the fields at their defaults are left out)."""
        body: dict[str, Any] = {"message": message, "conversation_id": conversation_id, "model": self.model,
                                "effort": self.effort, "computer_access": self.computer_access,
                                "permission_mode": self.permission_mode}
        rules = self.rules()
        if rules:
            body["permission_rules"] = rules
        if self.instructions():
            body["system_prompt_append"] = self.instructions()
        if self.max_turns:
            body["max_steps"] = int(self.max_turns)
        if mcp_servers:
            body["mcp_servers"] = mcp_servers
        body.update(self.extra)
        return body


accept_renamed(CarlEgidOptions, RENAMED_OPTIONS)
