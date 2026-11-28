"""
Rendering of the API cards (engine/coding/assist/api_cards.py): one line per name within a char budget, highest
value first (names that DO NOT EXIST, wrong keyword arguments -> third-party -> stdlib).
"""

from __future__ import annotations

import difflib
import re
from dataclasses import replace

from engine.coding.assist.api.model import (DEFAULT_BUDGET_CHARS, HEADER, MAX_DOC_CHARS, MAX_LINE_CHARS,
                                            MAX_LISTED_MEMBERS, MAX_SIGNATURE_CHARS, ApiInfo)

LISTED_MEMBERS_CAP = 40                  # the resolver sends at most this many members (resolver_script.py)


def short_signature(signature: str, limit: int = MAX_SIGNATURE_CHARS) -> str:
    """Signature cut at a parameter boundary when too long: `(a, b, c, ...)`."""
    signature = re.sub(r"\s+", " ", signature).strip()
    if len(signature) <= limit:
        return signature
    cut = signature.rfind(", ", 0, limit - 6)
    return (signature[:cut] if cut > 0 else signature[:limit - 6]) + ", ...)"


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit - 3].rstrip() + "..."


def _library(info: ApiInfo) -> str:
    if info.language == "python" and info.stdlib:
        return "stdlib"
    if info.language == "go" and info.stdlib:
        return "Go stdlib"
    return f"{info.package} {info.version}".strip()


def _members_text(names: list[str], similar: list[str]) -> str:
    shown = MAX_LISTED_MEMBERS // 2 if similar else MAX_LISTED_MEMBERS
    rest = [m for m in names if m not in similar][:shown]
    parts = []
    if similar:
        parts.append("similar: " + ", ".join(similar))
    if rest:
        parts.append("members: " + ", ".join(rest) + (", ..." if len(names) > len(rest) + len(similar) else ""))
    return f" ({'; '.join(parts)})" if parts else ""


def _missing_line(info: ApiInfo, python_version: str = "") -> str:
    if info.language == "js":
        return (f"- {info.name}: NOT FOUND in the type declarations of {info.parent or info.package}"
                f"{(' ' + info.version) if info.version else ''}{_members_text([], info.similar)} - check the name")
    library = f"stdlib Python {python_version}".strip() if info.stdlib and info.language == "python" else _library(info)
    where = info.parent or info.package
    place = f"{where} {info.version}".strip() if where == info.package and not info.stdlib else f"{where} ({library})"
    line = f"- {info.name}: DOES NOT EXIST in {place}"
    if not info.similar and len(info.members) >= LISTED_MEMBERS_CAP and info.version and not info.stdlib:
        # A large package (live 2026-10-23: cv2.CascadeClassifier in OpenCV 5.0, its first members "ACCESS_FAST, ..."
        # listed): the alphabetical start of thousands of names says nothing; the replacement is in the release notes
        return (line + f" (removed or renamed in this version: search \"{info.package} {info.version} "
                       f"{info.name.rsplit('.', 1)[-1]}\" with web_search before using another name)")
    return line + _members_text(info.members, info.similar)


def _found_line(info: ApiInfo) -> str:
    if info.language == "python":
        local = info.name if info.stdlib else (info.name.split(".", 1)[1] if "." in info.name else info.name)
        if info.kind == "instance attribute":
            return f"- {_library(info)}  {local}: instance attribute"
        signature = re.sub(r"^\(self(?:, |\))", lambda m: "(" if m.group(0) == "(self, " else "()", info.signature)
        text = f"- {_library(info)}  {local}{short_signature(signature) if signature else ''}"
    elif info.language == "js":
        text = f"- {_library(info)}  {short_signature(info.signature)}"
    else:
        text = f"- {_library(info)}  {info.package}: {short_signature(info.signature)}"
    if info.doc:
        text += f" - {_clip(info.doc, MAX_DOC_CHARS)}"
    if info.members and info.kind in ("class", "interface", "type"):
        more = ", ..." if len(info.members) > MAX_LISTED_MEMBERS else ""
        text += f" [methods: {', '.join(info.members[:MAX_LISTED_MEMBERS])}{more}]"
    return text


def _bad_keywords_line(info: ApiInfo) -> str:
    accepted = [p for p in info.params or [] if p != "self"]
    similar = sorted({m for k in info.bad_keywords for m in difflib.get_close_matches(k, accepted, n=2, cutoff=0.6)})
    local = info.name.rsplit(".", 1)[-1]
    wrong = ", ".join(f"'{k}'" for k in info.bad_keywords)
    hint = f"similar: {', '.join(similar)}; " if similar else ""
    signature = re.sub(r"^\(self(?:, |\))", lambda m: "(" if m.group(0) == "(self, " else "()", info.signature)
    return (f"- {info.name}: NO PARAMETER {wrong} in {_library(info)} ({hint}real signature: "
            f"{local}{short_signature(signature)})")


def check_keywords(info: ApiInfo, keywords: set[str]) -> ApiInfo:
    """A copy of info listing the keywords its signature does not accept (unchanged when it takes **kwargs)."""
    if not keywords or info.status != "ok" or info.params is None or info.var_keyword:
        return info
    bad = sorted(k for k in keywords if k not in info.params)
    return replace(info, bad_keywords=bad) if bad else info


def render_line(info: ApiInfo, python_version: str = "") -> str:
    """One card line for a resolved name, or "" when there is nothing useful to show."""
    if info.bad_keywords:
        line = _bad_keywords_line(info)
    elif info.status == "missing":
        line = _missing_line(info, python_version)
    elif info.status == "no-module":
        line = f"- {info.name}: module '{info.package}' is NOT INSTALLED for the project's Python" + \
            (f" {python_version}" if python_version else "") + " (install it or fix the import)"
    elif info.status == "not-installed":
        line = f"- {info.name}: package '{info.package}' is NOT INSTALLED in node_modules (install it or fix the import)"
    elif info.status == "import-error":
        line = f"- {info.name}: importing it fails: {_clip(info.error, 120)}"
    elif info.status == "ok" and (info.callable or info.kind == "instance attribute" or info.language != "python"):
        line = _found_line(info)
    else:
        return ""
    return _clip(line, MAX_LINE_CHARS)


def _rank(info: ApiInfo) -> int:
    if info.bad_keywords or info.status in ("missing", "no-module", "not-installed", "import-error"):
        return 0
    return 2 if info.stdlib else 1


def render_card(infos: list[ApiInfo], budget_chars: int = DEFAULT_BUDGET_CHARS, python_version: str = "") -> str:
    """Card text within the budget: missing names first, then third-party, then stdlib (input order kept)."""
    ordered = sorted(enumerate(infos), key=lambda pair: (_rank(pair[1]), pair[0]))
    lines: list[str] = []
    used = len(HEADER)
    for _index, info in ordered:
        line = render_line(info, python_version)
        if not line or line in lines:
            continue
        room = budget_chars - used - 1
        if len(line) > room and _rank(info) == 0 and room >= 60:
            line = _clip(line, room)                   # a wrong API is the most important line: shorten, keep it
        if len(line) > room:
            continue                                   # a shorter later line may still fit
        lines.append(line)
        used += 1 + len(line)
    return "\n".join([HEADER, *lines]) if lines else ""
