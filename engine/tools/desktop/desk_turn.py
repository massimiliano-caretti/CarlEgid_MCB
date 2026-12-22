"""
DESK-TURN: a desktop request in a chat with the Desktop chip on, as an ordered list of steps.

Live 2026-12-22 (qwen3.5:4b, Guide mode): "Apri Brawler. Apri Firefox. Clicca sul Bottone Web. Apri Progetti." went
whole to the model with the full tool set (write_file, git, forge, browser, working memory...), the complex-task
procedure (working memory first, an automatic reviewer) and a git-pr-flow pack. It wrote its ```desk block into a
file, gave an empty answer, was asked again, and answered with ONE step of four: six minutes, nothing done.

  steps()         the message's steps, in order: sentences (". ", "! ", "; ", a new line), "poi" / "then"; a dictation
                  keeps the rest of the message whole, quoted text is never split
  desk_step()     one short desktop action: an instant command (instant_grammar.parse) or a desktop verb in the
                  imperative (apri, clicca, premi, scorri, vai, chiudi... / open, click, press, scroll, go...)
  prepare()       (instant.py) the chip on, the owner's own plain turn, EVERY step a desktop step, else None of this:
                  the leading steps CarlEgid can do alone run now, in order, each one through instant_steps.run (the
                  same session, mode, gate, cards and stop as one instant command); "apri X" with no app X and one
                  close name answers "non trovo l'app X: intendevi Y?" (never a guess, never run). From the first step
                  it cannot do, that step and every later one go to the model, in order (a later instant step would
                  otherwise run before it). A step that does not go through (stopped, refused, not confirmed, busy)
                  ends the list: the rest is named as not done, nothing goes to the model
  the model's turn (DeskTurn on the TurnState, then on the loop): only the desktop tools (DESK_TOOLS among those the
                  turn may have; every other one withheld, also by name), no complex-task procedure, no instruction
                  pack, no agent offers (context.py, prepare.py, tools.py); a note with what was done and the model's
                  steps in order; an empty final answer names the steps not done instead of a second round
                  (file_answer.py); the lines done at once open the final answer (finalize.py)
  BLOCK_IN_TOOL   a ```desk block in a tool call's arguments (a file, a note) is refused: a plan runs only as the
                  reply's text (argument_check.py)
  speed           (live 2026-12-22: 17 s of preparation, thinking on every step, a full round to re-answer)
    closes()      the turn's first plan ran every one of the model's steps and went through (DONE checked, or GUIDED:
                  nothing sent), one acting line per step: the answer is written from the steps (plan_turn.turn_end,
                  file_answer.py), no model call after the block. A failed, refused, stopped, unverified or incomplete
                  plan, a later plan or a different number of steps: the model is asked again, as before
    think()       a small model writes the given steps without thinking (adaptive_thinking's "mechanical" step); it
                  thinks again where the plan is re-judged: after a failed tool, a plan's result note, a screenshot to
                  read, a reset
    plan_reply()  the reply that ran as a plan is never withdrawn for a rewrite (final_rewrites.py): its steps ran
    the turn      no embedding of the request, no tool selector, memories or documents (prepare.py, tools.py), no
                  own-name check (own_name.py: here CarlEgid is also a window on the screen)

Imported only with desktop_agent.enabled on, in a chat with the chip on (instant.py), never at start-up.
"""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from engine.core.i18n import localized, mark, msg
from engine.tools.desktop import instant_grammar as grammar

if TYPE_CHECKING:
    from engine.core.service_views import ConversationStorage, ToolCatalogue

logger = logging.getLogger(__name__)

DESK_TOOLS = ("take_screenshot", "mouse_click", "keyboard_type", "keyboard_key", "open_path")
MAX_STEPS = 12
MAX_WORDS = 8                    # a longer sentence is a task to understand, not a desktop step
WENT_THROUGH = ("done", "guided", "simulated")
SPLIT = re.compile(r"(?:(?<=[.!;])\s+|\s*\n+\s*|,?\s+(?:e\s+)?poi\s+|,?\s+(?:and\s+)?then\s+)", re.I)
VERBS_IT = (r"apri|aprire|chiudi|chiudere|clicca|cliccare|fai (?:un )?(?:doppio )?(?:clic|click)|"
            r"doppio (?:clic|click)|premi|premere|schiaccia|pigia|digita|scorri|scorrere|vai|torna|seleziona|"
            r"trascina|sposta|ingrandisci|riduci|massimizza|minimizza|passa (?:a|alla|al|allo)|spunta|compila")
VERBS_EN = (r"open|close|click|double[- ]click|right[- ]click|press|hit|type|scroll|go|switch to|select|drag|"
            r"maximi[sz]e|minimi[sz]e|tick|fill in")
VERB_IT = re.compile(rf"^(?:{VERBS_IT})\b", re.I)
VERB_EN = re.compile(rf"^(?:{VERBS_EN})\b", re.I)

NOT_FOUND = mark("Not done: no installed app is called “{name}”. Did you mean {suggestion}?")
NOT_DONE = mark("These steps were not done: {steps}.")
BLOCK_IN_TOOL = ("Not run: a ```desk block runs only as the text of your reply, never inside a tool call, a file or "
                 "a note. Write the block now as your whole reply.")
HINT_PLAN = ("; this turn is a desktop request: only the desktop tools. Write the steps as ONE ```desk block in "
             "your reply, one line per step")
HINT_TOOLS = "; this turn is a desktop request: only the desktop tools, one step at a time"


@dataclass
class Step:
    text: str
    status: str = ""              # an instant_steps status, "not_found", "model" or "not_run"
    line: str = ""                # what the owner reads about it (instant: the reply line)
    suggestion: str = ""


@dataclass
class DeskTurn:
    steps: list[Step]
    language: str = ""
    planner: bool = False
    notes: list[str] = field(default_factory=list)
    closing: str = ""                 # the answer written from the steps (closes()): no model call after the plan

    @property
    def pending(self) -> list[tuple[int, Step]]:
        return [(number, step) for number, step in enumerate(self.steps, 1) if step.status == "model"]

    def lines(self) -> str:
        """The steps handled at once, one numbered line each ("" when none)."""
        return "\n".join(f"{number}. {step.line}" for number, step in enumerate(self.steps, 1) if step.line)

    def not_run(self) -> str:
        left = [f"{number}. {step.text}" for number, step in enumerate(self.steps, 1) if step.status == "not_run"]
        return localized(msg(NOT_DONE, steps="; ".join(left)), self.language) if left else ""

    def answer(self) -> str:
        return "\n".join(part for part in (self.lines(), self.not_run()) if part)

    def note(self) -> str:
        """The model's note: what CarlEgid did, then its own steps in order."""
        done = []
        for number, step in enumerate(self.steps, 1):
            if step.status == "not_found":
                done.append(f"- {number}. \"{step.text}\": NOT done, no installed app has that name (the owner was "
                            f"asked whether they meant \"{step.suggestion}\")")
            elif step.status in WENT_THROUGH:
                done.append(f"- {number}. \"{step.text}\": {_WORDS[step.status]}")
        mine = "\n".join(f"{number}. {step.text}" for number, step in self.pending)
        how = ("Write them as ONE ```desk block in your reply, one line per step, in this order (no file, no working "
               "memory, nothing else first)." if self.planner else
               "Do them with the desktop tools, one at a time, in this order.")
        head = (f"Desktop request: CarlEgid split the owner's message into {len(self.steps)} steps, in order."
                + ("\nAlready handled by CarlEgid (never repeat them):\n" + "\n".join(done) if done else ""))
        return f"{head}\nYour steps, exactly these and in this order:\n{mine}\n{how}"

    def scoped(self, services: ToolCatalogue, turn) -> list:
        """The turn's tools: the desktop ones only, among those the turn may have (restrict-only when narrowed)."""
        wanted = [tool for tool in turn.tools if tool.name in DESK_TOOLS]
        if not (turn.narrowed or turn.read_only_request or turn.project_read_only or getattr(turn, "cpu_lane", False)
                or not turn.model.has_tools):
            have = {tool.name for tool in wanted}
            wanted += [tool for tool in services.tools.select(list(DESK_TOOLS),
                                                              computer_access=turn.tool_context.computer_access)
                       if tool.name not in have]
            policy = turn.project_policy
            if policy is not None and policy.filters_tools:
                wanted = policy.filter(wanted)
        order = {name: index for index, name in enumerate(DESK_TOOLS)}
        return sorted(wanted, key=lambda tool: order.get(tool.name, len(order)))

    def attach(self, loop, services: ToolCatalogue) -> None:
        """The loop of the model's turn: its note, every other tool withheld (also when called by name)."""
        others = frozenset(tool.name for tool in services.tools.all()) - frozenset(DESK_TOOLS)
        loop.withheld_tools = frozenset(getattr(loop, "withheld_tools", ()) or ()) | others
        for name in others:
            loop._hidden_tools.pop(name, None)
        loop.withheld_hint = HINT_PLAN if self.planner else HINT_TOOLS
        loop.desk_turn = self
        loop._empty_nudge_used = True                   # an empty answer: the steps not done, never a second round
        loop.add_note(self.note())

    def unanswered(self, loop) -> str:
        """An empty final answer of the model's turn: its steps named as not done ("" when a step of it ran)."""
        if self.pending and not _model_acted(loop):
            for _number, step in self.pending:
                step.status = "not_run"
            return self.not_run()
        return ""

    def closes(self, run) -> bool:
        """The turn's first plan did every one of the model's steps, in order, and went through (DONE as checked, or
        GUIDED: nothing sent): its steps become the final answer (self.closing), no model call. Anything else (a
        halt, unverified, no `done`, a later plan, another number of steps): False, the model is asked as before."""
        from engine.tools.desktop.plan_run import DONE, GUIDED

        pending = self.pending
        acting = [result for result in run.results if result.step.acting]
        if not pending or run.attempt != 1 or run.halt or run.end not in (DONE, GUIDED) or len(acting) != len(pending) \
                or any(result.status not in CLOSES for result in acting):
            return False
        for (_number, step), result in zip(pending, acting):
            step.status, step.line = result.status, _line(step.text, result.status, self.language)
        self.closing = self.answer()
        return True

    def think(self, loop, decision, outcome):
        """A small model writes the given steps without thinking; it thinks where the plan is re-judged (a failed
        tool, a plan's result note, a screenshot to read, a reset or a repair). Thinking off, or a larger model: the
        decision unchanged."""
        if decision.think is not True or not _small(loop):
            return decision
        judge = any(not ok or name == "take_screenshot" for name, ok in outcome.tools)
        if not outcome.first_step and (judge or not outcome.had_tool_calls or outcome.strategy_reset
                                       or outcome.repair_asked):
            return decision
        return type(decision)(False, "desktop request: a small model writes the given steps without thinking",
                              decision.mode)            # adaptive_thinking.ThinkDecision, no import of the loop

    async def finish(self, services: ConversationStorage, turn) -> str:
        """The lines done at once open the saved final answer; the turn's final text."""
        from engine.core import stream_events
        from engine.storage.conversation_store.turn_snapshot import chat_messages

        text, lines = str(turn.final_text or ""), self.lines()
        if not lines or self.closing:                    # written from the steps: already whole
            return text
        messages = services.conversations.list_messages(turn.conversation_id)
        last_user = max((index for index, message in enumerate(messages) if message.get("role") == "user"), default=-1)
        answer = next((message for message in reversed(messages[last_user + 1:]) if message.get("role") == "assistant"
                       and not message.get("tool_calls")), None)
        if answer is None:
            services.conversations.add_message(turn.conversation_id, "assistant", lines)
            joined = lines
        else:
            joined = f"{lines}\n\n{answer.get('content') or ''}".strip()
            services.conversations.set_text(answer["id"], joined)
        await turn.emit(stream_events.history(chat_messages(services, turn.conversation_id), full=True))
        return joined if not text else f"{lines}\n\n{text}"


_WORDS = {"done": "done", "guided": "shown to the owner in Guide mode (nothing sent)",
          "simulated": "simulated (nothing sent)"}
CLOSES = ("done", "sent", "guided", "simulated")      # a plan step's result that went through


def _line(text: str, status: str, language: str) -> str:
    """A step of the plan told as an instant step is (instant_replies.py): "Fatto: clicca sul Bottone Web."."""
    from engine.tools.desktop import instant_replies as replies

    words = text[:1].lower() + text[1:] if text[1:2].islower() else text
    template = {"guided": replies.GUIDED, "simulated": replies.SIMULATED_RUN}.get(status, replies.DONE)
    return localized(msg(template, what=words), language)


def _small(loop) -> bool:
    from engine.llm.catalogue.model_profile import SMALL, profile_of

    config, services = getattr(loop, "_config", None), getattr(loop, "_services", None)
    agent = getattr(getattr(services, "settings", None), "agent", None)
    return profile_of(getattr(config, "model", None), agent).size_class == SMALL


def plan_reply(loop) -> bool:
    """The reply just written ran as a desktop request's plan (its result not yet read): never withdrawn for a
    rewrite, its steps already ran (final_rewrites.py)."""
    if getattr(loop, "desk_turn", None) is None:
        return False
    plan = loop.__dict__.get("_desk_plan")
    return plan is not None and plan.unreported() is not None


def _model_acted(loop) -> bool:
    plan = loop.__dict__.get("_desk_plan")
    if plan is not None and getattr(plan, "runs", None):
        return True
    return any(ok and name in DESK_TOOLS for name, ok in (getattr(loop, "tool_log", None) or []))


# --------------------------------------------------------------------------- #
# The words
# --------------------------------------------------------------------------- #

def steps(text: str) -> list[str]:
    """The message's steps in order; a dictation keeps the rest of the message, quotes are never split."""
    if not isinstance(text, str) or not text.strip():
        return []
    parts, start = [], 0
    pieces = [(match.start(), match.end()) for match in SPLIT.finditer(text)] + [(len(text), len(text))]
    for cut, resume in pieces:
        piece = text[start:cut]
        if piece.count('"') % 2 or piece.count("“") != piece.count("”"):
            continue                                       # inside quotes: the next cut
        clean = piece.strip().rstrip(".!;").strip()
        if clean and grammar.DICTATION.match(grammar._strip_start(clean)[0]):
            parts.append(text[start:].strip())             # "scrivi: ... . ...": the rest is the text
            return parts
        if clean:
            parts.append(clean)
        start = resume
    return parts


def _bare(text: str) -> str:
    clean, _asked = grammar._strip_start(grammar._normalise(text).strip())
    return " ".join(clean.split()).rstrip(" .!…")


def desk_step(text: str) -> bool:
    """One short desktop action (never a question, never a negation)."""
    bare = _bare(text)
    if not bare or bare.endswith("?") or len(bare.split()) > MAX_WORDS or grammar._negated(bare):
        return False
    if VERB_IT.match(bare) or VERB_EN.match(bare):
        return True
    command = grammar.parse(text)                      # "avvia ..." / "esegui ...": an app only when one exists
    return command is not None and command.kind != "open"


def _language(request, parts: list[str]) -> str:
    for part in parts:
        command = grammar.parse(part)
        if command is not None:
            return command.lang
        bare = _bare(part)
        if VERB_IT.match(bare):
            return "it"
        if VERB_EN.match(bare):
            return "en"
    return (getattr(request, "language", "") or "en")[:2]


# --------------------------------------------------------------------------- #
# The turn
# --------------------------------------------------------------------------- #

async def _classify(desk: DeskTurn, chat: str, instant: bool) -> list:
    """Each leading step: (step, command, opened) to run now, or a "not found" step; from the first other step on,
    every step is the model's."""
    from engine.tools.desktop import instant as instant_module

    ready, handed = [], not instant
    for step in desk.steps:
        if handed:
            step.status = "model"
            continue
        command = grammar.parse(step.text)
        found = await instant_module.resolved(command, chat) if command is not None else None
        if found is not None:
            ready.append((step, *found))
            continue
        if command is not None and command.kind == "open" and command.open_as in ("app", ""):
            from engine.tools.desktop import app_lookup

            near = await asyncio.to_thread(app_lookup.suggestion, command.target, command.lang)
            if near:
                step.status, step.suggestion = "not_found", near
                step.line = localized(msg(NOT_FOUND, name=command.target, suggestion=near), command.lang)
                ready.append((step, None, None))
                continue
        handed, step.status = True, "model"
    return ready


async def _run(ready: list, context, chat: str, goal: str) -> None:
    """The steps CarlEgid does alone, in order; the first that does not go through ends the list."""
    from engine.tools.desktop import instant as instant_module
    from engine.tools.desktop import instant_replies, instant_steps

    stopped = False
    for step, command, opened in ready:
        if stopped:
            step.status = "not_run"
            continue
        if command is None:
            continue                                        # "not found": already answered
        result = await instant_steps.run(command, opened, context, goal)
        instant_module.remember(chat, command, result)
        step.status, step.line = result.status, instant_replies.compose(command, result, opened)
        stopped = result.status not in WENT_THROUGH
        logger.info("Desktop request step %r: %s in %s", step.text[:60], result.status, result.mode or "-")


async def prepare(runner, turn, context, instant: bool) -> bool:
    """True: every step was handled here, the turn is answered (no model). False: the turn goes on, with
    turn.desk_turn when the message is a desktop request (its model steps), unchanged otherwise."""
    from engine.core import stream_events

    services, request, chat = turn.services, turn.request, turn.conversation_id
    parts = steps(request.message)
    if not parts or len(parts) > MAX_STEPS or not all(desk_step(part) for part in parts):
        return False
    planner = getattr(services.settings.desktop_agent, "streaming_planner", False) is True
    desk = DeskTurn([Step(part) for part in parts], _language(request, parts), planner)
    ready = await _classify(desk, chat, instant)
    recorded = not desk.pending
    if recorded:                                         # all of it here: the message is shown first, as one command
        runner._record_user_message(request, chat)
        await turn.emit(stream_events.history(services.conversations.list_messages(chat), full=False))
    await _run(ready, context, chat, request.message)
    if any(step.status == "not_run" for step in desk.steps):
        for _number, step in desk.pending:
            step.status = "not_run"                      # a step did not go through: nothing goes to the model
    if desk.pending:
        turn.desk_turn = desk
        if desk.lines():
            await turn.emit(stream_events.status(desk.lines()))
        return False
    if not recorded:
        runner._record_user_message(request, chat)
        await turn.emit(stream_events.history(services.conversations.list_messages(chat), full=False))
    message = services.conversations.add_message(chat, "assistant", desk.answer())
    await turn.emit(stream_events.message_end(message))
    return True


__all__ = ["BLOCK_IN_TOOL", "CLOSES", "DESK_TOOLS", "DeskTurn", "Step", "desk_step", "plan_reply", "prepare",
           "steps"]
