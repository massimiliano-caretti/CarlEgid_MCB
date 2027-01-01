"""
The reviewable plan and the sites of a deep research (UNS-14).

    clean_request(raw)                 the `research` field of a chat request, checked (ValueError with the problem)
    saved_sites / save_sites           a user's saved default sites (data/research_sites/<user>.json)
    effective_rules(settings, user, allow, block)
                                       the SiteRules of a run: the run's own allowed list, else the user's saved one,
                                       else agent.research_allowed_sites; blocked = agent.research_blocked_sites + the
                                       run's own list (else the user's saved one). A blocked site always wins
    plan_card(...)                     the "research_plan" chat card (interface/js/components/research_plan_card.js)
    write_trace(path, ...)             the run's trace next to the report: the plan and where it came from, the
                                       searches sent, the sites, every result the rules dropped and the sources kept

The request field:
    {"step": "plan" | "run", "question": str, "queries": [str] (run), "depth": "normal" | "deep" | None,
     "allow_sites": [pattern] | None, "block_sites": [pattern] | None (None = the defaults), "edited": bool,
     "card_id": str | None (the card the run came from: marked as run)}
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

from engine.core.atomic_write import atomic_write
from engine.core.ids import new_id, utc_now_iso
from engine.tools.web.site_rules import SiteRules, parse_patterns

if TYPE_CHECKING:
    from engine.core.service_views import ConversationStorage

logger = logging.getLogger(__name__)

CARD_KIND = "research_plan"
STEPS = ("plan", "run")
MAX_QUESTION_CHARS = 2000
MAX_QUERY_CHARS = 300
MAX_QUERIES = 12
SITES_FOLDER = "research_sites"


# --------------------------------------------------------------------------- #
# The request field
# --------------------------------------------------------------------------- #

def _sites(raw: Any, name: str) -> list[str] | None:
    if raw is None:
        return None
    if not isinstance(raw, (list, str)):
        raise ValueError(f"{name} must be a list of sites")
    valid, invalid = parse_patterns(raw)
    if invalid:
        raise ValueError(f"{name}: not a site pattern: {', '.join(invalid[:5])}")
    return valid


def clean_queries(raw: Any) -> list[str]:
    """The searches of a plan: trimmed, one line each, without empty or repeated ones, at most MAX_QUERIES."""
    queries: list[str] = []
    for item in raw if isinstance(raw, list) else []:
        text = " ".join(str(item or "").split())[:MAX_QUERY_CHARS]
        if text and text not in queries:
            queries.append(text)
    return queries[:MAX_QUERIES]


def clean_request(raw: Any) -> dict | None:
    """The checked `research` field (None when absent); ValueError names what is wrong."""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError("research must be an object")
    step = raw.get("step")
    if step not in STEPS:
        raise ValueError("research.step must be plan or run")
    depth = raw.get("depth")
    if depth not in (None, "", "normal", "deep"):
        raise ValueError("research.depth must be normal or deep")
    question = " ".join(str(raw.get("question") or "").split())[:MAX_QUESTION_CHARS]
    queries = clean_queries(raw.get("queries"))
    if step == "run" and not queries:
        raise ValueError("research.queries: a plan to run needs at least one search")
    card_id = str(raw.get("card_id") or "")[:64]
    return {"step": step, "question": question, "queries": queries, "depth": depth or None,
            "allow_sites": _sites(raw.get("allow_sites"), "research.allow_sites"),
            "block_sites": _sites(raw.get("block_sites"), "research.block_sites"),
            "edited": raw.get("edited") is True, "card_id": re.sub(r"[^\w-]", "", card_id) or None}


# --------------------------------------------------------------------------- #
# A user's saved default sites
# --------------------------------------------------------------------------- #

def sites_file(settings: Any, user_id: str | None) -> Path:
    name = re.sub(r"[^\w-]", "_", user_id or "guest")[:80] or "guest"
    return Path(settings.paths.data_dir) / SITES_FOLDER / f"{name}.json"


def saved_sites(settings: Any, user_id: str | None) -> dict | None:
    """{allow, block} saved by this user, None when nothing was ever saved (or the file is unreadable)."""
    path = sites_file(settings, user_id)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.warning("Saved research sites not read (%s): %s", path, exc)
        return None
    if not isinstance(data, dict):
        return None
    return {"allow": parse_patterns(data.get("allow") or [])[0], "block": parse_patterns(data.get("block") or [])[0]}


def save_sites(settings: Any, user_id: str | None, allow: list[str], block: list[str]) -> dict:
    data = {"allow": list(allow), "block": list(block), "saved_at": utc_now_iso()}
    path = sites_file(settings, user_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(path, json.dumps(data, ensure_ascii=False, indent=1))
    return data


def engine_sites(settings: Any) -> tuple[list[str], list[str]]:
    """agent.research_allowed_sites / research_blocked_sites, as patterns (empty lists by default)."""
    agent = getattr(settings, "agent", None)
    allow = parse_patterns(getattr(agent, "research_allowed_sites", None) or [])[0]
    block = parse_patterns(getattr(agent, "research_blocked_sites", None) or [])[0]
    return allow, block


def effective_rules(settings: Any, user_id: str | None, allow: list[str] | None = None,
                    block: list[str] | None = None) -> SiteRules:
    engine_allow, engine_block = engine_sites(settings)
    saved = saved_sites(settings, user_id) if allow is None or block is None else None
    if allow is None:
        allow = saved["allow"] if saved else engine_allow
    if block is None:
        block = saved["block"] if saved else []
    blocked = list(dict.fromkeys([*engine_block, *block]))
    return SiteRules(allow=list(allow), block=blocked)


def review_enabled(settings: Any) -> bool:
    return bool(getattr(getattr(settings, "agent", None), "research_review_plan", False))


# --------------------------------------------------------------------------- #
# The card and the trace
# --------------------------------------------------------------------------- #

def plan_card(question: str, queries: list[str], depth: str, rules: SiteRules, settings: Any) -> dict:
    _, engine_block = engine_sites(settings)
    return {"id": new_id(), "kind": CARD_KIND, "name": "research plan", "question": question,
            "queries": list(queries), "depth": depth, "allow_sites": list(rules.allow),
            "block_sites": [site for site in rules.block if site not in engine_block],
            "engine_blocked": engine_block, "status": "pending"}


def plan_text(question: str, queries: list[str]) -> str:
    """The message of the plan card (model-facing, like every tool result): nothing has run yet."""
    lines = "\n".join(f"{number}. {query}" for number, query in enumerate(queries, 1))
    return (f"[Research plan] {len(queries)} searches planned for: {question}\n{lines}\n"
            "Nothing has run yet: the user edits the plan on the card and runs it.")


def mark_card_run(services: "ConversationStorage", conversation_id: str, card_id: str | None) -> None:
    """The card the run came from shows that it ran (when the chat is drawn again)."""
    if not card_id:
        return
    try:
        for message in reversed(services.conversations.list_messages(conversation_id)):
            attachments = message.get("attachments") or []
            if any(isinstance(item, dict) and item.get("id") == card_id and item.get("kind") == CARD_KIND
                   for item in attachments):
                updated = [{**item, "status": "ran", "ran_at": utc_now_iso()}
                           if isinstance(item, dict) and item.get("id") == card_id else item for item in attachments]
                services.conversations.set_attachments(message["id"], updated)
                return
    except Exception as exc:                 # the run itself never fails over its card
        logger.debug("Research plan card not marked: %s", exc)


def write_trace(path: Path, *, question: str, depth: str, plan: dict, searches: list[str], rules: SiteRules,
                sources: list[Any]) -> Path | None:
    data = {"question": question, "depth": depth, "plan": plan, "searches_sent": list(searches),
            "sites": rules.summary(), "sources": [{"number": s.number, "title": s.title, "url": s.url} for s in sources],
            "written_at": utc_now_iso()}
    try:
        atomic_write(path, json.dumps(data, ensure_ascii=False, indent=1))
    except OSError as exc:
        logger.warning("Research trace not written (%s): %s", path, exc)
        return None
    return path
