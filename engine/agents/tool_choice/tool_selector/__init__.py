"""
Dynamic selection of the tools to offer to the model at every turn.

The definitions of all the tools together take about 10,000 tokens: too many
for the context window (which can drop to 8,192 when VRAM is scarce).
So at every turn the model receives:
  1. a CORE of tools that are always useful
  2. the tools RELEVANT to the request: keywords + semantic similarity
     (embeddings of the descriptions, computed once and kept in a cache)
  3. the `find_tools` meta-tool, with which it can search for and enable other tools
     halfway through the work (like the deferred loading of tools in Claude Code)
  4. in coding requests, all the tools for code

The choice is "sticky" per chat: if the relevant tools are already among
those offered before, the same list is reused in the same order. The tool
definitions sit at the beginning of the prompt: if they stay identical Ollama reuses the
cache of the whole conversation instead of processing it again at every message.
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: keywords, selector. Every name of the old module stays importable from here: its
# imports, then its definitions (re-exports).
import asyncio
import hashlib
import logging
import re
from collections import OrderedDict
from pathlib import Path
from typing import Any, Callable

import numpy as np

from engine.agents.intent.detectors import LINK_OBJECT, VERIFY_DEMAND
from engine.agents.tool_choice import embedding_cache, tool_search, tool_stability
from engine.llm.backends import embedding_prompts
from engine.llm.backends.ollama_client import OllamaClient
from engine.tools.framework.base import Tool
from engine.tools.framework.registry import ToolRegistry

from engine.agents.tool_choice.tool_selector.keywords import (
    KEYWORD_ONLY_TOOLS,
    MAX_MATCH_CACHE,
    OPTIONAL_KEYWORD_TOOLS,
    _COMPILED,
    _keyword_matches,
    compiled,
    keyword_tool_names,
)
from engine.agents.tool_choice.tool_selector.selector import (
    CODING_TOOLS,
    CORE_TOOLS,
    EXTRAS_CORE,
    EXTRAS_FULL,
    EXTRAS_MODES,
    LEAN_CORE_TOOLS,
    LEAN_OUT,
    MAX_EXTRA_TOOLS,
    MAX_EXTRA_TOOLS_CODING,
    MAX_STICKY_EXTRA,
    MAX_TRACKED_CHATS,
    MIN_SIMILARITY,
    PER_CHAT_STATE,
    QUERY_CHARS,
    ToolSelector,
    core_tools,
    extras_mode,
    logger,
)


# Names that tests patch: they live in ONE module (the one that defines them) and are always read from it, so a
# patch of that module is seen by every reader, here included (`from <this package> import name` reads it at call
# time through __getattr__).
_PATCHED = {
    "KEYWORD_TOOLS": "keywords",
}


def __getattr__(name):
    if name in _PATCHED:
        import importlib
        return getattr(importlib.import_module(f"{__name__}.{_PATCHED[name]}"), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    return sorted(set(globals()) | set(_PATCHED))
