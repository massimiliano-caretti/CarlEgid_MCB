"""
Automatic section of the working memory: "Code state".

At the end of the turn (coding mode) it updates itself with the files
changed in the chat, the outcome of the last test run and the open
project. The model writes the rest (goal, plan, facts found): this
part is always correct because it does not depend on its memory.
"""

from __future__ import annotations

import re
from pathlib import Path

SECTION_TITLE = "## Code state (updated automatically)"
# Title written by earlier versions: still recognized in existing memories and replaced at the next update
LEGACY_SECTION_TITLES = ("## Stato del codice (aggiornato automaticamente)",)
_ANY_TITLE = "|".join(re.escape(title) for title in (SECTION_TITLE, *LEGACY_SECTION_TITLES))
SECTION_PATTERN = re.compile(rf"\n*(?:{_ANY_TITLE})\n.*?(?=\n## |\Z)", re.DOTALL)
MAX_FILES = 15


def split_code_state(memory: str) -> tuple[str, str]:
    """(text written by the model, automatic section)."""
    match = SECTION_PATTERN.search(memory or "")
    if not match:
        return (memory or "").strip(), ""
    return (memory[:match.start()] + memory[match.end():]).strip(), match.group(0).strip()


def keep_code_state(new_content: str, current: str) -> str:
    """When the model rewrites the memory, the automatic section stays (even if the model left it out)."""
    written, _ = split_code_state(new_content)
    _, state = split_code_state(current)
    return f"{written}\n\n{state}".strip() if state else written


def replace_section(content: str, title: str, body: str) -> str:
    """
    `content` with the Markdown section "## <title>" (any case) replaced by `body`, or added at the end when absent:
    the cheap update of update_working_memory (one section written instead of the whole document). A body that
    repeats its own heading, or carries other "## X" sections, replaces each of them by name: copied whole under the
    first heading they piled up (live 2026-10-25: the same sections three times in one notepad).
    """
    name = title.strip().lstrip("#").strip()
    lead, *rest = re.split(r"^(?=## )", body.strip(), flags=re.MULTILINE)
    sections = {name.lower(): (name, lead.strip())}
    for piece in rest:
        heading, _, text = piece.partition("\n")
        own = heading[3:].strip()
        if not own:
            continue
        key = own.lower()
        earlier = sections.get(key, (own, ""))[1]
        sections[key] = (sections.get(key, (own, ""))[0], "\n\n".join(part for part in (earlier, text.strip()) if part))
    for own, text in sections.values():
        if own.lower() == name.lower() or text:
            content = _replace_one(content, own, text)
    return content


def _replace_one(content: str, title: str, body: str) -> str:
    heading = f"## {title}"
    pattern = re.compile(rf"^({re.escape(heading)})[ \t]*$\n?.*?(?=^## |\Z)", re.MULTILINE | re.DOTALL | re.IGNORECASE)
    if pattern.search(content):                       # the existing heading keeps its own spelling
        return pattern.sub(lambda m: f"{m.group(1)}\n{body.strip()}\n\n", content, count=1).strip()
    return f"{content.strip()}\n\n{heading}\n{body.strip()}".strip()


def update_code_state(memory: str, modified: list[Path], tests_ok: bool | None, project_root: Path | None,
                      tried: list[str] | None = None) -> str:
    """
    tried: failed attempts of a turn stopped by the strategy reset (engine/agents/strategy/attempts.py), so the next turn
    does not repeat them; replaced at every update (only the last stopped turn is kept).
    """
    written, state = split_code_state(memory)
    previous = re.findall(r"^- file: (.+)$", state, re.MULTILINE)      # same label in the legacy section
    files = list(dict.fromkeys([str(p) for p in modified] + previous))[:MAX_FILES]
    lines = [SECTION_TITLE]
    if project_root:
        lines.append(f"- project: {project_root}")
    lines += [f"- file: {f}" for f in files]
    if tests_ok is not None:
        lines.append(f"- last tests: {'passed' if tests_ok else 'FAILED'}")
    lines += [f"- tried without success: {line}" for line in (tried or [])[:5]]
    return f"{written}\n\n" + "\n".join(lines) if written else "\n".join(lines)
