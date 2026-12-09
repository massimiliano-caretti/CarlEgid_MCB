"""
The remote endpoints of remote_models.endpoints and the names of their models.

A remote model is listed as "<model>@<endpoint>" (Ollama names never hold "@"): "gpt-4.1@work" is the model gpt-4.1
of the endpoint named work. The endpoint's address and API key come from the secret store (injected by the app:
engine/integrations/remote_model_secrets.py); `base_url` may also sit in config/settings.local.yaml.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field, fields
from typing import Any

logger = logging.getLogger(__name__)

REMOTE_SOURCE = "remote"                  # ModelInfo.source of a remote model
PROVIDER = "openai_compatible"            # ModelInfo.provider
SEPARATOR = "@"
ENDPOINT_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
OPENAI, ANTHROPIC = "openai", "anthropic"   # wire formats
PROVIDERS = (OPENAI, ANTHROPIC)
# How an endpoint takes the turn's reasoning choice (the request's `think` flag and the turn's effort: wire.py
# reasoning_fields). Only the servers on this computer have one (local_server.py SERVERS); the others get no field
EFFORT_FIELD = "effort_field"             # colibrì: `reasoning_effort` low / medium / high on, `enable_thinking` off
TEMPLATE_SWITCH = "template_switch"       # vLLM: `chat_template_kwargs.enable_thinking` on / off
EFFORT_LEVEL = "effort_level"             # Strata: `reasoning_effort` low / medium / high on, none off


@dataclass
class Endpoint:
    """One remote_models.endpoints.<name> entry (engine/core/settings/integration_sections.py RemoteEndpointSection)."""
    name: str
    base_url: str = ""                    # "" = from the secret store
    models: list[str] = field(default_factory=list)   # offered models; [] = the endpoint's own list (GET /models)
    list_models: bool = True              # read GET <base_url>/models (context windows when the server reports them)
    context_window: int = 0               # tokens; 0 = from the model list, else ollama.num_ctx
    router: bool = False                  # the automatic router may pick its models (else only a model chosen by name)
    network_users: bool = False           # users connected from the network may use it
    tools: bool = True                    # native tool calls (OpenAI "tools")
    vision: bool = False                  # images sent as image_url parts
    timeout_s: float = 120                # read timeout of a request (seconds between two streamed pieces)
    provider: str = OPENAI                # openai: chat completions | anthropic: the Messages API (anthropic_wire.py)
    owner_only: bool = False              # a connection of the panel (providers.py): the owner's turns only
    local_gpu: bool = False               # a server on THIS computer holding its own GPU / RAM (local_server.py): its
                                          # address is fixed (loopback only) and nothing leaves the computer
    api_key_env: str = ""                 # local_gpu: the environment variable with its key ("" = the secret store)
    reasoning: str = ""                   # local_gpu: how it takes the turn's reasoning choice (EFFORT_FIELD,
                                          # TEMPLATE_SWITCH, EFFORT_LEVEL); "" = nothing sent, the server's default


def endpoints(section: Any) -> dict[str, Endpoint]:
    """
    The usable endpoints of the remote_models settings: the owner's own (remote_models.endpoints, when enabled; a bad
    name or entry is skipped, logged), the panel's provider connections switched on (providers.py, UNS-27) and the
    model servers on this computer (remote_models.colibri, .vllm, .strata: local_server.py).
    """
    from engine.llm.backends.openai_compatible.local_server import local_server_endpoints
    from engine.llm.backends.openai_compatible.providers import preset_endpoints

    found = own_endpoints(section)
    for name, entry in {**preset_endpoints(section), **local_server_endpoints(section)}.items():
        if name in found:
            logger.warning("remote_models.endpoints.%s hides the panel's %s connection: rename one of them", name, name)
            continue
        found[name] = entry
    return found


def own_endpoints(section: Any) -> dict[str, Endpoint]:
    """remote_models.endpoints ({} when remote_models.enabled is off)."""
    if section is None or not getattr(section, "enabled", False):
        return {}
    known = {item.name for item in fields(Endpoint)} - {"name", "owner_only", "local_gpu", "api_key_env", "reasoning"}
    found: dict[str, Endpoint] = {}
    for name, values in (getattr(section, "endpoints", None) or {}).items():
        name = str(name)
        if not ENDPOINT_NAME.match(name) or not isinstance(values, dict):
            logger.warning("remote_models.endpoints.%s skipped: the name must be lowercase letters, digits, - or _", name)
            continue
        try:
            entry = Endpoint(name=name, **{key: value for key, value in values.items() if key in known})
        except TypeError as exc:
            logger.warning("remote_models.endpoints.%s skipped: %s", name, exc)
            continue
        entry.models = [str(model) for model in entry.models or [] if str(model).strip()]
        if entry.provider not in PROVIDERS:
            logger.warning("remote_models.endpoints.%s.provider %r is not one of %s: openai", name, entry.provider,
                           PROVIDERS)
            entry.provider = OPENAI
        found[name] = entry
    return found


def model_name(model: str, endpoint: str) -> str:
    return f"{model}{SEPARATOR}{endpoint}"


def split_name(name: str) -> tuple[str, str] | None:
    """(remote model, endpoint) of "<model>@<endpoint>", None for any other name."""
    model, sep, endpoint = str(name or "").rpartition(SEPARATOR)
    if not sep or not model or not ENDPOINT_NAME.match(endpoint):
        return None
    return model, endpoint


__all__ = ["ANTHROPIC", "EFFORT_FIELD", "EFFORT_LEVEL", "ENDPOINT_NAME", "Endpoint", "OPENAI", "PROVIDER", "PROVIDERS",
           "REMOTE_SOURCE", "SEPARATOR", "TEMPLATE_SWITCH", "endpoints", "model_name", "own_endpoints", "split_name"]
