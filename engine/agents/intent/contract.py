"""
The Intent Contract of a request: what the user wants, in one compact structure.

It extends the requirements checklist of a coding turn (engine/agents/modes/requirements.py, composed: the RequirementSet
keeps its extraction, checks and fix rounds) with goal, action class, constraints, answer format, read-only intent,
quoted commands, input -> output examples, vague comparatives and, from the model's side question of long requests,
material unknowns, declared assumptions and success criteria.

The contract reaches the model ONCE, as one step note right after the request (prompt-cache contract): the
requirements list exactly as before, followed by a short "Intent" section within a token budget (200-400 tokens,
less for small contexts). Nothing here enforces anything yet: read-only, commands and examples are shown to the model
(enforcement comes with a later wave).

Links: the URLs written by the user are read FIRST (fetch_webpage / view_webpage, before any web search; a light
reminder follows a web search made before reading them, engine/agents/intent/links.py), and a request for links that
work ("make sure", "che funzioni") asks the model to open every link it proposes and report what it found per link.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from engine.agents.intent.readings import Reading
from engine.agents.intent.readings import lines as reading_lines
from engine.agents.intent.detectors import ACTIONS, ANSWER, ACT_OUTSIDE, MAX_URLS, is_performance_term
from engine.agents.prompts.prompt_overrides import prompt_text
from engine.llm.context.context_builder import estimate_text_tokens

DEFAULT_NOTE_TOKENS = 300
MIN_NOTE_TOKENS = 120
MAX_NOTE_TOKENS = 400
MAX_UNKNOWNS = 3
MAX_ASSUMPTIONS = 4
MAX_CRITERIA = 5
LINE_CHARS = 260
ITEM_CHARS = 140

SECTION_TITLE = "## Intent of this request (follow it; do not repeat it to the user)"
# Model-facing lines of the clarification decision (clarify.py); {unknowns} = the unknowns joined by "; ".
# Tunable offline on a staging engine only (engine/agents/prompts/prompt_overrides.py, scripts/evolve/evolve_comprehension.py)
CLARIFY_FIRST_LINE = ("Clarify first: before any other tool, ask the user exactly ONE short question (with ask_user; "
                      "without it, as your whole answer); ask nothing else and do not start the work in this turn")
CLARIFY_COVERS_LINE = "The question covers: {unknowns}"
CLARIFY_DEFAULT_LINE = ("Propose your default in the same question (\"I'll proceed with X unless you say otherwise\") "
                        "and offer it as the first option")
AUTONOMOUS_LINE = ("Nobody can answer questions in this turn (automation): do not ask anything; pick reasonable defaults, "
                   "state them in the answer and complete the task")
ASSUME_LINE = "Make reasonable assumptions for: {unknowns} - and state them in your answer"
UNKNOWNS_LINE = "Unknowns (do not invent them: pick a reasonable default and declare it): {unknowns}"
# Links of the request (model-facing). USER_LINKS_LINE is followed by USER_LINKS_LIST with the links shown
USER_LINKS_LINE = ("The user gave these links: read them with fetch_webpage (or view_webpage for JavaScript pages) "
                   "BEFORE searching the web; base the answer on them and say where you used other sources")
USER_LINKS_LIST = "User links: {urls}"
VERIFY_LINKS_LINES = (
    "The user wants links that work: OPEN each link you propose (fetch_webpage / view_webpage, or check_links for "
    "several) before giving it; never list links you did not open",
    "Report per link: verified reachable / blocked in the user's country (geo-block, HTTP 451/403, \"not available in "
    "your country\") / paywall or login / dead. Reachable is not playable: a stream is confirmed only by opening it "
    "(play_media / view_webpage)",
    "When a link is geo-blocked, mention only official legal options (e.g. the broadcaster's international service), "
    "never VPNs or other ways around the block",
)
DISPLAY_URL_CHARS = 80
DISPLAY_QUERY_CHARS = 24
FORMAT_NAMES = {
    "command_only": "only the command, no explanation",
    "one_line": "one line",
    "table": "a table",
    "no_explanations": "no explanations",
    "full_file": "the whole file",
}


def note_budget(num_ctx: int | None) -> int:
    """Token cap of the Intent section: ~1/40 of the context, between MIN_NOTE_TOKENS and MAX_NOTE_TOKENS."""
    if not num_ctx or num_ctx <= 0:
        return DEFAULT_NOTE_TOKENS
    return max(MIN_NOTE_TOKENS, min(MAX_NOTE_TOKENS, int(num_ctx) // 40))


def _short(text: Any, limit: int = ITEM_CHARS) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit - 3].rstrip() + "..."


def display_url(url: str, limit: int = DISPLAY_URL_CHARS) -> str:
    """A link as shown in the note: a long query string / fragment is cut (the real URL stays in the contract)."""
    url = str(url or "")
    base, sep, query = url.partition("?")
    if not sep:
        base, sep, query = url.partition("#")
    shown = base + (sep + query if len(query) <= DISPLAY_QUERY_CHARS else sep + "...") if sep else base
    return shown if len(shown) <= limit else shown[:limit - 3] + "..."


def format_name(answer_format: str | None) -> str:
    if not answer_format:
        return ""
    if answer_format.startswith("max_sentences:"):
        count = answer_format.split(":", 1)[1]
        return "one sentence" if count == "1" else f"at most {count} sentences"
    return FORMAT_NAMES.get(answer_format, answer_format)


def _structure(state: Any) -> Any:
    """A stored problem structure (reasoning, RSN-1), read only when the state has one (no import otherwise)."""
    if not isinstance(state, dict):
        return None
    from engine.agents.reasoning.representation import ProblemStructure
    return ProblemStructure.from_state(state)


@dataclass
class IntentContract:
    goal: str = ""
    action: str = ANSWER                     # answer | explain | research | plan | create | modify | act_outside
    constraints: list[str] = field(default_factory=list)
    context_refs: list[str] = field(default_factory=list)       # names / references resolved before the turn (resolve.py)
    unknowns: list[str] = field(default_factory=list)
    assumptions: list[str] = field(default_factory=list)
    success_criteria: list[str] = field(default_factory=list)
    commands: list[str] = field(default_factory=list)            # commands quoted in the request (to verify)
    expected_outputs: dict[str, str] = field(default_factory=dict)   # command -> expected output, when stated
    examples: list[dict] = field(default_factory=list)           # [{"input", "output"}]
    answer_format: str | None = None         # command_only | one_line | table | no_explanations | full_file | max_sentences:N
    answer_language: str | None = None       # explicit "answer in Italian"
    vague_terms: list[str] = field(default_factory=list)
    read_only: bool = False                  # explain / analyse / propose without changing anything
    autonomous: bool = False                 # automation / benchmark: no questions, declared assumptions only
    source: str = "deterministic"            # deterministic | model
    follows_up: str = ""                     # goal of the previous task this follow-up continues
    clarify: str = ""                        # clarify.py decision of this turn: ask | assume | "" (nothing unknown)
    clarify_asked: bool = False              # a question was already asked for this task (at most one per task)
    requirements: Any = None                 # engine.agents.modes.requirements.RequirementSet (composed, not replaced)
    urls: list[str] = field(default_factory=list)                # links written by the user (read them first)
    verify_links: bool = False               # links / streams the user wants to WORK: open each one before giving it
    reading: Any = None                      # readings.Reading: a phrase with two readings (agent.readings, off)
    structure: Any = None                    # reasoning ProblemStructure of a hard turn (reasoning.problem_structure, off)
    hint: str = ""                           # the single hint slot (engine/agents/reasoning/slot.py; "" = empty)

    # ------------------------------------------------------------------ note
    def informative(self) -> bool:
        """Anything the model would not already read in the request's first sentence (else: no section at all)."""
        return bool(self.autonomous or self.read_only or self.action == ACT_OUTSIDE or self.answer_format or self.answer_language
                    or self.vague_terms or self.commands or self.examples or self.unknowns or self.assumptions
                    or self.success_criteria or self.follows_up or (self.constraints and not self.requirements)
                    or self.context_refs or self.urls or self.verify_links or self.reading is not None
                    or self.structure is not None or bool(self.hint))

    def _lines(self) -> list[str]:
        """Lines of the Intent section in priority order (the first ones survive a tight budget)."""
        lines = []
        if self.autonomous:
            lines.append(AUTONOMOUS_LINE)
        if self.clarify == "ask" and self.unknowns:
            lines.append(prompt_text("clarify_first", CLARIFY_FIRST_LINE).format())
            lines.append(prompt_text("clarify_covers", CLARIFY_COVERS_LINE).format(
                unknowns="; ".join(_short(u, 75) for u in self.unknowns)))
            lines.append(prompt_text("clarify_default", CLARIFY_DEFAULT_LINE).format())
        lines.extend(reading_lines(self.reading))            # two readings: the question's both, or the one acted on
        if self.read_only:
            lines.append(f"Action: {self.action} (read-only requested: explain or propose, do not change files)")
        elif self.action == ACT_OUTSIDE:
            lines.append("Action: act_outside (an action outside this computer: it needs the user's confirmation)")
        if self.urls:
            lines.append(USER_LINKS_LINE)
            lines.append(USER_LINKS_LIST.format(urls="; ".join(display_url(u) for u in self.urls)))
        if self.verify_links:
            lines.extend(VERIFY_LINKS_LINES)
        if self.follows_up:
            lines.append(f"Continues the previous task: {_short(self.follows_up, 200)}")
        if self.context_refs:
            lines.append("Resolved before the turn: " + "; ".join(_short(r, 120) for r in self.context_refs))
        if self.goal and (self.source == "model" or self.follows_up or not self.requirements):
            lines.append(f"Goal: {_short(self.goal, 220)}")
        fmt = format_name(self.answer_format)
        if fmt or self.answer_language:
            parts = [f"Answer format: {fmt}"] if fmt else []
            if self.answer_language:
                parts.append(f"answer in {self.answer_language}")
            lines.append("; ".join(parts))
        # Constraints are already in the requirements list of coding turns: here only when there is none, or when
        # some are inherited from the previous task
        if self.constraints and (not self.requirements or self.follows_up):
            lines.append("Constraints: " + "; ".join(_short(c) for c in self.constraints))
        for term in self.vague_terms:
            if is_performance_term(term):
                lines.append(f"Vague goal '{term}': measure a baseline before changing and compare after")
            else:
                lines.append(f"Vague goal '{term}': state the concrete criterion you apply")
        if self.commands:
            shown = []
            for command in self.commands:
                expected = self.expected_outputs.get(command)
                shown.append(f"`{_short(command, 120)}`" + (f" (expected: {_short(expected, 60)})" if expected else ""))
            lines.append("Commands to verify at the end: " + "; ".join(shown))
        if self.examples:
            lines.append("Examples: " + "; ".join(f"{_short(e.get('input'), 80)} -> {_short(e.get('output'), 60)}"
                                                 for e in self.examples))
        if self.success_criteria:
            lines.append("Done when: " + "; ".join(_short(c) for c in self.success_criteria))
        if self.unknowns and self.clarify == "assume":
            lines.append(prompt_text("assume", ASSUME_LINE).format(unknowns="; ".join(_short(u) for u in self.unknowns)))
        elif self.unknowns and self.clarify != "ask":
            lines.append(prompt_text("unknowns", UNKNOWNS_LINE).format(
                unknowns="; ".join(_short(u) for u in self.unknowns)))
        if self.assumptions:
            lines.append("Assumptions (state them in the final answer): " + "; ".join(_short(a) for a in self.assumptions))
        if self.structure is not None:                    # hard turns only (reasoning.problem_structure): last, so the
            lines.extend(self.structure.lines())          # lines above never change
        if self.hint:
            lines.append(self.hint)
        return [_short(line, LINE_CHARS) for line in lines]

    def section(self, budget_tokens: int = DEFAULT_NOTE_TOKENS) -> str:
        """The Intent section alone ("" when it carries nothing new), within budget_tokens."""
        if not self.informative():
            return ""
        budget = max(MIN_NOTE_TOKENS // 2, min(MAX_NOTE_TOKENS, int(budget_tokens or DEFAULT_NOTE_TOKENS)))
        kept = [SECTION_TITLE]
        used = estimate_text_tokens(SECTION_TITLE)
        for line in self._lines():
            cost = estimate_text_tokens(line) + 1
            if used + cost > budget:
                break
            kept.append(line)
            used += cost
        return "\n".join(kept) if len(kept) > 1 else ""

    def note(self, budget_tokens: int = DEFAULT_NOTE_TOKENS) -> str:
        """
        The one step note of the request: the requirements checklist exactly as before (when there is one), then
        the Intent section (capped at budget_tokens).
        """
        requirements = self.requirements.note() if self.requirements else ""
        return "\n\n".join(part for part in (requirements, self.section(budget_tokens)) if part)

    # ------------------------------------------------------------------ continuity and state
    def to_state(self) -> dict:
        """Durable task state (agents/task_store.py part "intent"); the requirements are saved by their own part."""
        return {"goal": self.goal, "action": self.action, "constraints": list(self.constraints),
                "context_refs": list(self.context_refs), "unknowns": list(self.unknowns),
                "assumptions": list(self.assumptions), "success_criteria": list(self.success_criteria),
                "commands": list(self.commands), "expected_outputs": dict(self.expected_outputs),
                "examples": [dict(e) for e in self.examples], "answer_format": self.answer_format,
                "answer_language": self.answer_language, "vague_terms": list(self.vague_terms),
                "read_only": self.read_only, "autonomous": self.autonomous, "source": self.source,
                "follows_up": self.follows_up, "clarify": self.clarify, "clarify_asked": self.clarify_asked,
                "urls": list(self.urls), "verify_links": self.verify_links,
                "reading": self.reading.to_state() if self.reading is not None else None,
                **({"structure": self.structure.to_state()} if self.structure is not None else {}),
                **({"hint": self.hint} if self.hint else {})}

    @classmethod
    def from_state(cls, state: dict | None, requirements: Any = None) -> "IntentContract":
        state = state if isinstance(state, dict) else {}

        def strings(key: str, limit: int = 12) -> list[str]:
            return [str(v) for v in (state.get(key) or []) if isinstance(v, (str, int, float)) and str(v).strip()][:limit]
        action = str(state.get("action") or ANSWER)
        return cls(goal=str(state.get("goal") or ""), action=action if action in ACTIONS else ANSWER,
                   constraints=strings("constraints"), context_refs=strings("context_refs"),
                   unknowns=strings("unknowns", MAX_UNKNOWNS), assumptions=strings("assumptions", MAX_ASSUMPTIONS),
                   success_criteria=strings("success_criteria", MAX_CRITERIA), commands=strings("commands"),
                   expected_outputs={str(k): str(v) for k, v in (state.get("expected_outputs") or {}).items()}
                   if isinstance(state.get("expected_outputs"), dict) else {},
                   examples=[{"input": str(e.get("input", "")), "output": str(e.get("output", ""))}
                             for e in state.get("examples") or [] if isinstance(e, dict)],
                   answer_format=state.get("answer_format") or None, answer_language=state.get("answer_language") or None,
                   vague_terms=strings("vague_terms"), read_only=bool(state.get("read_only")),
                   autonomous=bool(state.get("autonomous")), source=str(state.get("source") or "deterministic"),
                   follows_up=str(state.get("follows_up") or ""),
                   clarify=str(state.get("clarify") or "") if state.get("clarify") in ("ask", "assume") else "",
                   clarify_asked=bool(state.get("clarify_asked")), requirements=requirements,
                   urls=strings("urls", MAX_URLS), verify_links=bool(state.get("verify_links")),
                   reading=Reading.from_state(state.get("reading")), structure=_structure(state.get("structure")),
                   hint=str(state.get("hint") or "")[:LINE_CHARS])

    # ------------------------------------------------------------------ user-visible summaries
    def summary_rows(self) -> list[dict]:
        """Rows for the end-of-turn summaries (kind + text): declared assumptions and open unknowns."""
        rows = [{"kind": "assumption", "text": _short(a, 200)} for a in self.assumptions]
        rows += [{"kind": "unknown", "text": _short(u, 200)} for u in self.unknowns]
        return rows

    def card(self, card_id: str) -> dict:
        """"Here is what I understood" card of a long task (file-less attachment of kind "intent", no `path`).
        format: the answer_format key (e.g. "table", "max_sentences:2"; "" = none), format_text: its English name."""
        return {"id": card_id, "kind": "intent", "name": "intent", "goal": _short(self.goal, 300),
                "action": self.action, "read_only": self.read_only,
                "constraints": [_short(c, 200) for c in self.constraints],
                "assumptions": [_short(a, 200) for a in self.assumptions],
                "unknowns": [_short(u, 200) for u in self.unknowns],
                "format": self.answer_format or "", "format_text": format_name(self.answer_format)}
