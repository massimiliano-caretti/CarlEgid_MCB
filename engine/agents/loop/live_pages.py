"""
A live fact is read on a page, by the harness (agent.live_page_reading). Audit of 2026-10-31: 30 web_search and 0
fetch_webpage since 12 October, no lfm2.5 turn ever fetched; the model wrote "let me fetch" and searched again, and on
10-23 it made percentages out of a list of titles. So what a careful reader does is done here, not asked of the model:

  read_due    after the searches of a step of a chat turn asking for a live fact (live_data_check.live_fact): the 2-3
              results that fit are opened through the loop's normal tool path (the same permission, SSRF and privacy
              checks as a model's call, the same fence, a saved assistant call and its results), at the first search
              with a result that fits, at the second search with the best there is. fetch_webpage shows the lines about
              the request (page_reading.focus). A round whose pages say nothing gets one more at the next search.
              A page answering 403 goes to view_webpage, a page without text (JavaScript) to the headless render: one
              browser attempt per turn. More than one permission dialog is never asked in a round.
  choose      official operators first (OFFICIAL), the places of the route in the address or title, aggregators and
              social sites (AGGREGATORS) only when nothing better is there
  have_list   what the turn has: values read with their source, pages not read, what is missing. In the note after a
              reading and in the closing answer of the step limit. URLs are cut to host/path in plain characters and
              the values are the numbers a pattern found: nothing of a page's text enters this trusted list.
"""

from __future__ import annotations

import logging
import re
from typing import Any
from urllib.parse import urlparse

from engine.core.i18n import mark

logger = logging.getLogger(__name__)

PAGES_PER_ROUND = 3
MAX_ROUNDS = 2
FIT_NOW = 3                       # score that opens a page at the first search
THIN_CHARS = 300                  # less page text than this: a JavaScript shell
SHORT_REQUEST = 200
MAX_VALUES = 8
STATUS = mark("CarlEgid reads the pages found: {site}")
NOTE = ("[Pages read] CarlEgid opened the best results for this request (above, external content). Answer from them: "
        "give each value with its source, separate what they show from what they do not, and do not run the same "
        "search again. A price or a departure that only one source gives, and not its operator's own site: say so "
        "next to the value.\n{have}")
QUESTION = "Give the times and prices on this page for: {request}"
RESULT = re.compile(r"^\[\d+\] (?P<title>.*)\n {3}(?P<url>https?://\S+)\n {3}(?P<snippet>.*)$", re.MULTILINE)
BLOCKED = re.compile(r"HTTP (?:401|403|429|503)\b")
WINDOW = re.compile(r"(?<![\d:.])(\d{1,2})\s*[-–]\s*(\d{1,2})(?![\d:.])|(?:between|tra|fra|dalle)\s+(\d{1,2})(?::\d\d)?\s+"
                    r"(?:and|e|alle)\s+(\d{1,2})", re.IGNORECASE)
FARE_WORDS = re.compile(r"(?<!\w)(?:far(?:e|es)|tariff\w*|prezz\w*|prices?|cost\w*|bigliett\w*|tickets?)(?!\w)", re.I)
# Multilingual data: words that say nothing of what a page holds
COMMON = frozenset("""about after again before could from give have into list please show that them then there these
    this today tomorrow what when where which with would alle anche come con della delle dimmi dove oggi domani per puoi
    quale quali quando questo sono trovami vorrei""".split())
# Operators and national sources: their pages hold the fact, or the nearest thing to it
OFFICIAL = ("nationalrail.co.uk", "GWR.co.uk", "thameslinkrailway.com", "greatnorthernrail.com", "lner.co.uk",
            "crosscountrytrains.co.uk", "gwr.com", "avantiwestcoast.co.uk", "southeasternrailway.co.uk", "scotrail.co.uk",
            "tfl.gov.uk", "trenitalia.com", "trenitaliatper.it", "italotreno.com", "italotreno.it", "rfi.it", "trenord.it",
            "sncf-connect.com", "sncf.com", "bahn.de", "renfe.com", "sbb.ch", "oebb.at", "ns.nl", "eurostar.com",
            "amtrak.com", "nationalexpress.com", "flixbus.com", "flixbus.it", "heathrowairport.com", "heathrow.com",
            "adr.it", "ryanair.com", "easyjet.com", "ita-airways.com", "britishairways.com")
AGGREGATORS = ("rome2rio.com", "moovitapp.com", "wanderu.com", "omio.com", "busbud.com", "checkmybus.com", "trip.com",
               "thetrainline.com", "trainline.com", "raileurope.com", "tripadvisor.com", "tripadvisor.it", "booking.com",
               "skyscanner.net", "kayak.com", "facebook.com", "instagram.com", "tiktok.com", "x.com", "twitter.com",
               "youtube.com", "reddit.com", "quora.com", "pinterest.com", "linkedin.com", "wikipedia.org")


def _host_in(host: str, domains: tuple[str, ...]) -> bool:
    return any(host == domain or host.endswith("." + domain) for domain in domains)


def _host(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def _request_terms(request: str, places: list[str]) -> tuple[str, ...]:
    """Lowercase words that tell a page is about the request: the places, then its long words."""
    from engine.agents.loop.search_guard import GENERIC_PLACE

    named = [word.lower() for place in places for word in re.findall(r"\w+", place) if word.lower() not in GENERIC_PLACE]
    long_words = [word for word in re.findall(r"[^\W\d_]{4,}", request.lower()) if word not in COMMON]
    return tuple(dict.fromkeys([*named, *long_words]))


def score(result: dict, places: list[str], terms: tuple[str, ...]) -> int:
    """How well a search result fits: official source 3, a place of the route 2 each, the request's words 1."""
    from engine.agents.loop.search_guard import GENERIC_PLACE

    host, path = _host(result["url"]), urlparse(result["url"]).path.lower()
    text = f"{result['url']} {result['title']}".lower().replace("-", " ")
    value = 3 if _host_in(host, OFFICIAL) else 0
    for place in places:
        words = [word for word in re.findall(r"\w+", place.lower()) if word not in GENERIC_PLACE]
        value += 2 if words and all(word in text for word in words) else 0
    value += 1 if sum(term in f"{text} {result['snippet'].lower()}" for term in terms) >= 2 else 0
    return value - (1 if path in ("", "/") else 0)


def choose(results: list[dict], places: list[str], terms: tuple[str, ...], read: set[str], last_chance: bool) -> list[str]:
    """The URLs to open: one per site, best first; aggregators only when nothing else, and only at the last chance."""
    fresh = [item for item in results if item["url"] not in read]
    ranked = sorted(fresh, key=lambda item: -score(item, places, terms))    # stable: the engine's order breaks ties
    better = [item for item in ranked if not _host_in(_host(item["url"]), AGGREGATORS)]
    pool = better if not last_chance else (better or ranked)
    picks: list[str] = []
    hosts: set[str] = set()
    for item in pool:
        fits = score(item, places, terms) >= (1 if last_chance else FIT_NOW)
        if (fits or (last_chance and not picks)) and _host(item["url"]) not in hosts:
            hosts.add(_host(item["url"]))
            picks.append(item["url"])
    return picks[:PAGES_PER_ROUND]


def _body(output: str) -> str:
    """A page's output without the lines of the tool (their dates and addresses are not values of the page)."""
    return "\n".join(line for line in output.splitlines()
                     if not line.startswith(("SOURCE [", "TITLE:", "URL:", "Source:", "Retrieved:", "<<<", "[Lines about",
                                             "[Preview:", "[Whole page")))


def useful(output: str) -> bool:
    return len(_body(output).strip()) >= THIN_CHARS


def _show(url: str) -> str:
    parsed = urlparse(url)
    return re.sub(r"[^\w./%-]", "", f"{_host(url)}{parsed.path}")[:90]


def _values(output: str) -> tuple[list[str], list[str]]:
    """(times, prices) a page's text holds, each once."""
    from engine.tools.web.page_reading import PRICE, TIME

    body = _body(output)
    prices = list(dict.fromkeys(" ".join(match.group(0).split()) for match in PRICE.finditer(body)))
    times = list(dict.fromkeys(match.group(0) for match in TIME.finditer(PRICE.sub(" ", body))))
    return times, prices


def _window(request: str) -> tuple[int, int] | None:
    """The hours the person asked for ("12-13"), None when they named none."""
    match = WINDOW.search(request)
    if match is None:
        return None
    first, last = [int(group) for group in match.groups() if group is not None]
    return (first, last) if first < last <= 24 else None


def _in_window(time: str, window: tuple[int, int]) -> bool:
    hour = int(re.split(r"[:.]", time)[0])
    return window[0] <= hour < window[1] or time.replace(".", ":") == f"{window[1]:02d}:00"


def have_list(loop: Any) -> str:
    """What the pages of the turn gave and what they did not ("" = no page tried, or not a live fact)."""
    from engine.agents.loop import search_guard
    from engine.agents.loop.harness_announced import request_of
    from engine.agents.loop.live_data_check import TIMETABLE, live_fact

    state = search_guard.state_of(loop)
    if not state.pages or not live_fact(loop):
        return ""
    request = request_of(loop)
    have, unread, times, prices = [], [], [], []
    for url, (ok, output) in state.pages.items():
        if not ok:
            reason = BLOCKED.search(output)
            unread.append(f"{_show(url)} ({reason.group(0) if reason else 'not read'})")
            continue
        page_times, page_prices = _values(output)
        times, prices = times + page_times, prices + page_prices
        shown = (page_times + page_prices)[:MAX_VALUES]
        have.append(f"- {_show(url)}: {', '.join(shown) if shown else 'read, no time or price on it'}")
    window = _window(request)
    missing = []
    if TIMETABLE.search(request) and window and not any(_in_window(time, window) for time in times):
        missing.append(f"times between {window[0]} and {window[1]}")
    elif TIMETABLE.search(request) and not times:
        missing.append("times")
    if FARE_WORDS.search(request) and not prices:
        missing.append("prices")
    lines = ["Verified, read on the page:", *(have or ["- nothing"])]
    if unread:
        lines.append(f"Could not read: {'; '.join(unread)}")
    if missing:
        lines.append(f"Not found on any page: {', '.join(missing)}")
    return "\n".join(lines)


def _due(loop: Any) -> bool:
    agent = getattr(getattr(loop._services, "settings", None), "agent", None)
    return getattr(agent, "live_page_reading", False) is True


def _available(loop: Any, name: str) -> bool:
    return name in loop._tools or name in loop._hidden_tools


async def _run(loop: Any, calls: list[dict], terms: tuple[str, ...]) -> None:
    """The calls as an assistant message of the turn with their results (like harness_delegation.run_call)."""
    from engine.core import stream_events
    from engine.core.i18n import msg
    from engine.core.ids import new_id
    from engine.tools.web.page_reading import focus

    url = calls[0]["arguments"]["url"]
    await loop._ctx.emit(stream_events.status(msg(STATUS, site=_host(url))))
    message_id, model = new_id(), loop._config.model.name
    await loop._ctx.emit(stream_events.message_start(message_id, model))
    saved = loop._transcript.add_assistant("", "", calls, model, message_id)
    await loop._ctx.emit(stream_events.message_end(saved))
    with focus(terms):
        await loop._execute_tool_calls(calls)
    loop._persist_step()


def _browser_call(loop: Any, state: Any, request: str, urls: list[str]) -> dict | None:
    """The one browser attempt of a turn, on the first page the plain read could not use."""
    from engine.core.ids import new_id

    if state.browser_used or loop._ctx.restricted:
        return None
    for url in urls:
        ok, output = state.pages.get(url, (False, ""))
        if not ok and BLOCKED.search(output) and _available(loop, "view_webpage"):
            arguments = {"url": url, "question": QUESTION.format(request=request[:SHORT_REQUEST])}
            state.browser_used = True
            return {"id": new_id(), "name": "view_webpage", "arguments": arguments}
        if ok and not useful(output):
            state.browser_used = True
            return {"id": new_id(), "name": "fetch_webpage", "arguments": {"url": url, "render_javascript": True}}
    return None


async def read_due(loop: Any) -> None:
    """After a step's tool calls: opens the pages that are due (module docstring). Never raises for its own reasons."""
    from engine.agents.loop import search_guard
    from engine.agents.loop.harness_announced import request_of
    from engine.agents.loop.live_data_check import live_fact
    from engine.core.ids import new_id

    state = search_guard.state_of(loop)
    if not state.unread or not getattr(loop._config, "stream_to_user", False):
        return                                           # a delegated run: its searches wait for the main run's reading
    unread, state.unread = state.unread, []
    try:
        if not (_due(loop) and search_guard.limit(loop) and live_fact(loop) and _available(loop, "fetch_webpage")):
            return
        state.searches_read += len(unread)
        known = {item["url"] for item in state.results}
        for output in unread:
            for match in RESULT.finditer(output):
                if match["url"] not in known:
                    known.add(match["url"])
                    state.results.append(match.groupdict())
        if state.denied or state.reading_rounds >= MAX_ROUNDS or any(ok and useful(out) for ok, out in state.pages.values()):
            return
        request = request_of(loop)
        places = search_guard.route_endpoints(request)
        terms = _request_terms(request, places)
        urls = choose(state.results, places, terms, set(state.pages), state.searches_read >= 2)
        if not urls:
            return
        state.reading_rounds += 1
        calls = [{"id": new_id(), "name": "fetch_webpage", "arguments": {"url": url}} for url in urls]
        calls = [call for call in calls if loop._runs_without_dialog(call)] or calls[:1]
        await _run(loop, calls, terms)
        if not state.denied and not any(ok and useful(out) for ok, out in state.pages.values()):
            extra = _browser_call(loop, state, request, urls)
            if extra is not None:
                await _run(loop, [extra], terms)
        loop.add_note(NOTE.format(have=have_list(loop)))
        loop._trace.event("live_pages", f"read {len(state.pages)} page(s): {', '.join(urls)}"[:200], problem=False)
    except Exception as exc:                             # a help: the turn goes on with the search results
        logger.warning("Live pages not read: %s", exc)


__all__ = ["NOTE", "choose", "have_list", "read_due", "score", "useful"]
