"""
A failing test the pre-fetch already showed is the reproduction (agent.coding_trust_failing_test).

With a red test and the code on its path in the prompt, the notes used to order a new test, a script and prints all
the same: the debugging protocol's stage 1, the reproduction-test-first note, the acceptance note. Now the protocol
starts after that stage with a short note, the other two are not given, and the code shown counts as read. A probe
script in the project's scripts/ folder, or a new file nothing imports, is scratch for the stages: no "you changed
the code before reproducing", no VERIFY with no fix.
"""

from __future__ import annotations

import logging
from pathlib import Path

from engine.core import foreign_dirs

logger = logging.getLogger(__name__)

PROTOCOL_NOTE = ("[Debugging] The failing test above is the reproduction: no new test or script is needed for it. State "
                 "the most likely cause, fix the root cause, then run that test again.")
SOURCE_SCAN_FILES = 300            # files read to tell whether a new module is imported
SKIPPED_DIRS = frozenset({".git", "node_modules", "__pycache__", ".venv", "venv"})


def enabled(loop) -> bool:
    return bool(getattr(getattr(getattr(loop._services, "settings", None), "agent", None), "coding_trust_failing_test", False))


def mark(loop, test_ids: list[str], output: str, root: Path, functions: list) -> None:
    """The pre-fetch saw the named tests fail: the protocol moves past REPRODUCE, the code shown counts as read."""
    from engine.agents.modes import debug_mode
    from engine.coding.verification.acceptance import ACCEPTANCE_NOTE

    loop.failure_reproduced = True
    acceptance = ACCEPTANCE_NOTE.partition("]")[0]
    kept = [note for note in getattr(loop, "_pending_notes", [])
            if note != debug_mode.PROTOCOL_NOTE and not note.startswith(acceptance)]
    session = getattr(loop, "debug", None)
    if session is not None and session.active:
        protocol = session.protocol
        protocol.prefetched = True
        protocol.reproduction, protocol.reproduction_tool = f"run_tests: {' '.join(test_ids)}", "run_tests"
        protocol.record_failure(output)                  # stage 2, its note dropped: the failure is already shown
        loop._pending_notes = [*kept, PROTOCOL_NOTE]
    else:
        loop._pending_notes = kept
    _register_read(loop, root, functions)


def from_baseline(loop, session) -> bool:
    """
    The baseline run (before the first edit) shows a failing test the request names: the failure is reproduced (no
    pre-fetch needed: any framework, a temporary chat too). The debugging protocol leaves REPRODUCE with that failure
    as its exact text. True when it marked the turn now. Never raises.
    """
    try:
        if getattr(loop, "failure_reproduced", False) or session is None or not getattr(session, "baseline", None):
            return False
        from engine.coding.verification.acceptance import named_failing_tests
        from engine.coding.verification.evidence import ERROR, FAILED

        statuses = session.baseline.get("statuses", {}) or {}
        request = str(getattr(loop, "_request_text", "") or getattr(loop, "echo_request", "") or "")
        red = [test_id for test_id in named_failing_tests(request, getattr(session, "root", None))
               if any(status in (FAILED, ERROR) and (known == test_id or known.startswith(test_id + "::")
                                                    or known.startswith(test_id + "["))
                      for known, status in statuses.items())]
        if not red:
            return False
        loop.failure_reproduced = True
        debug = getattr(loop, "debug", None)
        if debug is not None and debug.active:
            texts = getattr(session, "_failure_texts", {}) or {}
            failure = next((texts[i] for i in red if texts.get(i)), f"{', '.join(red)} failed in the baseline run")
            for note in debug.protocol.record_failure(failure, f"run_tests: {' '.join(red)}", "run_tests"):
                loop.add_note(note)
        trace = getattr(loop, "_trace", None)
        if trace is not None:
            trace.event("failure_reproduced", f"baseline: {', '.join(red)}", problem=False)
        return True
    except Exception as exc:                              # a help: never breaks the turn
        logger.debug("Baseline reproduction not read: %s", exc)
        return False


def _register_read(loop, root: Path, functions: list) -> None:
    from engine.coding.analysis.failing_test_prefetch import FUNCTION_MAX_LINES

    reads = getattr(loop._services, "file_reads", None)
    if reads is None:
        return
    conversation_id = loop._ctx.conversation_id
    for function in functions:
        if function.end - function.start + 1 > FUNCTION_MAX_LINES:
            continue                                     # shown cut: not all of it was seen
        path = Path(root) / function.path
        if path.is_file():
            reads.record(conversation_id, path)
            reads.saw_lines(conversation_id, path, function.start, function.end)


def _imported(stem: str, root: Path, skip: Path) -> bool:
    """Whether a source file of the project names the module (a bounded scan)."""
    read = 0
    for folder, directories, files in foreign_dirs.walk(root):
        directories[:] = [name for name in directories if name not in SKIPPED_DIRS]
        for name in files:
            path = Path(folder) / name
            if path.suffix != skip.suffix or path == skip:
                continue
            read += 1
            if read > SOURCE_SCAN_FILES:
                return True                              # too wide to tell: an ordinary edit
            try:
                if stem in path.read_text(encoding="utf-8", errors="ignore"):
                    return True
            except OSError:
                continue
    return False


def is_probe_file(loop, path: Path, created: bool, test_file: bool) -> bool:
    """A script under the project's scripts/, or a new file nothing imports: scratch for the debugging stages."""
    root = getattr(loop._ctx, "project_root", None)
    if not root or test_file or not enabled(loop):
        return False
    try:
        project, resolved = Path(root).resolve(), path.resolve()
        relative = resolved.relative_to(project)
    except (OSError, ValueError):
        return False
    return relative.parts[0] == "scripts" or (created and not _imported(resolved.stem, project, resolved))
