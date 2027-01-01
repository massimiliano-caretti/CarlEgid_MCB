"""The cloud step's settings, read in one place (agent.escalation_cloud ...: core/settings/agent_cloud.py)."""

from __future__ import annotations

from typing import Any

ON = "on"
APPROVAL_ASK, APPROVAL_AUTO = "ask", "auto"
DEFAULT_CURRENCY = "USD"
OUTPUT_ALLOWANCE = 4096          # answer tokens counted for the next call when its request sets no limit
LOCAL_SERVERS = ("colibri", "vllm", "strata")    # remote_models.<name> on THIS computer: a local step, not the cloud


def agent_of(settings: Any) -> Any:
    return getattr(settings, "agent", None)


def switched_on(settings: Any) -> bool:
    """agent.escalation_cloud is on (YAML's bare `on` reads as True)."""
    value = getattr(agent_of(settings), "escalation_cloud", "off")
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in (ON, "true", "yes")


def chain(settings: Any) -> list[str]:
    """agent.escalation_models as a list of names (a comma-separated string accepted)."""
    names = getattr(agent_of(settings), "escalation_models", None) or []
    if isinstance(names, str):
        names = names.split(",")
    return [str(name).strip() for name in names if str(name).strip()]


def is_remote_name(name: str) -> bool:
    """"<model>@<endpoint>" of an endpoint that is not a server on this computer."""
    from engine.llm.backends.openai_compatible.endpoints import split_name

    parts = split_name(name)
    return parts is not None and parts[1] not in LOCAL_SERVERS


def cloud_model(settings: Any) -> str:
    """The cloud step's model: the LAST entry of agent.escalation_models when it is a remote model ("" = none)."""
    names = chain(settings)
    return names[-1] if names and is_remote_name(names[-1]) else ""


def currency(settings: Any) -> str:
    text = str(getattr(agent_of(settings), "cloud_currency", DEFAULT_CURRENCY) or DEFAULT_CURRENCY).strip().upper()
    return text[:8] or DEFAULT_CURRENCY


def budget(settings: Any) -> float:
    """The daily budget in currency(); 0 = none set (the cloud step never runs)."""
    try:
        return max(0.0, float(getattr(agent_of(settings), "cloud_daily_budget", 0) or 0))
    except (TypeError, ValueError):
        return 0.0


def max_steps(settings: Any) -> int:
    try:
        return max(1, int(getattr(agent_of(settings), "cloud_max_steps", 12) or 12))
    except (TypeError, ValueError):
        return 12


def approval(settings: Any) -> str:
    """"auto" only when written so; anything else asks (the safe default)."""
    value = str(getattr(agent_of(settings), "cloud_approval", APPROVAL_ASK) or APPROVAL_ASK).strip().lower()
    return APPROVAL_AUTO if value == APPROVAL_AUTO else APPROVAL_ASK


def price(settings: Any, model: str) -> tuple[float, float] | None:
    """(input, output) per million tokens in currency(): agent.cloud_prices, then (USD only) the Statistics' prices
    (integrations.usage_prices.models). None = no price declared: never guessed."""
    from engine.maintenance.usage_stats import price_of, valid_prices

    found = price_of(model, valid_prices(getattr(agent_of(settings), "cloud_prices", None)))
    if found is None and currency(settings) == DEFAULT_CURRENCY and isinstance(getattr(settings, "integrations", None),
                                                                                dict):
        from engine.core.settings import integration_options

        found = price_of(model, valid_prices(integration_options(settings, "usage_prices").get("models")))
    return found


def cost(found_price: tuple[float, float] | None, input_tokens: int, output_tokens: int) -> float:
    if found_price is None:
        return 0.0
    return round(max(0, input_tokens) * found_price[0] / 1e6 + max(0, output_tokens) * found_price[1] / 1e6, 6)


__all__ = ["APPROVAL_ASK", "APPROVAL_AUTO", "DEFAULT_CURRENCY", "OUTPUT_ALLOWANCE", "approval", "budget", "chain",
           "cloud_model", "cost", "currency", "is_remote_name", "max_steps", "price", "switched_on"]
