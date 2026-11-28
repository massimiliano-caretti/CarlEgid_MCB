"""The ripple checklist of a coding turn (detection, the judge for ambiguous items, the note)."""

from __future__ import annotations

import asyncio
import re
from pathlib import Path
from typing import Any, Iterable


from engine.coding.analysis.ripple.model import (
    CHANGELOG,
    CONFIG,
    DEPENDENCIES,
    DOCS,
    FileChange,
    I18N,
    KINDS,
    MAX_AMBIGUOUS,
    MAX_ITEMS_PER_KIND,
    Repo,
    RippleReport,
    SCHEMA,
    TESTS,
    logger,
)
from engine.coding.analysis.ripple.items_dependencies import _dependency_items
from engine.coding.analysis.ripple.items_i18n_config import _changelog_items, _config_items, _i18n_items, _schema_items
from engine.coding.analysis.ripple.surface import turn_surface
from engine.coding.analysis.ripple.items_tests_docs import _docs_items, _tests_items
from engine.core.service_views import ConversationStorage
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.coding.analysis.ripple.model import Judge, RippleItem


# --------------------------------------------------------------------------- #
# Entry points
# --------------------------------------------------------------------------- #

def detect_ripple(root: Path, changes: list[FileChange],
                  ambiguous: list[tuple[RippleItem, str]] | None = None) -> RippleReport:
    """Deterministic ripple detection on the changes of a turn. `ambiguous` collects doc mentions for a judge."""
    repo = Repo(Path(root), [c for c in changes if c.before != c.after])
    if not repo.changes:
        return RippleReport()
    surface = turn_surface(list(repo.changes.values()))
    pending = ambiguous if ambiguous is not None else []
    report = RippleReport()
    detectors = ((DEPENDENCIES, lambda: _dependency_items(repo, surface)), (I18N, lambda: _i18n_items(repo, surface)),
                 (TESTS, lambda: _tests_items(repo, surface)), (DOCS, lambda: _docs_items(repo, surface, pending)),
                 (CONFIG, lambda: _config_items(repo, surface)), (SCHEMA, lambda: _schema_items(repo, surface)),
                 (CHANGELOG, lambda: _changelog_items(repo, surface)))
    for kind, detector in detectors:
        try:
            found = detector()
        except Exception as exc:                            # one detector failing never hides the others
            logger.warning("Ripple check %s failed: %s", kind, exc)
            continue
        report.checked.append(kind)
        seen: set[tuple[str, str]] = set()
        unique = [i for i in found if not ((i.subject, str(i.text)) in seen or seen.add((i.subject, str(i.text))))]
        report.items += unique[:MAX_ITEMS_PER_KIND]
    return report


JUDGE_PROMPT = (
    "[Automatic documentation check, not written by the user] Code names were removed or renamed in this turn. "
    "For each numbered line of documentation, answer YES if it refers to that code name (so the doc must be updated), "
    "NO if the word is used with another meaning. Do NOT call tools. Answer one line per case: \"1: YES\".\n{cases}")


async def judge_ambiguous(ambiguous: list[tuple[RippleItem, str]], ask: Judge | None) -> list[RippleItem]:
    """One batched question to the resident model; without a judge (or on failure) ambiguous mentions are dropped."""
    if not ambiguous or ask is None:
        return []
    cases = ambiguous[:MAX_AMBIGUOUS]
    lines = "\n".join(f"{i}. name `{item.subject}` — doc {item.files[0]}: \"{excerpt}\"" for i, (item, excerpt) in enumerate(cases, 1))
    try:
        answer = await ask(JUDGE_PROMPT.format(cases=lines))
    except Exception as exc:
        logger.info("Ripple judge not available: %s", exc)
        return []
    yes = {int(n) for n, verdict in re.findall(r"(\d+)\s*[:.)-]\s*(YES|NO)", str(answer or ""), re.IGNORECASE)
           if verdict.upper() == "YES"}
    return [item for i, (item, _) in enumerate(cases, 1) if i in yes]


def ripple_enabled(services: ConversationStorage, root: Path | None, conversation_id: str | None = None) -> bool:
    """Global switch, per-project list in the settings, CarlEgid.md front matter, project flag."""
    if root is None:
        return False
    agent = getattr(getattr(services, "settings", None), "agent", None)
    if agent is not None and getattr(agent, "ripple_check", True) is False:
        return False
    disabled = {str(x) for x in (getattr(agent, "ripple_disabled_projects", None) or [])}
    project = None
    try:
        conversation = services.conversations.get_conversation(conversation_id) if conversation_id else None
        if conversation and conversation.get("project_id"):
            project = services.projects.get(conversation["project_id"])
    except Exception:
        project = None
    if project:
        if project.get("ripple_check") is False:
            return False
        if {str(project.get("id")), str(project.get("name"))} & disabled:
            return False
    if disabled:
        resolved = {str(Path(x).expanduser().resolve()) for x in disabled if "/" in x or "\\" in x}
        if str(Path(root).resolve()) in resolved or Path(root).name in disabled:
            return False
    carlegid_md = Path(root) / "CarlEgid.md"
    try:
        if carlegid_md.is_file():
            from engine.coding.workspace.project_hooks import _front_matter
            value = _front_matter(carlegid_md.read_text(encoding="utf-8", errors="replace")).get("ripple")
            if value is False or str(value).lower() in ("off", "false", "no", "disabled"):
                return False
    except Exception as exc:
        logger.warning("CarlEgid.md ripple setting not read, ripple stays enabled: %s", exc)
    return True


def changes_of_turn(context: Any) -> tuple[Path | None, list[FileChange]]:
    """(root, changes) of the current turn from its restore point; ([]) when unknown."""
    services = getattr(context, "services", None)
    store = getattr(services, "checkpoints", None)
    root = getattr(context, "project_root", None) or getattr(context, "code_root", None)
    if store is None or root is None or not hasattr(store, "turn_changes"):
        return None, []
    root = Path(root)
    changes = []
    from engine.coding.workspace.scratch import is_scratch_path

    for path, original in store.turn_changes(context.conversation_id):
        path = Path(path)
        if is_scratch_path(path, context):
            continue                                          # scratch experiments have no ripple
        try:
            rel = path.resolve().relative_to(root.resolve()).as_posix()
        except ValueError:
            continue
        try:
            current = path.read_text(encoding="utf-8", errors="replace") if path.exists() else None
        except OSError:
            continue
        changes.append(FileChange(rel, original, current))
    return root, changes


async def ripple_for_turn(context: Any, ask: Judge | None = None) -> RippleReport | None:
    """Ripple report of the current coding turn (None: disabled, nothing changed or not available). Never raises."""
    try:
        root, changes = await asyncio.to_thread(changes_of_turn, context)     # file reads off the loop (review 2026-10-29)
        if root is None or not changes:
            return None
        services = getattr(context, "services", None)
        if not ripple_enabled(services, root, getattr(context, "conversation_id", None)):
            return None
        ambiguous: list[tuple[RippleItem, str]] = []
        report = await asyncio.to_thread(detect_ripple, root, changes, ambiguous)
        agent = getattr(getattr(services, "settings", None), "agent", None)
        if ambiguous and getattr(agent, "ripple_judge", True) is not False:
            confirmed = await judge_ambiguous(ambiguous, ask)
            room = MAX_ITEMS_PER_KIND - len([i for i in report.items if i.kind == DOCS])
            report.items += confirmed[:max(0, room)]
        report.items.sort(key=lambda item: (not item.blocking, KINDS.index(item.kind)))
        return report
    except Exception as exc:                                  # a help: never break the turn
        logger.warning("Ripple check failed: %s", exc, exc_info=True)
        return None


def ripple_note(report: RippleReport) -> str:
    """The note given to the agent once: the dependent artifacts that may need updating."""
    lines = "\n".join(f"- {line}" for line in report.note_lines())
    return ("These may need updating too (files that depend on your change; update the ones that really need it, "
            f"say briefly why the others do not; items marked (required) must be fixed):\n{lines}")


def as_changes(pairs: Iterable[tuple[str, str | None, str | None]]) -> list[FileChange]:
    return [FileChange(path, before, after) for path, before, after in pairs]
