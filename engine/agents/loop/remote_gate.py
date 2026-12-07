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
  remote_models.anthropic ...)       a turn unless the owner assigned the model to a person (personality.*.model)
  colibrì (remote_models.colibri,    the network-user rule only (never allowed); no confidential-chat dialog: the
  loopback only)                     server runs on this computer and nothing leaves it
A refusal raises RemoteModelRefused before anything is sent; the turn ends with its text.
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
_engine_settings: Any = None              # for a call outside any turn (attach_settings): who the owner assigned what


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
        raise RemoteModelRefused(msg("Not sent to the remote model {model}: this chat holds health data, which stays "
                                     "on this computer (medimaging.remote_calls: refuse).", model=model))
    permissions = getattr(services, "permissions", None)
    if context is None or permissions is None:
        raise RemoteModelRefused(msg("Not sent to the remote model {model}: this chat holds confidential data and "
                                     "the request was not approved.", model=model))
    await _ask(context, permissions, model, destination, tuple(categories))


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
    """A server on this computer (remote_models.colibri, loopback only): no confidential-chat dialog."""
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
    if context is None:
        from engine.llm.backends.openai_compatible.providers import assigned_to_a_person
        from engine.llm.residency.warm_state import current_conversation

        settings = getattr(services, "settings", None) or _engine_settings
        if current_conversation() is None and assigned_to_a_person(settings, model):
            return
        raise RemoteModelRefused(msg("Not sent to the remote model {model}: it is used only in the owner's chats, or "
                                     "by a person the owner assigned it to.", model=model))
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


__all__ = ["PERMISSION_TOOL", "RemoteModelRefused", "attach_settings", "before_send", "bind"]
