"""
One news article: its public text, with paywalls respected.

paywall_state() tells, from the page itself, whether the text is reserved to subscribers: the schema.org mark-up
newspapers publish for search engines ("isAccessibleForFree": false), the `article:content_tier` meta ("locked"), or
a paywall box around a short teaser. A paywalled article is NEVER read past what it shows publicly: only its title,
public summary (description), author, date and link are returned and saved.

extract() gets the title, metadata and readable text: with the optional `trafilatura` library when it is installed in
CarlEgid's environment (best main-text extraction), otherwise with CarlEgid's own HTML reader (the <article> element
when the page has one, else the whole page without menus / scripts). The model gets at most `max_chars` of text;
quoting is limited by the agent's playbook (short quotes, always with the link).
"""

from __future__ import annotations

import html as html_lib
import importlib.util
import json
import re
from dataclasses import dataclass

PAYWALL_CLASSES = re.compile(r"""(class|id)\s*=\s*["'][^"']*(paywall|piano-?offer|premium-?content|abbonati-?box|"""
                             r"""locked-?content|subscriber-?only|tp-?modal)[^"']*["']""", re.IGNORECASE)
SHORT_TEASER_CHARS = 1500


@dataclass
class Article:
    url: str
    title: str = ""
    site: str = ""
    author: str = ""
    date: str = ""
    description: str = ""                 # the public summary (og:description / meta description)
    text: str = ""                        # the readable text ("" when paywalled)
    paywalled: bool = False
    paywall_reason: str = ""
    extractor: str = ""                   # "trafilatura" | "CarlEgid's HTML reader"


def has_trafilatura() -> bool:
    return importlib.util.find_spec("trafilatura") is not None


def _meta(page: str, *names: str) -> str:
    for name in names:
        for pattern in (rf'<meta[^>]+(?:property|name|itemprop)\s*=\s*["\']{re.escape(name)}["\'][^>]*content\s*=\s*["\']([^"\']*)["\']',
                        rf'<meta[^>]+content\s*=\s*["\']([^"\']*)["\'][^>]*(?:property|name|itemprop)\s*=\s*["\']{re.escape(name)}["\']'):
            match = re.search(pattern, page, re.IGNORECASE)
            if match and match.group(1).strip():
                return html_lib.unescape(match.group(1)).strip()
    return ""


def _json_ld(page: str) -> list[dict]:
    blocks = []
    for raw in re.findall(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', page, re.IGNORECASE | re.DOTALL)[:10]:
        try:
            data = json.loads(raw.strip())
        except ValueError:
            continue
        stack = [data]
        while stack:
            node = stack.pop()
            if isinstance(node, list):
                stack.extend(node)
            elif isinstance(node, dict):
                blocks.append(node)
                # the paywall marks of schema.org often sit in the parts of the article (hasPart: a
                # WebPageElement with isAccessibleForFree false) or in the page's mainEntity
                stack.extend(v for k, v in node.items() if k in ("@graph", "hasPart", "mainEntity"))
    return blocks


def paywall_state(page: str, text_chars: int | None = None) -> tuple[bool, str]:
    """(paywalled, why). `text_chars`: length of the readable text, when known (a short teaser in a paywall box)."""
    for block in _json_ld(page):
        free = block.get("isAccessibleForFree")
        if free is False or str(free).strip().lower() == "false":
            return True, "the page marks the article as not free (isAccessibleForFree: false)"
    tier = _meta(page, "article:content_tier").lower()
    if tier in ("locked", "premium", "paid"):
        return True, f"the page marks the article as {tier} (article:content_tier)"
    if PAYWALL_CLASSES.search(page) and text_chars is not None and text_chars < SHORT_TEASER_CHARS:
        return True, "a subscription box covers the article after a short teaser"
    return False, ""


def _metadata(page: str, url: str) -> Article:
    title = _meta(page, "og:title", "twitter:title")
    if not title:
        match = re.search(r"<title[^>]*>(.*?)</title>", page, re.IGNORECASE | re.DOTALL)
        title = html_lib.unescape(" ".join(match.group(1).split())) if match else ""
    article = Article(url, title, _meta(page, "og:site_name"), _meta(page, "author", "article:author"),
                      _meta(page, "article:published_time", "datePublished", "date"),
                      _meta(page, "og:description", "description", "twitter:description"))
    for block in _json_ld(page):
        if str(block.get("@type", "")).lower().endswith("article"):
            author = block.get("author")
            if not article.author and author:
                names = [a.get("name", "") if isinstance(a, dict) else str(a) for a in
                         (author if isinstance(author, list) else [author])]
                article.author = ", ".join(n for n in names if n)[:200]
            article.date = article.date or str(block.get("datePublished") or "")
    return article


def _own_text(page: str, url: str) -> str:
    from engine.tools.web.web import ReadableTextParser

    match = re.search(r"<article\b[^>]*>(.*?)</article>", page, re.IGNORECASE | re.DOTALL)
    parser = ReadableTextParser(url)
    parser.feed(match.group(1) if match and len(match.group(1)) > 500 else page)
    return parser.text()


def extract(page: str, url: str) -> Article:
    """Title, metadata and readable text of an article page (text empty when it is paywalled)."""
    article = _metadata(page, url)
    text, extractor = "", "CarlEgid's HTML reader"
    if has_trafilatura():
        try:
            import trafilatura                                    # optional (dependency "trafilatura")

            text = trafilatura.extract(page, url=url, include_comments=False, include_tables=False) or ""
            extractor = "trafilatura"
        except Exception:                                         # noqa: BLE001 - fall back to CarlEgid's reader
            text = ""
    if not text:
        text, extractor = _own_text(page, url), "CarlEgid's HTML reader"
    article.extractor = extractor
    paywalled, why = paywall_state(page, len(text))
    if paywalled:
        article.paywalled, article.paywall_reason = True, why
    else:
        article.text = text.strip()
    return article


def excerpt(text: str, max_chars: int) -> tuple[str, bool]:
    """The start of `text` cut at a sentence or word end: (excerpt, shortened)."""
    if len(text) <= max_chars:
        return text, False
    cut = text[:max_chars]
    end = max(cut.rfind(". "), cut.rfind(".\n"))
    cut = cut[:end + 1] if end > max_chars // 2 else cut.rsplit(" ", 1)[0]
    return cut.rstrip() + " …", True


def to_markdown(article: Article, retrieved: str) -> str:
    """The saved copy (reading list): the public text, or only the public summary of a paywalled article."""
    lines = [f"# {article.title or article.url}", ""]
    details = [part for part in (article.site, article.author, article.date) if part]
    if details:
        lines.append(" — ".join(details))
    lines += [f"Original: {article.url}", f"Retrieved: {retrieved}", ""]
    if article.description:
        lines += [f"> {article.description}", ""]
    if article.paywalled:
        lines.append(f"Subscriber content ({article.paywall_reason}): only the public summary is kept. "
                     "Read the full article on the outlet's site.")
    else:
        lines.append(article.text)
    return "\n".join(lines).rstrip() + "\n"


def render(article: Article, max_chars: int) -> str:
    """What the model reads."""
    lines = [f"TITLE: {article.title}", f"URL: {article.url}"]
    for label, value in (("OUTLET", article.site), ("AUTHOR", article.author), ("DATE", article.date)):
        if value:
            lines.append(f"{label}: {value}")
    if article.description:
        lines.append(f"PUBLIC SUMMARY: {article.description}")
    if article.paywalled:
        lines.append(f"PAYWALL: {article.paywall_reason}. The text is reserved to subscribers and was NOT read: "
                     "use only the public summary above, say so to the user and give the link.")
        return "\n".join(lines)
    text, shortened = excerpt(article.text, max_chars)
    lines += [f"TEXT ({article.extractor}{', first part only' if shortened else ''}):", text or "(no readable text)"]
    return "\n".join(lines)
