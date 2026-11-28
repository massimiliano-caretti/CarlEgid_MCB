"""
Shared parts of the language packs built on the project census (engine/coding/language_packs/census.py) and the
toolchains (toolchains.py): the pack's setting, its detection, the "tools on this computer" line and the turn note.

    PACK = make_pack("go", "Go", facts, rules=("...",))

  facts(root) -> list[str]   short facts read from the project's files (manifests, configs): never a process run
  rules                      one or two lines of the language's working rules for the coding turn
  extra_tools                registered tools the pack adds besides lang_check
  search                     where solution_search (engine/tools/code/python_dev/, shared with the Python pack)
                             looks for this language: Stack Overflow tag, official docs; offered, as in the Python
                             pack, from the turn whose request asks to look for a solution online, then kept

The note (once per chat, in the turn note, never in the stable prompt) is at most about ten lines: the title, the
facts, which of the language's programs are installed here (the best free one per OS; missing ones with the install
command for THIS operating system: CarlEgid never installs them itself), how to use the pack's tools, the rules.
Setting: langpacks.enabled (all the packs of this kind) and langpacks.disabled (names of single packs turned off).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Callable

from engine.coding.language_packs import LanguagePack, SearchSpec

BASE_TOOLS = ("lang_check",)
MAX_MISSING = 5
TOOLS_LINE = ("- lang_check: lint / format_check / build / audit (online, asks first) / status; results come from these "
              "programs, never estimated. Online solutions (solution_search, when asked): untrusted until the tests "
              "pass; cite them, check the licence.")


def settings_of(settings: Any) -> Any:
    return getattr(settings, "langpacks", None)


def pack_enabled(name: str) -> Callable[[Any], bool]:
    def enabled(settings: Any) -> bool:
        config = settings_of(settings)
        if config is None:
            return True
        disabled = {str(item).strip().lower() for item in (getattr(config, "disabled", None) or [])}
        return bool(getattr(config, "enabled", True)) and name not in disabled
    return enabled


def detector(name: str) -> Callable[[Path], bool]:
    def detect(root: Path) -> bool:
        from engine.coding.language_packs.census import is_language
        return is_language(root, name)
    return detect


def read_text(path: Path, limit: int = 400_000) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")[:limit]
    except OSError:
        return ""


def read_json(path: Path) -> dict:
    """A JSON file, tolerant of the comments and trailing commas of tsconfig / jsconfig ({} when unreadable)."""
    text = read_text(path)
    if not text:
        return {}
    try:
        data = json.loads(text)
    except ValueError:
        cleaned = re.sub(r"//[^\n]*|/\*.*?\*/", "", text, flags=re.DOTALL)
        cleaned = re.sub(r",(\s*[}\]])", r"\1", cleaned)
        try:
            data = json.loads(cleaned)
        except ValueError:
            return {}
    return data if isinstance(data, dict) else {}


def read_toml(path: Path) -> dict:
    import tomllib
    try:
        return tomllib.loads(read_text(path))
    except (tomllib.TOMLDecodeError, ValueError):
        return {}


def joined(items, limit: int = 8) -> str:
    items = [str(item) for item in items if item]
    return ", ".join(items[:limit]) + (f" (+{len(items) - limit})" if len(items) > limit else "")


def relevant_keys(name: str, root: Path) -> set[str]:
    """The programs this project would use: the language's runtime (its first dependency) and the tools of the
    offline checks that apply to it (a configured linter, the formatter in its devDependencies...)."""
    from engine.coding.language_packs.toolchains import CHECKS, DEPENDENCIES

    keys = {DEPENDENCIES[name][0].key} if DEPENDENCIES.get(name) else set()
    for checks in CHECKS.get(name, {}).values():
        for check in checks:
            try:
                if check.dependency and not check.online and (check.when is None or check.when(root)):
                    keys.add(check.dependency)
            except Exception:                      # a condition never breaks the note
                continue
    return keys


def tools_line(name: str, root: Path, settings: Any) -> str:
    """Installed / missing programs of the language on this computer (missing: the command for this OS)."""
    from engine.domains.framework.dependencies import OS_LABELS, applies, check, current_os, install_command
    from engine.domains.framework.spec import PROGRAM
    from engine.coding.language_packs.toolchains import DEPENDENCIES, find_program

    deps = [dep for dep in DEPENDENCIES.get(name, ()) if applies(dep)]
    wanted = relevant_keys(name, root)
    installed, missing = [], []
    others = [dep for dep in deps if dep.kind != PROGRAM]
    status = {s.dependency.key: s.installed for s in check(others, settings)} if others else {}
    for dep in deps:
        found = bool(find_program(dep.target, root)) if dep.kind == PROGRAM else status.get(dep.key, False)
        if found:
            installed.append(dep)
        elif dep.key in wanted:                   # missing AND this project would use it (the rest: action=status)
            missing.append(dep)
    lines = []
    if installed:
        lines.append(f"- Installed here ({OS_LABELS.get(current_os(), current_os())}): "
                     f"{joined([dep.label for dep in installed], 10)}.")
    if missing:
        hints = [f"{dep.label} (`{install_command(dep)}`)" if install_command(dep) else dep.label
                 for dep in missing[:MAX_MISSING]]
        more = f" and {len(missing) - MAX_MISSING} more (lang_check action=status)" if len(missing) > MAX_MISSING else ""
        lines.append(f"- Not installed: {'; '.join(hints)}{more} — only with the user's OK, never installed by you.")
    return "\n".join(lines)


def make_pack(name: str, label: str, facts: Callable[[Path], list[str]], rules: tuple[str, ...] = (),
              extra_tools: tuple[str, ...] = (), search: SearchSpec | None = None) -> LanguagePack:
    title = f"## {label} project (language pack)"

    def note(root: Path, settings: Any) -> str:
        lines = [title]
        try:
            lines += [f"- {fact}" for fact in facts(root) if fact]
        except Exception:                          # a fact never breaks the note
            pass
        toolchain = tools_line(name, root, settings)
        if toolchain:
            lines.append(toolchain)
        lines.append(TOOLS_LINE)
        lines += [f"- {rule}" for rule in rules]
        return "\n".join(lines)

    from engine.coding.language_packs.python import SEARCH_KEYWORDS

    return LanguagePack(name, label, detector(name), (*BASE_TOOLS, *extra_tools), note, pack_enabled(name),
                        keyword_tools=((SEARCH_KEYWORDS, ("solution_search",)),), search=search)
