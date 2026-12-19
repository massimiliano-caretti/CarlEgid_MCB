"""
Investigation mode in a chat turn (agent.investigation; engine/agents/modes/investigation.py).

    for_turn(services, turn)    context phase: "/investigate <goal>" opens the notebook (stop closes it); with one open
                                the turn gets the method and a bounded summary in the note, and the tool
    Watch.on_step(loop, step)   every step of the main loop: two steps with nothing new and the code proposes the next
                                source as a step note; the model is not asked to remember
    after_turn(services, turn)  end of the turn: the report when the investigation closed or the turn hit a wall; with
                                none open, at a wall, the suggestion, once per chat (agent.investigation_suggest),
                                never for program work (a script that fails is no research question) and never as a
                                second reply to the same message (agent.single_reply)

Activation is the owner's: no model output opens a notebook. A chat with none open pays one primary-key read a turn
and its prompt is byte-identical. The note travels in the turn note, like hints, so earlier turns stay as they were.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from engine.agents.modes.investigation import BINARY_RULE, Notebook
from engine.core.i18n import localized, mark, msg
from engine.memory.working_memory import changes_topic
from engine.core.service_views import MemoryKnowledge, MemoryTools, ToolCatalogue

logger = logging.getLogger(__name__)

COMMAND = re.compile(r"^\s*/investigate\b[ \t]*(.*)$", re.IGNORECASE | re.DOTALL)
STOP_WORDS = ("stop", "close", "end", "chiudi", "basta", "fine")
IDLE_STEPS = 2                     # steps with no new fact before the code proposes the next item
WALLS = ("step_limit", "stuck", "strategy_stop")
GOAL_CHARS = 120
# a wall in a greeting or a few words is no problem to investigate (live 2026-11-05 06:05: "Buongiorno <its name>" on a
# model half on the CPU ran out of time, and "/investigate Buongiorno <its name>" was offered)
SOCIAL = re.compile(r"^\W*(?:ciao|buongiorno|buon\s?pomeriggio|buonasera|buonanotte|salve|hey|ehi|hi|hello|good\s+"
                    r"(?:morning|evening|night)|grazie|thanks|come\s+stai|how\s+are\s+you)\b", re.IGNORECASE)
MIN_GOAL_WORDS = 3
SUGGESTION = mark("This looks like a problem with no known answer. To work on it methodically across turns, with a "
                  "notebook of sources, facts and hypotheses, send: /investigate {goal}")
METHOD = ("## Investigation mode: ON\n"
          "Work on one step at a time and record it with the investigation tool: facts with where they came from, "
          "then a hypothesis with a prediction, then its test and outcome. Do not guess, do not retry a closed branch. "
          "End every turn with what is proven, what is disproven and what is open.\n"
          f"{BINARY_RULE}")
HALTED = "## Investigation closed\nThe owner closed the investigation. Its report is added after your answer."
ALREADY_OPEN = "The owner asked for a new goal ({asked}) but this one is still open: say so, /investigate stop ends it."


def enabled(settings: Any) -> bool:
    return getattr(getattr(settings, "agent", None), "investigation", False) is True


class Watch:
    """The turn's view of an investigation (on the loop as `investigation_watch`)."""

    def __init__(self, services: MemoryKnowledge, conversation_id: str, notebook: Notebook):
        self.services, self.conversation_id = services, conversation_id
        self.was_active = notebook.active
        self.marker = notebook.progress()
        self.idle = 0
        self.quiet = False                                  # a turn about something else: no notes about the notebook

    def on_step(self, loop: Any, step: int) -> None:
        try:
            if self.quiet:
                return
            store = self.services.investigations
            notebook = store.get(self.conversation_id)
            if notebook is None or not notebook.active or step == 0:
                return
            notebook.causal = causal_enabled(getattr(self.services, "settings", None))
            marker = notebook.progress()
            if marker != self.marker:
                self.marker, self.idle = marker, 0
                return
            self.idle += 1
            if self.idle < IDLE_STEPS:
                return
            self.idle = 0
            step_text = notebook.stalled()
            self.marker = notebook.progress()
            store.save(self.conversation_id, notebook)
            loop.add_note(f"[Investigation] {IDLE_STEPS} steps with no new fact. Next: {step_text}")
        except Exception as exc:                            # the notebook must never break a turn
            logger.warning("Investigation step check failed: %s", exc)


def _opened(store: Any, conversation_id: str, notebook: Notebook | None, argument: str) -> tuple[Notebook, str]:
    """The notebook a command leaves, and the extra line for this turn's note."""
    if argument.lower() in STOP_WORDS:
        if notebook is not None and notebook.active:
            notebook.close("closed by the owner")
            store.save(conversation_id, notebook)
        return notebook, ""
    if notebook is not None and notebook.active:
        return notebook, ALREADY_OPEN.format(asked=argument) if argument and argument != notebook.goal else ""
    fresh = Notebook(earlier=notebook.archived() if notebook is not None else [])
    fresh.start(argument)
    store.save(conversation_id, fresh)
    return fresh, ""


def for_turn(services: MemoryTools, turn: Any) -> str:
    """The turn note of the investigation; "" with none open or the setting off. Never raises."""
    if not enabled(services.settings):
        return ""
    try:
        store, conversation_id = services.investigations, turn.conversation_id
        command = COMMAND.match(turn.user_text or "")
        notebook = store.get(conversation_id)
        extra = ""
        if command:
            before = notebook.active if notebook is not None else False
            notebook, extra = _opened(store, conversation_id, notebook, command.group(1).strip())
            if notebook is None:
                return ""
            if before and not notebook.active:
                turn.investigation = Watch(services, conversation_id, notebook)
                turn.investigation.was_active = True
                return HALTED
        if notebook is None or not notebook.active:
            return ""
        notebook.causal = causal_enabled(services.settings)          # RSN-6, off by default
        turn.investigation = Watch(services, conversation_id, notebook)
        if not command and changes_topic(turn.user_text or "", f"{notebook.goal} {notebook.check}"):
            turn.investigation.quiet = True                 # this turn is about something else: the notebook waits
            return ""
        turn.tools = _with_tool(services, turn)
        limit = int(getattr(services.settings.agent, "investigation_note_chars", 1400))
        return "\n".join(line for line in (METHOD, notebook.summary(limit), extra) if line)
    except Exception as exc:
        logger.warning("Investigation note not built: %s", exc)
        return ""


def _with_tool(services: ToolCatalogue, turn: Any) -> list:
    tool = services.tools.get("investigation")
    if tool is None or turn.plan_turn or turn.lean or turn.narrowed or turn.request.fixed_tools is not None \
            or not turn.model.has_tools or any(item.name == tool.name for item in turn.tools):
        return turn.tools
    return [*turn.tools, tool]


async def after_turn(services: MemoryKnowledge, turn: Any) -> None:
    """The report or the suggestion, as a closing message of the system. Never raises."""
    if not enabled(services.settings):
        return
    try:
        loop, conversation_id = turn.loop, turn.conversation_id
        if not getattr(getattr(loop, "_config", None), "stream_to_user", False):
            return
        language = turn.request.language or ""
        # the turn's time running out is no hard problem (live 2026-11-06: the weather, read, then "/investigate")
        wall = getattr(loop, "stop_reason", "") in WALLS and not getattr(loop, "_closed_by_time", False)
        watch = turn.investigation
        notebook = services.investigations.get(conversation_id) if watch is not None else None
        if notebook is not None:
            if (watch.was_active and not notebook.active) or (wall and notebook.active):
                def translate(template: str, **params: Any) -> str:
                    return localized(msg(template, **params), language)
                await loop._finish_with(notebook.report(translate))
            return
        asked = " ".join((turn.user_text or "").split())
        problem = len(asked.split()) >= MIN_GOAL_WORDS and not SOCIAL.match(asked)
        # a coding turn at its wall gets the coding report (what is done / verified / not), never the notebook: live
        # 2026-11-06 a missing library was offered "/investigate ... a problem with no known answer"
        coding = bool(getattr(getattr(loop, "_config", None), "coding", False))
        if wall and problem and not coding and not _replied(loop) and not _program_work(loop, turn) \
                and not turn.plan_turn and not turn.request.autonomous \
                and getattr(services.settings.agent, "investigation_suggest", False) is True \
                and services.investigations.suggest_once(conversation_id):
            goal = " ".join((turn.user_text or "").split())[:GOAL_CHARS]
            await loop._finish_with(localized(msg(SUGGESTION, goal=goal), language))
    except Exception as exc:
        logger.warning("Investigation closing not written: %s", exc)


# A turn that worked on a program is no open research question (live 2026-11-25 15:56: a failing mountain script hit
# the step limit, its honest closing reply went out, then "/investigate voglio un immagine..." as a second message)
CODE_TOOLS = frozenset({"run_python", "python_session", "run_shell", "write_file", "edit_file", "multi_edit"})


def _program_work(loop: Any, turn: Any) -> bool:
    """A program request or its follow-up, or a turn that ran or wrote code."""
    if getattr(turn, "program_request", False) or getattr(getattr(loop, "_config", None), "program", False):
        return True
    return any(name in CODE_TOOLS for name, _ in getattr(loop, "tool_log", None) or [])


def _replied(loop: Any) -> bool:
    """One message, one reply (agent.single_reply): the wall's closing reply already went out (_finish_with), so the
    suggestion would be a second reply to the same message; it is not sent."""
    agent = getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)
    return bool(getattr(agent, "single_reply", False) and getattr(loop, "closed_by_system", False))


__all__ = ["Watch", "after_turn", "enabled", "for_turn"]


def causal_enabled(settings) -> bool:
    """RSN-6's switch, imported on first use: the reasoning layer stays out of start-up."""
    from engine.agents.reasoning.causal import enabled

    return enabled(settings)
