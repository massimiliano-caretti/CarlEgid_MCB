"""
Constants, system notes and module-level helpers of the agentic loop, with AgentConfig and ModelTurn.

Everything here is re-exported by engine/agents/loop/agent_loop.py (the public import path).
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from engine.agents.modes.edits import FILE_CHANGING_TOOLS
from engine.agents.modes.requirements import unwrapped
from engine.core.i18n import mark
from engine.agents.prompts.prompts import PromptParts
from engine.llm.context.context_builder import full_reply_reserve
from engine.llm.catalogue.model_registry import ModelInfo
from engine.tools.framework.base import Tool


# The prompt builder returns a text or PromptParts (stable part + dynamic note at the end)
SystemPromptBuilder = Callable[[], Awaitable["str | PromptParts"]]
# Called at the "safe points" of the loop: inserts the messages the user wrote
# while the agent was working. Returns True if new ones arrived.
SafePointHook = Callable[[], Awaitable[bool]]

# After this number of consecutive failures of the same tool the agent
# is explicitly told to change strategy (avoids loops of attempts)
REPEATED_FAILURE_THRESHOLD = 3
# Coding mode: already at the second consecutive failure a structured reflection is requested
REFLECTION_THRESHOLD = 2
REFLECTION_NOTE = (
    "[Reflect before retrying: {name} failed {count} times in a row. Write in a few lines: "
    "1) what exactly happened (the error), 2) your hypothesis about the cause and which evidence supports it, "
    "3) what you will do DIFFERENTLY to verify or fix it. Only then act.]"
)
CHANGE_STRATEGY_HINT = (
    "\n\n[WARNING: this tool failed {count} times in a row. Do NOT repeat the same approach: "
    "read the error again, choose a different route (another dedicated tool, a different library, simpler "
    "code) or explain the problem to the user.]"
)

# Coding mode with a model without "thinking": before acting it is asked for a written analysis
ANALYSIS_REQUEST = (
    "[Before using the tools] Write a short ANALYSIS (at most 150 words), without calling tools:\n"
    "1. Goal: what exactly the user wants.\n2. What you must find out in the code before changing it.\n"
    "3. Main hypothesis (for a bug: the most likely cause).\n4. Plan in a few steps.\n"
    "5. How you will verify that it works (tests, running the code)."
)
ANALYSIS_TITLE = "## Your initial analysis (follow it, update it if you discover more)"


def analysis_request(loop) -> str:
    """ANALYSIS_REQUEST, plus what the request protects (request_protections.py) so the plan never writes there."""
    globs = tuple(getattr(getattr(loop, "_ctx", None), "request_protected", None) or ())
    if not globs:
        return ANALYSIS_REQUEST
    from engine.coding.workspace.request_protections import describe
    return (ANALYSIS_REQUEST + "\nThe request forbids changing: " + ", ".join(describe(g) for g in globs)
            + ". Your plan must not write there (reproduce and verify with the existing tests or a scratch script).")


def analysis_note(analysis: str) -> str:
    """Step note carrying the initial analysis (appended after the request of the turn, before step 1)."""
    return f"{ANALYSIS_TITLE}\n{analysis}"


def analysis_worthwhile(request_text: str, min_words: int) -> bool:
    """
    The initial analysis costs a full model call before the first action: worth it for complex
    requests, not for a short one-line request (e.g. "rename foo to bar in utils.py").
    min_words <= 0 keeps the analysis for every coding request. A sentence wrapped onto the next line is one line
    (P2-10, 3b: a two-line wrap of a one-sentence fix request paid a full analysis call, ~30 s on an 8 GB GPU).
    """
    if min_words <= 0:
        return True
    text = "\n".join(unwrapped((request_text or "").strip()))
    multi_line = len([line for line in text.splitlines() if line.strip()]) > 1
    return multi_line or "```" in text or len(text.split()) >= min_words

# Progress check: steps with nothing new (same calls or only errors)
NO_PROGRESS_WARNING = (
    "[WARNING: in the last {count} steps you made no progress (same actions or only errors). Stop and "
    "think: what do you know for sure, which hypothesis is wrong, which information are you missing? Then choose ONE "
    "different route. If you cannot go on, explain to the user what is blocking you and ask how to proceed.]"
)
STUCK_NOTICE = ("I stopped because I was not making progress (same actions or repeated errors). "
                "Latest errors:\n{errors}\n\nTell me how you would like to proceed, or give me one more hint.")
EDITING_TOOLS = FILE_CHANGING_TOOLS                      # one shared definition (engine/agents/modes/edits.py)
# Project hooks: a failed before_finish hook sends the model back to work (at most this many times per turn)
BEFORE_FINISH_RETRIES = 2
# A degenerate loop in the streamed answer (engine/coding/assist/repetition_guard.py) is resampled at most this many
# times per turn with a stronger repetition penalty (same messages: the prompt cache is kept)
MAX_REPETITION_RETRIES = 2
BEFORE_FINISH_FAILED_NOTE = (
    "[The project hooks that run before finishing FAILED. Fix the problem (read the output below), then finish.]\n{report}"
)
# Read-only tools that still run one at a time: they end the turn, change the tool set or use a model
PARALLEL_EXCLUDED_TOOLS = {"ask_user", "find_tools", "load_instructions", "ask_model", "analyze_image", "analyze_video",
                           "summarize_document", "look_at_image_url", "explore"}
LESSON_TOOLS = {"run_tests", "run_python", "run_shell", "shell_session", "python_session"}
# Commands and scripts: in a git project the working tree is snapshotted before the first of a turn (command_snapshot.py)
COMMAND_SNAPSHOT_TOOLS = {"run_shell", "run_python", "shell_session", "python_session"}
REPEATED_CALL_NOTE = (
    "[You just repeated EXACTLY the same action ({name}) with the same arguments: the result does not change. "
    "Do not repeat it: use the information you already have and move on to the next step (e.g. read the code involved "
    "with read_file, then fix it with edit_file).]"
)


# Reminder (not saved in the chat) when an answer stops mid-sentence:
# it happens to small models that emit a malformed tool call
TRUNCATION_NUDGE = (
    "[System note] Your last answer stopped mid-sentence. If you wanted to use a tool, "
    "call it now correctly; otherwise complete the answer."
)
# A final answer whose last sentence announces an immediate tool step it never made (live 2026-10-24, three times on the
# weather: the answer said it would use a tool for the local forecast right away, and the turn ended). Probe on
# the owner's 684 saved answers: 15 such last sentences, 12 with the call in the same message (fine), the other 3 are
# exactly the failures. Multilingual model-output data (Italian, English).
_NOW = r"(?:ora|adesso|subito|immediatamente|now|right away|right now)"
# live 2026-11-08 (a PDF newspaper): "Correggo e riprovo subito per creare il PDF completo." and "Ora
# preparo un vero giornale [...]. Uso Python con ReportLab [...]." ended two turns with nothing done: the verbs of making
# and fixing, the words of files and code, and the last TWO sentences (the "now" sits in the one before)
_ACT = (r"(?:attivo|avvio|lancio|chiamo|uso|utilizzo|eseguo|procedo|cerco|controllo|verifico|recupero|leggo|apro|"
        r"mi aiuto|faccio partire|interrogo|consulto|correggo|riprovo|preparo|creo|genero|scrivo|riscrivo|costruisco|"
        r"sistemo|rifaccio|impagino|compongo)")
ANNOUNCED = re.compile(rf"\b{_ACT}\b[^.!?\n]{{0,60}}\b{_NOW}\b|\b{_NOW}\b[^.!?\n]{{0,25}}\b{_ACT}\b|"
                       r"\b(?:i'll|i will|let me|i'm going to|i am going to)\s+(?:use|call|run|check|search|look|fetch|"
                       r"read|open|launch|activate|query|fix|retry|create|generate|write|build)\b", re.IGNORECASE)
_TOOLISH = re.compile(r"tool|strument|sensor|ricerc|cerc|web|meteo|previsioni|dati|search|fetch|check|look|python|"
                      r"script|codice|code\b|pdf|document|file|reportlab", re.IGNORECASE)
# The notice of a run that used all its steps, in the person's language when it is shown to them (live 2026-10-24:
# an Italian chat ended twice in this notice, in English)
STEP_LIMIT_NOTICE = mark("I reached the limit of {steps} steps without completing the task.")
# A message the person sent while the turn ran (live 2026-11-06: "parla con me sempre in italiano" and
# "voglio l'interfaccia nel browser" were never acknowledged, and the answers went back to English)
INTERJECTION_NOTE = ("[The person wrote while you were working (the message above). In your next text confirm it in one "
                     "short line, in their language, then apply it from now on together with the task; if it states a "
                     "lasting rule (\"always\", \"sempre\", \"from now on\") save it with remember first.]")
ANNOUNCED_NUDGE = (
    "[System note] Your answer ends by announcing a step (\"{step}\") but you called no tool, so nothing was done. "
    "Call the tool now. If you cannot, say plainly that you could not get it: never write values, forecasts or data "
    "that no tool returned in this turn."
)


def announced_step(text: str) -> str:
    """The last sentence of a final answer when it announces an immediate tool step ("" otherwise)."""
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", (text or "").strip()) if s.strip()]
    last = sentences[-1] if sentences else ""
    if not last or "?" in last:                         # a question to the person ends the turn on purpose
        return ""
    window = " ".join(sentences[-2:])
    if ANNOUNCED.search(window) and _TOOLISH.search(window):
        return last[:160]
    from engine.agents.loop.closing_promise import announced      # 25 November: "correggo l'import e ricorro allo
    step = announced(text)                                         # stesso script", no "ora" in it, never done
    return step if step and _TOOLISH.search(step) else ""


# Reminder (once per turn) when the final answer has no visible text: the model reasoned (thinking) but wrote nothing
EMPTY_ANSWER_NUDGE = (
    "[System note] Your last reply had no visible text: the user sees nothing. Write your answer now "
    "(or, if you need to ask the user something, write the question)."
)
# The same in a coding turn that changed nothing yet: "write your answer" pushed the model to end the work it had not
# begun (live 2026-11-21, FACE_TAG "procedi all'implementazione": a thinking-only step, then 194 s writing a text)
EMPTY_STEP_NUDGE = (
    "[System note] Your last reply had no visible text and no tool call: nothing was done. Continue the work now with "
    "the next tool call; write the final answer only when the work is finished (or a question if you need the user)."
)


def empty_nudge(coding: bool, has_tools: bool, modified_files) -> str:
    """The reminder after a reply with no visible text: go on working in a coding turn that changed nothing yet."""
    return EMPTY_STEP_NUDGE if coding and has_tools and not modified_files else EMPTY_ANSWER_NUDGE


# Tool calls of an answer cut by the output length limit (done_reason "length") are never executed
TRUNCATED_CALL_NOTE = (
    "ERROR: your previous tool call was cut off by the output length limit and was NOT executed: "
    "repeat it with smaller arguments (e.g. edit in smaller pieces)."
)
# The colon does NOT count as an ending: "Here are the results:" followed by nothing is a truncated answer
SENTENCE_ENDINGS = (".", "!", "?", ")", "`", "*", "\"", "»")
# A single line of at most this many words ending with a letter is a complete short answer, not a truncated one
SHORT_ANSWER_WORDS = 2


# Minimum room for the history of the turn (requests, tool results, notes) on top of prompt and tools,
# AFTER the reserve for the answer (context_builder.reply_reserve)
WORKING_ROOM_TOKENS = 5000
CONTEXT_STEP = 4096


def required_context(fixed_tokens: int, room: int = WORKING_ROOM_TOKENS, reply_tokens: int | None = None) -> int:
    """
    Minimum context (a multiple of 4096) so that prompt + tools + working room fit the history budget of the
    context builder: window - reply_reserve(window, reply_tokens) - fixed >= room (truncation guard: prompt +
    reserve <= num_ctx). reply_tokens: the output expected for the turn (None = a chat turn, 2560). E.g. prompt
    2600 + tools 7900 + note 1000 tokens = 11500: 20480 leaves 20480 - 2560 - 11500 = 6420 >= 5000 (with the old
    fixed 25% reserve it took 24576). The WHOLE expected reply counts (full_reply_reserve, never the capped share):
    a context planned this way holds prompt + answer; when it cannot grow, the step caps num_predict (reply_limit).
    """
    window = -(-(fixed_tokens + room) // CONTEXT_STEP) * CONTEXT_STEP
    while window - full_reply_reserve(reply_tokens) - fixed_tokens < room:
        window += CONTEXT_STEP
    return window


# Tool-call parsing failures of the backend (Ollama could not parse the model's tool-call markup and answered
# with an error instead of a message): the step is retried instead of ending the turn
TOOL_CALL_PARSE_ERROR = re.compile(
    r"XML syntax error|element <\w+> closed by|error parsing tool call|failed to parse tool call|"
    r"tool.?call.{0,40}(pars|malformed|invalid|unexpected)|(pars|unmarshal)\w*.{0,40}tool.?call", re.I | re.S)
MALFORMED_CALL_NOTE = (
    "[System note] Your previous tool call was malformed: the backend could not parse it and it was NOT executed. "
    "Emit ONE valid tool call now (correct format, every parameter closed), or answer in text."
)
TEXT_TOOLS_NOTE = (
    "[System note] Native tool calls are failing. To use a tool, write in your answer ONE line exactly like:\n"
    '<tool_call>{{"name": "TOOL_NAME", "arguments": {{"param": "value"}}}}</tool_call>\n'
    "with valid JSON arguments. Available tools (name(parameters, * = required): purpose):\n{tools}"
)
TOOL_CALL_FAILED_TEXT = (
    "I could not complete this step: the model wrote a malformed tool call {count} times in a row and the backend "
    "could not parse it ({error}). The work done so far is kept; the checks below report its state."
)


def is_tool_call_parse_error(exc: BaseException) -> bool:
    """True for a backend error caused by tool-call markup it could not parse (never for timeouts, cancels...)."""
    if isinstance(exc, (asyncio.CancelledError, asyncio.TimeoutError)):
        return False
    return bool(TOOL_CALL_PARSE_ERROR.search(str(exc)))


def describe_tools_as_text(definitions: list | None, max_description: int = 140, sentences: bool = False) -> str:
    """
    Compact text description of tool definitions (engine/tools/framework/definition.ToolDefinition), for a request
    sent without native tools: the text adapter of the canonical model. sentences (agent.tool_listing_sentences):
    a long description is cut on a sentence boundary (definition.brief_description) with "(details: find_tools)"
    when find_tools is among the tools; off = the old cut at the last word before max_description.
    """
    from engine.tools.framework.definition import brief_description

    definitions = list(definitions or [])
    more = "details: find_tools" if any(d.name == "find_tools" for d in definitions) else ""
    lines = []
    for definition in definitions:
        schema = definition.input_schema or {}
        required = set(schema.get("required") or [])
        params = ", ".join(f"{name}{'*' if name in required else ''}: {(spec or {}).get('type', 'any')}"
                           for name, spec in (schema.get("properties") or {}).items())
        description = " ".join(str(definition.description or "").split())
        if sentences:
            description = brief_description(description, max_description, more)
        elif len(description) > max_description:
            description = description[:max_description].rsplit(" ", 1)[0] + "..."
        lines.append(f"- {definition.name}({params}): {description}")
    return "\n".join(lines)


def looks_truncated(text: str) -> bool:
    """
    An answer that ends mid-sentence looks truncated: last line ending with a letter,
    a comma or a colon. URLs, numbers, emoji, table rows and code blocks do not.
    """
    stripped = text.rstrip()
    if not stripped or stripped.endswith(SENTENCE_ENDINGS) or stripped.endswith("```"):
        return False
    last_line = stripped.splitlines()[-1].strip()
    if last_line.startswith(("|", "-", "*", "#", ">")) or "://" in last_line.split()[-1]:
        return False
    if last_line[-1].isalpha():
        # A short one-line answer without punctuation ("Hello", "Sure", "Ciao Marco") is complete, not cut
        return not ("\n" not in stripped and len(stripped.split()) <= SHORT_ANSWER_WORDS)
    return last_line[-1] in ",:;"


def truncation_nudge_due(text: str, done_reason: str, length_only: bool = True) -> bool:
    """
    Whether a final answer gets the "it stopped mid-sentence" reminder. length_only (agent.truncation_nudge_length_only):
    only when the backend says the answer was cut by the output limit (done_reason "length"), or when it ends by
    announcing a next step (":") without making it; the old shape heuristic (looks_truncated) fired on complete answers
    such as a list item without a period or one capitalised word. Off: the heuristic, as before.
    """
    if not length_only:
        return looks_truncated(text)
    stripped = (text or "").rstrip()
    return bool(stripped) and (done_reason == "length" or stripped.endswith(":"))


@dataclass
class AgentConfig:
    model: ModelInfo
    tools: list[Tool]
    think: bool = False
    options: dict = field(default_factory=dict)
    max_steps: int = 15
    stream_to_user: bool = True          # True: text and messages visible in the chat
    agent_label: str | None = None       # name of the specialist
    coding: bool = False                 # coding mode (initial analysis, progress check)
    program: bool = False                # a request made by writing a program (engine/coding/turn/program_request.py):
                                         # thinks like coding, plain talk leaves its content alone; nothing else changes
    initial_analysis: bool = True        # False with "fast" effort: no written analysis before acting
    lean: bool = False                   # lean harness profile of a coding turn (engine/agents/strategy/harness_profile.py)
    lean_mode: bool = False              # lean coding mode (agent.coding_lean_mode, engine/agents/loop/lean_mode.py)
    fixed_tools: bool = False            # the tool set is an allowlist (custom agent / assistant / fixed request): the loop
                                         # adds no turn tools of its own (run_helper, code_mode, think)
    # agent.<switch> values of this turn only (engine/core/settings/agent_coding.py TURN_SWITCHES and turn_setting:
    # the coding bench's paired arms); empty = every switch from the settings, as before
    agent_overrides: dict = field(default_factory=dict)


@dataclass
class ModelTurn:
    content: str = ""
    thinking: str = ""
    tool_calls: list[dict] = field(default_factory=list)
    done_reason: str = ""                # "stop", "length" (output limit or context full)...
    prompt_eval_count: int = 0
    eval_count: int = 0
    estimated_tokens: int = 0            # estimate of the prompt (messages + tool definitions)
    unparsed_calls: int = 0              # tool calls returned without a name (cut too early to be identified)
    cut_notes: dict[str, str] = field(default_factory=dict)   # call id -> how to go on with a cut write (cut_write.py)
    call_failed: bool = False            # every recovery of a malformed tool call failed: content is a system notice


def offered_tools(tools: list, context: Any) -> list:
    """The tools of this turn; a chat bound to a remote host gets its remote versions (the SSH workspace package is
    imported only then, so a local chat never loads it)."""
    if getattr(context, "remote", None) is None:
        return list(tools)
    from engine.coding.remote import tools as remote_tools
    return remote_tools.swapped(tools, context)
