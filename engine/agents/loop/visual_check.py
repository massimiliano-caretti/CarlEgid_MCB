"""
The visual check of a picture the turn made (agent.visual_check, owner 2026-11-25: on): look before describing.

Live 2026-11-25: a Pillow script drew a white canvas of sand-coloured triangles for "a snowy mountain" and the answer
followed with nobody looking at it (morning); in the afternoon a flat grey picture was told as "several mountains,
shading, fog" and, with no vision model with room beside a 27B model, an almost blank one as "moon with a halo, stars,
falling snow, two ranges" (16:54), read from the code. The owner: "controlla sempre prima".

THE RULE: a picture a turn makes is looked at with vision BEFORE it is described, and the reply describes only what
the look saw. When a VISUAL_TOOLS call (a script: run_python / python_session; generate_image, edit_image,
create_diagram) succeeds with an image (png, jpg, webp, or an svg drawn by the built-in rasterizer) in a main turn
(coding turns: only when the task asks for a picture):

  1. a look (visual_look.py): a short factual description, a score 1-5, defects, a fix. With
     agent.visual_check_ground_truth the description goes to the model as a step note, after every look: "this is
     what the picture shows: describe it only with what the check saw; if it is not what was asked, say so".
  2. no look possible (no vision model with room, a timeout, an unreadable file, the turn's looks used up): a step
     note says the picture was NOT looked at, so the reply says so and never tells what it shows.
  3. a score below visual_check_min_score: ONE repair round in the turn, the critique in the note (a script is
     rewritten and run again under a NEW name; a generated picture is made again with a prompt that fixes it); the first
     picture is copied to <name>_first<ext>, never lost; the next step thinks.
  4. the repaired picture's look decides: the better of the two is presented (a tie: the new one); when it is the first,
     it is attached again to the repair's result, the last picture of the turn.
The final answer is then checked against what was seen (visual_claims.py). Bounds: at most visual_check_max_looks looks
a turn, one repair; each look bounded (visual_look.py). Every look is a trace event "visual_check". Off, or any other
call: one name test, nothing else.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from engine.agents.loop.visual_look import (RUBRIC, VERDICT_SCHEMA, Look, encoded, judge, look, setting,
                                            verdict)
from engine.coding.turn.program_task import PICTURE

logger = logging.getLogger(__name__)

SCRIPT_TOOLS = frozenset({"run_python", "python_session"})
GENERATION_TOOLS = frozenset({"generate_image", "edit_image", "create_diagram"})
VISUAL_TOOLS = SCRIPT_TOOLS | GENERATION_TOOLS
RASTER = frozenset({".png", ".jpg", ".jpeg", ".webp"})
IMAGES = RASTER | {".svg"}
# A picture is asked for (the request of the task, or the message of the turn): program_task.PICTURE
VISUAL_REQUEST = PICTURE
MADE = {"generate_image": "the image generator", "edit_image": "the image editor", "create_diagram": "the diagram tool"}
SEEN_NOTE = ("[Visual check] {name}, looked at: {description} Score {score}/5{defects}. This is what the picture "
             "shows: describe it ONLY with what this check saw (never what the code or the prompt meant), and if it is "
             "not what was asked, say so.")
UNSEEN_NOTE = ("[Visual check] {name} could NOT be looked at ({why}). Do not describe what it shows: say plainly that "
               "you have not looked at it, and say only what it was made to show.")
REPAIR = {
    "script": "Rewrite the script to fix this and run it again, saving the picture under a NEW file name (the first "
              "one is kept as {kept}). This is the one repair round.",
    "generated": "Make it again with a prompt that fixes this (the first one is kept as {kept}). This is the one "
                 "repair round.",
}
BETTER_NOTE = ("[Visual check] The first picture scored {first}/5, the repaired one {second}/5: present {better} as the "
               "result (both stay in the folder).")


# --------------------------------------------------------------------------- #
# The turn's state
# --------------------------------------------------------------------------- #

@dataclass
class VisualState:
    looks: list[Look] = field(default_factory=list)
    unseen: list[str] = field(default_factory=list)  # pictures made and not looked at (their names)
    failing: Look | None = None                       # the look a repair was asked for
    kept: str = ""                                    # its copy, made before the repair
    repaired: bool = False                            # the turn's one repair was asked
    repair_pending: bool = False                      # read once by the thinking decision of the next step


def _state(loop: Any) -> VisualState:
    return loop.__dict__.setdefault("_visual_check", VisualState())


def state_of(loop: Any) -> VisualState | None:
    """The turn's state, None when no picture was made (the final-answer check reads it)."""
    return loop.__dict__.get("_visual_check")


def take_repair(loop: Any) -> bool:
    """True once after a repair was asked (the next step thinks)."""
    state = state_of(loop)
    if state is None or not state.repair_pending:
        return False
    state.repair_pending = False
    return True


# --------------------------------------------------------------------------- #
# When to look
# --------------------------------------------------------------------------- #

def images_to_check(loop: Any, call: dict, result: Any) -> list[Path]:
    """The pictures of this call the check looks at ([] for every other call: the name is tested first)."""
    if call.get("name") not in VISUAL_TOOLS or not getattr(result, "ok", False):
        return []
    images = [Path(path) for path in (getattr(result, "files", None) or []) if Path(path).suffix.lower() in IMAGES]
    if not images or setting(loop, "visual_check", True) is not True:
        return []
    config, context = getattr(loop, "_config", None), getattr(loop, "_ctx", None)
    if not getattr(config, "stream_to_user", False) or getattr(context, "plan_mode", False):
        return []
    if getattr(config, "coding", False):                          # a coding turn: only a task that asks for a picture
        request = str(getattr(loop, "echo_request", "") or getattr(loop, "_request_text", "") or "")
        origin = str(getattr(loop, "program_origin", "") or "")
        if not (VISUAL_REQUEST.search(request) or VISUAL_REQUEST.search(origin)):
            return []
    return [path for path in images if path.is_file()]


# --------------------------------------------------------------------------- #
# The loop's hook
# --------------------------------------------------------------------------- #

def _first_copy(path: Path) -> str:
    """The picture copied beside it before the repair (never overwritten: an existing name gets a number)."""
    target = path.with_name(f"{path.stem}_first{path.suffix}")
    number = 2
    while target.exists():
        target, number = path.with_name(f"{path.stem}_first{number}{path.suffix}"), number + 1
    shutil.copy2(path, target)
    return str(target)


def _seen(loop: Any, found: Look, name: str) -> str:
    """The ground-truth note of a look ("" with agent.visual_check_ground_truth off)."""
    if setting(loop, "visual_check_ground_truth", True) is not True:
        return ""
    defects = f"; defects: {'; '.join(found.defects)}" if found.defects else ""
    return SEEN_NOTE.format(name=name, description=found.description or "(no description given).",
                            score=found.score, defects=defects)


async def after_call(loop: Any, call: dict, result: Any) -> None:
    """Before the result of a successful call that made a picture is attached: the look and what follows. Never raises."""
    images = images_to_check(loop, call, result)
    if not images:
        return
    state = _state(loop)
    path = images[-1]
    try:
        if len(state.looks) + len(state.unseen) >= int(setting(loop, "visual_check_max_looks", 4)):
            found, why = None, "the looks of this turn are used up"
        else:
            found, why = await look(loop, path, MADE.get(call.get("name"), "the script just run"))
        if found is None:
            state.unseen.append(path.name)
            if setting(loop, "visual_check_ground_truth", True) is True:
                loop.add_note(UNSEEN_NOTE.format(name=path.name, why=why))
            return
        state.looks.append(found)
        notes = [_seen(loop, found, path.name)]
        if state.failing is not None:
            notes.append(_after_repair(state, result, found))
        elif found.score < int(setting(loop, "visual_check_min_score", 4)) and not state.repaired:
            notes.append(_repair(state, path, found, call.get("name")))
        loop.add_note("\n".join(note for note in notes if note))
    except asyncio.CancelledError:
        raise
    except Exception as exc:                          # a check: the turn goes on as it was
        logger.warning("Visual check skipped: %s", exc)


def _repair(state: VisualState, path: Path, found: Look, tool: str | None) -> str:
    state.failing, state.kept, state.repaired, state.repair_pending = found, _first_copy(path), True, True
    fix = f"Fix: {found.fix.rstrip('.')}. " if found.fix else ""
    how = REPAIR["script" if tool in SCRIPT_TOOLS else "generated"].format(kept=Path(state.kept).name)
    return f"{fix}{how}"


def _after_repair(state: VisualState, result: Any, second: Look) -> str:
    first, state.failing = state.failing, None
    better_is_first = first.score > second.score
    better = state.kept if better_is_first else second.path
    if better_is_first and Path(better).is_file():
        result.files = [*(result.files or []), Path(better)]       # attached again: the last picture of the turn
    return BETTER_NOTE.format(first=first.score, second=second.score, better=Path(better).name)


__all__ = ["VISUAL_REQUEST", "VISUAL_TOOLS", "RUBRIC", "VERDICT_SCHEMA", "Look", "VisualState", "images_to_check",
           "encoded", "judge", "verdict", "look", "after_call", "take_repair", "state_of"]
