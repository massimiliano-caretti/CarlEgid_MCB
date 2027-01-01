"""A strict HTML check for the kinds' pages: balanced tags, no event-handler attribute, no script address."""

from __future__ import annotations

from html.parser import HTMLParser

import pytest

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}


class StrictPage(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[str] = []
        self.tags: list[tuple[str, dict]] = []
        self.scripts: list[str] = []
        self.text: list[str] = []

    def _check(self, tag: str, attrs: list) -> dict:
        found = dict(attrs)
        for name, value in found.items():
            assert not name.startswith("on"), f"event handler attribute {name} on <{tag}>"
            if name in ("href", "src", "xlink:href") and value:
                assert not value.strip().lower().startswith(("javascript:", "vbscript:", "data:text")), value
        self.tags.append((tag, found))
        return found

    def handle_starttag(self, tag, attrs):
        self._check(tag, attrs)
        if tag not in VOID:
            self.stack.append(tag)

    def handle_startendtag(self, tag, attrs):
        self._check(tag, attrs)

    def handle_endtag(self, tag):
        if tag in VOID:
            return
        assert self.stack and self.stack[-1] == tag, f"</{tag}> closes <{self.stack[-1] if self.stack else None}>"
        self.stack.pop()

    def handle_data(self, data):
        if self.stack and self.stack[-1] == "script":
            self.scripts.append(data)
        else:
            self.text.append(data)

    def self_contained(self) -> bool:
        """Nothing fetched from elsewhere: no stylesheet link, no script file, no remote CSS import or url()."""
        style = "".join(self.text)
        return (self.count("link") == 0 and not any(found.get("src") for name, found in self.tags if name == "script")
                and "@import" not in style and "url(http" not in style)

    def count(self, tag: str, **attrs) -> int:
        return sum(1 for name, found in self.tags if name == tag
                   and all(value in (found.get(key) or "").split() or found.get(key) == value
                           for key, value in attrs.items()))


def parse(html: str | bytes) -> StrictPage:
    text = html.decode("utf-8") if isinstance(html, bytes) else html
    assert text.startswith("<!doctype html>")
    page = StrictPage()
    page.feed(text)
    page.close()
    assert page.stack == [], f"unclosed: {page.stack}"
    return page


@pytest.fixture
def parse_html():
    return parse
