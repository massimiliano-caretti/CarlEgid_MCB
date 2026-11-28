"""The switches of the delegation features (agent.* in settings.yaml); every reader tolerates a missing section."""

from __future__ import annotations

from typing import Any

RETRY_AUTO, RETRY_ON, RETRY_OFF = "auto", "on", "off"
GUIDED_FILES_MENTIONS, GUIDED_ALL, GUIDED_OFF = "files_mentions", "all", "off"
RETRY_EFFORTS = ("normal", "deep", "heavy")          # retry "auto": never with fast effort (D53)


def _agent(settings: Any) -> Any:
    return getattr(settings, "agent", None)


def _flag(settings: Any, name: str, default: bool) -> bool:
    value = getattr(_agent(settings), name, default)
    if isinstance(value, str):
        return value.strip().lower() in ("true", "on", "yes", "1")
    return bool(value)


def brief_enabled(settings: Any) -> bool:
    return _flag(settings, "delegation_brief", True)


def acceptance_enabled(settings: Any) -> bool:
    return _flag(settings, "delegation_acceptance", True)


def outcomes_enabled(settings: Any) -> bool:
    return _flag(settings, "delegation_outcomes", True)


def residency_enabled(settings: Any) -> bool:
    return _flag(settings, "delegation_model_residency", True)


def resume_enabled(settings: Any) -> bool:
    return _flag(settings, "delegation_resume", False)


def nested_enabled(settings: Any) -> bool:
    return _flag(settings, "nested_delegation", True)


def retry_mode(settings: Any) -> str:
    value = getattr(_agent(settings), "delegation_retry", RETRY_AUTO)
    if isinstance(value, bool):
        return RETRY_ON if value else RETRY_OFF
    value = str(value or RETRY_AUTO).strip().lower()
    return value if value in (RETRY_AUTO, RETRY_ON, RETRY_OFF) else RETRY_AUTO


def retry_allowed(settings: Any, effort: str) -> bool:
    """One retry of a failed run (D53): auto = effort normal or higher, never fast."""
    if not acceptance_enabled(settings):
        return False
    mode = retry_mode(settings)
    if mode == RETRY_OFF:
        return False
    return mode == RETRY_ON or str(effort or "normal") in RETRY_EFFORTS


def guided_mode(settings: Any) -> str:
    value = getattr(_agent(settings), "delegation_guided", GUIDED_FILES_MENTIONS)
    if value is False:
        return GUIDED_OFF
    value = str(value or GUIDED_OFF).strip().lower()
    return value if value in (GUIDED_FILES_MENTIONS, GUIDED_ALL, GUIDED_OFF) else GUIDED_FILES_MENTIONS
