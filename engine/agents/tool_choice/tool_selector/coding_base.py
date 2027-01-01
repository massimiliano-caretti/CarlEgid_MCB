"""
The compact tool base of a coding turn (agent.coding_lean_tools) and the keyword guard (agent.coding_keyword_guard).

On qwen3-coder:30b generation slows down with the prompt length, and the 30 schemas of CODING_TOOLS are about 40% of
it. With agent.coding_lean_tools the base is the lean set plus find_tools; what is left out stays callable by name
(the loop's hidden tools, loop_run.keep_coding_callable) and reachable with find_tools. A project large enough to
need a search agent keeps explore.

The keyword table matches words of a request, so in a coding turn the identifiers of the code it quotes must not
count: test_due_on_sunday is a name, not an appointment.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from engine.agents.strategy.harness_profile import LEAN_TOOLS
from engine.core import foreign_dirs

LARGE_PROJECT_FILES = 30         # source files from which a project gets explore
MAX_DIRS_SCANNED = 400           # the count stops here: a project this wide is large
MAX_KEYWORD_EXTRAS = 2           # keyword tools beyond the base in a guarded coding turn
SOURCE_SUFFIXES = frozenset({".py", ".js", ".jsx", ".ts", ".tsx", ".go", ".rs", ".java", ".c", ".h", ".cc", ".cpp",
                             ".hpp", ".cs", ".rb", ".php", ".swift", ".kt", ".scala", ".jl", ".lua", ".sh", ".mjs"})
SKIPPED_DIRS = frozenset({".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build", "target"})
# Quoted code, paths and test ids, snake_case and camelCase names
IDENTIFIERS = re.compile(r"`[^`\n]*`|\S*(?:/|\\|::)\S*|\b\w+(?:_\w+)+\b|\b[a-z]+[A-Z]\w*\b")


def compact_base(coding_tools: tuple[str, ...], large_project: bool = False) -> tuple[str, ...]:
    """CODING_TOOLS reduced to the lean set and find_tools (explore too in a large project), in the same order."""
    kept = {"find_tools", *LEAN_TOOLS, *(("explore",) if large_project else ())}
    return tuple(name for name in coding_tools if name in kept)


def lean_wanted(agent, model) -> bool:
    """The compact base for this coding turn: agent.coding_lean_tools, or agent.coding_lean_tools_small with a model of
    size class small (<= assist_small_max_b, 14B: plan 2026-12-13 G1.11, fewer schemas for a 9B to choose among)."""
    if getattr(agent, "coding_lean_tools", False):
        return True
    if not getattr(agent, "coding_lean_tools_small", False) or model is None:
        return False
    from engine.llm.catalogue.model_profile import SMALL, profile_of
    try:
        return profile_of(model, agent).size_class == SMALL
    except Exception:                                  # an unknown model: the base as configured
        return False


def is_large_project(root: Path | str | None) -> bool:
    """At least LARGE_PROJECT_FILES source files under root (bounded scan; False without a project)."""
    if not root:
        return False
    found = 0
    for visited, (_, directories, files) in enumerate(foreign_dirs.walk(root)):
        directories[:] = [name for name in directories if name not in SKIPPED_DIRS]
        found += sum(1 for name in files if os.path.splitext(name)[1].lower() in SOURCE_SUFFIXES)
        if found >= LARGE_PROJECT_FILES or visited >= MAX_DIRS_SCANNED:
            return True
    return False


def without_identifiers(request_text: str) -> str:
    """The request, lower-cased, without what names code: the text the keyword table may match in a coding turn."""
    return IDENTIFIERS.sub(" ", request_text).lower()
