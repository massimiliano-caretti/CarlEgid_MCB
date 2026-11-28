"""
"/init": a first CarlEgid.md drafted from the project, for the user to review.

The draft is built from what the knowledge base already detects (knowledge/generation.py: commands from the
manifests and the test planner, conventions counted on the code and read from the linters, top-level layout, critical
modules; plus the optional summary of the chat's resident model) and the project profile (languages, tests, git).
It stays under the cap the model is shown of CarlEgid.md (project.py MAX_NOTES_CHARS).

NOTHING is written here: the draft is a knowledge proposal (memory/proposals.py) with its diff, written to CarlEgid.md
only when the user confirms it (apply_knowledge_proposal, which also refuses when the file changed in the meantime).
An existing CarlEgid.md is never replaced: the proposal only APPENDS the sections it lacks (matched by heading, the
user's text kept byte for byte); when it lacks none there is no proposal.

"/init" can draft CarlEgid.chat.md too (file="chat"): the general notes read in EVERY turn of a chat on the project,
conversation and coding alike (engine/coding/workspace/project.py chat_notes_with_files). Its draft has the project in words
(the first paragraph of the README, or the detected languages) and two sections for the user to fill (tone and
language, who they are), with the same rules: a proposal with its diff, written only on confirm, an existing file only
gets the sections it lacks.
"""

from __future__ import annotations

import re
from pathlib import Path

from engine.coding.knowledge.base import CHAT_LOCATION, CARLEGID_FILE, _cap_section, _read, unified_diff
from engine.coding.workspace.project import CHAT_NOTES_FILE
from engine.core.service_views import ChatContext

DRAFT_NOTE = ("<!-- Draft written by /init from the project files: check it, correct it and keep what helps. CarlEgid "
              "reads this file at the start of every chat on this project; @ followed by the path of a file imports that file. -->")
ADDED_NOTE = "<!-- Sections added by /init from the project files: check them. -->"
# Draft section -> its source among the generated knowledge sections, and the headings that already cover it
SECTIONS = (("Overview", None), ("Commands", "Commands"), ("Layout", "Architecture"), ("Conventions", "Conventions"),
            ("Critical modules", "Critical modules"))
ALIASES = {"overview": {"overview", "about", "project", "summary"}, "commands": {"commands", "build", "how to run", "testing"},
           "layout": {"layout", "architecture", "structure", "project structure"}, "conventions": {"conventions", "style",
           "code style", "coding style"}, "critical modules": {"critical modules", "key modules"}}
MAX_DRAFT_CHARS = 3600
SECTION_CHARS = 900
OTHER_NOTES = ("CLAUDE.md", "AGENTS.md", ".cursorrules", ".clinerules")
NOT_DOCUMENTS = {"readme.md", "changelog.md", "license.md", "carlegid.md", "carlegid.chat.md",
                 *(name.lower() for name in OTHER_NOTES)}
MAX_DOCUMENTS = 6


def _overview(root: Path) -> str:
    from engine.coding.workspace.project import project_profile

    lines = [line for line in project_profile(root).splitlines() if line.strip()]
    others = [name for name in OTHER_NOTES if (root / name).is_file()]
    if others:
        lines.append(f"- Other instruction files: {', '.join(others)} (also read, lower priority than this file)")
    # the specification a project was built from (FACE_TAG's progetto.md): what the next chats must read first
    documents = sorted(p.name for p in root.glob("*.md") if p.is_file() and p.name.lower() not in NOT_DOCUMENTS)
    if documents:
        named = ", ".join(documents[:MAX_DOCUMENTS])
        lines.append(f"- Documents at the root: {named} (requirements and plans: read them before changing it)")
    return "\n".join(lines)


def draft_sections(root: Path, generated: dict[str, str]) -> dict[str, str]:
    """{draft section: body} (empty sections left out), each capped."""
    root = Path(root)
    result = {}
    for title, source in SECTIONS:
        body = _overview(root) if source is None else (generated.get(source) or "").strip()
        body = _cap_section(body, SECTION_CHARS, keep_tail=False) if body else ""
        if body:
            result[title] = body
    return result


def _headings(text: str) -> set[str]:
    return {match.group(1).strip().lower() for match in re.finditer(r"^#{1,4}\s+(.+?)\s*$", text or "", re.MULTILINE)}


def _render(sections: dict[str, str], budget: int = MAX_DRAFT_CHARS) -> str:
    parts, used = [], 0
    for title, body in sections.items():
        block = f"## {title}\n{body}"
        if used + len(block) > budget:
            break
        parts.append(block)
        used += len(block) + 2
    return "\n\n".join(parts)


def init_content(root: Path, generated: dict[str, str]) -> tuple[str | None, str]:
    """
    (current CarlEgid.md or None, proposed content). A new file: the whole draft. An existing one: its text unchanged
    followed by the draft sections it has no heading for (the same text when it lacks none).
    """
    root = Path(root)
    path = root / CARLEGID_FILE
    current = _read(path, 2_000_000) if path.is_file() else None
    sections = draft_sections(root, generated)
    if current is None:
        return None, f"# {root.name}\n\n{DRAFT_NOTE}\n\n{_render(sections)}\n"
    present = _headings(current)
    missing = {title: body for title, body in sections.items() if not (ALIASES[title.lower()] & present)}
    if not missing:
        return current, current
    room = max(0, MAX_DRAFT_CHARS - len(current))
    added = _render(missing, room)
    if not added:
        return current, current
    return current, f"{current.rstrip()}\n\n{ADDED_NOTE}\n\n{added}\n"


# --------------------------------------------------------------------------- #
# CarlEgid.chat.md: the general notes of every turn
# --------------------------------------------------------------------------- #

CHAT_DRAFT_NOTE = ("<!-- Draft written by /init: CarlEgid reads this file in EVERY turn of a chat on this project, the "
                   "everyday questions too. Keep here the general rules (tone, language, who you are, the project in "
                   "words); the coding rules stay in CarlEgid.md. @ followed by the path of a file imports that file. -->")
CHAT_ALIASES = {"the project in words": {"the project in words", "project", "about the project", "overview", "summary"},
                "tone and language": {"tone and language", "tone", "language", "style", "how to answer"},
                "about me": {"about me", "who i am", "the user", "me"}}
CHAT_PLACEHOLDERS = {
    "Tone and language": "<!-- e.g. Answer in Italian, briefly; explain the technical terms. -->",
    "About me": "<!-- e.g. who you are, what you do with this project, what you already know. -->",
}
README_NAMES = ("README.md", "README.rst", "README.txt", "README")
README_CHARS = 600


def _readme_summary(root: Path) -> str:
    """The first paragraph of prose of the project's README ("" without one): no heading, badge, HTML or code."""
    for name in README_NAMES:
        path = Path(root) / name
        if not path.is_file():
            continue
        text = re.sub(r"^```.*?^```", "", _read(path, 50_000), flags=re.M | re.S)
        for paragraph in re.split(r"\n\s*\n", text):
            lines = [line.strip() for line in paragraph.strip().splitlines() if line.strip()]
            if not lines or lines[0].startswith(("#", "!", "[!", "<", "---", "===", "|", "..", "```")):
                continue
            prose = " ".join(lines)
            if len(prose) >= 20:
                return prose[:README_CHARS].rstrip() + ("..." if len(prose) > README_CHARS else "")
    return ""


def chat_draft_sections(root: Path) -> dict[str, str]:
    """{section: body} of the CarlEgid.chat.md draft (the project in words, then the two sections for the user)."""
    from engine.coding.workspace.project import project_profile

    root = Path(root)
    words = _readme_summary(root)
    if not words:
        languages = next((line for line in project_profile(root).splitlines() if line.startswith("- Languages:")), "")
        words = f"{root.name}. {languages[2:]}" if languages else root.name
    return {"The project in words": words, **CHAT_PLACEHOLDERS}


def init_chat_content(root: Path) -> tuple[str | None, str]:
    """(current CarlEgid.chat.md or None, proposed content): a new draft, or the sections it lacks appended."""
    root = Path(root)
    path = root / CHAT_NOTES_FILE
    current = _read(path, 2_000_000) if path.is_file() else None
    sections = chat_draft_sections(root)
    if current is None:
        return None, f"# {root.name}: general notes\n\n{CHAT_DRAFT_NOTE}\n\n{_render(sections)}\n"
    present = _headings(current)
    missing = {title: body for title, body in sections.items() if not (CHAT_ALIASES[title.lower()] & present)}
    if not missing:
        return current, current
    added = _render(missing, max(0, MAX_DRAFT_CHARS - len(current)))
    if not added:
        return current, current
    return current, f"{current.rstrip()}\n\n{ADDED_NOTE}\n\n{added}\n"


INIT_FILES = {"carlegid": (CARLEGID_FILE, "carlegid_md"), "chat": (CHAT_NOTES_FILE, CHAT_LOCATION)}


async def propose_init(services: ChatContext, root: Path, user_id: str | None, conversation_id: str | None,
                       model_name: str = "", emit=None, file: str = "carlegid") -> dict | None:
    """
    The /init draft as a knowledge proposal with its diff; None when the file already has every section.
    file: "carlegid" = CarlEgid.md, "chat" = CarlEgid.chat.md (no model call: its draft is deterministic).
    """
    import asyncio

    from engine.coding.knowledge.proposals import _hash, _store_and_show
    from engine.memory.proposals import KIND_KNOWLEDGE, PENDING, WITHDRAWN, proposal_store

    name, location = INIT_FILES.get(file, INIT_FILES["carlegid"])
    root = Path(root).resolve()
    if location == CHAT_LOCATION:
        current, updated = await asyncio.to_thread(init_chat_content, root)
    else:
        from engine.coding.knowledge.generation import generate_sections

        generated = await generate_sections(services, root, model_name)
        current, updated = await asyncio.to_thread(init_content, root, generated)
    if current == updated:
        return None
    store = proposal_store(services)
    for old in store.list(user_id, PENDING, KIND_KNOWLEDGE):
        if old.get("project_root") == str(root) and old.get("init") and old.get("location", "carlegid_md") == location:
            store.resolve(old["id"], WITHDRAWN)                  # superseded by this newer draft of the same file
    return await _store_and_show(services, {
        "text": f"Draft {name} for {root.name}", "section": "all", "init": True, "created": current is None,
        "target": str(root / name), "target_label": name, "project_root": str(root),
        "location": location, "new_content": updated, "base_hash": _hash(current),
        "diff": unified_diff(current, updated, name)[:60_000]}, user_id, conversation_id, emit)
