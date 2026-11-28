"""
CarlEgid's features and profiles (I217 M2): which parts of the engine run (features.profile / custom / disabled),
decided here without importing any of them — engine.core imports nothing, so every package may ask
(`active(settings)`). What each feature contributes: its HTTP routers in engine/app/features.py, its tools in
engine/tools/framework/catalogue.py; the domain agents follow the "agents" feature; its Python packages in
engine/core/feature_packages.py (I217 M6): a feature whose required package is not installed is unavailable, left
out of the running ones and named by problems() (never core). A tool or tool class of another package that belongs to
a feature of its own says so with a class attribute `requires_feature` (the fine-tuning tools: "finetuning"); gated()
keeps only those whose feature runs. A prompt text that names them (a domain agent's playbook) marks that part as a
feature block, which feature_blocks() keeps only while the feature runs.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

PROFILES = ("full", "minimal", "coding", "custom")


@dataclass(frozen=True)
class Feature:
    name: str
    label: str
    summary: str
    profiles: tuple[str, ...]                 # the profiles (besides full and custom choices) that include it


# --------------------------------------------------------------------------- #
# The features
# --------------------------------------------------------------------------- #

_ALL = ("full",)
_CODING = ("full", "coding")
_EVERY = ("full", "minimal", "coding", "custom")

FEATURES: dict[str, Feature] = {feature.name: feature for feature in (
    Feature("core", "Chat", "chat, history, files, tasks, runs and traces, permissions, health, behaviour profiles",
            _EVERY),
    Feature("memory", "Memory", "long-term memory, learning proposals, project memory", _CODING),
    Feature("knowledge", "Documents", "document search (RAG) and projects", _CODING),
    Feature("coding", "Coding", "code tools, editor, canvas, git, Arena, sandbox network, packages, forge watch",
            _CODING),
    Feature("documents", "Documents and formats", "documents, spreadsheets, LaTeX and the many file formats", _ALL),
    Feature("desktop", "Desktop control", "screenshots, mouse, keyboard, volume, sensors", _ALL),
    Feature("voice", "Voice", "speech to text, text to speech, personas, record mode", _ALL),
    Feature("media", "Media", "images, videos, media player, medical images, song generator", _ALL),
    Feature("cameras", "Cameras", "camera mode and security cameras", _ALL),
    Feature("home", "Home Assistant", "the Home Assistant agent's connection", _ALL),
    Feature("browser", "Browser extension", "\"Explain with CarlEgid\" from the browser", _ALL),
    Feature("api", "OpenAI / Anthropic API", "the /v1 compatible API, its keys and triggers", _ALL),
    Feature("channels", "Channels", "Telegram, Discord, Matrix, Signal, email, remote use, push, shared links", _ALL),
    Feature("automations", "Automations", "calendar, automations, nightly batch, briefing, webhooks", _ALL),
    Feature("agents", "Agents", "the domain agents, custom agents, saved prompts, recipes, news sources", _ALL),
    Feature("mcp", "MCP server", "`carlegid mcp-serve`: CarlEgid's tools for MCP clients", _ALL),
    Feature("backends", "Optional backends", "llama.cpp server, directional steering", _ALL),
    Feature("finetuning", "Fine-tuning", "LoRA / QLoRA fine-tuning runs of local models (finetune_read, finetune_run, "
            "their resumable runs and results; the training itself runs in the training Python)", _ALL),
)}


# --------------------------------------------------------------------------- #
# Which features run
# --------------------------------------------------------------------------- #

def _options(settings: Any) -> tuple[str, list[str], list[str]]:
    features = getattr(settings, "features", None)
    profile = str(getattr(features, "profile", "full") or "full").strip().lower()
    return profile, list(getattr(features, "custom", None) or []), list(getattr(features, "disabled", None) or [])


def problems(settings: Any) -> list[str]:
    """Unknown profile or feature names (the doctor shows them; the engine then runs as `full` / ignores them)."""
    profile, custom, disabled = _options(settings)
    found = [] if profile in PROFILES else [f"features.profile: unknown profile {profile!r} (one of {', '.join(PROFILES)})"]
    found += [f"features.{key}: unknown feature {name!r}" for key, names in (("custom", custom), ("disabled", disabled))
              for name in names if name not in FEATURES]
    found += ["features.disabled: \"core\" cannot be turned off"] if "core" in disabled else []
    from engine.core.feature_packages import unavailable

    found += [f"features: {name!r} is not available here, missing {', '.join(lacking)} "
              f"(scripts/install/install_engine.sh installs the packages of the full profile)"
              for name, lacking in sorted(unavailable(_chosen(settings)).items())]
    return found


def _chosen(settings: Any) -> set[str]:
    """The profile's features, plus `custom` for profile custom, minus `disabled` (never core)."""
    profile, custom, disabled = _options(settings)
    if profile not in PROFILES or profile == "full":
        chosen = set(FEATURES)
    elif profile == "custom":
        chosen = {"core"} | {name for name in custom if name in FEATURES}
    else:
        chosen = {name for name, feature in FEATURES.items() if profile in feature.profiles}
    return chosen - (set(disabled) - {"core"})


def active(settings: Any) -> set[str]:
    """
    The names of the features that run: the profile's, plus `custom` for profile custom, minus `disabled` (never
    core), minus those whose required package is not installed here (feature_packages.unavailable: probed once).
    """
    from engine.core.feature_packages import unavailable

    chosen = _chosen(settings)
    return chosen - (set(unavailable(chosen)) - {"core"})


def profile(settings: Any) -> str:
    """The profile in use (an unknown name runs as full)."""
    name = _options(settings)[0]
    return name if name in PROFILES else "full"


def gated(items: Any, settings: Any) -> list:
    """The items (tool classes or instances) whose `requires_feature` (a name), when they declare one, runs here."""
    running = active(settings)
    return [item for item in items
            if not isinstance(feature := getattr(item, "requires_feature", None), str) or feature in running]


_BLOCK = re.compile(r"^<!-- feature: ([\w-]+) -->\n(.*?)^<!-- /feature -->(?:\n|$)", re.M | re.S)


def feature_blocks(text: str, settings: Any) -> str:
    """
    A prompt text with its feature blocks (lines between `<!-- feature: <name> -->` and `<!-- /feature -->`, each
    marker on a line of its own): kept without the two markers while <name> runs (the text is then byte-identical to
    the one without blocks), left out otherwise, so the text never names a tool that is not offered.
    """
    if "<!-- feature: " not in text:
        return text
    running = active(settings)
    return _BLOCK.sub(lambda found: found.group(2) if found.group(1) in running else "", text)
