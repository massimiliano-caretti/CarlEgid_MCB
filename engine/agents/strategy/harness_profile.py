"""
Harness profile of a coding turn: agent.harness (full | lean | auto), overridable per request ("harness") and per
model (agent.strategy_overrides, engine/agents/strategy/strategy_overrides.py).

full (default): every layer as configured - nothing changes.
lean: the fewest model calls and the least prompt text, with the context prepared by code instead of discovered by the
model. Motivation, measured (scripts/bench/waste_report.py on the full-v2-20261007 benchmark run): on a local model about 80%
of a coding turn is GENERATION; 16% of it went to calls the harness asks for (working memory, compaction, initial
analysis) and 25% to exploratory print scripts. A lean coding turn:
  - prompt: a short coding method (prompts.LEAN_CODING_MODE) in place of the coding, working and memory guides; no
    few-shot examples, workflow example or prompt fragment
  - tools: LEAN_TOOLS only (read, search, edit, test, run, ask); no working memory, todo list, delegation, candidates
  - before the first step: no initial analysis, no requirements / intent side question, no Agentless safe mode;
    instead the failing-test pre-fetch (engine/coding/analysis/failing_test_prefetch.py) and the DETERMINISTIC localization
    (no model picks, no spec inference)
  - during the turn: no recitation, no task-state compaction call (the plain trim), no automatic recall, no model-gap
    assists, no debugging-protocol notes
  - after: verification at most "light" (diagnostics, tests, one fix round), no best-of-N / tree search
Never changed by the profile: sandbox, permissions, destructive guard, protected paths, the final evidence check.
Whether lean is better is a question for the benchmark (suite micro / v2, A/B full vs lean): the default stays full.
auto: the profile with the better MEASURED score for the turn's model and kind of coding task on this machine
(engine/agents/strategy/harness_choice.py); full until both profiles have enough turns. A lean turn chosen by auto keeps the
turn's verification level (its tests and fix rounds are never cut by the choice).
"""

from __future__ import annotations

FULL, LEAN, AUTO = "full", "lean", "auto"
MODES = (FULL, LEAN)
# Tools of a lean coding turn (those of the chat's edit format among them; the rest are not offered)
LEAN_TOOLS = frozenset({
    "read_file", "list_directory", "find_files", "search_code", "file_outline", "code_navigation",
    "edit_file", "multi_edit", "write_file", "replace_symbol", "apply_patch",
    "run_tests", "run_shell", "run_python", "git_status", "git_diff", "undo_changes", "ask_user",
})
LEAN_MAX_VERIFICATION = "light"
VERIFICATION_ORDER = ("off", "light", "standard", "thorough")


def mode_of(value) -> str:
    """'full' or 'lean' (anything else, None included, is 'full')."""
    text = str(value or "").strip().lower()
    return text if text in MODES else FULL


def choice_of(value) -> str:
    """'full', 'lean' or 'auto' (anything else is 'full'; an unquoted YAML boolean too)."""
    text = "" if isinstance(value, bool) else str(value or "").strip().lower()
    return text if text in (FULL, LEAN, AUTO) else FULL


def setting_of(agent) -> str:
    """agent.harness of an agent settings section: full | lean | auto."""
    return choice_of(getattr(agent, "harness", FULL))


def resolve(settings, override: str | None, coding: bool) -> str:
    """The profile of a turn: only coding turns can be lean; the request's choice wins over agent.harness."""
    if not coding:
        return FULL
    if override:
        return mode_of(override)
    return mode_of(getattr(getattr(settings, "agent", None), "harness", FULL))


def lean_tools(tools: list) -> list:
    """The lean tool set, keeping the order (and the restrictions) the turn already applied."""
    return [tool for tool in tools if tool.name in LEAN_TOOLS]


def capped_level(level: str) -> str:
    """The verification level of a lean turn: the turn's level, at most LEAN_MAX_VERIFICATION (never raised)."""
    if level not in VERIFICATION_ORDER:
        return level
    cap = VERIFICATION_ORDER.index(LEAN_MAX_VERIFICATION)
    return VERIFICATION_ORDER[min(VERIFICATION_ORDER.index(level), cap)]
