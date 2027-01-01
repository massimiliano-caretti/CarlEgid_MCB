"""
Deep research ("Deep Research" style).

Pipeline:
  1. PLAN        the model breaks the question down into targeted sub-searches
  2. SEARCH      the sub-searches are run in parallel on the web
  3. READING     the best pages (deduplicated by site) are downloaded and cleaned
  4. EXTRACTION  for each source the model notes only the facts useful for the question
  5. SYNTHESIS   structured report with numbered citations [n] and the list of sources

Depth "deep" (chosen automatically with effort deep / heavy) does more of everything: more queries and
sources, a second iteration of searches on what the notes do not cover yet, and it follows the most
relevant links of the pages read one level deeper.

The report is saved in the outputs/ folder of the chat.

UNS-14: run(queries=...) runs a plan the user reviewed (no planning call), and `sites` (engine/tools/web/site_rules.py)
keeps the run inside the allowed / blocked sites at every step that touches the web: the search results, every page
request (redirects included) and the links followed. With no plan and no rules nothing changes.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Awaitable, Callable
from urllib.parse import urlparse

import httpx

from engine.core.i18n import msg
from engine.core.platform.network import public_only_hooks
from engine.llm.backends.ollama_client import OllamaClient
from engine.tools.web.web import HTTP_HEADERS, ReadableTextParser, search_with_ddgs

if TYPE_CHECKING:
    from engine.tools.web.site_rules import SiteRules

logger = logging.getLogger(__name__)

MAX_SOURCES = 12
MAX_PAGE_CHARS = 12000
RESULTS_PER_QUERY = 6
PARALLEL_FETCHES = 6
DEPTHS = ("normal", "deep")
MAX_PLAN_QUERIES = 12                  # searches of a plan the user wrote or edited
MAX_SITE_SEARCHES = 12                 # searches when allowed sites turn each query into "query site:<site>"


@dataclass(frozen=True)
class DepthProfile:
    min_queries: int
    max_queries: int
    results_per_query: int
    max_sources: int
    followup_queries: int = 0         # second iteration: searches on the gaps of the notes (0 = none)
    followed_links: int = 0           # links of the pages read, followed one level deeper (0 = none)
    links_per_page: int = 0


DEPTH_PROFILES = {
    "normal": DepthProfile(4, 6, RESULTS_PER_QUERY, MAX_SOURCES),
    "deep": DepthProfile(6, 9, 8, 24, followup_queries=4, followed_links=8, links_per_page=3),
}


def depth_for(effort: str | None, requested: str | None = None) -> str:
    """Research depth: the one requested explicitly, otherwise "deep" with effort deep / heavy."""
    if requested in DEPTHS:
        return requested
    return "deep" if effort in ("deep", "heavy") else "normal"


PLAN_PROMPT = """You have to plan a web search to answer this question thoroughly (today is {today}):

{question}

Write {min_queries} to {max_queries} different, complementary search queries (in the language of the question, and also in English when useful)
that cover the main aspects.
Reply ONLY with JSON: {{"queries": ["...", "..."]}}"""

EXTRACT_PROMPT = """Research question: {question}

Source: {title} ({url})
Text of the source:
{text}

Extract ONLY the facts, data, numbers, dates and claims of this source that help answer the question, as short points.
If the source is not relevant reply only: NOT RELEVANT"""

FOLLOWUP_PROMPT = """Research question (today is {today}):

{question}

Notes collected so far:
{notes}

Which important aspects of the question are NOT covered (or are contradictory) in the notes? Write up to {count} new,
targeted web search queries for them. Reply ONLY with JSON: {{"queries": ["...", "..."]}}"""

SYNTHESIS_PROMPT = """Write a RESEARCH REPORT in Markdown, entirely (headings included) in the language of the question,
about this question:

{question}

Use ONLY the notes below, each one with the number of its source. Cite the sources with [n] right after the claims.
Structure: # title, ## Summary (5-8 lines), thematic sections with ##, ## Points of disagreement or uncertainty
(if any), ## Conclusions. Do not invent anything that is not in the notes. No list of sources (I add it myself).

NOTES:
{notes}"""


@dataclass
class Source:
    number: int
    title: str
    url: str
    notes: str = ""


SKIPPED_LINK_PARTS = ("login", "signin", "sign-in", "register", "subscribe", "privacy", "cookie", "terms", "account",
                      "facebook.com", "twitter.com", "x.com/", "instagram.com", "linkedin.com/share", "whatsapp", "/tag/")


def points_inside(url: str) -> bool:
    """
    A link that names this computer or the local network by itself (localhost, *.local, a private / loopback / link-local
    IP): a page read during the research never makes it fetch such an address (no DNS lookup needed: literal hosts).
    """
    host = (urlparse(url).hostname or "").lower().rstrip(".")
    if not host or host == "localhost" or host.endswith((".localhost", ".local", ".internal", ".lan", ".home.arpa")):
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return not address.is_global


def question_words(question: str) -> set[str]:
    return {word for word in re.findall(r"\w+", question.lower()) if len(word) > 3}


def relevant_links(question: str, links: list[tuple[str, str]], seen: set[str], limit: int) -> list[dict]:
    """The links of a page most related to the question (words of the question in the link text or address)."""
    words = question_words(question)
    scored = []
    for text, url in links:
        lower = url.lower()
        if (not url.startswith("http") or url.split("#")[0] in seen or any(part in lower for part in SKIPPED_LINK_PARTS)
                or points_inside(url)):
            continue                                   # links chosen by an untrusted page never reach the local network
        score = len(words & question_words(f"{text} {urlparse(url).path.replace('-', ' ').replace('/', ' ')}"))
        if score:
            scored.append((score, text, url.split("#")[0]))
    scored.sort(key=lambda item: -item[0])
    picked, urls = [], set()
    for _, text, url in scored:
        if url not in urls:
            urls.add(url)
            picked.append({"title": text[:120], "url": url})
        if len(picked) >= limit:
            break
    return picked


ProgressCallback = Callable[[str], Awaitable[None]]
# (url, title, full text) -> path of the saved Markdown file (None when not saved)
PageSaver = Callable[[str, str, str], "Path | None"]


class DeepResearcher:
    def __init__(self, client: OllamaClient, model: str, public_web_only: bool = False,
                 page_saver: PageSaver | None = None, depth: str = "normal", sites: SiteRules | None = None):
        self._client = client
        self._model = model
        self._public_web_only = public_web_only      # users connected from the network: no internal services
        self._page_saver = page_saver                # saves the full text of every page read (files of the chat)
        self.saved_pages: list[tuple[str, Path]] = []   # (url, saved Markdown file)
        self.depth = depth if depth in DEPTHS else "normal"
        self._profile = DEPTH_PROFILES[self.depth]
        if not sites:                                # site_rules.py at the first research: nothing at start
            from engine.tools.web.site_rules import SiteRules

            sites = SiteRules()
        self.sites = sites                           # no rules: every check passes, nothing is recorded
        self.queries_run: list[str] = []             # the searches actually sent (the run's trace)

    async def _ask(self, prompt: str, temperature: float = 0.2) -> str:
        reply = await self._client.chat(self._model, [{"role": "user", "content": prompt}], think=False,
                                        options={"temperature": temperature})
        return (reply.get("content") or "").strip()

    @staticmethod
    def _queries_of(text: str) -> list[str]:
        # The first JSON object that decodes and has "queries" (a greedy {.*} spans prose and several objects)
        decoder = json.JSONDecoder()
        for match in re.finditer(r"\{", text or ""):
            try:
                data, _ = decoder.raw_decode(text, match.start())
            except (json.JSONDecodeError, RecursionError):
                continue
            if isinstance(data, dict) and isinstance(data.get("queries"), list):
                return [q for q in data["queries"] if isinstance(q, str) and q.strip()]
        return []

    async def plan(self, question: str) -> list[str]:
        profile = self._profile
        text = await self._ask(PLAN_PROMPT.format(question=question, today=date.today().isoformat(),
                                                  min_queries=profile.min_queries, max_queries=profile.max_queries))
        return (self._queries_of(text) or [question])[:profile.max_queries]

    async def followup_queries(self, question: str, sources: list[Source]) -> list[str]:
        """Second iteration (deep): searches on what the notes collected so far do not cover."""
        notes = "\n\n".join(f"- {s.title}: {s.notes[:600]}" for s in sources)[:8000]
        text = await self._ask(FOLLOWUP_PROMPT.format(question=question, notes=notes or "(none)",
                                                      count=self._profile.followup_queries, today=date.today().isoformat()))
        return self._queries_of(text)[:self._profile.followup_queries]

    def _searches(self, queries: list[str]) -> list[str]:
        """The searches to send: with allowed plain sites each query names one (rotating), within MAX_SITE_SEARCHES."""
        sites = self.sites.search_sites()
        if not sites:
            return list(queries)
        searches = []
        for turn in range(len(sites)):
            for index, query in enumerate(queries):
                searches.append(f"{query} site:{sites[(index + turn) % len(sites)]}")
        return searches[:max(len(queries), MAX_SITE_SEARCHES)]

    async def gather_results(self, queries: list[str], seen: set[str] | None = None, limit: int | None = None) -> list[dict]:
        per_query = self._profile.results_per_query
        searches = self._searches(queries)
        self.queries_run += searches
        batches = await asyncio.gather(*(asyncio.to_thread(search_with_ddgs, q, "text", per_query) for q in searches),
                                       return_exceptions=True)
        results, seen_urls, per_site = [], set(seen or ()), {}
        for batch in batches:
            if isinstance(batch, BaseException):
                continue
            for item in batch:
                url = item.get("url", "")
                site = urlparse(url).netloc
                if not url.startswith("http") or url in seen_urls or per_site.get(site, 0) >= 2:
                    continue
                if not self.sites.keep(url, "search"):
                    continue                           # outside the run's sites: dropped and traced
                seen_urls.add(url)
                per_site[site] = per_site.get(site, 0) + 1
                results.append(item)
        return results[:limit or self._profile.max_sources]

    @staticmethod
    async def fetch_page(client: httpx.AsyncClient, url: str) -> tuple[str, str, list[tuple[str, str]]]:
        """(title, whole readable text, links) of a page; empty when it cannot be read."""
        try:
            response = await client.get(url)
            if response.status_code >= 400 or "html" not in response.headers.get("content-type", ""):
                return "", "", []
            def parse(base: str, html: str):          # in a thread: a 3 MB page never holds the event loop
                parser = ReadableTextParser(base)
                parser.feed(html)
                return parser.title.strip(), parser.text(), parser.links   # whole: cut for the extraction
            return await asyncio.to_thread(parse, str(response.url), response.text[:3_000_000])
        except Exception as exc:          # httpx.InvalidURL, decoding errors...: one odd link never ends the research
            logger.debug("Page not read (%s): %s", url, exc)
            return "", "", []

    @staticmethod
    async def fetch(client: httpx.AsyncClient, url: str) -> tuple[str, str]:
        title, text, _ = await DeepResearcher.fetch_page(client, url)
        return title, text

    def _save_page(self, url: str, title: str, text: str) -> None:
        """Keeps the whole text of a page read in the files of the chat (when a saver was given)."""
        if not self._page_saver or not text:
            return
        try:
            path = self._page_saver(url, title, text)
        except OSError as exc:
            logger.warning("Page of the research not saved (%s): %s", url, exc)
            return
        if path:
            self.saved_pages.append((url, path))

    async def _read_sources(self, question: str, results: list[dict], progress: ProgressCallback,
                            client: httpx.AsyncClient, sources: list[Source],
                            page_links: list[list[tuple[str, str]]] | None = None) -> None:
        """
        Downloads the results in parallel, saves every page read and extracts the notes of the relevant ones
        (appended to sources). page_links (deep depth): receives the links of every source kept.
        """
        semaphore = asyncio.Semaphore(PARALLEL_FETCHES)

        async def limited(url):
            async with semaphore:
                if page_links is not None:
                    return await self.fetch_page(client, url)
                title, text = await self.fetch(client, url)
                return title, text, []

        pages = await asyncio.gather(*(limited(r["url"]) for r in results))
        for result, (title, text, links) in zip(results, pages):
            self._save_page(result["url"], title or result.get("title", ""), text)
            if len(text) < 300 or len(sources) >= self._profile.max_sources:
                continue
            number = len(sources) + 1
            await progress(msg("Deep research: analysing source {number}", number=number))
            notes = await self._ask(EXTRACT_PROMPT.format(question=question, title=title or result["title"], url=result["url"],
                                                          text=text[:MAX_PAGE_CHARS]), 0.1)
            if notes and "NOT RELEVANT" not in notes.upper()[:40]:
                sources.append(Source(number, title or result["title"], result["url"], notes))
                if page_links is not None:
                    page_links.append(links)

    async def run(self, question: str, progress: ProgressCallback,
                  queries: list[str] | None = None) -> tuple[str, list[Source]]:
        """The research; `queries` = a plan the user reviewed (run as given, no planning call)."""
        deep = self.depth == "deep"
        if queries:
            queries = queries[:MAX_PLAN_QUERIES]
        else:
            await progress(msg("Deep research: planning the searches") if not deep
                           else msg("Deep research (deep): planning the searches"))
            queries = await self.plan(question)
        await progress(msg("Deep research: {count} searches in parallel", count=len(queries)))
        results = await self.gather_results(queries)
        if not results:
            return "", []

        await progress(msg("Deep research: reading {count} sources", count=len(results)))
        if self._public_web_only:
            limits = {"event_hooks": public_only_hooks()}
        else:                                    # the owner's guard, redirects included: never CarlEgid's own API
            from engine.security.guards.url_guard import guard_hooks, url_problem

            async def owner_problem(url: str) -> str | None:
                return await url_problem(url, allow_private=True)
            limits = {"event_hooks": guard_hooks(owner_problem)}
        if not self.sites.empty:                 # the run's sites: every request, redirects included
            from engine.tools.web.site_rules import merged_hooks

            limits = {"event_hooks": merged_hooks(limits["event_hooks"], self.sites.hooks())}
        sources: list[Source] = []
        page_links: list[list[tuple[str, str]]] = []
        async with httpx.AsyncClient(timeout=30, headers=HTTP_HEADERS, follow_redirects=True, **limits) as client:
            await self._read_sources(question, results, progress, client, sources, page_links if deep else None)
            seen = {r["url"] for r in results}
            if deep and self._profile.followup_queries and len(sources) < self._profile.max_sources:
                # Iteration 2: new searches on the gaps of the notes
                followups = await self.followup_queries(question, sources)
                if followups:
                    await progress(msg("Deep research: {count} follow-up searches on the gaps", count=len(followups)))
                    more = await self.gather_results(followups, seen=seen, limit=self._profile.max_sources - len(sources))
                    seen |= {r["url"] for r in more}
                    await self._read_sources(question, more, progress, client, sources, page_links)
            if deep and self._profile.followed_links and len(sources) < self._profile.max_sources:
                # One level deeper: the most relevant links of the pages already read
                linked: list[dict] = []
                for links in page_links:
                    taken = seen | {item["url"] for item in linked}
                    linked += relevant_links(question, links, taken, self._profile.links_per_page)
                linked = [item for item in linked if self.sites.keep(item["url"], "link")][:self._profile.followed_links]
                if linked:
                    await progress(msg("Deep research: following {count} links of the sources", count=len(linked)))
                    await self._read_sources(question, linked, progress, client, sources)
        # compact renumbering after discarding the sources that are not relevant
        for index, source in enumerate(sources, 1):
            source.number = index
        if not sources:
            return "", []

        await progress(msg("Deep research: writing the report from {count} sources", count=len(sources)))
        notes_text = "\n\n".join(f"[{s.number}] {s.title}\n{s.notes}" for s in sources)
        report = await self._ask(SYNTHESIS_PROMPT.format(question=question, notes=notes_text), 0.3)
        bibliography = "\n".join(f"{s.number}. [{s.title}]({s.url})" for s in sources)
        return f"{report}\n\n## Sources\n{bibliography}\n", sources
