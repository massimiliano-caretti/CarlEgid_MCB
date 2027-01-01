"""
ask_user: the model asks the user one question, or a few related ones, and the turn ends on them.

Each question has 2-5 options. An option can carry a one-line description (its meaning or trade-off) and, with
agent.ask_user_previews on, a short preview. The model can mark the option it RECOMMENDS: that option is moved to the
front and the interfaces badge it. multi_select lets the user pick several options. Up to MAX_MORE_QUESTIONS more
questions are answered together in one form. Every card also offers a free-text "Other" answer. While the user is
away (SG-9, engine/agents/away/) the questions are held for his return and the turn goes on (no card, no end).

The chat card is the "choices" attachment: `options` (the first question's labels, which older clients read) plus
`questions`, one entry per question ({question, header, options: [{label, description, preview}], recommended, multi}).
The user's answer comes back as the next user message: the label of the option for one single-choice question,
otherwise one "question → answers" line per question (interface/js/components/choice_card.js).
"""

from __future__ import annotations

import copy

from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

# --------------------------------------------------------------------------- #
# Limits
# --------------------------------------------------------------------------- #

MAX_OPTIONS = 5
MAX_OPTION_CHARS = 120
MAX_DETAIL_CHARS = 160
MAX_MORE_QUESTIONS = 3
MAX_PREVIEW_CHARS = 600
MAX_PREVIEW_LINES = 12

# --------------------------------------------------------------------------- #
# Schema (kept short: it is sent to the model on every turn)
# --------------------------------------------------------------------------- #

_QUESTION_PROPERTIES = {
    "question": {"type": "string", "description": "Clear and short question"},
    "options": {"type": "array", "items": {"type": "string"}, "description": "2-5 short answers (none: free text)"},
    "details": {"type": "array", "items": {"type": "string"}, "description": "Optional: one line per option"},
    "recommended": {"type": "integer", "description": "Number (1 = first) of the option you recommend"},
    "multi_select": {"type": "boolean", "description": "true: several options can be chosen"},
}
# The extra questions take the same fields (no details), with the shortest descriptions
_MORE_QUESTION = {"type": "object", "required": ["question"], "properties": {
    "question": {"type": "string", "description": "Question"},
    "options": {"type": "array", "items": {"type": "string"}, "description": "Answers"},
    "recommended": {"type": "integer", "description": "Recommended option number"},
    "multi_select": {"type": "boolean", "description": "Several can be chosen"},
}}

PREVIEWS_PROPERTY = {
    "type": "array", "items": {"type": "string"},
    "description": "Optional: one SHORT preview per option, same order (a few lines of code or a layout sketch); "
                   "use \"\" for an option without one",
}


class AskUserTool(Tool):
    name = "ask_user"
    read_only = True
    group = "agents"
    description = (
        "Asks the user a QUESTION when the request is ambiguous or their choice is needed, instead of guessing; the "
        "turn ends and resumes on the answer. Not for obvious confirmations or what you can find out yourself."
    )
    input_schema = {
        "type": "object",
        "properties": {
            **_QUESTION_PROPERTIES,
            "more_questions": {"type": "array", "description": "Optional: up to 3 more related questions",
                               "items": _MORE_QUESTION},
        },
        "required": ["question"],
    }
    annotations = ToolAnnotations(open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.agents.delegation import unattended
        if unattended.of(context):               # nobody can answer: assume and go on, the run never stops on it
            return ToolResult(unattended.ASK_REFUSED)
        previews_on = previews_enabled(getattr(context.services, "settings", None))
        first = clean_question(arguments, previews_on)
        if first is None:
            return ToolResult.failure("empty question")
        more = arguments.get("more_questions")
        extra = [q for q in (clean_question(item, previews_on) for item in (more if isinstance(more, list) else [])
                             if isinstance(item, dict)) if q is not None][:MAX_MORE_QUESTIONS]
        questions = [first, *extra]
        from engine.agents.away.turn import hold_question
        if (held := hold_question(context, arguments, questions)) is not None:
            return held                          # SG-9: the user is away, the questions wait for his return
        labels = [option["label"] for option in first["options"]]
        previews = [option["preview"] for option in first["options"]]
        text = first["question"] if not extra else "\n".join(f"{n}. {q['question']}" for n, q in enumerate(questions, 1))
        has_card = bool(labels) or bool(extra)
        return ToolResult(text, choices=labels or None,
                          choice_previews=previews if any(p.strip() for p in previews) else None,
                          choice_questions=questions if has_card else None, end_turn=True)


# --------------------------------------------------------------------------- #
# One question, cleaned: options capped, the recommended one first
# --------------------------------------------------------------------------- #

def clean_question(raw: dict, previews_on: bool = False) -> dict | None:
    """{question, header, options: [{label, description, preview}], recommended, multi}; None without a question."""
    question = str(raw.get("question") or "").strip()
    if not question:
        return None
    labels = [str(o).strip()[:MAX_OPTION_CHARS] for o in (raw.get("options") or []) if str(o).strip()][:MAX_OPTIONS]
    details = _aligned(raw.get("details"), len(labels), MAX_DETAIL_CHARS)
    previews = (clean_previews(raw.get("previews"), len(labels)) if previews_on else None) or [""] * len(labels)
    options = [{"label": label, "description": " ".join(detail.split()), "preview": preview}
               for label, detail, preview in zip(labels, details, previews)]
    recommended = _option_number(raw.get("recommended"), len(options))
    if recommended is not None:
        options.insert(0, options.pop(recommended))       # the recommended answer comes first, as a person says it
        recommended = 0
    multi = raw.get("multi_select") is True or str(raw.get("multi_select")).lower() == "true"
    return {"question": question, "header": "", "options": options, "recommended": recommended,
            "multi": bool(multi and len(options) > 1)}


def _option_number(value, count: int) -> int | None:
    """The 0-based index of a 1-based option number (a numeric string too); None when out of range or absent."""
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return number - 1 if 1 <= number <= count else None


def _aligned(raw, count: int, limit: int) -> list[str]:
    items = [str(item or "").strip()[:limit] for item in raw[:count]] if isinstance(raw, list) else []
    return items + [""] * (count - len(items))


# --------------------------------------------------------------------------- #
# Previews of the options (agent.ask_user_previews, off by default)
# --------------------------------------------------------------------------- #
# A short snippet per option (a code variant, a layout sketch) shown under its button. The `previews` parameter
# exists only in the copy of ask_user built for a turn with the setting on: off, the schema is byte-identical.

def previews_enabled(settings) -> bool:
    return bool(getattr(getattr(settings, "agent", None), "ask_user_previews", False))


def clean_previews(raw, count: int) -> list[str] | None:
    """One preview per option (capped in lines and characters), None when the model gave none at all."""
    if not isinstance(raw, list):
        return None
    previews = []
    for item in raw[:count]:
        text = str(item or "").strip("\n")
        lines = text.splitlines()
        if len(lines) > MAX_PREVIEW_LINES:
            text = "\n".join(lines[:MAX_PREVIEW_LINES] + ["..."])
        previews.append(text[:MAX_PREVIEW_CHARS])
    previews += [""] * (count - len(previews))
    return previews if any(p.strip() for p in previews) else None


def with_previews(tools: list, settings) -> list:
    """The turn's tools with ask_user accepting `previews` when agent.ask_user_previews is on (off: unchanged)."""
    if not previews_enabled(settings):
        return tools

    def extend(tool):
        clone = copy.copy(tool)
        schema = copy.deepcopy(tool.input_schema)
        schema["properties"]["previews"] = dict(PREVIEWS_PROPERTY)
        schema["properties"]["more_questions"]["items"]["properties"]["previews"] = dict(PREVIEWS_PROPERTY)
        clone.input_schema = schema
        return clone
    return [extend(tool) if tool.name == AskUserTool.name else tool for tool in tools]
