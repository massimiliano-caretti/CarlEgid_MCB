"""
The visual check of what a turn made for the eye (agent.visual_check, owner 2026-11-25: on; videos, pages and documents
too, owner 2026-12-18): look before describing.

Live 2026-11-25: a Pillow script drew a white canvas of sand-coloured triangles for "a snowy mountain" and the answer
followed with nobody looking at it (morning); in the afternoon a flat grey picture was told as "several mountains,
shading, fog" and, with no vision model with room beside a 27B model, an almost blank one as "moon with a halo, stars,
falling snow, two ranges" (16:54), read from the code. The owner: "controlla sempre prima". Live 2026-12-17: a 3D video
"of a horse" with no visible horse was told as a success.

THE RULE: what a turn makes for the eye is looked at with vision BEFORE it is described, and the reply describes only
what the look saw. A tool declares what its successful calls make (Tool.visual_output: image, video, page, document,
or any for a script, each file by its extension; visual_kinds.py); in a main turn (coding turns: only when the task
asks for a picture) the last thing a call made is looked at as its kind asks (visual_sheet.py: the image, a video's
contact sheet of frames chosen where the picture changes, a page's screenshot, a document's first pages):

  1. a look (visual_look.py): a short factual description, a score 1-5, defects, a fix; a video also the request's
     subject, the frames it is visible in and what happens. With agent.visual_check_ground_truth the description goes
     to the model as a step note, after every look: "this is what it shows: describe it only with what the check saw;
     if it is not what was asked, say so".
  2. no look possible (no vision model with room, a timeout, an unreadable file, no ffmpeg or browser, the turn's
     looks used up): a step note says it was NOT looked at, so the reply says so and never tells what it shows.
  3. a score below visual_check_min_score, for a tool that can be run again (Tool.visual_repair): ONE repair round in
     the turn, the critique in the note (a script is rewritten and run again under a NEW name; a generation is made
     again with a request that fixes it; an AppliCE is published again); a file is first copied to <name>_first<ext>,
     never lost (an AppliCE keeps its versions); the next step thinks. Any other tool (an edit of a given file): the
     honest note only.
  4. the repaired output's look decides: the better of the two is presented (a tie: the new one); when it is the first
     file, it is attached again to the repair's result, the last of the turn.
  5. a tool that measured its own output (structured["seen"]: {"subject", "in_frame"}, create_3d_scene's Blender
     facts, scene3d_facts.py): the look complements the facts, and when they disagree (the subject measured in the
     frame, seen in no frame of the sheet, or the other way round) the note says so: never hidden.
The final answer is then checked against what was seen (visual_claims.py). Bounds: at most visual_check_max_looks looks
a turn, one repair; each look bounded (visual_look.py). Every look is a trace event "visual_check" (its seconds and
the seconds spent preparing its picture). Off, or any other call: one dict lookup and one attribute, nothing else.
"""

from __future__ import annotations

import asyncio
import logging
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from engine.agents.loop.visual_kinds import IMAGE, NOUNS, PAGE, VIDEO, Made, declared, made
from engine.agents.loop.visual_look import VERDICT_SCHEMA, Look, encoded, judge, look, setting, verdict
from engine.agents.loop.visual_sheet import stamp
from engine.coding.turn.program_task import PICTURE

logger = logging.getLogger(__name__)

SCRIPT_TOOLS = frozenset({"run_python", "python_session"})
# A picture or a video is asked for (the request of the task, or the message of the turn): program_task.PICTURE, and
# the words of a moving picture (multilingual user-input data: it, en, fr, es, de, pt, ru, zh, ja)
MOVING = re.compile(r"\b(?:video\w*|vidéo\w*|vídeo\w*|animazion\w*|animat\w*|animaci\w*|gif|видео\w*|анимаци\w*)\b"
                    r"|视频|动画|動画|アニメ", re.IGNORECASE)


def asks_visual(text: str) -> bool:
    return bool(PICTURE.search(text) or MOVING.search(text))
MADE = {"generate_image": "the image generator", "edit_image": "the image editor", "create_diagram": "the diagram tool",
        "create_svg": "the SVG tool", "generate_video": "the video generator", "extend_video": "the video generator",
        "create_3d_scene": "Blender (a 3D scene rendered to video)", "artifact_publish": "the AppliCE publisher",
        "create_document": "the document tool", "compile_latex": "LaTeX"}
SEEN_NOTE = ("[Visual check] {name}, looked at: {description} Score {score}/5{defects}. This is what the {noun} "
             "shows: describe it ONLY with what this check saw (never what the code or the prompt meant), and if it is "
             "not what was asked, say so.")
VIDEO_LINE = (" The whole video ({duration:.1f} s) was looked at in {count} frames ({times}). {subject}{happens}")
UNSEEN_NOTE = ("[Visual check] {name} could NOT be looked at ({why}). Do not describe what it shows: say plainly that "
               "you have not looked at it, and say only what it was made to show.")
REPAIR = {
    "script": "Rewrite the script to fix this and run it again, saving the output under a NEW file name (the first "
              "one is kept as {kept}). This is the one repair round.",
    "generated": "Make it again with a request that fixes this (the first one is kept as {kept}). This is the one "
                 "repair round.",
    PAGE: "Publish it again with a change that fixes this ({kept} stays in its history). This is the one repair round.",
}
BETTER_NOTE = ("[Visual check] The first {noun} scored {first}/5, the repaired one {second}/5: present {better} as the "
               "result (both are kept).")
DISAGREE_NOTE = ("[Visual check] The tool's measurement and the look DISAGREE: the tool measured {subject} in the frame "
                 "on {measured} of its checked frames, the look saw it in {seen} of the {count} frames. Tell the person "
                 "both plainly; never say the subject is clearly visible unless the look saw it.")
MEASURED_IN = 0.5          # a subject measured in the frame on at least this share of frames is "there"


# --------------------------------------------------------------------------- #
# The turn's state
# --------------------------------------------------------------------------- #

@dataclass
class VisualState:
    looks: list[Look] = field(default_factory=list)
    unseen: list[str] = field(default_factory=list)   # outputs made and not looked at (their names)
    handled: set[str] = field(default_factory=set)    # files this check took (made_files.py leaves them to it)
    failing: Look | None = None                       # the look a repair was asked for
    kept: str = ""                                    # its copy (a file) or its version (an AppliCE), before the repair
    repaired: bool = False                            # the turn's one repair was asked
    repair_pending: bool = False                      # read once by the thinking decision of the next step


def _state(loop: Any) -> VisualState:
    return loop.__dict__.setdefault("_visual_check", VisualState())


def state_of(loop: Any) -> VisualState | None:
    """The turn's state, None when nothing visual was made (the final-answer check reads it)."""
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

def to_look(loop: Any, call: dict, result: Any) -> list[Made]:
    """What of this call the check looks at ([] for every other call: the tool's declaration is tested first)."""
    output, _ = declared(loop, call.get("name"))
    if not output or not getattr(result, "ok", False):
        return []
    found = made(output, result)
    if not found or setting(loop, "visual_check", True) is not True:
        return []
    config, context = getattr(loop, "_config", None), getattr(loop, "_ctx", None)
    if not getattr(config, "stream_to_user", False) or getattr(context, "plan_mode", False):
        return []
    if getattr(config, "coding", False):                          # a coding turn: only a task that asks for a picture
        request = str(getattr(loop, "echo_request", "") or getattr(loop, "_request_text", "") or "")
        origin = str(getattr(loop, "program_origin", "") or "")
        if not (asks_visual(request) or asks_visual(origin)):
            return []
    return [item for item in found if item.path is None or item.path.is_file()]


def images_to_check(loop: Any, call: dict, result: Any) -> list[Path]:
    """The files of this call the check looks at (to_look's files)."""
    return [item.path for item in to_look(loop, call, result) if item.path is not None]


# --------------------------------------------------------------------------- #
# The loop's hook
# --------------------------------------------------------------------------- #

def _first_copy(path: Path) -> str:
    """The file copied beside it before the repair (never overwritten: an existing name gets a number)."""
    target = path.with_name(f"{path.stem}_first{path.suffix}")
    number = 2
    while target.exists():
        target, number = path.with_name(f"{path.stem}_first{number}{path.suffix}"), number + 1
    shutil.copy2(path, target)
    return str(target)


def _video_line(found: Look) -> str:
    count = len(found.frames)
    if found.subject_frames:
        subject = (f"The subject ({found.subject or 'asked'}) is clearly visible in frames "
                   f"{', '.join(map(str, found.subject_frames))} of {count}.")
    else:
        subject = f"The subject ({found.subject or 'asked'}) is NOT clearly visible in any of the {count} frames."
    happens = f" What happens: {found.happens}" if found.happens else ""
    return VIDEO_LINE.format(duration=found.duration, count=count, times=", ".join(map(stamp, found.frames)),
                             subject=subject, happens=happens)


def _seen(loop: Any, found: Look, name: str) -> str:
    """The ground-truth note of a look ("" with agent.visual_check_ground_truth off)."""
    if setting(loop, "visual_check_ground_truth", True) is not True:
        return ""
    defects = f"; defects: {'; '.join(found.defects)}" if found.defects else ""
    note = SEEN_NOTE.format(name=name, description=found.description or "(no description given).",
                            score=found.score, defects=defects, noun=NOUNS.get(found.kind, "picture"))
    return note + (_video_line(found) if found.kind == VIDEO else "")


def _percent(value: float) -> str:
    return f"{float(value) * 100:.0f}%"


def disagreement(result: Any, found: Look) -> str:
    """The note when the tool's own measurement of its subject (structured["seen"]) and the look disagree; "" else."""
    measured = (getattr(result, "structured", None) or {}).get("seen")
    if found.kind != VIDEO or not isinstance(measured, dict) or measured.get("in_frame") is None or not found.frames:
        return ""
    try:
        share = float(measured["in_frame"])
    except (TypeError, ValueError):
        return ""
    there, seen = share >= MEASURED_IN, bool(found.subject_frames)
    if there == seen:
        return ""
    return DISAGREE_NOTE.format(subject=str(measured.get("subject") or found.subject or "the subject"),
                                measured=_percent(share), seen=len(found.subject_frames), count=len(found.frames))


async def after_call(loop: Any, call: dict, result: Any) -> None:
    """Before the result of a successful call that made something visual is attached: the look and what follows.
    Never raises."""
    items = to_look(loop, call, result)
    if not items:
        return
    state = _state(loop)
    item = items[-1]
    state.handled.add(item.name)
    try:
        if len(state.looks) + len(state.unseen) >= int(setting(loop, "visual_check_max_looks", 4)):
            found, why = None, "the looks of this turn are used up"
        else:
            found, why = await look(loop, item.path or Path(item.name), MADE.get(call.get("name"), "the script just run"),
                                    item)
        if found is None:
            state.unseen.append(item.name)
            if setting(loop, "visual_check_ground_truth", True) is True:
                loop.add_note(UNSEEN_NOTE.format(name=item.name, why=why))
            return
        state.looks.append(found)
        notes = [_seen(loop, found, item.name), disagreement(result, found)]
        if notes[-1]:
            loop._trace.event("visual_check", f"{item.name}: the measurement and the look disagree", problem=True)
        _, repairable = declared(loop, call.get("name"))
        if state.failing is not None:
            notes.append(_after_repair(state, result, found))
        elif found.score < int(setting(loop, "visual_check_min_score", 4)) and repairable and not state.repaired:
            notes.append(_repair(state, item, found, call.get("name")))
        loop.add_note("\n".join(note for note in notes if note))
    except asyncio.CancelledError:
        raise
    except Exception as exc:                          # a check: the turn goes on as it was
        logger.warning("Visual check skipped: %s", exc)


def _repair(state: VisualState, item: Made, found: Look, tool: str | None) -> str:
    kept = _first_copy(item.path) if item.path is not None else f"version {(item.artifact or {}).get('version')}"
    state.failing, state.kept, state.repaired, state.repair_pending = found, kept, True, True
    fix = f"Fix: {found.fix.rstrip('.')}. " if found.fix else ""
    how = REPAIR[PAGE if item.path is None else "script" if tool in SCRIPT_TOOLS else "generated"]
    return f"{fix}{how.format(kept=Path(kept).name if item.path is not None else kept)}"


def _after_repair(state: VisualState, result: Any, second: Look) -> str:
    first, state.failing = state.failing, None
    better_is_first = first.score > second.score
    better = state.kept if better_is_first else second.path
    if better_is_first and Path(better).is_file():
        result.files = [*(result.files or []), Path(better)]       # attached again: the last output of the turn
    name = better if second.kind == PAGE and not Path(second.path).is_file() else Path(better).name   # an AppliCE
    return BETTER_NOTE.format(noun=NOUNS.get(second.kind, "picture"), first=first.score, second=second.score,
                              better=name)


__all__ = ["asks_visual", "SCRIPT_TOOLS", "VERDICT_SCHEMA", "IMAGE", "Look", "VisualState", "to_look",
           "images_to_check", "encoded", "judge", "verdict", "look", "after_call", "take_repair", "state_of",
           "disagreement"]
