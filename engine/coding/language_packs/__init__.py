"""
Language packs of the coding turns: what one programming language adds to the main coding turn of a project in that
language (instead of a separate sub-agent: the review, the evidence, undo, VS Code and Arena stay in the main turn).

A pack is chosen ONCE per chat, at its first coding turn on a project (sticky like the edit format: the tool list and
the prompt stay stable for the prompt cache); it is decided again only when the chat's project changes. A pack gives:

  tools          registered tools added to the coding turns of that project (keyword-only tools: no other turn sees them)
  note           a few lines for the turn note, once per chat (with the environment facts: never the stable prompt)
  project_tools  tools added for SOME projects of the language (e.g. python_session for a notebook / data project),
                 decided with the pack and kept for the chat
  keyword_tools  (pattern, tools) offered from the turn whose request matches the pattern, then kept for the chat (the
                 list only grows, like the sticky tools of the selector)
  own_tools      tools that only make sense in this language: with the pack's drop_elsewhere setting on they leave the
                 coding turns of a project recognised as another language (foreign); off = nothing is dropped
  search         where the online solution search (engine/tools/python_dev_tools.SolutionSearchTool) looks for this
                 language: Stack Exchange tag, documentation sites, package registry

A project no pack recognises gets nothing: its tools and prompts are byte-identical to a CarlEgid without packs.
Packs today, in this order of detection: julia (engine/coding/language_packs/julia.py); the main-language packs
(census.py decides the project's main language; toolchains.py, pack_kit.py): javascript (JS / TS + web), sql, jvm,
cfamily (C / C++), dotnet, go, rust, php, ruby, shell, dart, r; python (engine/coding/language_packs/python.py).
More languages register the same way (register()).
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections import OrderedDict
from dataclasses import dataclass, field
from importlib import import_module
from pathlib import Path
from typing import Any, Callable
from engine.core.service_views import SettingsView, ToolCatalogue

logger = logging.getLogger(__name__)

MAX_TRACKED_CHATS = 500


@dataclass(frozen=True)
class SearchSpec:
    """Where the online solution search looks for one language (all public, free, declared online each time)."""
    language: str                               # words added to the web queries ("python")
    stack_tag: str                              # Stack Overflow tag ("python")
    docs_sites: tuple[str, ...] = ()            # official documentation sites (site: filters of the web search)
    registry: str = ""                          # package registry with a JSON API ("pypi")


@dataclass(frozen=True)
class LanguagePack:
    name: str                                   # "julia"
    label: str                                  # "Julia"
    detect: Callable[[Path], bool]              # the project is in this language (cheap, from its files)
    tools: tuple[str, ...]                      # registered tools added to the coding turns
    note: Callable[[Path, Any], str]            # (project root, settings) -> the turn note ("" = none)
    enabled: Callable[[Any], bool] = lambda settings: True   # the pack's setting
    project_tools: Callable[[Path, Any], tuple[str, ...]] | None = None   # (root, settings) -> tools for this project
    keyword_tools: tuple[tuple[str, tuple[str, ...]], ...] = ()          # (regex on the lower-cased request, tools)
    own_tools: tuple[str, ...] = ()             # tools of this language only (dropped elsewhere when drop_elsewhere)
    drop_elsewhere: Callable[[Any], bool] = lambda settings: False
    foreign: Callable[[Path], bool] = lambda root: False                 # the project is clearly in another language
    search: SearchSpec | None = None


@dataclass
class ChatPack:
    """What one chat decided at its first coding turn on a project (kept until the project changes)."""
    root: str
    name: str                                   # the pack ("" = none)
    project_tools: tuple[str, ...] = ()
    dropped: tuple[str, ...] = ()               # own tools of other packs left out (their drop_elsewhere on)
    added: list[str] = field(default_factory=list)   # keyword tools offered so far in this chat
    note: str | None = None                     # the pack's turn note, built once per chat (None = not built yet)


_packs: list[LanguagePack] = []
_chats: "OrderedDict[str, ChatPack]" = OrderedDict()            # chat -> its decision
_loaded = False


def register(pack: LanguagePack) -> LanguagePack:
    """Adds (or replaces) a pack; the order of registration is the order of detection."""
    _builtin()
    global _packs
    _packs = [p for p in _packs if p.name != pack.name] + [pack]
    return pack


def _builtin() -> None:
    global _loaded
    if _loaded:
        return
    _loaded = True
    from engine.coding.language_packs.julia import PACK as JULIA
    from engine.coding.language_packs.python import PACK as PYTHON
    _packs.append(JULIA)
    # Packs of the main language of a project, before Python: census.primary_language never gives them a project whose
    # code is mostly Python, and a JS / Go / ... project with a helper requirements.txt stays theirs
    for module in ("javascript", "sql", "jvm", "cfamily", "dotnet", "go", "rust", "php", "ruby", "shell", "dart", "r"):
        _packs.append(import_module(f"{__name__}.{module}").PACK)
    _packs.append(PYTHON)


def packs() -> list[LanguagePack]:
    _builtin()
    return list(_packs)


def get(name: str) -> LanguagePack | None:
    return next((pack for pack in packs() if pack.name == name), None)


def decide(root: Path | None, settings: Any) -> LanguagePack | None:
    """The pack of a project (None: no pack, the turn as without packs)."""
    if root is None:
        return None
    for pack in packs():
        try:
            if pack.enabled(settings) and pack.detect(Path(root)):
                return pack
        except Exception as exc:                  # a pack never breaks a turn
            logger.warning("Language pack %s not decided: %s", pack.name, exc)
    return None


def _decide_chat(root: Path, settings: Any) -> ChatPack:
    pack = decide(root, settings)
    project_tools: tuple[str, ...] = ()
    if pack is not None and pack.project_tools is not None:
        try:
            project_tools = tuple(pack.project_tools(Path(root), settings))
        except Exception as exc:
            logger.warning("Project tools of the %s language pack not decided: %s", pack.name, exc)
    dropped: list[str] = []
    for other in packs():
        if other is pack or not other.own_tools:
            continue
        try:
            if other.enabled(settings) and other.drop_elsewhere(settings) and other.foreign(Path(root)):
                dropped += [name for name in other.own_tools if name not in dropped]
        except Exception as exc:
            logger.warning("Language pack %s: foreign project not decided: %s", other.name, exc)
    return ChatPack(str(root), pack.name if pack else "", project_tools, tuple(dropped))


async def for_chat(services: SettingsView, conversation_id: str, root: Path | None) -> LanguagePack | None:
    """The chat's pack, decided at its first coding turn on this project and kept for the chat."""
    if root is None:
        return None
    key = str(root)
    known = _chats.get(conversation_id)
    if known is None or known.root != key:
        known = await asyncio.to_thread(_decide_chat, root, getattr(services, "settings", None))
        _chats[conversation_id] = known
        while len(_chats) > MAX_TRACKED_CHATS:
            _chats.popitem(last=False)
    _chats.move_to_end(conversation_id)
    pack = get(known.name) if known.name else None
    return pack if pack is not None and pack.enabled(getattr(services, "settings", None)) else None


def chat_pack(conversation_id: str) -> ChatPack | None:
    """The chat's decision (None before its first coding turn on a project)."""
    return _chats.get(conversation_id)


def forget(conversation_id: str) -> None:
    _chats.pop(conversation_id, None)


def with_pack_tools(services: ToolCatalogue, tools: list, pack: LanguagePack | None, computer_access: bool,
                    conversation_id: str = "", request_text: str = "") -> list:
    """
    The turn's tools plus the pack's (appended in the pack's order, once; the code tools need computer access): its
    tools, the project's tools, the keyword tools matched now or earlier in the chat. The own tools of other packs are
    left out when the chat's decision dropped them. No pack and nothing dropped: `tools` itself.
    """
    state = _chats.get(conversation_id) if conversation_id else None
    dropped = set(state.dropped) if state is not None else set()
    if dropped:
        tools = [tool for tool in tools if tool.name not in dropped]
    if pack is None:
        return tools
    from engine.tools.framework.registry import COMPUTER_ACCESS_GROUPS

    names = list(pack.tools)
    if state is not None and state.name == pack.name:
        names += [n for n in state.project_tools if n not in names]
        lowered = (request_text or "").lower()
        for pattern, matched in pack.keyword_tools:
            if lowered and re.search(pattern, lowered):
                state.added += [n for n in matched if n not in state.added]
        names += [n for n in state.added if n not in names]
    present = {tool.name for tool in tools}
    added = []
    for name in names:
        tool = services.tools.get(name)
        if tool is None or name in present or (not computer_access and tool.group in COMPUTER_ACCESS_GROUPS):
            continue
        added.append(tool)
        present.add(name)
    return [*tools, *added] if added else tools


def pack_note(pack: LanguagePack | None, root: Path | None, settings: Any) -> str:
    if pack is None or root is None:
        return ""
    try:
        return pack.note(Path(root), settings)
    except Exception as exc:
        logger.warning("Note of the %s language pack not built: %s", pack.name, exc)
        return ""


def chat_pack_note(conversation_id: str, pack: LanguagePack | None, root: Path | None, settings: Any) -> str:
    """
    pack_note, built once per chat and kept on its ChatPack (the note probes the toolchain: running it at every coding
    turn would only repeat the same text). A chat without a decision for this pack and root builds it every time; a
    failed build is not kept (the next turn tries again).
    """
    state = _chats.get(conversation_id)
    if pack is None or root is None or state is None or state.name != pack.name or state.root != str(root):
        return pack_note(pack, root, settings)
    if state.note is None:
        try:
            state.note = pack.note(Path(root), settings)
        except Exception as exc:
            logger.warning("Note of the %s language pack not built: %s", pack.name, exc)
            return ""
    return state.note
