"""
A write_file cut at the output limit is not lost (agent.cut_write_resume: off | auto = size class small | on; off until
a GPU run). The dev runs of 2026-12-23/24 threw away 14 cut calls, 1,204 s of generation. agent.cut_call_note only asks
for the same text again in pieces: a file of 6,000 tokens is still paid for twice, and the second time there is less
time left. Here the part already written is kept and the model goes on from its end.

WHERE THE PART COMES FROM. The backends that stream a call's arguments (llama-server, an OpenAI-compatible or Anthropic
endpoint) give them in message["tool_call_delta"]. Ollama parses the call itself and drops one that never closed
(Qwen35Parser of 0.40.25: the raw text stays in its buffer). Asked for "logprobs", a documented field of /api/chat
since 0.12.11, it sends every token's text as it is written, also while the parser holds the call back
(server/routes.go ChatHandler). So a step that has an output limit asks for them (option CALL_TEXT, read by
ollama_client.py); without them, or in a format cut_args.py does not read, the answer goes the old way. NOT MEASURED:
what the log-probabilities cost in tokens/s; the GPU run has to say it.

WHAT IS DONE WITH IT. Only a write_file whose path is whole, that would run without a dialog, on a path the agent may
write. The text up to a clean place (engine/tools/files/cut_text.py) is kept in memory, never on disk; the call is
recorded with that text, not run, and its result says how to go on with edit_file. The rest joins it there and is
written by the tools' own path: permissions, guards, restore points. A cut edit is not applied, as before.
While a part waits, the turn does not end in silence: one reminder, then the answer itself says the file is not
written, and so do the facts of a turn closed by its time (coding_close.py).

  collector(loop, options)        what follows the stream of one step (None = setting off)
  resolve(loop, turn, final, c)   after the stream: the cut call kept, its note in turn.cut_notes
  pending(loop) / remind(loop) / honest(loop, turn)
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from engine.agents.loop import cut_args

logger = logging.getLogger(__name__)

SETTING = "cut_write_resume"
CALL_TEXT = "call_text"                 # the option that asks Ollama for the text of every token (ollama_client.py)
STATE = "_cut_writes"                   # per loop: {path: its name} of the writes cut in this turn
WRITE, EDIT = "write_file", "edit_file"
TOKENS_PER_LINE = 12
NOTE = ("ERROR: this write_file reached the output limit of one step ({limit} tokens) and was cut off. {name} is NOT "
        "written{unchanged}, but its first {lines} lines are kept: do not write them again. {go_on} Write at most about "
        "{piece} lines in the next call, up to the end of a function or block. The file is written as soon as it has no "
        "syntax error.")
REMINDER = ("[System note] {name} is NOT written: only its first {lines} lines are kept from the call that was cut. "
            "{go_on} If you do not finish it, say in your answer that {name} is not written.")
FACT = "- NOT written: {name} (its write_file was cut at the output limit; its first {lines} lines are kept, not on disk)"


def wanted(loop: Any) -> bool:
    try:
        from engine.llm.catalogue.model_profile import on_for_size
        config = getattr(loop, "_config", None)
        agent = getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)
        return bool(getattr(config, "coding", False)) and on_for_size(agent, SETTING, getattr(config, "model", None),
                                                                      "off")
    except Exception as exc:                     # a help: off on any doubt
        logger.debug("%s not read: %s", SETTING, exc)
        return False


class Collector:
    """The text of the calls of one step, as the backend streams it."""

    def __init__(self) -> None:
        self.names: dict[int, str] = {}
        self.arguments: dict[int, list[str]] = {}
        self.tokens: list[str] = []

    def feed(self, chunk: dict) -> None:
        for delta in (chunk.get("message") or {}).get("tool_call_delta") or []:
            index = delta.get("index") or 0
            self.names[index] = delta.get("name") or self.names.get(index, "")
            self.arguments.setdefault(index, []).append(delta.get("arguments") or "")
        for entry in chunk.get("logprobs") or []:
            self.tokens.append(str(entry.get("token") or "") if isinstance(entry, dict) else "")

    def cut_call(self, content: str) -> tuple[cut_args.CutCall | None, str]:
        """(the call that was being written, where it was found: "arguments", "tokens" or "content")."""
        if self.arguments:
            last = max(self.arguments)
            return cut_args.from_json(self.names[last], "".join(self.arguments[last])), "arguments"
        if self.tokens:
            return cut_args.from_text("".join(self.tokens)), "tokens"
        return cut_args.from_text(content), "content"      # tools described in the text; Ollama's plain qwen3-coder parser


def collector(loop: Any, options: dict) -> tuple[Collector | None, dict]:
    """(the collector of this step, the options to send); (None, the same options) with the setting off."""
    if not wanted(loop) or WRITE not in (getattr(loop, "_tools", None) or {}):
        return None, options
    limit = options.get("num_predict")                     # without a limit only a full context cuts: not asked for
    return Collector(), {**options, CALL_TEXT: True} if isinstance(limit, int) and limit > 0 else options


# --------------------------------------------------------------------------- #
# After the stream
# --------------------------------------------------------------------------- #

def _free_to_write(loop: Any, call: dict) -> Path | None:
    """The file, when this write_file would run now: no dialog, no rule or guard against it. None = not kept."""
    from engine.agents.loop import rule_check
    from engine.coding.workspace.paths import is_freely_writable, new_path_problem, resolve_code_path
    from engine.coding.workspace.protected_paths import write_problem
    from engine.core.atomic_write import replace_problem
    from engine.security.permissions.permission_rules import DENY
    from engine.security.privacy.sensitive import tool_gate
    from engine.tools.files.edit import EditFileTool
    from engine.tools.files.files import WriteFileTool

    context, tool = loop._ctx, loop._tools.get(WRITE)
    if not isinstance(tool, WriteFileTool) or not isinstance(loop._tools.get(EDIT), EditFileTool):
        return None                                        # a remote chat's tools write on another computer
    if getattr(context, "plan_mode", False) or not all(
            loop._runs_without_dialog({**call, "name": name}, writes=True) for name in (WRITE, EDIT)):
        return None                                        # a dialog would show only half of the text
    ruled = rule_check.decision_for(loop, tool, call["arguments"])
    path_rules = getattr(loop._services, "path_rules", None)
    decision = path_rules.evaluate(tool, call["arguments"], context) if path_rules else None
    if (ruled is not None and ruled.effect == DENY) or getattr(decision, "action", None) == "deny":
        return None
    if tool_gate(tool, call["arguments"], context)[0]:
        return None
    raw = str(call["arguments"]["path"]).strip()
    path = resolve_code_path(raw, context)
    if not raw or write_problem(path, context) or path.is_dir() or not (
            context.computer_access or is_freely_writable(path, context)):
        return None
    if not path.exists():
        return None if new_path_problem(raw, context) else path
    read_first = loop._services.file_reads.problem_before_edit(context.conversation_id, path)
    return None if read_first or replace_problem(path) else path


def _text_on_disk(path: Path) -> str | None:
    from engine.core.atomic_write import read_text_file
    return read_text_file(path)[0] if path.is_file() else None


def _keep(loop: Any, call: dict, limit: int, options: dict) -> str:
    """The first part kept in memory, and the note that goes on from it ("" = nothing worth keeping)."""
    from engine.agents.loop import cut_call
    from engine.tools.files import cut_text, rejected_edit

    path = _free_to_write(loop, call)
    if path is None:
        return ""
    before = _text_on_disk(path)
    if before is not None and not cut_text.lost_names(before, ""):
        return ""                                          # nothing tells a whole new version of it from half of one
    text = cut_text.kept_part(path, call["arguments"]["content"])
    call["arguments"]["content"] = text
    earlier = rejected_edit.cut_kept(loop._ctx, path, before)
    if earlier is not None:                                # cut again: the rest joins it, a shorter retry adds nothing
        text = cut_text.added(earlier, text)[0]
        text = max(earlier, text, key=lambda part: part.count("\n"))
    lines = text.count("\n")
    if lines < cut_text.MIN_LINES or not cut_text.anchor(text):
        return ""
    rejected_edit.keep_cut(loop._ctx, path, before, text)
    loop.__dict__.setdefault(STATE, {})[path] = path.name
    following = cut_call._next_cap(loop)
    piece = max(20, min(limit, following or limit) // 2 // TOKENS_PER_LINE)
    loop._trace.event("cut_write", f"{path.name}: write_file cut at {limit} tokens, its first {lines} lines kept",
                      problem=True, eval_count=limit, lines=lines)
    return NOTE.format(limit=limit, name=path.name, lines=lines, piece=piece, go_on=cut_text.go_on(path.name, text),
                       unchanged=" (the file on disk is unchanged)" if before is not None else "")


def resolve(loop: Any, turn: Any, final: dict, found: Collector | None, options: dict) -> bool:
    """
    A step that stopped at the output limit inside a write_file: the call takes the kept text (in the history the model
    sees what it wrote) and its note. True when the call was in the visible text, which is then cleaned. Never raises.
    """
    if found is None or final.get("done_reason") != "length":
        return False
    try:
        cut, source = found.cut_call(turn.content)
        if cut is None:
            return False
        from engine.agents.loop import dialect_hooks
        from engine.core.ids import new_id

        call = {"id": new_id(), "name": cut.name, "arguments": {**cut.arguments, cut.key: cut.text}}
        dialect_hooks.inbound(loop, [call])                # a dialect's whole-file write is a write_file too
        arguments = call["arguments"]
        if call["name"] != WRITE or arguments.get("content") != cut.text or not isinstance(arguments.get("path"), str):
            return False
        limit = int(final.get("eval_count") or 0) or int(options.get("num_predict") or 0)
        note = _keep(loop, call, limit, options)
        if not note:
            return False
        # the backend's own half of this call; a backend that dropped it answers fewer calls than it streamed, and the
        # last one is then a whole call that keeps its own "not executed" note
        if source == "arguments" and turn.tool_calls and len(turn.tool_calls) >= len(found.arguments):
            call["id"] = turn.tool_calls.pop()["id"]
        turn.tool_calls.append(call)
        turn.cut_notes[call["id"]] = note
        if source == "content":
            turn.content = turn.content[:cut_args.open_call(turn.content)].rstrip()
        return source == "content"
    except Exception as exc:                               # a help: the cut call goes the old way
        logger.warning("Cut write_file not kept: %s: %s", type(exc).__name__, exc)
        return False


# --------------------------------------------------------------------------- #
# While a part waits
# --------------------------------------------------------------------------- #

def pending(loop: Any) -> list[tuple[str, str]]:
    """(name, kept text) of the writes cut in this turn whose file is still not written."""
    from engine.tools.files import rejected_edit

    waiting = []
    for path, name in (getattr(loop, STATE, None) or {}).items():
        try:
            text = rejected_edit.cut_kept(loop._ctx, path, _text_on_disk(path))
        except OSError:
            text = None
        if text is not None:
            waiting.append((name, text))
    return waiting


def facts(loop: Any) -> list[str]:
    """The lines of the closing report."""
    return [FACT.format(name=name, lines=text.count("\n")) for name, text in pending(loop)]


def remind(loop: Any) -> bool:
    """Before the final answer, once a turn: True when the model was told that a file is not written."""
    from engine.tools.files.cut_text import go_on

    waiting = pending(loop)
    if not waiting or loop.__dict__.get("_cut_write_reminded"):
        return False
    loop._cut_write_reminded = True
    for name, text in waiting:
        loop.add_note(REMINDER.format(name=name, lines=text.count("\n"), go_on=go_on(name, text)))
    return True


async def honest(loop: Any, turn: Any) -> str:
    """The final answer, followed by the files that are still not written (nothing waiting: the answer as it is)."""
    waiting = pending(loop)
    if not waiting:
        return turn.content
    from engine.core import stream_events
    from engine.core.i18n import localized, msg
    from engine.core.ids import new_id

    language = getattr(loop._ctx, "language", "") or ""
    streamed = bool(loop._config.stream_to_user)
    lines = [msg("{name} is planned, not written yet", name=name) for name, _ in waiting]
    text = "\n".join(localized(line, language) if streamed else str(line) for line in lines)
    if streamed:
        message_id = new_id()
        await loop._ctx.emit(stream_events.message_start(message_id, loop._config.model.name))
        await loop._ctx.emit(stream_events.token(text))
        await loop._ctx.emit(stream_events.message_end(
            loop._transcript.add_assistant(text, "", [], loop._config.model.name, message_id)))
    return f"{turn.content}\n\n{text}"


__all__ = ["CALL_TEXT", "Collector", "collector", "facts", "honest", "pending", "remind", "resolve", "wanted"]
