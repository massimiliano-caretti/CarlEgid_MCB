"""
web_search kind "deep" (RG-3, the owner 2026-12-15): for a rare or recent fact one search is often not enough. The
same question is searched in a few phrasings AT ONCE (so it costs about the time of one search, not of several), the
results are merged by address, and each result says how many of the searches found it: a result many phrasings agree
on is more likely the right page, a result found once is a single source and the answer must say so.

  variants(query) -> [(phrasing, kind)]       pure: the query as written; its keywords only; its quoted names; the
                                              news engines too when the query asks for something recent. No model
                                              call: the phrasings are made by rules, so they cost nothing.
  merge(runs, limit) -> [result + "found"]    pure: one entry per page (the address without www, fragment, tracking
                                              parameters, trailing slash), ranked by how many searches found it,
                                              then by its best position; "found" = how many found it
  search(run_one, query, limit) -> (results, header)
                                              the searches together (asyncio.gather, each with its own time limit;
                                              one that fails is just not counted), cached CACHE_S by the query

The search engines themselves are the caller's (web.py): this module never opens the network on its own.
"""

from __future__ import annotations

import asyncio
import re
import time
from typing import Awaitable, Callable
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


CACHE_S = 900.0                     # the same deep search within 15 minutes answers from the cache
CACHE_MAX = 64
RUN_TIMEOUT_S = 25.0                # one phrasing that hangs never holds the others
MAX_VARIANTS = 4

# Words that carry no meaning for a search engine (the languages the interface speaks most; user input data)
STOPWORDS = frozenset("""
a ad al alla alle allo agli ai che chi come con cosa cui da dal dalla dalle dei del della delle dello degli di e ed
gli i il in la le lo ma mi ne nei nel nella nelle non o per perché piu più quale quali quando quanto se si sono su
sul sulla tra un una uno è
an and are as at be by can could did do does for from had has have how i if in into is it its me my of on or
our that the their there these this to was were what when where which who why will with would you your
au aux avec ce ces dans des du elle est et il je la le les leur mais ne nous ou par pas pour qu que qui se sur un
une vous el ella ellos en es esta este las los lo por qué quien una y der die das den dem des ein eine einen und
ist nicht mit von zu wie was wer wo
""".split())
# A query about something recent: the news engines are searched too
RECENT = re.compile(r"\b(oggi|ieri|stamattina|stasera|ultim[aoie]|recent[ei]?|attual[ei]|adesso|questa settimana|"
                    r"today|yesterday|latest|recent(?:ly)?|current(?:ly)?|this week|news|notizi[ae]|"
                    r"aujourd'hui|hoy|heute|20[2-3]\d)\b", re.IGNORECASE)
NAME = re.compile(r"\b(?:[A-ZÀ-Ý][\w'’-]+)(?:\s+(?:[A-ZÀ-Ý][\w'’-]+|de|di|da|del|van|von|la|le))*\s+[A-ZÀ-Ý][\w'’-]+")
WORD = re.compile(r"[\w'’.-]+", re.UNICODE)
TRACKING = re.compile(r"^(utm_\w+|fbclid|gclid|mc_cid|mc_eid|ref|ref_src)$", re.IGNORECASE)

Run = Callable[[str, str], Awaitable[list[dict]]]
_cache: dict[tuple, tuple[float, list[dict], str]] = {}


# --------------------------------------------------------------------------- #
# The phrasings
# --------------------------------------------------------------------------- #
def keywords(query: str) -> str:
    """The query without its function words (an engine matches the meaning words better on their own)."""
    words = [word for word in WORD.findall(query) if word.lower().strip("'’.") not in STOPWORDS]
    return " ".join(words)


def names(query: str) -> list[str]:
    """The multi-word proper names of the query ("Ada Lovelace", "Università di Bologna"), at most three."""
    found = [match.group(0) for match in NAME.finditer(query)]
    return list(dict.fromkeys(found))[:3]


def recent(query: str) -> bool:
    return bool(RECENT.search(query))


def variants(query: str) -> list[tuple[str, str]]:
    """The searches of one deep search: (phrasing, kind), the query as written first, no repeat, at most MAX_VARIANTS."""
    query = " ".join(query.split())
    out: list[tuple[str, str]] = [(query, "text")]
    short = keywords(query)
    if short and short.lower() != query.lower() and len(short.split()) >= 2:
        out.append((short, "text"))
    quoted = names(query)
    if quoted:
        rest = keywords(NAME.sub(" ", query))
        phrasing = " ".join([f'"{name}"' for name in quoted] + ([rest] if rest else []))
        if phrasing.lower() not in {text.lower() for text, _ in out}:
            out.append((phrasing, "text"))
    if recent(query):
        out.append((query, "news"))
    return out[:MAX_VARIANTS]


# --------------------------------------------------------------------------- #
# The merge
# --------------------------------------------------------------------------- #
def canonical(url: str) -> str:
    """One key per page: scheme and host lower case, no www, no fragment, no tracking parameters, no trailing slash."""
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return url.strip()
    host = parts.netloc.lower()
    host = host[4:] if host.startswith("www.") else host
    query = urlencode([(key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True)
                       if not TRACKING.match(key)])
    path = parts.path.rstrip("/") or "/"
    return urlunsplit(("https" if parts.scheme in ("http", "https") else parts.scheme, host, path, query, ""))


def merge(runs: list[list[dict]], limit: int) -> list[dict]:
    """The results of every search, one per page, ranked by how many searches found it, then by its best position."""
    pages: dict[str, dict] = {}
    for results in runs:
        seen_here: set[str] = set()
        for position, result in enumerate(results):
            url = str(result.get("url") or "")
            if not url.startswith(("http://", "https://")):
                continue
            key = canonical(url)
            if key in seen_here:
                continue
            seen_here.add(key)
            page = pages.get(key)
            if page is None:
                pages[key] = page = {**result, "found": 0, "best": position}
            page["found"] += 1
            page["best"] = min(page["best"], position)
            if len(str(result.get("snippet") or "")) > len(str(page.get("snippet") or "")):
                page["snippet"] = result.get("snippet") or ""
    ranked = sorted(pages.values(), key=lambda page: (-page["found"], page["best"]))
    return [{key: value for key, value in page.items() if key != "best"} for page in ranked[:limit]]


# --------------------------------------------------------------------------- #
# The searches together
# --------------------------------------------------------------------------- #
async def _one(run_one: Run, phrasing: str, kind: str) -> list[dict] | None:
    try:
        return await asyncio.wait_for(run_one(phrasing, kind), RUN_TIMEOUT_S)
    except Exception:            # a phrasing that fails or times out is not counted; the others still answer
        return None


async def search(run_one: Run, query: str, limit: int) -> tuple[list[dict], str]:
    """The deep search of `query`: (merged results, the header that says what was searched and how to read [k/n])."""
    key = (" ".join(query.lower().split()), limit)
    hit = _cache.get(key)
    if hit and time.monotonic() - hit[0] < CACHE_S:
        return hit[1], hit[2]
    planned = variants(query)
    runs = await asyncio.gather(*(_one(run_one, phrasing, kind) for phrasing, kind in planned))
    answered = [results for results in runs if results is not None]
    results = [{**result, "runs": len(answered)} for result in merge(answered, limit)]
    phrasings = "; ".join(f"{text} [{kind}]" for text, kind in planned)
    header = (f"Deep search: {len(answered)} of {len(planned)} searches answered ({phrasings}). (k/{len(answered)}) = "
              "how many of them found the page: more agree, more likely; a page found once is a single source.")
    if results:
        if len(_cache) >= CACHE_MAX:
            _cache.pop(next(iter(_cache)))
        _cache[key] = (time.monotonic(), results, header)
    return results, header


def reset() -> None:
    _cache.clear()
