"""
Optional overrides of model-facing comprehension texts, for OFFLINE tuning only (scripts/evolve/evolve_comprehension.py).

An override is used only when ALL of these hold:
  - the process is a staging engine: CARLEGID_STAGING=1 in its environment (set by the staging runner of
    scripts/evolve/evolve_harness.py, never by scripts/launch/start_carlegid.sh);
  - its configuration file (CARLEGID_CONFIG) is not the project's own config/settings.yaml;
  - that file (read alone: no local overlay) has `staging: {prompt_overrides: {key: text}}` with the key in OVERRIDABLE;
  - the text passes validate_override (placeholders, required markers, length, no control characters).
Anything else is ignored (invalid entries with a warning) and the built-in text is used. The live engine therefore
never reads overrides: a winning text is adopted by applying the proposal patch to the source by hand.

The overrides are fixed for the life of the process (the file of a staging engine does not change), so the
byte-exact prefix contract of a turn holds.
"""

from __future__ import annotations

import logging
import os
import re
import string
from dataclasses import dataclass
from pathlib import Path

import yaml

from engine.core import yaml_fast

logger = logging.getLogger(__name__)

STAGING_ENV = "CARLEGID_STAGING"
LIVE_CONFIG = Path(__file__).resolve().parents[3] / "config" / "settings.yaml"
CONTROL = re.compile(r"[\x00-\x09\x0b-\x1f\x7f]")


@dataclass(frozen=True)
class PromptSpec:
    module: str                         # where the built-in text lives (a module-level constant)
    constant: str
    fields: frozenset = frozenset()     # str.format placeholders the caller fills
    required_fields: frozenset = frozenset()
    required_text: tuple = ()           # markers the parsers of the answer depend on
    max_chars: int = 260
    multiline: bool = False


# The allow-list: no other key is ever read
OVERRIDABLE: dict[str, PromptSpec] = {
    "extraction": PromptSpec("engine.agents.modes.requirements", "EXTRACTION_REQUEST", frozenset({"plan", "max", "request"}),
                             frozenset({"request"}), max_chars=1500, multiline=True),
    "extraction_contract": PromptSpec("engine.agents.modes.requirements", "EXTRACTION_REQUEST_CONTRACT",
                                      frozenset({"plan", "max", "request"}), frozenset({"request"}),
                                      ("GOAL:", "UNKNOWN:", "ASSUME:", "DONE WHEN:"), max_chars=2000, multiline=True),
    "clarify_first": PromptSpec("engine.agents.intent.contract", "CLARIFY_FIRST_LINE"),
    "clarify_covers": PromptSpec("engine.agents.intent.contract", "CLARIFY_COVERS_LINE", frozenset({"unknowns"}),
                                 frozenset({"unknowns"})),
    "clarify_default": PromptSpec("engine.agents.intent.contract", "CLARIFY_DEFAULT_LINE"),
    "assume": PromptSpec("engine.agents.intent.contract", "ASSUME_LINE", frozenset({"unknowns"}),
                         frozenset({"unknowns"})),
    "unknowns": PromptSpec("engine.agents.intent.contract", "UNKNOWNS_LINE", frozenset({"unknowns"}),
                           frozenset({"unknowns"})),
}

_cache: dict[tuple[str, float], dict[str, str]] = {}


def validate_override(key: str, text: object) -> str:
    """The problem of an override ("" = valid)."""
    spec = OVERRIDABLE.get(key)
    if spec is None:
        return f"{key}: not an overridable prompt (allowed: {', '.join(sorted(OVERRIDABLE))})"
    if not isinstance(text, str) or not text.strip():
        return f"{key}: the text must be a non-empty string"
    if len(text) > spec.max_chars:
        return f"{key}: {len(text)} characters, at most {spec.max_chars}"
    if CONTROL.search(text) or (not spec.multiline and "\n" in text):
        return f"{key}: control characters" + ("" if spec.multiline else " or line breaks") + " are not allowed"
    try:
        parsed = list(string.Formatter().parse(text))
    except ValueError as exc:
        return f"{key}: bad placeholder syntax ({exc}; write a literal brace as {{{{ or }}}})"
    used = set()
    for _, name, format_spec, conversion in parsed:
        if name is None:
            continue
        if name not in spec.fields or format_spec or conversion:
            return (f"{key}: placeholder {{{name}{'!' + conversion if conversion else ''}"
                    f"{':' + format_spec if format_spec else ''}}} not allowed (allowed: "
                    f"{', '.join('{' + f + '}' for f in sorted(spec.fields)) or 'none'})")
        used.add(name)
    missing = sorted(spec.required_fields - used)
    if missing:
        return f"{key}: missing placeholder(s) {', '.join('{' + m + '}' for m in missing)}"
    absent = [marker for marker in spec.required_text if marker not in text]
    if absent:
        return f"{key}: missing required text {', '.join(repr(m) for m in absent)} (the answer parser depends on it)"
    return ""


def _read(file: Path) -> dict[str, str]:
    try:
        raw = yaml_fast.safe_load(file.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        logger.warning("Prompt overrides not read (%s): %s", file, exc)
        return {}
    section = raw.get("staging") if isinstance(raw, dict) else None
    mapping = section.get("prompt_overrides") if isinstance(section, dict) else None
    if not isinstance(mapping, dict):
        return {}
    overrides = {}
    for key, text in mapping.items():
        problem = validate_override(str(key), text)
        if problem:
            logger.warning("Prompt override ignored: %s", problem)
            continue
        overrides[str(key)] = text
    if overrides:
        logger.info("Staging engine: prompt overrides active for %s", ", ".join(sorted(overrides)))
    return overrides


def active_overrides() -> dict[str, str]:
    """The valid overrides of this process ({} on the live engine). Never raises."""
    if os.environ.get(STAGING_ENV) != "1":
        return {}
    configured = os.environ.get("CARLEGID_CONFIG")
    if not configured:
        return {}
    try:
        file = Path(os.path.expanduser(configured)).resolve()
        if file == LIVE_CONFIG.resolve():           # the project's own configuration never carries overrides
            return {}
        cache_key = (str(file), file.stat().st_mtime)
    except OSError:
        return {}
    if cache_key not in _cache:
        _cache.clear()
        _cache[cache_key] = _read(file)
    return _cache[cache_key]


def prompt_text(key: str, default: str) -> str:
    """The override of an allow-listed key on a staging engine, else the built-in text."""
    if key not in OVERRIDABLE:
        return default
    return active_overrides().get(key, default)
