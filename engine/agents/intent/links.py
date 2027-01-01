"""
The links of the user's request are read FIRST (agent.intent_contract): the light run-time side of the contract's
link lines (contract.USER_LINKS_LINE).

A user who pastes a product page and asks a question about it expects the answer to come from that page: a model that
searches the web first tends to answer from whatever the search returns. The contract's note already says so; here,
when the model runs web_search while none of the user's links was read yet in this turn, the result of that search
gets ONE line reminding it (at most once per turn). Nothing is refused: the search runs and its results are kept.

A link counts as read when a reading tool (fetch_webpage, view_webpage, check_links) is CALLED on it: calls are observed
when they are announced, so a search and a read sent in the same answer (run in parallel) need no reminder.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

from engine.agents.intent.contract import display_url

READING_TOOLS = ("fetch_webpage", "view_webpage")
CHECK_TOOL = "check_links"
SEARCH_TOOL = "web_search"
# Model-facing (English): appended to the result of a web search made before reading the user's links
READ_LINKS_FIRST = ("[Reminder: the user gave links in the request ({urls}) and none was read yet: read them with "
                    "fetch_webpage (or view_webpage) before relying on these search results.]")


def link_key(url: str) -> str:
    """Host (without "www.") + path without the trailing "/": the same page with or without tracking parameters."""
    text = str(url or "").strip()
    if text.lower().startswith("www."):
        text = "https://" + text
    try:
        parsed = urlparse(text)
    except ValueError:
        return text.lower()
    host = (parsed.hostname or "").lower()
    host = host[4:] if host.startswith("www.") else host
    return f"{host}{parsed.path.rstrip('/')}"


def urls_of_call(call: dict) -> list[str]:
    """The URLs a reading call opens ([] for any other tool)."""
    arguments = call.get("arguments") if isinstance(call.get("arguments"), dict) else {}
    name = call.get("name")
    if name in READING_TOOLS:
        return [str(arguments.get("url") or "")]
    if name == CHECK_TOOL:
        urls = arguments.get("urls")
        return [str(u) for u in urls] if isinstance(urls, list) else [str(urls or "")]
    return []


def reads_user_link(call: dict, user_urls: list[str]) -> bool:
    keys = {link_key(u) for u in user_urls}
    return any(link_key(u) in keys for u in urls_of_call(call) if u)


def observe_call(loop: Any, call: dict) -> None:
    """At the announcement of a call: remember that one of the user's links is being read in this turn."""
    contract = getattr(loop, "intent", None)
    urls = getattr(contract, "urls", None) if contract is not None else None
    if urls and not getattr(loop, "user_link_read", False) and reads_user_link(call, urls):
        loop.user_link_read = True


def remind_after(loop: Any, call: dict, result: Any) -> None:
    """After a web_search made before any of the user's links was read: one reminder line, once per turn."""
    if call.get("name") != SEARCH_TOOL:
        return
    contract = getattr(loop, "intent", None)
    urls = getattr(contract, "urls", None) if contract is not None else None
    if not urls or getattr(loop, "user_link_read", False) or getattr(loop, "link_reminder_given", False):
        return
    loop.link_reminder_given = True
    line = READ_LINKS_FIRST.format(urls="; ".join(display_url(u) for u in urls))
    result.output = f"{result.output}\n\n{line}" if result.output else line
