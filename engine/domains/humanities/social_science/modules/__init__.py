"""
Modules of the social-science agent: each software / method is a MODULE (its tools, a playbook section, trigger
words, file formats, optional dependencies, tests) added without touching the agent's core.

    MODULE = SocialModule(key="iramuteq", label="IRaMuTeQ-like text analysis", tools=(...), triggers=(...), ...)

Built-in modules are the files listed in BUILTIN_MODULES (one per module, each exporting MODULE); a CarlEgid package
adds one at run time with engine.domains.humanities.social_science.agent.install_module(MODULE) (the agent's declaration is
rebuilt with it). The owner turns a module off with socialscience.modules_disabled: its tools then refuse, the rest
of the agent keeps working.

`programs` says which programs the module mirrors and HOW, honestly: "transparent" = CarlEgid runs the program /
library headless (the user never opens it); "partial" = the program has no headless path, so the same analysis runs
with free equivalents and its files are read / written.
"""

from __future__ import annotations

import importlib
import logging
import re
import threading
from dataclasses import dataclass
from typing import Any, Callable

from engine.domains.framework.spec import Dependency

logger = logging.getLogger(__name__)

BUILTIN_MODULES: tuple[str, ...] = (
    "engine.domains.humanities.social_science.modules.elan",
    "engine.domains.humanities.social_science.modules.iramuteq",
    "engine.domains.humanities.social_science.modules.networks",
    "engine.domains.humanities.social_science.modules.qualitative",
    "engine.domains.humanities.social_science.modules.spad",
    "engine.domains.humanities.social_science.modules.spss",
    "engine.domains.humanities.social_science.modules.statistics",
)
KEY_PATTERN = re.compile(r"^[a-z][a-z0-9_]{1,30}$")
HOW_PATTERN = re.compile(r"^(transparent|partial)\b[^:]{0,30}: \S")    # "transparent: ...", "transparent for files: ..."


@dataclass(frozen=True)
class SocialModule:
    key: str                                           # "iramuteq": socialscience.modules_disabled, social_modules
    label: str
    summary: str                                       # one sentence: what it adds
    programs: dict[str, str]                           # program -> "transparent: how" | "partial: how"
    tools: tuple[Callable[[], Any], ...] = ()          # tool classes that exist only in the agent's runs
    registered_tools: tuple[str, ...] = ()             # registered CarlEgid tools the module also relies on
    triggers: tuple[str, ...] = ()                     # Italian AND English, specific words only
    files: tuple[str, ...] = ()                        # extensions / globs offering the agent
    examples: tuple[str, ...] = ()
    dependencies: tuple[Dependency, ...] = ()
    file_formats: tuple[str, ...] = ()
    playbook: str = ""                                 # Markdown section appended to the agent's playbook


_modules: dict[str, SocialModule] = {}
_loaded = False
_lock = threading.Lock()


def validate_module(module: SocialModule, others: list[SocialModule] | None = None) -> list[str]:
    problems = []
    if not KEY_PATTERN.match(module.key or ""):
        problems.append(f"module key {module.key!r}: lower-case letters, digits and _")
    if not module.summary.strip() or not module.programs:
        problems.append(f"module {module.key}: give a summary and the programs it mirrors")
    for program, how in module.programs.items():
        if not HOW_PATTERN.match(str(how)):
            problems.append(f"module {module.key}: say 'transparent: ...' or 'partial: ...' for {program}")
    names = {factory.name for factory in module.tools}
    for other in others or []:
        if other.key == module.key:
            continue
        clash = names & {factory.name for factory in other.tools}
        if clash:
            problems.append(f"module {module.key}: tools {sorted(clash)} already in module {other.key}")
    return problems


def _load_builtin() -> None:
    global _loaded
    if _loaded:
        return
    with _lock:
        if _loaded:
            return
        for name in BUILTIN_MODULES:
            try:
                module = getattr(importlib.import_module(name), "MODULE")
                problems = validate_module(module, list(_modules.values()))
                if problems:
                    logger.warning("Social-science module %s not loaded: %s", name, "; ".join(problems))
                    continue
                _modules.setdefault(module.key, module)
            except Exception as exc:                   # one broken module never breaks the agent
                logger.warning("Social-science module %s not loaded: %s", name, exc)
        _loaded = True


def register_module(module: SocialModule) -> SocialModule:
    _load_builtin()
    problems = validate_module(module, list(_modules.values()))
    if problems:
        raise ValueError("; ".join(problems))
    with _lock:
        _modules[module.key] = module
    return module


def unregister_module(key: str) -> None:
    with _lock:
        _modules.pop(key, None)


def all_modules() -> list[SocialModule]:
    _load_builtin()
    with _lock:
        return sorted(_modules.values(), key=lambda module: module.key)


def get_module(key: str) -> SocialModule | None:
    _load_builtin()
    return _modules.get(str(key or "").strip().lower())


def disabled_keys(settings: Any) -> set[str]:
    section = getattr(settings, "socialscience", None)
    return {str(key).strip().lower() for key in (getattr(section, "modules_disabled", None) or [])}


def module_enabled(key: str, settings: Any) -> bool:
    return key not in disabled_keys(settings)


def module_of_tool(name: str) -> SocialModule | None:
    for module in all_modules():
        if any(factory.name == name for factory in module.tools):
            return module
    return None
