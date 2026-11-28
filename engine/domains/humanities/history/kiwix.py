"""
Wikipedia offline: a reader of Kiwix ZIM files (history.zim_path), working ONLY when the file and the libzim
library (python-libzim, GPL-3.0) are there. Nothing is downloaded: the user chose to add an offline Wikipedia later,
when disk space allows; until then the tool answers with NOT_READY (what is missing and the reminder) and the agent
uses the online sources.

  search(text)      full-text search (the ZIM's own index) or, when the file has none, title suggestions
  article(title)    the article's text (HTML tags removed), by path or title
  find_entry(title) the entry of an article by path or title (None when missing); entry_html(entry) its HTML
  random_article()  a random article (redirects followed, only HTML pages): the self's free-time reading
  links(entry, html) the articles an article links to, inside the same ZIM
"""

from __future__ import annotations

import html
import posixpath
import re
from pathlib import Path

MAX_ARTICLE_CHARS = 60_000
MAX_ARTICLE_BYTES = 4 * 1024 * 1024        # the HTML of one page read at most (a huge page is cut)
NOT_READY = ("Offline Wikipedia is not set up on this computer ({why}). You may offer the user a Wikipedia ZIM in "
             "their language without pictures (e.g. wikipedia_it_all_nopic; sizes on https://library.kiwix.org), to "
             "be downloaded ONLY with the user's explicit permission, then set "
             "history.zim_path to the file. Reading it also needs libzim (`pip install libzim` in CarlEgid's engine "
             "environment, GPL-3.0). Meanwhile use the online sources.")


class KiwixError(ValueError):
    """The ZIM cannot be read (the text says why)."""


def open_archive(path_text: str):
    path = Path(str(path_text or "")).expanduser()
    if not str(path_text or "").strip():
        raise KiwixError(NOT_READY.format(why="no ZIM file configured in history.zim_path"))
    if not path.is_file():
        raise KiwixError(NOT_READY.format(why=f"{path} does not exist"))
    try:
        from libzim.reader import Archive
    except ImportError:
        raise KiwixError(NOT_READY.format(why="the libzim library is not installed")) from None
    try:
        return Archive(str(path))
    except Exception as exc:                       # libzim raises RuntimeError and its own errors
        raise KiwixError(f"the ZIM file {path.name} cannot be opened: {exc}") from exc


def html_text(content: str) -> str:
    content = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", content)
    content = re.sub(r"(?i)<br\s*/?>|</p>|</h\d>|</li>|</tr>", "\n", content)
    text = html.unescape(re.sub(r"<[^>]+>", " ", content))
    lines = [" ".join(line.split()) for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


def search(archive, text: str, limit: int = 10) -> list[tuple[str, str]]:
    """[(path, title)] of the best matches."""
    paths: list[str] = []
    if getattr(archive, "has_fulltext_index", False):
        from libzim.search import Query, Searcher

        found = Searcher(archive).search(Query().set_query(text))
        paths = list(found.getResults(0, limit))
    if not paths and getattr(archive, "has_title_index", True):
        from libzim.suggestion import SuggestionSearcher

        paths = list(SuggestionSearcher(archive).suggest(text).getResults(0, limit))
    result = []
    for path in paths:
        try:
            result.append((path, archive.get_entry_by_path(path).title))
        except KeyError:
            continue
    return result


def find_entry(archive, title: str):
    """The entry of an article by path or title (redirects followed); None when the ZIM has none."""
    entry = None
    for candidate in (title, title.replace(" ", "_"), f"A/{title.replace(' ', '_')}"):
        try:
            if archive.has_entry_by_path(candidate):
                entry = archive.get_entry_by_path(candidate)
                break
        except Exception:
            continue
    if entry is None:
        try:
            if archive.has_entry_by_title(title):
                entry = archive.get_entry_by_title(title)
        except Exception:
            entry = None
    return _followed(entry)


def _followed(entry, hops: int = 5):
    """A redirect's target (at most `hops` redirects: a loop gives None)."""
    while entry is not None and getattr(entry, "is_redirect", False):
        if hops <= 0:
            return None
        entry, hops = entry.get_redirect_entry(), hops - 1
    return entry


def entry_html(entry, max_bytes: int = MAX_ARTICLE_BYTES) -> str:
    """The HTML of an entry, at most `max_bytes` (a huge page is cut, never read whole); "" when it is not HTML."""
    item = entry.get_item()
    if not str(getattr(item, "mimetype", "text/html")).startswith("text/html"):
        return ""
    return bytes(memoryview(item.content)[:max_bytes]).decode("utf-8", errors="replace")


def article(archive, title: str) -> tuple[str, str]:
    """(title, text) of an article by path or title; KiwixError when not found."""
    entry = find_entry(archive, title)
    if entry is None:
        raise KiwixError(f"no article {title!r} in the ZIM (use the search first)")
    return entry.title, html_text(entry_html(entry))[:MAX_ARTICLE_CHARS]


def random_article(archive, tries: int = 8):
    """A random article entry (an HTML page, redirects followed); None when none was found in `tries` draws."""
    for _ in range(max(1, tries)):
        try:
            entry = _followed(archive.get_random_entry())
            if entry is not None and str(entry.get_item().mimetype).startswith("text/html"):
                return entry
        except Exception:
            continue
    return None


LINK = re.compile(r"""<a\b[^>]*?href\s*=\s*["']([^"'#?]+)[^"']*["']""", re.IGNORECASE)


def links(archive, entry, content: str, limit: int = 20) -> list[str]:
    """The paths of the articles `content` (the HTML of `entry`) links to inside the same ZIM, in page order."""
    from urllib.parse import unquote

    base = posixpath.dirname(entry.path)
    found: list[str] = []
    for href in LINK.findall(content):
        if "://" in href or href.startswith(("mailto:", "/")):
            continue
        path = posixpath.normpath(posixpath.join(base, unquote(href)))
        if path in found or path == entry.path or path.startswith(".."):
            continue
        try:
            if archive.has_entry_by_path(path):
                found.append(path)
        except Exception:
            continue
        if len(found) >= limit:
            break
    return found
