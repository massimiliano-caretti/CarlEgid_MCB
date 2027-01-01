"""
Preferred or required model of a sub-agent run (audit 2026-10-14, item 3).

A configured model is a PREFERENCE by default: the reliability choice and the residency rule
(engine/agents/delegation/budget.py) may run the agent on the chat's model instead, with a notice. The owner can make
it a REQUIREMENT per agent in agent.specialists.<name> (built-in specialists, domain agents, custom agents):

    model: "qwen3-coder:30b"     # the model (for a custom agent, empty = the model of its file)
    model_required: true         # default false = today's preference
    model_fallback: wait         # what happens when the required model cannot run as chosen:
                                 #   wait   = accept the model swap and wait for the load (default)
                                 #   refuse = the run does not start; the main agent gets the reason
                                 #   notice = the chat's model runs it, with a notice (today's behaviour, announced)

A required model that is not installed, has no tool support or is not served by Ollama is never downloaded: wait and
refuse refuse the run with the reason, notice falls back to the chat's model. No requirement set = exactly today's
choice (same models, same notices).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from engine.agents.delegation.budget import resident_choice, run_model_choice
from engine.core.service_views import ModelAccess
from engine.llm.catalogue.model_registry import runs_locally

logger = logging.getLogger(__name__)

WAIT, REFUSE, NOTICE = "wait", "refuse", "notice"
FALLBACKS = (WAIT, REFUSE, NOTICE)


@dataclass(frozen=True)
class Requirement:
    model: str = ""                  # "" = no required model (the configured one is a preference)
    fallback: str = WAIT


@dataclass
class RunModel:
    model: Any
    avoided: str = ""                # the preferred model replaced by the resident one (today's notice)
    refused: str = ""                # not empty: the run does not start, this is the reason
    notice: str = ""                 # one more line for the user / run page (a required model's swap or fallback)


def _truthy(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ("true", "on", "yes", "1")
    return bool(value)


def requirement(settings: Any, agent: str, custom_model: str = "") -> Requirement:
    """agent.specialists.<agent>.model_required / model_fallback (see the module docstring)."""
    configured = ((getattr(getattr(settings, "agent", None), "specialists", None) or {}).get(agent) or {})
    if not _truthy(configured.get("model_required", False)):
        return Requirement()
    model = str(configured.get("model") or custom_model or "").strip()
    if not model:
        logger.warning("agent.specialists.%s.model_required is set without a model: ignored", agent)
        return Requirement()
    fallback = str(configured.get("model_fallback") or WAIT).strip().lower()
    if fallback not in FALLBACKS:
        logger.warning("agent.specialists.%s.model_fallback %r is not one of %s: wait", agent, fallback, FALLBACKS)
        fallback = WAIT
    return Requirement(model, fallback)


async def _usable(services: ModelAccess, name: str) -> tuple[Any, str]:
    """(model, "") when `name` can run a sub-agent (installed, Ollama, tool support), else (None, why not)."""
    try:
        model = await services.models.get(name)
    except Exception as exc:                       # unreachable backend: same as not installed for this run
        return None, f"not readable ({exc})"
    if model is None:
        return None, "not installed (CarlEgid never downloads models: install it or change the setting)"
    if not runs_locally(model):
        return None, "not served on this computer (Ollama or a local GGUF)"
    if not getattr(model, "has_tools", False):
        return None, "without tool support"
    return model, ""


async def _preferred(agent: str, context: Any, domain: Any, custom: Any) -> tuple[Any, bool]:
    """Today's choice before the residency rule: (model, fixed)."""
    if domain is not None:
        from engine.domains.framework.registry import choose_model
        model = await choose_model(domain.agent, context)
    else:
        from engine.agents.specialists.specialist_runner import choose_specialist_model
        model = await choose_specialist_model(agent, context)
    if custom is not None:                         # a custom agent's own model is the owner's choice
        from engine.agents.custom.turn import agent_model
        own = await agent_model(context.services, custom)
        if own is not None and own.has_tools:
            return own, True
    return model, False


async def choose_run_model(agent: str, context: Any, *, effort: str, domain: Any = None,
                           custom: Any = None) -> RunModel:
    """The model of one sub-agent run: today's preference, or the required model under its fallback."""
    services: ModelAccess = context.services
    need = requirement(services.settings, agent, getattr(custom, "model", "") if custom is not None else "")
    if not need.model:
        model, fixed = await _preferred(agent, context, domain, custom)
        model, avoided = await run_model_choice(services, model, context.model_name, effort, agent=agent, fixed=fixed)
        return RunModel(model, avoided)
    required, why = await _usable(services, need.model)
    if required is None:
        reason = f"Agent {agent} requires the model {need.model}, which is {why}."
        if need.fallback != NOTICE:
            return RunModel(None, refused=reason + " The run did not start (agent.specialists."
                            f"{agent}.model_fallback: {need.fallback}).")
        model, _ = await _preferred(agent, context, None, None)     # the chat's model (no other preference)
        name = getattr(model, "name", "?")
        return RunModel(model, notice=f"{reason} {name} runs it instead (model_fallback: notice).")
    model, avoided = await resident_choice(services, required, context.model_name, effort)
    if not avoided:
        return RunModel(required)
    if need.fallback == WAIT:
        return RunModel(required, notice=f"Agent {agent} requires {need.model}: loading it replaces the loaded "
                                         "model (model swap accepted, model_fallback: wait).")
    if need.fallback == REFUSE:
        return RunModel(None, refused=f"Agent {agent} requires the model {need.model}, which is not loaded and would "
                        f"replace the loaded model; the run did not start (agent.specialists.{agent}.model_fallback: "
                        "refuse). Ask the user, or retry with deep effort.")
    return RunModel(model, avoided)
