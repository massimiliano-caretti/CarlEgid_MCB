"""
Project context of the delegated coder (specialist_runner.py, agent "coder"; the Arena and team runners run it too).

A coding turn of the main loop reads the project before it writes: the coding method (CODING_MODE, its EDIT step
naming the edit tools of the model's edit format), the tool-use examples of small models, the project notes
(CarlEgid.md / AGENTS.md / CLAUDE.md with the detected profile and the confirmed knowledge digest; instruction files
reach coding turns only, and a delegated coder run is one by construction) and the repo map. The delegated coder used
to get its role prompt and the workspace only: no conventions, no commands, no map of the project it was editing.

extend() appends the same sections, in the main loop's order and with the same size caps, to the coder's system
prompt. A sub-run is a fresh context (no prompt cache to protect); within one run the prompt is fixed at its start.
agent.coder_project_context: false = the role prompt only, byte for byte as before. Nothing here ever raises: a
section that cannot be built is left out and the run starts.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any

from engine.core.service_views import ModelAccess, SettingsView

logger = logging.getLogger(__name__)

SETTING = "coder_project_context"
CODER = "coder"


def enabled(settings: Any) -> bool:
    return bool(getattr(getattr(settings, "agent", None), SETTING, True))


async def extend(system_prompt: str, task: str, model: Any, tools: list, context: Any, services: ModelAccess) -> str:
    """The coder's system prompt with the coding method, the examples, the project notes and the repo map appended."""
    stable, ranked = await extend_parts(system_prompt, task, model, tools, context, services)
    return "\n\n".join(part for part in (stable, ranked) if part)


async def extend_parts(system_prompt: str, task: str, model: Any, tools: list, context: Any,
                       services: ModelAccess) -> tuple[str, str]:
    """(the system prompt with the sections that do not depend on the task, the repo map ranked for the task): RT-7's
    agent.stable_agent_prefix puts the second in the run's note, so the instructions open every run the same way."""
    if not enabled(getattr(services, "settings", None)):
        return system_prompt, ""
    try:
        sections = await _sections(task, model, tools, context, services)
    except Exception as exc:                                 # a help: the run starts with the role prompt as before
        logger.warning("Project context of the coder not built: %s", exc)
        return system_prompt, ""
    ranked = sections.pop() if getattr(context, "project_root", None) is not None else ""
    return "\n\n".join([system_prompt, *[section for section in sections if section]]), ranked


async def _sections(task: str, model: Any, tools: list, context: Any, services: ModelAccess) -> list[str]:
    """The sections in order; with an open project the last one is the repo map ranked for the task."""
    from engine.agents.prompts.prompt_fragments import coding_fragment_section
    from engine.agents.prompts.prompts import CODING_MODE, labelled, project_rules_label, with_edit_tools
    from engine.agents.tool_choice.few_shot import few_shot_section
    from engine.llm.catalogue import model_card, model_families

    agent = getattr(services.settings, "agent", None)
    sections = [with_edit_tools(CODING_MODE, edit_tools_of(model, tools, services)),
                coding_fragment_section(getattr(agent, "coding_prompt_fragment", ""))]
    # Small or measured-weak model: the examples of correct tool use, gated exactly like the main loop
    family = model_families.profile_for(model, services.settings)
    measured = await model_card.measured_weak(services, getattr(model, "name", ""))
    sections.append(few_shot_section(model, True, float(getattr(agent, "few_shot_max_params_b", 0) or 0),
                                     family.few_shot_rules, measured.weak))
    root = getattr(context, "project_root", None)
    if root is None:                                         # no open project: the workspace has no notes or map
        return sections
    sections += await asyncio.gather(_notes(Path(root), labelled, project_rules_label),
                                     _repo_map(Path(root), task, model, services))
    return sections


def edit_tools_of(model: Any, tools: list, services: SettingsView) -> tuple[str, ...]:
    """
    The edit tools of the model's edit format (engine/coding/assist/edit_format.py) that the coder really has: the
    EDIT step names those. () when the format cannot be decided (the method text as written).
    """
    from engine.coding.assist.edit_format import decide_for_model

    offered = {getattr(tool, "name", "") for tool in tools}
    return tuple(name for name in decide_for_model(services, model).tools if name in offered)


async def _notes(root: Path, labelled, project_rules_label) -> str:
    """CarlEgid.md / AGENTS.md / CLAUDE.md, the detected profile and the knowledge digest, labelled as in the main loop."""
    from engine.coding.workspace.project import project_notes_section

    try:
        notes = await asyncio.to_thread(project_notes_section, root)
    except Exception as exc:
        logger.warning("Project notes of the coder not read: %s", exc)
        return ""
    return labelled(notes, project_rules_label(notes)) if notes else ""


async def _repo_map(root: Path, task: str, model: Any, services: ModelAccess) -> str:
    """The repo map ranked for the task, within the share of the context window the main loop grants it."""
    from engine.agents.loop.context_budget import DEFAULT_SHARE, budget_tokens, shorten
    from engine.coding.analysis.code_map import repo_map

    try:
        text = await asyncio.to_thread(repo_map, root, task)
    except Exception as exc:
        logger.warning("Repo map of the coder not built: %s", exc)
        return ""
    if not text:
        return ""
    share = float(getattr(getattr(services.settings, "agent", None), "context_budget_share", DEFAULT_SHARE) or 0)
    window = int(services.context_builder.context_window(model) or 0)
    return shorten(text, budget_tokens(window, share)) if share > 0 and window > 0 else text
