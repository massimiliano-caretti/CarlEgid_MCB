"""
What the prompt of a PROGRAM turn steers toward (fix 3 of the quality-gap study of 2026-11-25,
docs/research/2026-11-25-quality-gap-vs-unsloth-studio.md): three switches, all OFF until the owner's A/B.

A program turn is a program request or a follow-up of its task (turn.program_request, engine/coding/turn/
program_request.py and program_task.py), never coding mode, never a plan; every other turn is untouched. The study
found three things in CarlEgid's request that pull a "draw it in python" away from one careful script:

  agent.program_request_soft_image_guide   the tool guide's "To create images use generate_image" and the "images"
                                           instruction pack (a generate_image procedure) the request's words load:
                                           the pack is not loaded, and the turn note says the picture is drawn by
                                           running code (SOFT_IMAGE_NOTE)
  agent.program_request_no_concise         the Conversational style's "Be concise" and the working method's "answer
                                           ... concisely": the turn note says they do not apply (NO_CONCISE_NOTE)
  agent.program_request_small_toolset      the ~17 tool schemas (~3.5k tokens) become SMALL_TOOLSET (the code tools,
                                           show / look, three file tools and find_tools, so any other tool can still
                                           be enabled)

Prompt cache: the tool guide and the style live in the STABLE system prompt, a per-chat snapshot (D85) shared by
every turn of the chat. Editing it for one turn would change the first bytes of the request: the whole chat read
again, twice (into the program turn and back out of it). The two notes go in the TURN NOTE instead, rendered after the
person's message and fixed for the turn, so the cached prefix (system prompt and history) is reused unchanged; a
later turn sees the note where it was, as every turn note. The tool set changes the request's tool definitions, which
the templates render before the messages: a program turn with the small set reads its prompt again once, and the next
ordinary turn once more (measured in the report of the change; it is why it is an A/B).

The same transforms for the ablation harness (scripts/bench/qgap_ablation.py builds its arms from traced requests):
steered_context(text, soft_image, no_concise) and small_schemas(schemas), pure.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from engine.core.service_views import ToolCatalogue

SOFT_IMAGE = "program_request_soft_image_guide"
NO_CONCISE = "program_request_no_concise"
SMALL_TOOLSET = "program_request_small_toolset"
SOFT_IMAGE_NOTE = ("[Program request] The picture asked for is drawn by WRITING AND RUNNING CODE (run_python), never "
                   "with generate_image: \"To create images use generate_image\" is for a picture made by the image "
                   "model, not for this one.")
NO_CONCISE_NOTE = ("[Program request] \"Be concise\" and \"answer concisely\" do not apply to this answer: take the room "
                   "the program needs (one complete, careful script, run and checked), then say what it made.")
IMAGE_PACK = "images"
SMALL_TOOLS = ("run_python", "python_session", "show_to_user", "analyze_image", "read_file", "write_file",
               "list_directory", "find_tools")
PACK_HEADING = "## Specialised instructions for this job: "


def _on(settings: Any, name: str) -> bool:
    return getattr(getattr(settings, "agent", None), name, False) is True


def applies(turn: Any) -> bool:
    """A program turn outside coding mode and plan mode."""
    return bool(getattr(turn, "program_request", False)) and not getattr(turn, "coding_task", False) \
        and not getattr(turn, "plan_turn", False)


# --------------------------------------------------------------------------- #
# The turn's hooks
# --------------------------------------------------------------------------- #

def notes(settings: Any, turn: Any) -> list[str]:
    """The turn-note lines of the switches that are on ([] for any other turn)."""
    if not applies(turn):
        return []
    return [note for name, note in ((SOFT_IMAGE, SOFT_IMAGE_NOTE), (NO_CONCISE, NO_CONCISE_NOTE)) if _on(settings, name)]


def packs(settings: Any, turn: Any, matched: list) -> list:
    """The instruction packs of the turn without the generate_image procedure (soft image guide on, program turn)."""
    if not (matched and applies(turn) and _on(settings, SOFT_IMAGE)):
        return matched
    return [pack for pack in matched if getattr(pack, "name", "") != IMAGE_PACK]


def toolset(services: ToolCatalogue, turn: Any) -> list:
    """The turn's tools: SMALL_TOOLS (those the person may use) for a program turn with the switch on, else as they are.
    A custom assistant's or agent's list, fixed tools and a model without tools are never changed."""
    if not (applies(turn) and _on(services.settings, SMALL_TOOLSET)) or getattr(turn, "narrowed", False) \
            or getattr(turn.request, "fixed_tools", None) is not None or not turn.model.has_tools:
        return turn.tools
    allowed = {tool.name: tool for tool in services.tools.select(computer_access=turn.tool_context.computer_access)}
    small = [allowed[name] for name in SMALL_TOOLS if name in allowed]
    return small or turn.tools


# --------------------------------------------------------------------------- #
# The same transforms on a traced request (the ablation's arms)
# --------------------------------------------------------------------------- #

def steered_context(text: str, soft_image: bool = False, no_concise: bool = False) -> str:
    """A traced turn note as the switches make it: the images pack's section out, the notes appended."""
    text = str(text or "")
    if soft_image:
        text = re.sub(rf"{re.escape(PACK_HEADING)}{IMAGE_PACK}\n.*?(?=\n## |\Z)", "", text, flags=re.DOTALL)
    lines = [note for on, note in ((soft_image, SOFT_IMAGE_NOTE), (no_concise, NO_CONCISE_NOTE)) if on]
    return "\n\n".join([text.rstrip(), *lines]) if lines else text


def small_schemas(schemas: list[dict]) -> list[dict]:
    """The traced tool definitions kept by the small set, in its order."""
    by_name = {(item.get("function") or {}).get("name"): item for item in schemas or []}
    return [by_name[name] for name in SMALL_TOOLS if name in by_name]


__all__ = ["SOFT_IMAGE", "NO_CONCISE", "SMALL_TOOLSET", "SOFT_IMAGE_NOTE", "NO_CONCISE_NOTE", "SMALL_TOOLS", "applies",
           "notes", "packs", "toolset", "steered_context", "small_schemas"]
