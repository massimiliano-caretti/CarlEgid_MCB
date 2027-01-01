"""
The explorer's compact conclusion: the report handed back to the main agent, capped to a token budget
(snippets shortened first, then dropped, then the references limited, finally the text cut).
"""

from __future__ import annotations

import re

EXPLORER_MAX_TOKENS = 1200                 # cap of the conclusion handed back to the main agent

SECTION = re.compile(r"^##\s+(.+?)\s*$", re.MULTILINE)
CODE_BLOCK = re.compile(r"```[^\n]*\n(.*?)```", re.DOTALL)
MAX_SNIPPET_LINES = 10
MAX_SNIPPETS = 3
MAX_REFERENCES = 15


def _sections(text: str) -> list[tuple[str, str]]:
    """[(title, body)] of the '## ' sections; text before the first header becomes an 'Answer'."""
    matches = list(SECTION.finditer(text))
    if not matches:
        return [("Answer", text.strip())]
    result = []
    head = text[:matches[0].start()].strip()
    if head:
        result.append(("Answer", head))
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        result.append((match.group(1).strip(), text[match.end():end].strip()))
    return result


def _shorten_snippets(body: str) -> str:
    """At most MAX_SNIPPETS code blocks of at most MAX_SNIPPET_LINES lines each."""
    count = 0

    def shorten(match: re.Match) -> str:
        nonlocal count
        count += 1
        if count > MAX_SNIPPETS:
            return ""
        lines = match.group(1).rstrip("\n").splitlines()
        if len(lines) > MAX_SNIPPET_LINES:
            lines = lines[:MAX_SNIPPET_LINES] + ["..."]
        opening = match.group(0).split("\n", 1)[0]
        return opening + "\n" + "\n".join(lines) + "\n```"
    return CODE_BLOCK.sub(shorten, body).strip()


def compact_conclusion(text: str, max_tokens: int = EXPLORER_MAX_TOKENS) -> str:
    """
    The explorer's conclusion capped to max_tokens: snippets are shortened first, then dropped, then the
    references are limited, and finally the text is cut (the answer and the references always come first).
    """
    from engine.llm.context.context_builder import estimate_text_tokens

    text = (text or "").strip() or "(the explorer returned no conclusion)"
    if estimate_text_tokens(text) <= max_tokens:
        return text
    sections = []
    for title, body in _sections(text):
        lowered = title.lower()
        if lowered.startswith("snippet"):
            body = _shorten_snippets(body)
        elif lowered.startswith("reference"):
            lines = [line for line in body.splitlines() if line.strip()]
            body = "\n".join(lines[:MAX_REFERENCES] + ([f"- ... {len(lines) - MAX_REFERENCES} more"]
                                                      if len(lines) > MAX_REFERENCES else []))
        sections.append((title, body))

    def render(parts) -> str:
        return "\n\n".join(f"## {title}\n{body}".strip() for title, body in parts if body)

    result = render(sections)
    if estimate_text_tokens(result) > max_tokens:
        result = render([(t, b) for t, b in sections if not t.lower().startswith("snippet")])
    if estimate_text_tokens(result) > max_tokens:
        from engine.llm.context.context_builder import CHARS_PER_TOKEN
        limit = int(max_tokens * CHARS_PER_TOKEN) - 40
        result = result[:max(limit, 0)].rstrip() + "\n[... conclusion cut to fit the limit]"
    return result
