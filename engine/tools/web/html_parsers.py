"""
The HTML parsers of the web tools (standard library only), moved out of engine/tools/web/web.py, which re-exports
them for its callers (deep research, link check, page questions, presentations, the society domain).

  ReadableTextParser       readable text, title and links of a page, without scripts, styles and menus
  DuckDuckGoResultParser   the results of DuckDuckGo's HTML search page
"""

from __future__ import annotations

import re
from html.parser import HTMLParser
from urllib.parse import parse_qs, unquote, urljoin, urlparse


class ReadableTextParser(HTMLParser):
    """Extracts readable text, title and links, ignoring scripts, styles and menus."""

    SKIP_TAGS = {"script", "style", "noscript", "svg", "nav", "footer", "header", "form", "iframe"}
    BLOCK_TAGS = {"p", "div", "br", "li", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "section", "article", "pre", "blockquote"}

    def __init__(self, base_url: str):
        super().__init__(convert_charrefs=True)
        self._base_url = base_url
        self._skip_depth = 0
        self._in_title = False
        self.title = ""
        self.parts: list[str] = []
        self.links: list[tuple[str, str]] = []
        self.images: list[tuple[str, str]] = []       # (alt text, url)
        self.iframes: list[str] = []
        self._current_link: str | None = None
        self._link_text: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in {"iframe", "video", "source"}:
            src = dict(attrs).get("src")                 # before the skip check: iframes are skipped as text
            if src:
                self.iframes.append(urljoin(self._base_url, src))
        if tag in self.SKIP_TAGS:
            self._skip_depth += 1
        elif tag == "title":
            self._in_title = not self._skip_depth and not self.title   # not the <title> of an inline <svg>
        elif tag == "img":
            attributes = dict(attrs)
            src = attributes.get("src") or attributes.get("data-src")
            if src and not src.startswith("data:"):
                self.images.append((attributes.get("alt") or "", urljoin(self._base_url, src)))
        elif tag == "a":
            href = dict(attrs).get("href")
            if href and not href.startswith(("javascript:", "#", "mailto:")):
                self._current_link = urljoin(self._base_url, href)
                self._link_text = []
        if tag in self.BLOCK_TAGS:
            self.parts.append("\n")
        if tag in {"h1", "h2", "h3"}:
            self.parts.append("## ")

    def handle_endtag(self, tag):
        if tag in self.SKIP_TAGS and self._skip_depth:
            self._skip_depth -= 1
        elif tag == "title":
            self._in_title = False
        elif tag == "a" and self._current_link:
            text = " ".join("".join(self._link_text).split())
            if text:
                self.links.append((text, self._current_link))
            self._current_link = None

    def handle_data(self, data):
        if self._in_title:
            self.title += data
            return
        if self._skip_depth:
            return
        self.parts.append(data)
        if self._current_link is not None:
            self._link_text.append(data)

    def text(self) -> str:
        raw = "".join(self.parts)
        lines = [" ".join(line.split()) for line in raw.splitlines()]
        return re.sub(r"\n{3,}", "\n\n", "\n".join(line for line in lines if line))


class DuckDuckGoResultParser(HTMLParser):
    """Extracts title, URL and snippet from the results page of html.duckduckgo.com."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.results: list[dict] = []
        self._field: str | None = None

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        css = attributes.get("class") or ""
        if tag == "a" and "result__a" in css:
            self.results.append({"title": "", "url": self._clean_url(attributes.get("href", "")), "snippet": ""})
            self._field = "title"
        elif "result__snippet" in css and self.results:
            self._field = "snippet"

    def handle_endtag(self, tag):
        if tag in {"a", "td", "div"}:
            self._field = None

    def handle_data(self, data):
        if self._field and self.results:
            self.results[-1][self._field] += data

    @staticmethod
    def _clean_url(href: str) -> str:
        """DuckDuckGo wraps links in /l/?uddg=<real url>."""
        if "uddg=" in href:
            return unquote(parse_qs(urlparse(href).query).get("uddg", [href])[0])
        return href if href.startswith("http") else urljoin("https://duckduckgo.com", href)
