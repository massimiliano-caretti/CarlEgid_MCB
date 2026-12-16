"""
The gate in front of a REMOTE main model (remote_models, engine/llm/backends/openai_compatible): what a turn sends to
the user's OpenAI-compatible endpoint follows the confidential-chat policy of engine/security/privacy/sensitive.py.

The backend awaits before_send(model, destination) before EVERY request (the turn's steps and its side calls alike:
requirements, analysis, verifiers), so nothing leaves the computer unchecked. The turn binds its ToolContext at
the start (bind(): a context variable, inherited by the tasks the turn starts).

  network user (request.restricted)  refused unless the endpoint allows them (remote_models.endpoints.<name>.
                                     network_users); in a confidential chat always refused (no dialog is possible)
  chat marked confidential           the permission dialog ALWAYS asks (full access, "approve all" and "always
                                     allow" never cover it), with the warning naming the category; health data with
                                     medimaging.remote_calls: refuse is never sent. One answer per turn, model and
                                     categories: approved = the turn goes on; denied or unanswered = refused, and
                                     not asked again in the turn
  not confidential                   sent (the user chose this model)
  a panel connection (UNS-27,        only the owner's turns: refused for another account, a network user, and outside
  remote_models.anthropic ...)       a turn
  colibrì, vLLM, Strata              the network-user rule only (never allowed); no confidential-chat dialog: the
  (remote_models.colibri / .vllm /   server runs on this computer and nothing leaves it
  .strata, loopback only)
  "never leaves this computer"       refused for every model but the servers on this computer, before anything
  (engine/security/privacy/          else: the global agent.never_leaves, the chat's project or its CarlEgid.md
  never_leaves.py, PC-2.1)           (it wins over everything, an approval included)
A refusal raises RemoteModelRefused before anything is sent; the turn ends with its text.

The cloud step of the escalation chain (engine/agents/strategy/cloud_step) reads the bound turn here (current_turn)
and, once the owner approved a confidential chat for it, records that approval (approve_for_turn): one dialog.
"""

from __future__ import annotations

import asyncio
import contextvars
import logging
from typing import Any

from engine.core.i18n import msg
from engine.core.service_views import ConversationStorage
from engine.security.privacy.sensitive import HEALTH, off_machine_warning, sensitive_categories

logger = logging.getLogger(__name__)

PERMISSION_TOOL = "remote_model"          # the name the permission dialog shows (not a model tool)
STATE_ATTRIBUTE = "_remote_model_gate"

_turn: contextvars.ContextVar[Any] = contextvars.ContextVar("carlegid_remote_gate_turn", default=None)
_engine_settings: Any = None              # the engine's settings (attach_settings); a call outside a turn is refused


def attach_settings(settings: Any) -> None:
    global _engine_settings
    _engine_settings = settings


class RemoteModelRefused(RuntimeError):
    """Nothing was sent to the remote model; `text` says why (localizable)."""

    def __init__(self, text):
        super().__init__(str(text))
        self.text = text


def bind(tool_context: Any) -> None:
    """The turn's context: requests sent from here on (and from the tasks started here) belong to this turn."""
    _turn.set(tool_context)


def turn_effort() -> str:
    """The bound turn's effort (fast / normal / deep / heavy), "" outside a turn: a local server's reasoning level
    (engine/llm/backends/openai_compatible/wire.py reasoning_fields, injected as the backend's `effort`)."""
    return str(getattr(_turn.get(), "effort", "") or "")


def _state(context: Any) -> dict:
    state = getattr(context, STATE_ATTRIBUTE, None)
    if state is None:
        state = {"approved": set(), "denied": set(), "lock": asyncio.Lock()}
        try:
            setattr(context, STATE_ATTRIBUTE, state)
        except AttributeError:                          # a read-only stand-in: asked every time
            pass
    return state


def _health_refused(settings: Any) -> bool:
    from engine.formats.medical_imaging.health import REFUSE, remote_rule
    try:
        return remote_rule(settings) == REFUSE
    except Exception:                                   # unreadable setting: the safe reading
        return True


async def before_send(model: str, destination: str) -> None:
    """Raises RemoteModelRefused when this request may not go to the remote model (see the module docstring)."""
    context = _turn.get()
    services = getattr(context, "services", None)
    backend = getattr(services, "remote_models", None)
    restricted = bool(getattr(context, "restricted", False))
    if restricted and not (backend is not None and backend.network_allowed(model)):
        raise RemoteModelRefused(msg("The remote model {model} is not available to users connected from the network.",
                                     model=model))
    if _panel_model(backend, model):
        _owner_only(context, services, model)
    if _stays_local(backend, model):
        return                                          # colibrì on this computer: nothing leaves it
    _never_leaves(context, services, model)
    if context is None:
        from engine.llm.residency.warm_state import current_conversation
        categories = sensitive_categories(current_conversation())
    else:
        categories = sensitive_categories(context)
    if not categories:
        return
    if restricted:
        raise RemoteModelRefused(msg("Not sent to the remote model {model}: this chat holds confidential data, which "
                                     "never leaves this computer from a user connected from the network.", model=model))
    settings = getattr(services, "settings", None)
    if HEALTH in categories and (settings is None or _health_refused(settings)):
        raise RemoteModelRefused(msg("Not sent to the remote model {model}: this chat holds health data, which never leaves "
                                     "this computer. Choose a local model to go on.", model=model))
    permissions = getattr(services, "permissions", None)
    if context is None or permissions is None:
        raise RemoteModelRefused(msg("Not sent to the remote model {model}: this chat holds confidential data and "
                                     "the request was not approved.", model=model))
    await _ask(context, permissions, model, destination, tuple(categories))


def _never_leaves(context: Any, services: ConversationStorage | None, model: str) -> None:
    """The chat never leaves this computer (engine/security/privacy/never_leaves.py): refused, whatever else holds."""
    from engine.security.privacy.never_leaves import flag_of_context

    flag = flag_of_context(context, getattr(services, "settings", None) or _engine_settings)
    if flag.flagged:
        raise RemoteModelRefused(msg("Not sent to the remote model {model}: this chat never leaves this computer (set "
                                     "by {where}).", model=model, where=flag.where))


def current_turn() -> Any:
    """The ToolContext of the turn this task belongs to (None outside a turn)."""
    return _turn.get()


def approve_for_turn(context: Any, model: str, categories: tuple[str, ...]) -> None:
    """The owner approved sending this confidential chat to `model` for the rest of the turn (the cloud step's own
    dialog): the gate does not ask again for it."""
    if context is not None and categories:
        _state(context)["approved"].add((model, tuple(categories)))


def _is_owner(services: ConversationStorage | None, user_id: str | None, restricted: bool) -> bool:
    """The owner's turn: an admin account, or this computer with nobody signed in."""
    if restricted:
        return False
    if not user_id:
        return True
    from engine.security.auth.access_policy import ROLE_ADMIN
    try:
        user = services.users.get(user_id)
    except Exception:                                   # no user store: nobody is the owner but the local session
        return False
    return bool(user) and user.get("role") == ROLE_ADMIN


def _stays_local(backend: Any, model: str) -> bool:
    """A server on this computer (remote_models.colibri / .vllm / .strata, loopback only): no confidential-chat
    dialog."""
    check = getattr(backend, "stays_local", None) if backend is not None else None
    return bool(callable(check) and check(model))


def _panel_model(backend: Any, model: str) -> bool:
    """A model of the panel's provider connections (by the backend when the turn has one, else by its name)."""
    if backend is not None and getattr(backend, "owner_only", None) is not None:
        return bool(backend.owner_only(model))
    from engine.llm.backends.openai_compatible.endpoints import split_name
    from engine.llm.backends.openai_compatible.providers import PRESETS

    parts = split_name(model)
    return parts is not None and parts[1] in PRESETS


def _owner_only(context: Any, services: ConversationStorage | None, model: str) -> None:
    """A panel connection's model: used only by the owner (see the module docstring)."""
    if context is None:                                 # outside a turn: nobody the owner could be
        raise RemoteModelRefused(msg("The remote model {model} is used only in the owner's chats.", model=model))
    if not _is_owner(services, getattr(context, "user_id", None), bool(getattr(context, "restricted", False))):
        raise RemoteModelRefused(msg("The remote model {model} is used only in the owner's chats.", model=model))


async def _ask(context: Any, permissions: Any, model: str, destination: str, categories: tuple[str, ...]) -> None:
    state = _state(context)
    key = (model, categories)
    async with state["lock"]:                           # concurrent side calls: one dialog
        if key in state["approved"]:
            return
        if key not in state["denied"]:
            summary = msg("Send this chat to the remote model {destination}? Nothing is sent unless you approve; "
                          "denied, the answer stops here.", destination=destination)
            arguments = {"model": model, "destination": destination, "sensitive": list(categories)}
            try:
                allowed = bool(await permissions.request(context.conversation_id, PERMISSION_TOOL, arguments, summary,
                                                         context.emit, always_ask=True,
                                                         warning=off_machine_warning(categories, destination)))
            except Exception as exc:                    # no dialog possible: nothing is sent
                logger.warning("Remote model approval not asked: %s", exc)
                allowed = False
            if allowed:
                state["approved"].add(key)
                return
            state["denied"].add(key)
            logger.info("Remote model %s not used: the confidential chat was not approved for it", model)
    raise RemoteModelRefused(msg("Not sent to the remote model {model}: this chat holds confidential data and the "
                                 "request was not approved.", model=model))


def is_owner(context: Any) -> bool:
    """The turn of `context` is the owner's (an admin account, or this computer with nobody signed in)."""
    return context is not None and _is_owner(getattr(context, "services", None), getattr(context, "user_id", None),
                                             bool(getattr(context, "restricted", False)))


def backend_hooks() -> dict[str, Any]:
    """What the app injects into the remote backend: this gate, the turn's effort and the coding turn's cloud step
    (engine/agents/strategy/cloud_step/outbound.py: a no-op for every request that is not the cloud step's)."""
    from engine.agents.strategy.cloud_step.outbound import CloudWatch

    return {"gate": before_send, "effort": turn_effort, "watch": CloudWatch()}


__all__ = ["PERMISSION_TOOL", "RemoteModelRefused", "approve_for_turn", "attach_settings", "backend_hooks",
           "before_send", "bind", "current_turn", "is_owner", "turn_effort"]
