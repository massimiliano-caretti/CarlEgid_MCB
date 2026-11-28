"""
Mid-turn compaction with a durable task state (design of ds4's agent compaction, misc/COMPACT.md).

When the block policy of the context builder has to trim the oldest messages in the MIDDLE of an
agentic turn (the window no longer fits, e.g. after a long tool result), the model would lose the
start of its own task: the request of the user, the files it already read, the decisions taken.
Before that happens for good, the resident model (same model, same num_ctx) is asked once, as a
side question that EXTENDS the conversation it already has in its prompt cache, for a structured
summary of the task state. The summary becomes one message at the trim point (WindowState.task_state,
rendered by context_builder.plan_window right before the first kept message): the window is

    system prompt | task state | recent tail kept verbatim

and stays byte-identical from one step to the next until the next trim (prefix stability).

Never executes tools (tool calls in the answer are ignored) and never thinks.

Modes (agent.compaction_structured; compaction_mode() reads the value):
  true           structured: the request carries the six sections as a JSON schema (Ollama `format`), so the grammar
                 rules out tool calls and an empty answer, and the JSON is rendered back into the numbered sections.
                 When the call still fails (error, timeout, nothing usable), the summary is built WITHOUT a model from
                 what the turn already holds (fallback_summary): the request, the tool calls and their outcomes, the
                 files changed, the last test outcome, the errors still open. A compaction never leaves an empty state.
  deterministic  (default) coding turns take that tool-log summary directly, with no model call at all: in the bench
                 traces a compaction call cost ~44 s of generation plus the cold re-read of the prompt after it, and
                 its content is what the tool log already states; conversation turns keep the structured model summary
                 (their state is in the dialogue, not in a tool log).
  deterministic+model  the same inside the turn; after the turn the decisions record of the folded part may be
                 condensed by the auxiliary model while the chat is idle (engine/agents/virtual_context/decisions_why.py).
  false          the plain prompt; a failed or empty answer leaves the plain trim in place, as before.

The decisions section of a tool-log summary also carries the decisions and their reasons kept by rules from the messages
(engine/agents/virtual_context/decisions.py, agent.compaction_decisions): the person's constraints, the root cause stated,
ask_user answers, approaches given up, approved plans, "Not done" lines.

A model summary never decides the goal: its Goal section is the request word for word (checked_summary), and its
"rejected / none exists" statements with no tool result behind them are marked unverified. One failed summary ends the
model's part for the turn: the later compactions of that turn are built from the tool log (a failure cost 72 s, live).
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import re

from engine.llm.context.context_builder import CHARS_PER_TOKEN, TURN_NOTE_LABEL, estimate_tokens

logger = logging.getLogger(__name__)

SUMMARY_MIN_TOKENS = 256
SUMMARY_MAX_TOKENS = 2048
# A shorter answer ("OK", "{}", a refusal) cannot hold goal, files and next steps: the plain trim is kept
MIN_SUMMARY_CHARS = 80
# Tokens of the compaction request itself (prompt below + template overhead)
REQUEST_OVERHEAD_TOKENS = 400

TASK_STATE_LABEL = ("[Durable task state written by you before the older messages of this task were removed from "
                    "the context (system note, not written by the user). Continue the same task from here.]")

COMPACTION_PROMPT = (
    "[Internal context compaction request from the system. This is not a user request.]\n"
    "The oldest messages of this conversation are about to be removed from your context. Write a durable "
    "task-state summary so that you can continue the CURRENT task without them. Use these sections:\n"
    "1. Goal and constraints: what the user asked (quote key requirements), preferences, limits.\n"
    "2. Files inspected or edited: exact paths with line ranges, and what you changed.\n"
    "3. Commands run and important results (tests passed/failed, errors with their key line).\n"
    "4. Decisions taken, rejected approaches and why, known bugs.\n"
    "5. Pending steps: what remains to do, in order.\n"
    "6. What to re-read: exact paths/ranges/commands to fetch again bulky data you still need.\n\n"
    "Do not invent facts. No generic narration. Do not copy raw file contents unless essential to a conclusion. "
    "Do not solve unfinished work here: record it as pending.\n"
    "After the summary, stop. Do not continue the task, do not call tools, do not output thinking.\n"
    "Output only the summary."
)

# Structured mode: the six sections as a JSON schema (the grammar forbids tool calls and an empty object)
STATE_SECTIONS = (
    ("goal", "Goal and constraints"),
    ("files", "Files inspected or edited"),
    ("commands", "Commands run and important results"),
    ("decisions", "Decisions taken, rejected approaches, known bugs"),
    ("pending", "Pending steps"),
    ("reread", "What to re-read"),
)
STATE_SCHEMA = {
    "type": "object",
    "properties": {key: {"type": "string"} for key, _ in STATE_SECTIONS},
    "required": [key for key, _ in STATE_SECTIONS],
}
STRUCTURED_SUFFIX = ("\nAnswer with ONE JSON object with these string fields, one per section: "
                     + ", ".join(f'"{key}"' for key, _ in STATE_SECTIONS) + ".")
FALLBACK_TITLE = "(Built from the tool log of this turn: the model could not write the summary.)"
DETERMINISTIC_TITLE = "(Built from the tool log of this turn.)"
MODE_OFF, MODE_STRUCTURED, MODE_DETERMINISTIC = "off", "structured", "deterministic"
MAX_FALLBACK_CALLS = 24                   # most recent tool calls listed in a fallback summary
MAX_FALLBACK_GOAL_CHARS = 1500
CALL_TARGET_KEYS = ("path", "paths", "filename", "command", "target", "pattern", "query", "url", "name")
FAILED_RESULT = re.compile(r"^error|traceback|exit code: [1-9]", re.I | re.M)
ERROR_LINE = re.compile(r"error|exception|fail|exit code", re.I)
LOOKUP_CALL = re.compile(r"(read_file|file_outline|search_code|find_files|list_directory)\((.*?)\) -> ")
SUMMARY_TAIL_CHARS = 4000               # the end of a tool result where test runners print their summary
LOOKUP_TOOLS = {"read_file", "file_outline", "search_code", "find_files", "list_directory", "search_documents",
                "web_search", "fetch_webpage"}

# The model's summary may rewrite the task (live 2026-10-31: "trains Oxford to Gatwick" came back as "Oxford to
# Victoria", "a direct service: none exists", and no tool had said so): the goal is copied by code, and a claim
# that something does not exist needs a tool result saying so
GOAL_HEAD = "1. Goal and constraints:"
VERBATIM_LABEL = "(the person's request, word for word)"
READING_LABEL = "Your reading of it, for a request this short:"
SHORT_REQUEST_WORDS = 6                  # "vai avanti": only here the model's reading of the goal says what it means
UNVERIFIED_MARK = " [unverified: no tool result says this]"
NEGATIVE_CLAIM = re.compile(
    r"\b(?:rejected(?! approaches)|none exists?|no such|no direct|do(?:es)? not exist|doesn'?t exist|not available|unavailable|"
    r"impossible|not possible|non esiste|non esistono|non c'è|non ci sono|nessun[oa]?|impossibile|non è possibile|"
    r"scartat[oa]|inesistente)\b", re.I)
NEGATION_WORD = re.compile(r"\b(?:no|none|not|never|non|nessun[oa]?|without|senza|unavailable|cannot|n't)\b", re.I)
CLAIM_WORD = re.compile(r"[^\W\d_]{4,}")
CLAIM_NOISE = {"rejected", "none", "exists", "exist", "direct", "service", "available", "unavailable", "impossible",
               "possible", "esiste", "esistono", "nessun", "nessuno", "nessuna", "scartato", "scartata", "there", "that",
               "this", "with", "from", "does", "such", "impossibile"}
MIN_CLAIM_TERMS = 2                      # distinctive words of a claim a single line of a tool result must share

THINK_BLOCK = re.compile(r"<think>.*?(</think>|$)", re.S)
TOOL_MARKUP = re.compile(r"<tool_call>.*?(</tool_call>|$)|<function=.*?(</function>|$)", re.S)


def summary_budget(num_ctx: int) -> int:
    """Answer budget of the summary: max(256, min(ctx/8, 2048)) tokens."""
    return max(SUMMARY_MIN_TOKENS, min(int(num_ctx or 0) // 8, SUMMARY_MAX_TOKENS))


def compaction_mode(value) -> str:
    """
    agent.compaction_structured -> off | structured | deterministic. YAML booleans and their words are accepted
    (true / on = structured, false / off = the plain prompt); "deterministic+model" is deterministic inside the turn;
    anything unknown is structured, the safe default.
    """
    if isinstance(value, bool):
        return MODE_STRUCTURED if value else MODE_OFF
    text = str(value or "").strip().lower()
    if text in (MODE_DETERMINISTIC, MODE_DETERMINISTIC + "+model"):
        return MODE_DETERMINISTIC
    if text in ("false", "off", "no", "0", "none", "plain"):
        return MODE_OFF
    return MODE_STRUCTURED


def clean_summary(text: str, max_tokens: int) -> str:
    """Drops thinking and tool-call markup (hard boundaries) and caps the length."""
    text = THINK_BLOCK.sub("", text or "")
    text = TOOL_MARKUP.sub("", text).strip()
    limit = int(max_tokens * CHARS_PER_TOKEN)
    if len(text) > limit:
        cut = text[:limit]
        text = cut[:cut.rfind("\n")] if "\n" in cut[limit // 2:] else cut
        text = text.rstrip() + "\n[...]"
    return text


def task_state_text(summary: str) -> str:
    """Content of the message inserted at the trim point."""
    return f"{TASK_STATE_LABEL}\n{summary.strip()}"


def render_state(data: dict) -> str:
    """The JSON answer of the structured mode as the numbered sections of the plain prompt ("" when empty)."""
    lines = []
    for number, (key, title) in enumerate(STATE_SECTIONS, 1):
        value = data.get(key) if isinstance(data, dict) else None
        if isinstance(value, (list, tuple)):
            value = "; ".join(str(item) for item in value)
        text = str(value or "").strip()
        if text:
            lines.append(f"{number}. {title}: {text}")
    return "\n".join(lines)


def structured_text(content: str) -> str:
    """The summary text of a structured answer: the rendered JSON, or the raw text when it is not JSON."""
    raw = (content or "").strip()
    start, end = raw.find("{"), raw.rfind("}")
    if start >= 0 and end > start:
        try:
            rendered = render_state(json.loads(raw[start:end + 1]))
        except ValueError:
            rendered = ""
        if rendered:
            return rendered
    return raw


def _call_target(arguments) -> str:
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except ValueError:
            return " ".join(arguments.split())[:80]
    if not isinstance(arguments, dict):
        return ""
    for key in CALL_TARGET_KEYS:
        value = arguments.get(key)
        if isinstance(value, list):
            value = ", ".join(str(item) for item in value[:4])
        if value:
            return " ".join(str(value).split())[:120]
    return ""


def _failed_summary(text: str) -> bool:
    """A failed / errored test in the run's summary. Only the tail is read (runners print the summary last) and only
    when a failure word is there at all: a long passing output costs a scan of its tail, not a parse."""
    tail = text[-SUMMARY_TAIL_CHARS:]
    lowered = tail.lower()
    if "fail" not in lowered and "error" not in lowered:     # substring tests: ~50x cheaper than a re.I search
        return False
    from engine.coding.verification.run_counts import failing_tests

    return failing_tests(tail) > 0


def _outcome(content, tool: str = "") -> str:
    """
    'ok', or 'FAILED: <first error line>' for a tool result that reports an error: an error line, a traceback, a
    failing exit code, or a test summary with any failed / errored test ("1 passed, 1 failed, 0 errors", pytest, jest,
    go, cargo, unittest: engine/coding/verification/run_counts.py). The result of a lookup tool (a file read, a
    search) is never read as a test summary: the text it shows is not its outcome.
    """
    text = str(content or "").strip()
    if not FAILED_RESULT.search(text[:600]) and (tool in LOOKUP_TOOLS or not _failed_summary(text)):
        return "ok"
    line = next((line for line in text.splitlines() if ERROR_LINE.search(line) and len(line.strip()) > 5), "")
    return "FAILED" + (": " + " ".join(line.split())[:160] if line else "")


def tool_log_lines(messages: list[dict]) -> list[str]:
    """One line per tool call of the messages, in order: 'tool(target) -> ok | FAILED: first error line'."""
    pending: list[str] = []
    lines: list[str] = []
    for message in messages or []:
        role = message.get("role")
        if role == "assistant":
            for call in message.get("tool_calls") or []:
                function = call.get("function") or call
                pending.append(f"{function.get('name', '?')}({_call_target(function.get('arguments'))})")
        elif role == "tool":
            label = pending.pop(0) if pending else f"{message.get('tool_name') or 'tool'}()"
            lines.append(f"{label} -> {_outcome(message.get('content'), label.split('(', 1)[0])}")
    return lines + [f"{label} -> (no result yet)" for label in pending]


def turn_request(messages: list[dict]) -> str:
    """
    The request of the turn in the window: the latest user message carrying a turn note (the note is attached to the
    request of its turn, context_builder.with_turn_note), without the note; else the latest user message.
    """
    users = [str(m.get("content") or "") for m in messages or [] if m.get("role") == "user"]
    for content in reversed(users):
        if TURN_NOTE_LABEL in content:
            return content.split(TURN_NOTE_LABEL, 1)[0].strip()
    return users[-1].strip() if users else ""


def turn_messages(messages: list[dict]) -> list[dict]:
    """
    The messages of the current turn: from its request (the latest user message carrying the turn note) on; all of
    them when no request is marked. Live 2026-11-21: the tool log of a turn's step-1 task state listed the previous
    turn's writes and server start as this turn's commands.
    """
    messages = list(messages or [])
    for index in range(len(messages) - 1, -1, -1):
        if messages[index].get("role") == "user" and TURN_NOTE_LABEL in str(messages[index].get("content") or ""):
            return messages[index:]
    return messages


def fallback_summary(request_text: str, messages: list[dict], modified_files=(), last_test_ok: bool | None = None,
                     recent_errors=(), tried=(), title: str = FALLBACK_TITLE, decisions=()) -> str:
    """
    A task state written without a model from what the turn holds (the structured mode's fallback, the deterministic
    mode's summary): never empty. request_text: the request of the turn ("" = the first user message of `messages`).
    decisions: lines kept by rules from the messages (virtual_context/decisions.lines), after the attempts tried.
    """
    goal = (request_text or "").strip() or turn_request(messages)
    goal = " ".join(goal.split())[:MAX_FALLBACK_GOAL_CHARS] or "(the request of this turn: see the conversation)"
    calls = tool_log_lines(turn_messages(messages))
    read: list[str] = []
    for line in calls:
        match = LOOKUP_CALL.match(line)
        if match and match.group(2) and match.group(2) not in read:
            read.append(match.group(2))
    edited = [str(path) for path in modified_files or []]
    files = "; ".join(filter(None, ["edited: " + ", ".join(edited[-12:]) if edited else "",
                                    "inspected: " + ", ".join(read[-12:]) if read else ""]))
    pending = "continue the request from the last step above"
    if recent_errors:
        pending += "; open errors: " + "; ".join(str(error)[:160] for error in list(recent_errors)[-3:])
    if last_test_ok is not None:
        pending += f"; last test run {'passed' if last_test_ok else 'FAILED'}"
    decided = (["; ".join(str(line) for line in list(tried)[-5:])] if tried else []) + [str(line) for line in decisions]
    state = {
        "goal": goal,
        "files": files or "none recorded",
        "commands": ("\n   - " + "\n   - ".join(calls[-MAX_FALLBACK_CALLS:])) if calls else "no tool call yet",
        "decisions": "\n   ".join(decided) or "not recorded (see the recent messages)",
        "pending": pending,
        "reread": ", ".join((edited + [path for path in read if path not in edited])[-10:]) or "nothing specific",
    }
    return title + "\n" + render_state(state)


def with_verbatim_goal(summary: str, request: str) -> str:
    """
    The Goal section of a model summary replaced by the request itself: whatever the model wrote there is gone, except
    for a very short request, where it is kept as a reading of what the request refers to. No request: unchanged.
    """
    request = (request or "").strip()
    if not request:
        return summary
    if len(request) > MAX_FALLBACK_GOAL_CHARS:
        request = request[:MAX_FALLBACK_GOAL_CHARS].rstrip() + " [...]"
    goal = f"{GOAL_HEAD} {VERBATIM_LABEL} {request}"
    start = summary.find(GOAL_HEAD)
    if start < 0:
        return f"{goal}\n{summary}"
    end = summary.find("\n2. ", start)
    end = len(summary) if end < 0 else end
    reading = summary[start + len(GOAL_HEAD):end].strip()
    if reading and len(request.split()) <= SHORT_REQUEST_WORDS:
        goal += f"\n   {READING_LABEL} {reading}"
    return summary[:start] + goal + summary[end:]


def _tool_lines(messages: list[dict]) -> list[str]:
    """The lines of the tool results of the messages (lower case), the only evidence a claim can have."""
    lines: list[str] = []
    for message in messages or []:
        if message.get("role") == "tool":
            lines += [line for line in str(message.get("content") or "").lower().splitlines() if line.strip()]
    return lines


def _backed(claim: str, lines: list[str]) -> bool:
    """One line of a tool result names what the claim is about, with a negation of its own."""
    terms = {word.lower() for word in CLAIM_WORD.findall(claim)} - CLAIM_NOISE
    needed = min(MIN_CLAIM_TERMS, len(terms))
    return bool(needed) and any(NEGATION_WORD.search(line) and sum(term in line for term in terms) >= needed
                                for line in lines)


def mark_unverified(summary: str, messages: list[dict]) -> str:
    """Every "rejected / none exists" statement of a summary no tool result backs carries UNVERIFIED_MARK."""
    if not NEGATIVE_CLAIM.search(summary):
        return summary
    lines = _tool_lines(messages)

    def marked(found: re.Match) -> str:
        claim = found.group(0)
        if not NEGATIVE_CLAIM.search(claim) or _backed(claim, lines):
            return claim
        stripped = claim.rstrip()
        return stripped + UNVERIFIED_MARK + claim[len(stripped):]

    return re.sub(r"[^.;\n]+[.;]?", marked, summary)


def checked_summary(summary: str, request: str, messages: list[dict]) -> str:
    """A model summary made safe to carry on from: claims without evidence marked, then the request put back."""
    return with_verbatim_goal(mark_unverified(summary, messages), request or turn_request(messages)) if summary else summary


def _accepts_format(method) -> bool:
    """True when the client's call accepts `format` (test doubles and optional backends may not)."""
    try:
        parameters = inspect.signature(method).parameters
    except (TypeError, ValueError):
        return False
    return "format" in parameters or any(p.kind is p.VAR_KEYWORD for p in parameters.values())


def compaction_request(previous_request: list[dict], tail: list[dict], num_ctx: int,
                       tools_tokens: int = 0) -> list[dict] | None:
    """
    Messages of the summary request: the previous request of the turn (cached by the backend) plus the
    messages appended since (assistant answer, tool results), plus the compaction prompt. When the tail
    does not fit with room for the summary, only the previous request is summarized (the tail stays verbatim
    in the window anyway). None = not even that fits.
    """
    room = num_ctx - summary_budget(num_ctx) - REQUEST_OVERHEAD_TOKENS - tools_tokens
    prompt = {"role": "user", "content": COMPACTION_PROMPT}
    for candidate in (previous_request + tail, previous_request):
        if candidate and sum(estimate_tokens(m) for m in candidate) <= room:
            return [*candidate, prompt]
    return None


class TaskStateCompactor:
    """Asks the resident model for the task-state summary (one side call, no tools executed, no thinking)."""

    def __init__(self, ollama, model, timeout_s: float | None = None):
        self._ollama = ollama
        self._model = model
        self._timeout_s = timeout_s
        self.last_usage: dict = {}      # token counts / durations of the last call ({} when the client gives none)
        self.last_request: list[dict] | None = None    # the messages really sent (structured: the JSON fields named)

    async def summarize(self, request: list[dict], options: dict, tools: list[dict] | None,
                        max_chars_tokens: int | None = None, structured: bool = False) -> str:
        """
        The summary text ("" if the model did not write one). Tool definitions are sent unchanged so the
        request extends the cached prompt; tool calls in the answer are ignored, never executed.
        structured: the answer follows STATE_SCHEMA (Ollama `format`) and is rendered into the sections.
        Raises on backend errors and timeouts (the caller falls back to the plain trim / fallback_summary).
        """
        num_ctx = int(options.get("num_ctx") or 0)
        budget = summary_budget(num_ctx)
        think = False if getattr(self._model, "has_thinking", False) else None
        call_options = {**options, "num_predict": budget}
        self.last_usage = {}
        with_usage = getattr(self._ollama, "chat_usage", None)
        method = with_usage if with_usage is not None else self._ollama.chat
        extra = {"format": STATE_SCHEMA} if structured and _accepts_format(method) else {}
        if extra and request and request[-1].get("content") == COMPACTION_PROMPT:     # the JSON fields, named
            request = [*request[:-1], {**request[-1], "content": COMPACTION_PROMPT + STRUCTURED_SUFFIX}]
        self.last_request = request
        if with_usage is not None:          # the usage of the call goes to the trace / task store / statistics
            call = with_usage(self._model.name, request, tools=tools, think=think, options=call_options, **extra)
            reply, self.last_usage = await (asyncio.wait_for(call, self._timeout_s) if self._timeout_s else call)
        else:
            call = self._ollama.chat(self._model.name, request, tools=tools, think=think, options=call_options, **extra)
            reply = await (asyncio.wait_for(call, self._timeout_s) if self._timeout_s else call)
        if reply.get("tool_calls"):
            logger.info("Compaction: the model tried to call tools while summarizing (ignored)")
        content = reply.get("content") or ""
        if structured:
            content = structured_text(THINK_BLOCK.sub("", content))
        summary = clean_summary(content, min(budget, max_chars_tokens or budget))
        if len(summary) < MIN_SUMMARY_CHARS:
            logger.info("Compaction: answer too short to be a task state (%d characters)", len(summary))
            return ""
        return summary
