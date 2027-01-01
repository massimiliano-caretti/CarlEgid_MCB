"""
Allowed and blocked sites of a web research run (UNS-14), enforced where the research touches the web: the search
results it keeps, every page request (redirects included, through an httpx event hook) and the links it follows.

A pattern is one of:
    example.com          the site and every subdomain (www.example.com, news.example.com)
    *.example.com        only the subdomains, not example.com itself
    example.com/blog     the site (and subdomains) under that path only
    .gov / gov           a whole top-level domain (every *.gov site)
A scheme, "www." and a trailing slash are dropped; anything else (spaces, a port, a query) is not a pattern.

    parse_patterns(raw)      (valid, invalid): from a list or a comma / newline separated text, deduplicated, capped
    SiteRules(allow, block)  verdict(url): None when the url may be used, else the reason; a blocked site always wins
    SiteRules.hooks()        httpx event hooks refusing a request (redirect included) outside the rules
    SiteRules.drop(url, stage, reason)   the run's trace of what the rules dropped (stage: search | page | link)

No rules (both lists empty) = every check returns None and nothing is recorded: the research runs as before.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit

MAX_PATTERNS = 50
MAX_PATTERN_CHARS = 200
MAX_DROPPED = 200                       # entries kept in the trace (the count goes on)
_HOST = re.compile(r"^(\*\.)?\.?[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)*$")
_PATH = re.compile(r"^/[\w\-./~%]*$")


class SiteRefused(PermissionError):
    """A page request outside the research's site rules (raised by the httpx hook, caught by the page reader)."""


# --------------------------------------------------------------------------- #
# Patterns
# --------------------------------------------------------------------------- #

def normalize_pattern(text: str) -> str | None:
    """The canonical form of one pattern ("example.com", "*.example.com", "example.com/blog", ".gov"), None if invalid."""
    value = str(text or "").strip().lower()
    if not value or len(value) > MAX_PATTERN_CHARS:
        return None
    value = re.sub(r"^[a-z]+://", "", value)
    host, slash, path = value.partition("/")
    path = ("/" + path).rstrip("/") if slash else ""
    host = ascii_host(host)
    if not host or not _HOST.match(host) or (path and not _PATH.match(path)):
        return None
    if not host.startswith(("*.", ".")) and "." not in host:
        host = "." + host                    # "gov" alone: the whole top-level domain
    return host + path


def parse_patterns(raw) -> tuple[list[str], list[str]]:
    """(valid patterns in order, the entries that are not patterns) from a list or a text with commas / new lines."""
    if raw is None:
        return [], []
    items = re.split(r"[,\n\s]+", raw) if isinstance(raw, str) else [str(item) for item in raw if item is not None]
    valid, invalid = [], []
    for item in items:
        if not str(item).strip():
            continue
        pattern = normalize_pattern(item)
        if pattern is None:
            invalid.append(str(item).strip()[:MAX_PATTERN_CHARS])
        elif pattern not in valid:
            valid.append(pattern)
    return valid[:MAX_PATTERNS], invalid


def ascii_host(host: str) -> str:
    """Lower case, no trailing dot, no "www.", an international name in its ASCII (punycode) form."""
    host = (host or "").strip().lower().rstrip(".")
    if host.startswith("www."):
        host = host[4:]
    if host and not host.isascii():
        try:
            host = host.encode("idna").decode("ascii")
        except UnicodeError:
            return ""
    return host


def matches(host: str, path: str, pattern: str) -> bool:
    """True when host + path fall under the pattern."""
    host = ascii_host(host)
    pattern_host, slash, pattern_path = pattern.partition("/")
    if pattern_host.startswith("*."):
        site = host.endswith(pattern_host[1:])                       # subdomains only
    elif pattern_host.startswith("."):
        site = host.endswith(pattern_host)                           # a top-level domain
    else:
        site = host == pattern_host or host.endswith("." + pattern_host)
    if not site or not slash:
        return site
    prefix = "/" + pattern_path
    path = path or "/"
    return path == prefix or path.startswith(prefix.rstrip("/") + "/")


# --------------------------------------------------------------------------- #
# Rules of one run
# --------------------------------------------------------------------------- #

@dataclass
class SiteRules:
    allow: list[str] = field(default_factory=list)
    block: list[str] = field(default_factory=list)
    dropped: list[dict] = field(default_factory=list)      # the run's trace: {url, stage, reason}
    dropped_count: int = 0

    @property
    def empty(self) -> bool:
        return not self.allow and not self.block

    def verdict(self, url: str) -> str | None:
        """None when the url may be used; otherwise why not ("blocked: x", "not in the allowed sites")."""
        if self.empty:
            return None
        try:
            parts = urlsplit(url or "")
        except ValueError:
            return "not a valid web address"
        host, path = parts.hostname or "", parts.path or "/"
        blocked = next((pattern for pattern in self.block if matches(host, path, pattern)), None)
        if blocked:
            return f"blocked: {blocked}"
        if self.allow and not any(matches(host, path, pattern) for pattern in self.allow):
            return "not in the allowed sites"
        return None

    def drop(self, url: str, stage: str, reason: str) -> None:
        self.dropped_count += 1
        if len(self.dropped) < MAX_DROPPED:
            self.dropped.append({"url": str(url)[:500], "stage": stage, "reason": reason})

    def keep(self, url: str, stage: str) -> bool:
        """True when the url passes; a refused one is recorded in the trace."""
        reason = self.verdict(url)
        if reason is None:
            return True
        self.drop(url, stage, reason)
        return False

    def hooks(self) -> dict:
        """httpx event hooks: a request (a redirect too) outside the rules is refused before it leaves."""
        async def on_request(request) -> None:
            url = str(request.url)
            reason = self.verdict(url)
            if reason:
                self.drop(url, "page", reason)
                raise SiteRefused(reason)
        return {"request": [on_request]}

    def search_sites(self) -> list[str]:
        """The allowed sites a search can name with site: (plain domains, no path or wildcard)."""
        return [pattern for pattern in self.allow if "/" not in pattern and not pattern.startswith(("*", "."))]

    def summary(self) -> dict:
        return {"allow": list(self.allow), "block": list(self.block), "dropped_count": self.dropped_count,
                "dropped": list(self.dropped)}


def merged_hooks(*hook_sets: dict) -> dict:
    """Event hooks of several sources joined per event (each list runs in order)."""
    joined: dict[str, list] = {}
    for hooks in hook_sets:
        for event, functions in (hooks or {}).items():
            joined.setdefault(event, []).extend(functions)
    return joined
