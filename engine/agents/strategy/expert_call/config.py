"""Constants, prompts and the configuration of the expert calls (switch, key, endpoint, role models, approval)."""

from __future__ import annotations

import ipaddress
import logging
import os
from typing import Any
from urllib.parse import urlsplit


logger = logging.getLogger("engine.agents.strategy.expert_call")

FAILURE, STUCK, SELECTION = "failure", "stuck", "selection"
TRIGGERS = (FAILURE, STUCK, SELECTION)
ON_VALUES = {"on", "true", "yes", "1"}
STUCK_STEPS = 4
FAILED_VERIFICATION_ROUNDS = 2
MAX_FIELD_CHARS = 2500
MAX_PAYLOAD_CHARS = 14000
MAX_ADVICE_CHARS = 3000
MAX_SESSIONS = 64
LOG_FILE = "expert_calls.jsonl"
PERMISSION_TOOL = "expert_call"            # name shown in the permission dialog (not a model tool)
APPROVAL_ASK, APPROVAL_AUTO = "ask", "auto"
# Remote models per role (agent.expert_roles) and the triggers of the role calls
PLANNER, REVIEWER, ESCALATION = "planner", "reviewer", "escalation"
ROLES = (PLANNER, REVIEWER, ESCALATION)
ROLE_ALIASES = {"architect": PLANNER, "plan": PLANNER, "final_reviewer": REVIEWER, "review": REVIEWER,
                "hard_bug": ESCALATION, "hard_bugs": ESCALATION}
PLAN, REVIEW = "plan", "review"
MAX_OUTLINE_FILES = 150
OUTLINE_SKIP = {"node_modules", "__pycache__", "venv", "env", "dist", "build", "target"}
MAX_PLAN_CHARS = 3000
MAX_REVIEW_PROBLEMS = 6

SYSTEM_PROMPT = (
    "You are a senior software engineer advising a smaller coding agent that runs on the user's computer and is "
    "having trouble. You cannot run tools or see the files beyond the excerpts given. Answer briefly: the most likely "
    "root cause, then the next 2-4 concrete actions. Do not rewrite whole files."
)
ADVICE_NOTE = (
    "[Advice from the external expert model {model} (the user enabled expert calls; it saw only the excerpts sent, "
    "not the files). Weigh it against the code before acting on it.]\n{advice}"
)
TRIGGER_TEXT = {
    FAILURE: "the agent's fix keeps failing",
    STUCK: "the agent is stuck (no progress, or it had to reset its strategy)",
}
PLANNER_SYSTEM = (
    "You are a senior software architect planning a change for a smaller coding agent that runs on the user's "
    "computer. You cannot run tools or read the files: you see only the request and the list of the project's files. "
    "Write a short plan (at most 300 words): the files and functions most likely involved, the change in each place, "
    "how to verify it (tests to run or write). Do not write whole files."
)
PLAN_NOTE = (
    "[Plan from the remote planner model {model} (the user mapped the planner role to it; it saw only the request and "
    "the file list, not the code). Use it as a starting point: read the files before acting and follow the code where "
    "it disagrees.]\n{plan}"
)
REVIEWER_SYSTEM = "You are a strict senior code reviewer."
REVIEW_NOTE = (
    "[Final review by the remote reviewer model {model} (the user mapped the reviewer role to it; it saw only the diff "
    "of this turn)] Before delivering, check these points:\n{problems}\nFix the real ones with the tools and verify "
    "again (run_tests or by running the code), then give the final answer. If a point is not real, say so briefly."
)


# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #

def _agent(settings: Any) -> Any:
    return getattr(settings, "agent", None)


def switched_on(settings: Any) -> bool:
    value = getattr(_agent(settings), "expert_calls", "off")
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in ON_VALUES


def api_key(settings: Any) -> str:
    agent = _agent(settings)
    env_var = str(getattr(agent, "expert_api_key_env_var", "") or "")
    value = os.environ.get(env_var, "").strip() if env_var else ""
    return value or str(getattr(agent, "expert_api_key", "") or "").strip()


def endpoint_problem(endpoint: str) -> str | None:
    """None when the endpoint may receive data; otherwise why not (http(s) only, https beyond this network)."""
    parts = urlsplit(endpoint or "")
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return "the expert endpoint must be an http(s) address"
    if parts.scheme == "http":
        host = parts.hostname
        if host == "localhost":
            return None
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            return "plain http is allowed only to this computer or a private address: use https"
        if not (address.is_loopback or address.is_private):
            return "plain http is allowed only to this computer or a private address: use https"
    return None


def role_models(settings: Any) -> dict[str, str]:
    """agent.expert_roles normalised: {planner|reviewer|escalation: remote model}; unknown roles are ignored."""
    raw = getattr(_agent(settings), "expert_roles", None) or {}
    if not isinstance(raw, dict):
        return {}
    roles: dict[str, str] = {}
    for key, value in raw.items():
        name = str(key or "").strip().lower().replace("-", "_").replace(" ", "_")
        role = ROLE_ALIASES.get(name, name)
        model = str(value or "").strip()
        if role in ROLES and model:
            roles[role] = model
    return roles


def role_model(settings: Any, role: str) -> str:
    """The remote model of a role ("" = the role is not used). Escalation falls back to agent.expert_model."""
    model = role_models(settings).get(role, "")
    if role == ESCALATION and not model:
        model = str(getattr(_agent(settings), "expert_model", "") or "").strip()
    return model


def configuration(settings: Any) -> tuple[bool, str]:
    """(usable, reason): on, endpoint + a model (expert_model or a role) configured, endpoint acceptable."""
    agent = _agent(settings)
    if not switched_on(settings):
        return False, "off"
    endpoint = str(getattr(agent, "expert_endpoint", "") or "").strip()
    model = str(getattr(agent, "expert_model", "") or "").strip() or any(role_models(settings).values())
    if not endpoint or not model:
        return False, "agent.expert_endpoint and agent.expert_model (or agent.expert_roles) are not configured"
    problem = endpoint_problem(endpoint)
    if problem:
        return False, problem
    return True, ""


def approval_mode(settings: Any) -> str:
    """agent.expert_calls_approval: "auto" only when written so; anything else asks (the safe default)."""
    value = str(getattr(_agent(settings), "expert_calls_approval", APPROVAL_ASK) or APPROVAL_ASK).strip().lower()
    return APPROVAL_AUTO if value == APPROVAL_AUTO else APPROVAL_ASK


def trigger_allowed(settings: Any, trigger: str) -> bool:
    chosen = [str(t).strip().lower() for t in (getattr(_agent(settings), "expert_triggers", None) or [])]
    return not chosen or trigger in chosen
