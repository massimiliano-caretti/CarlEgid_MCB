"""
The provider connections of the panel (UNS-27, Settings > Models > Remote providers, owner only), OFF by default.

    anthropic    Anthropic's own Messages API (anthropic_wire.py): "<model>@anthropic"
    openrouter   OpenRouter, OpenAI-compatible (wire.py): "<model>@openrouter"

Each one is switched on by remote_models.<name> (config/settings.local.yaml, written by the panel) and needs its API
key in the secret store (engine/integrations/remote_model_secrets.py, the file data/secrets/remote_model_<name>, mode
600; or CARLEGID_REMOTE_MODEL_<NAME>_KEY). The address is fixed here: a stored address never redirects the key.

What sets them apart from the owner's own endpoints (remote_models.endpoints) is that they are used only by a model the
owner picks: never the automatic router, never a user connected from the network, never another account's turn, never
a person's activity unless the owner assigned the model to it (remote_gate.py, leisure.model_of). Everything else is
the same backend: the confidential-chat gate before every request, the preserved reasoning never sent (UNS-13), the
model list with its context windows, no GPU taken.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from engine.llm.backends.openai_compatible.endpoints import ANTHROPIC, OPENAI, Endpoint

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Preset:
    name: str
    label: str
    base_url: str
    provider: str
    keys_page: str                                      # where the owner creates a key (shown as a link)
    vision: bool = True


PRESETS: dict[str, Preset] = {
    "anthropic": Preset("anthropic", "Anthropic", "https://api.anthropic.com/v1", ANTHROPIC,
                        "https://console.anthropic.com/settings/keys"),
    "openrouter": Preset("openrouter", "OpenRouter", "https://openrouter.ai/api/v1", OPENAI,
                         "https://openrouter.ai/settings/keys"),
}


def switched_on(section: Any, name: str) -> bool:
    return name in PRESETS and bool(getattr(section, name, False))


def preset_endpoint(preset: Preset) -> Endpoint:
    return Endpoint(name=preset.name, base_url=preset.base_url, provider=preset.provider, router=False,
                    network_users=False, tools=True, vision=preset.vision, owner_only=True, timeout_s=300)


def preset_endpoints(section: Any) -> dict[str, Endpoint]:
    """The connections switched on (remote_models.anthropic / openrouter); {} by default."""
    return {name: preset_endpoint(preset) for name, preset in PRESETS.items() if switched_on(section, name)}


def any_on(section: Any) -> bool:
    return any(switched_on(section, name) for name in PRESETS)


def not_a_panel_model(name: str) -> str:
    """The name, or "" when it is a panel connection's model ("<model>@anthropic"): a person's FALLBACK model (the fast
    or the default model) never goes to one; only a model the owner names in personality.*.model does."""
    from engine.llm.backends.openai_compatible.endpoints import split_name

    parts = split_name(name)
    return "" if parts is not None and parts[1] in PRESETS else str(name or "")


def assigned_to_a_person(settings: Any, model: str) -> bool:
    """The owner named this model in a person's setting (personality.<activity>.model, friend.model): an explicit
    assignment."""
    personality = getattr(settings, "personality", None)
    if not model:
        return False
    sections = [getattr(settings, "friend", None)]
    if personality is not None:
        sections += [personality] + [value for value in vars(personality).values() if hasattr(value, "__dict__")]
    return any(str(getattr(section, "model", "") or "") == model for section in sections if section is not None)


__all__ = ["PRESETS", "Preset", "any_on", "assigned_to_a_person", "not_a_panel_model", "preset_endpoint",
           "preset_endpoints", "switched_on"]
