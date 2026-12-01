"""
Curated engineering knowledge of a code project, per-folder instructions and the knowledge-cutoff rule.

1. Engineering knowledge base, versionable with the repository: `.carlegid/knowledge.md` (default) or the
   "## Engineering knowledge" section of CarlEgid.md (agent.knowledge_location = carlegid_md, or CarlEgid.md front
   matter `knowledge: carlegid_md`). Sections:

     Architecture      top-level folders, entry points, purpose (deterministic) + optional model summary
     Commands          build / test / run / lint, detected from the manifests, the test planner and CarlEgid.md
     Conventions       naming, formatting, error handling, testing style: counted on sample files and read from
                       the linters' configuration (deterministic); the model may add a few bullets (one batched call)
     Critical modules  from the repository index (importers, incoming calls, git churn); fallback import scan
     Decisions         appended from turns (strategy changes, explicit choices) as proposals
     Incidents         appended from turns (regressions found, changes the user reverted) as proposals

   NOTHING is written silently: every generation or update is a proposal (memory/proposals.py) with the diff, written
   only when the user confirms it. In coding turns the file is a compact, size-capped section of the stable prompt
   (project.py, after CarlEgid.md) and the explorer gets a short digest.

2. Per-folder instructions: CarlEgid.md in subfolders (and AGENTS.md / CLAUDE.md / .cursorrules / .clinerules,
   read-only sources with lower priority) apply when a CODING turn touches files under them (a conversation or media
   turn that reads a file never gets them): nearest folder first, size-capped, given as a
   turn note only when the set of applicable files changes (the prompt prefix stays byte-identical otherwise). The
   root files are already in the stable prompt (project notes).

3. Knowledge-cutoff rule: an edit that ADDS calls to an external package gets a note asking to check the real API
   (lookup_api / the installed source / the docs) when the installed version may be newer than the model's training
   data (its install date, a lower bound of its release date being unknown offline, is after the model's cutoff:
   agent.model_knowledge_cutoffs, else the cutoff the model's /api/show metadata states) or the call is unknown to the project (no other file of the repository index uses
   it). Cheap: no subprocess, no model call; once per package per turn.

Layout (this module is the public facade: every name below is re-exported, `from project_knowledge import X` keeps
working; the agent-loop hook observe_call stays here):
  knowledge/base.py                 constants, file helpers, source walk, location and parsing of the knowledge
                                    file, prompt section and explorer digest
  knowledge/detection.py            commands and conventions (deterministic)
  knowledge/conventions_digest.py   compact digest of the detected conventions for projects that document none
  knowledge/architecture.py         architecture and critical modules
  knowledge/generation.py           generation of the sections (deterministic + one optional model call)
  knowledge/proposals.py            proposals, written only on confirmation
  knowledge/folder_instructions.py  per-folder instructions
  knowledge/cutoff.py               knowledge-cutoff rule
  knowledge/versions.py             installed / locked version of a dependency (offline), environment fingerprint
  knowledge/evidence_ledger.py      versioned claims, their sources and checks; the cache across turns
  knowledge/evidence_hook.py        wiring of the ledger (agent.evidence_ledger, off by default: replaces the
                                    cutoff note when on)
"""

from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path

from engine.coding.knowledge.architecture import (  # noqa: F401
    ENTRY_NAMES, _fallback_centrality, _first_line, _folder_summary, _python_module_map, critical_modules,
    describe_architecture)
from engine.coding.knowledge.base import (  # noqa: F401
    APPENDED_SECTIONS, DEFAULT_PROMPT_CHARS, EMPTY_ENTRY, FILE_NOTE, FILE_TITLE, CARLEGID_FILE, CARLEGID_SECTION,
    GENERATED_SECTIONS, KNOWLEDGE_FILE, LANGUAGE_NAMES, MAJORITY, MAX_SAMPLE_BYTES, MAX_SAMPLE_FILES, MAX_WALK_FILES,
    PROMPT_ORDER, SECTIONS, SOURCE_SUFFIXES, _cap_section, _front_matter, _carlegid_section_span, _ignored_dirs, _json,
    _read, _strip_front_matter, _toml, explorer_digest, file_content_with, instruction_file_inside, is_test_path,
    knowledge_location,
    knowledge_path, knowledge_prompt_section, parse_sections, read_knowledge, render_knowledge, unified_diff,
    walk_sources)
from engine.coding.knowledge.conventions_digest import conventions_digest, documents_conventions  # noqa: F401
from engine.coding.knowledge.cutoff import (  # noqa: F401
    JS_BUILTINS, JS_SUFFIXES, InstalledPackage, _is_local_python, _js_imports, _js_package, _normalize,
    _python_imports, _site_packages, added_text, cutoff_note, external_calls, installed_package, model_cutoff,
    removed_text, symbol_known)
from engine.coding.knowledge.detection import (  # noqa: F401
    TEST_COMMANDS, _indentation, _make_targets, _percent, _share, detect_commands, extract_conventions,
    js_conventions, linter_conventions, python_conventions, python_test_conventions, sample_files)
from engine.coding.knowledge.folder_instructions import (  # noqa: F401
    FOLDER_FILES, MIN_SOURCE_CHARS, PRIMARY_FILE, InstructionSource, _folder_chain, folder_instructions_note,
    resolve_folder_instructions, root_extra_sources)
from engine.coding.knowledge.generation import (  # noqa: F401
    SUMMARY_PROMPT, _bullets, _parse_summary, _samples_text, deterministic_sections, generate_sections, model_summary)
from engine.coding.knowledge.proposals import (  # noqa: F401
    KnowledgeError, _hash, _label, _location, _store_and_show, apply_knowledge_proposal, build_generation,
    propose_entry, propose_from_turn, propose_generation, with_entry)
from engine.core.settings.agent_coding import turn_setting

logger = logging.getLogger(__name__)


# --------------------------------------------------------------------------- #
# Agent-loop hook (one call from agent_loop._finish_call)
# --------------------------------------------------------------------------- #

TOUCH_TOOLS = {"read_file", "edit_file", "multi_edit", "write_file", "file_outline", "inspect_file"}
EDIT_TOOLS = {"edit_file", "multi_edit", "write_file"}
STATE_ATTRIBUTE = "_project_knowledge_state"


def _call_path(root: Path, call: dict) -> Path | None:
    arguments = call.get("arguments") or {}
    raw = arguments.get("path") or arguments.get("file_path") or arguments.get("file")
    if not isinstance(raw, str) or not raw.strip():
        return None
    path = Path(os.path.expanduser(raw.strip()))
    path = path if path.is_absolute() else Path(root) / path
    try:
        resolved = path.resolve()
    except OSError:
        return None
    return resolved if resolved.is_relative_to(Path(root).resolve()) else None


def _external_code(loop, context, path: Path) -> bool:
    """The path is in code cloned from outside and not opened as a project (security/injection_guard.py)."""
    guard = getattr(getattr(loop, "_services", None), "guard", None)
    conversation_id = getattr(context, "conversation_id", None)
    if guard is None or not conversation_id:
        return False
    try:
        return guard.for_conversation(conversation_id).is_external_path(path)
    except Exception:
        return False


def _evidence_enabled(loop) -> bool:
    try:
        return bool(turn_setting(loop, "evidence_ledger", False))
    except Exception:
        return False


def _evidence_sources(loop, call: dict, result, root) -> None:
    """agent.evidence_ledger: a non-edit call may be a source or a check of the open claims (off: skipped)."""
    if call.get("name") in EDIT_TOOLS or not _evidence_enabled(loop):
        return
    try:
        from engine.coding.knowledge.evidence_hook import observe as evidence_observe
        evidence_observe(loop, call, result, Path(root), loop._services.settings.agent, None)
    except Exception as exc:
        logger.debug("Evidence ledger bookkeeping failed for %s: %s", call.get("name"), exc)


def _prepare(loop, call: dict, result, sources: bool = True):
    """The cheap part on the loop thread: settings, path, turn state and the injection guard (None: nothing to do).
    sources False: the caller records the evidence ledger's sources itself (observe_call_async, in a thread)."""
    context = getattr(loop, "_ctx", None)
    root = getattr(context, "project_root", None)
    if root is None:
        return None
    if sources:
        _evidence_sources(loop, call, result, root)
    if call.get("name") not in TOUCH_TOOLS or not getattr(result, "ok", False):
        return None
    settings = loop._services.settings.agent
    path = _call_path(root, call)
    if path is None:
        return None
    state = loop.__dict__.setdefault(STATE_ATTRIBUTE, {"last": None, "given": set(), "packages": set()})
    external = _external_code(loop, context, path)
    # The folder instruction files are coding rules: a conversation / media turn that reads a file never gets them;
    # the folder instructions of cloned code (external) are not orders either
    coding = bool(getattr(getattr(loop, "_config", None), "coding", True))
    folder = bool(getattr(settings, "folder_instructions", True)) and coding and not external
    # agent.evidence_ledger: versioned claims, sources and checks (knowledge/evidence_hook.py) replace the cutoff note
    ledger = call["name"] in EDIT_TOOLS and _evidence_enabled(loop) and not external
    return context, Path(root), settings, path, state, folder, ledger


def _compute(context, root: Path, settings, path: Path, call: dict, folder: bool, ledger: bool, seen: set[str]):
    """The expensive part, safe off the loop thread: it reads files and may walk the project (symbol_known, up to
    MAX_WALK_FILES files without a repository index) and touches no loop state; `seen` is a private copy."""
    key, note, cutoff = None, "", ""
    if folder:
        key, note = folder_instructions_note(root, path, int(getattr(settings, "folder_instructions_max_chars", 3000) or 3000),
                                             imports=bool(getattr(settings, "instruction_imports", True)))
    if call["name"] in EDIT_TOOLS and not ledger and getattr(settings, "api_cutoff_check", True) and path.is_file():
        relative = path.relative_to(root.resolve()).as_posix()
        cutoff = cutoff_note(root, relative, added_text(call), _read(path, 500_000), removed_text(call),
                             getattr(settings, "model_knowledge_cutoffs", None), getattr(context, "model_name", ""), seen)
    return folder, key, note, cutoff, seen


def _apply(loop, state: dict, computed) -> None:
    """The loop-state part, on the loop thread: turn state, notes, Run page decision."""
    folder, key, note, cutoff, seen = computed
    state["packages"] |= seen
    if folder and key != state["last"]:
        state["last"] = key
        if note and key not in state["given"]:
            state["given"].add(key)
            loop.add_note(note)
            recorder = getattr(loop, "task_recorder", None)       # Run page: the instruction files of the turn
            if recorder is not None:
                files = [source_path for source_path, _ in key]
                recorder.decision("instruction_files", "folder instructions: " + ", ".join(files),
                                  files=files, folder=True)
    if cutoff:
        loop.add_note(cutoff)


def _ledger_edit(loop, call: dict, result, root: Path, settings, path: Path) -> None:
    """The evidence ledger's note for an edit, on the loop thread (it updates the turn's ledger)."""
    from engine.coding.knowledge.evidence_hook import observe as evidence_observe
    note = evidence_observe(loop, call, result, root, settings, path)
    if note:
        loop.add_note(note)


def observe_call(loop, call: dict, result) -> None:
    """Folder instructions when the touched folder changes; the cutoff note (or the evidence ledger's) on edits adding
    external calls."""
    try:
        prepared = _prepare(loop, call, result)
        if prepared is not None:
            context, root, settings, path, state, folder, ledger = prepared
            _apply(loop, state, _compute(context, root, settings, path, call, folder, ledger, set(state["packages"])))
            if ledger:
                _ledger_edit(loop, call, result, root, settings, path)
    except Exception as exc:                                      # a help: never breaks the tool call
        logger.debug("Project knowledge hook failed for %s: %s", call.get("name"), exc)


async def observe_call_async(loop, call: dict, result) -> None:
    """observe_call for the agent loop: the file reads and the project walk run in a worker thread, the turn state and
    the notes stay on the loop thread (without a repository index it walked up to 4000 files on the event loop)
    (review 2026-10-29)."""
    try:
        # agent.evidence_ledger on: its sources / checks (file reads, the facts cache written) and an edit's claims
        # (symbol_known walks up to 4000 files without a repository index, the environment fingerprint, the version
        # lookups) run in the worker thread too, not on the event loop; the turn awaits each call in order, so the
        # turn's ledger is never touched by two threads at once; the note is added on the loop thread
        # (merge review 2026-10-29)
        root = getattr(getattr(loop, "_ctx", None), "project_root", None)
        if (root is not None and call.get("name") not in EDIT_TOOLS and "_evidence_ledger" in loop.__dict__
                and _evidence_enabled(loop)):                    # no claim yet in the turn: nothing to source
            await asyncio.to_thread(_evidence_sources, loop, call, result, root)
        prepared = _prepare(loop, call, result, sources=False)
        if prepared is None:
            return
        context, root, settings, path, state, folder, ledger = prepared
        computed = await asyncio.to_thread(_compute, context, root, settings, path, call, folder, ledger,
                                           set(state["packages"]))
        _apply(loop, state, computed)
        if ledger:
            from engine.coding.knowledge.evidence_hook import observe as evidence_observe
            note = await asyncio.to_thread(evidence_observe, loop, call, result, root, settings, path)
            if note:
                loop.add_note(note)
    except Exception as exc:                                      # a help: never breaks the tool call
        logger.debug("Project knowledge hook failed for %s: %s", call.get("name"), exc)
