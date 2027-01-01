"""
PC-8.11: the environment a green verification ran in, kept with the proof of the turn and with the project.

When the tests of a coding turn pass after its last edit (the proof block of proof.py says so), the record says what
produced that green, so the same check can be run again in the same environment, or refused when that environment
is gone (environment_rerun.py):

  sandbox       where the commands ran: bubblewrap | container | session-container | none (limits only) | off |
                refused | ssh-remote, and whether it is available on this computer now
  container     runtime, image and the image's id (a re-pulled tag with another id is another environment)
  remote        the SSH folder and what isolates its commands there (PC-3.3, engine/coding/remote/isolation.py)
  runtimes      the language versions actually used (engine/coding/workspace/environment: the project's venv,
                node, go...), the Python interpreter's path and version, the package managers, the key packages
  lock_files    sha256 (16 hex) of each lock file present (uv.lock, poetry.lock, package-lock.json, Cargo.lock...)
  setup         the setup commands that ran (CarlEgid.md `setup` in the chat's worktree, copy_setup.py; the session
                container's declared setup) and whether they ran
  commands      the passing test commands after the last edit, as argv, the verification's work folder replaced by
                {work} (a re-run writes its reports elsewhere)
  content       HEAD and the blob id (`git hash-object`, nothing written) of every file that differed from it: the
                exact content the checks ran on, comparable with any commit (forge PR evidence)

build() is pure reading (a few git / container calls in a worker thread). attach() is the coordinator's hook right
after proof.attach_to_card: card["proof"]["environment"], the run part "proof" again, and the project's store
<data>/verification/environments/<hash of the project path>.json (the last MAX_RECORDS; never for a temporary chat).
agent.verification_environment_record (default true) turns it off; it only writes metadata.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import shlex
import subprocess
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from engine.core.ids import new_id
from engine.core.service_views import SettingsView

logger = logging.getLogger(__name__)

STORE_FOLDER = ("verification", "environments")
MAX_RECORDS = 20
MAX_COMMANDS = 6
MAX_CONTENT_FILES = 300
GIT_TIMEOUT_S = 15.0
PROBE_TIMEOUT_S = 15.0
WORK_PLACEHOLDER = "{work}"
# Runs whose command CarlEgid itself chose and ran without a dialog: the only ones a re-run repeats
RERUNNABLE_SOURCES = ("impact", "final", "full", "flaky_rerun", "group_rerun", "run_tests")
LOCK_FILES = ("uv.lock", "poetry.lock", "Pipfile.lock", "pdm.lock", "requirements.txt", "requirements-dev.txt",
              "package-lock.json", "pnpm-lock.yaml", "yarn.lock", "bun.lock", "bun.lockb", "deno.lock", "Cargo.lock",
              "go.sum", "Gemfile.lock", "composer.lock", "pubspec.lock", "mix.lock", "packages.lock.json")
SESSION_CONTAINER, SSH_REMOTE = "session-container", "ssh-remote"
_store_lock = threading.Lock()


# --------------------------------------------------------------------------- #
# The parts of the record
# --------------------------------------------------------------------------- #

def _run(argv: list[str], cwd: Path | None = None, stdin: str | None = None,
         timeout: float = GIT_TIMEOUT_S) -> str | None:
    try:
        done = subprocess.run(argv, cwd=str(cwd) if cwd else None, input=stdin, capture_output=True, text=True,
                              timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout if done.returncode == 0 else None


def _git(root: Path, *args: str, stdin: str | None = None) -> str | None:
    from engine.sandbox.git_safety import git_argv

    return _run(git_argv(root, *args), stdin=stdin)


def content_snapshot(root: Path) -> dict[str, Any]:
    """{"head", "files": {path: blob id | None (deleted)}} of a git work tree; {} without git or with too many files."""
    head = _git(root, "rev-parse", "HEAD")
    status = _git(root, "status", "--porcelain=v1", "-z", "--untracked-files=all") if head else None
    if not head or status is None:
        return {}
    entries, paths, index = status.split("\0"), [], 0
    while index < len(entries):
        entry = entries[index]
        index += 1
        if len(entry) < 4:
            continue
        if entry[0] in "RC":
            index += 1                                  # the original path follows; it is gone from the tree
            paths.append(entries[index - 1])
        paths.append(entry[3:])
    if len(paths) > MAX_CONTENT_FILES:
        return {"head": head.strip(), "files": {}, "truncated": True}
    present = [p for p in dict.fromkeys(paths) if (root / p).is_file()]
    blobs = _git(root, "hash-object", "--stdin-paths", stdin="\n".join(present) + "\n") if present else ""
    ids = (blobs or "").split()
    if len(ids) != len(present):
        return {"head": head.strip(), "files": {}, "truncated": True}
    files: dict[str, str | None] = {p: None for p in dict.fromkeys(paths)}
    files.update(zip(present, ids))
    return {"head": head.strip(), "files": files}


def _image_id(engine: str, image: str) -> str:
    if not engine or not image:
        return ""
    out = _run([engine, "image", "inspect", "--format", "{{.Id}}", image], timeout=PROBE_TIMEOUT_S)
    return (out or "").strip().splitlines()[0] if (out or "").strip() else ""


def _session_container(settings: Any, conversation_id: str) -> dict[str, Any] | None:
    from engine.sandbox.session import binding
    from engine.sandbox.session.manager import MANAGER

    if not binding.enabled(settings):
        return None
    running = next((c for c in MANAGER.containers() if c.chat_id == conversation_id), None)
    if running is None:
        return None
    spec = running.spec
    return {"runtime": Path(spec.engine).name, "engine": spec.engine, "image": spec.image,
            "image_id": _image_id(spec.engine, spec.image), "network": bool(spec.network)}


def local_sandbox(settings: Any) -> dict[str, Any]:
    """{kind, profile, container?}: what isolates a test run on this computer NOW (the same choice as the sandbox)."""
    from engine.sandbox.core.container import (USE_BUBBLEWRAP, USE_CONTAINER, USE_NONE, USE_REFUSED, engine_for,
                                               image_of, select_backend)
    from engine.sandbox.core.profiles import PROFILE_OFF, PROFILE_TASK, normalize_profile

    agent = settings.agent
    profile = normalize_profile(getattr(agent, "sandbox", PROFILE_TASK))
    if profile == PROFILE_OFF:
        return {"kind": "off", "profile": profile, "available": True}
    use, refusal = select_backend(agent)
    kind = {USE_BUBBLEWRAP: "bubblewrap", USE_CONTAINER: "container", USE_NONE: "none",
            USE_REFUSED: "refused"}.get(use, "none")
    found: dict[str, Any] = {"kind": kind, "profile": profile, "available": use != USE_REFUSED}
    if refusal:
        found["detail"] = refusal[:300]
    if use == USE_CONTAINER:
        engine = engine_for(agent) or ""
        image = image_of(agent)
        found["container"] = {"runtime": Path(engine).name, "engine": engine, "image": image,
                              "image_id": _image_id(engine, image)}
    return found


def remote_sandbox(context: Any) -> dict[str, Any] | None:
    workspace = getattr(context, "remote", None)
    if workspace is None:
        return None
    from engine.coding.remote import isolation

    address = workspace.address
    agent = getattr(getattr(getattr(context, "services", None), "settings", None), "agent", None)
    tools = isolation.cached(address, agent)
    choice = isolation.choose(agent, tools) if tools is not None else None
    described = isolation.describe(choice, tools)
    return {"kind": SSH_REMOTE, "available": True, "url": str(getattr(address, "url", "")),
            "isolation": described.get("kind", "unknown"), "image": described.get("image", "")}


def sandbox_facts(settings: Any, context: Any = None) -> dict[str, Any]:
    remote = remote_sandbox(context) if context is not None else None
    if remote is not None:
        return remote
    session = _session_container(settings, str(getattr(context, "conversation_id", "") or "")) if context else None
    if session is not None:
        return {"kind": SESSION_CONTAINER, "available": True, "container": session}
    return local_sandbox(settings)


def runtime_facts(root: Path) -> dict[str, Any]:
    from engine.coding.strategies.test_runner import project_python
    from engine.coding.workspace.environment import collect_facts

    facts = collect_facts(root, sys.executable)
    python = project_python(root, sys.executable)
    version = ".".join(str(part) for part in facts.versions.get("python", ()))
    return {"system": facts.system, "runtimes": dict(facts.runtimes), "managers": list(facts.managers),
            "dependencies": {name: list(items) for name, items in facts.dependencies.items()},
            "python": {"path": python, "version": version} if version else {}}


def lock_hashes(root: Path) -> dict[str, str]:
    found = {}
    for name in LOCK_FILES:
        path = root / name
        try:
            if path.is_file() and path.stat().st_size <= 20_000_000:
                found[name] = hashlib.sha256(path.read_bytes()).hexdigest()[:16]
        except OSError:
            continue
    return found


def setup_facts(settings: Any, context: Any, root: Path, sandbox: dict[str, Any]) -> list[dict[str, Any]]:
    """The setup commands behind the environment: {"commands", "where", "status"} per declaration."""
    rows: list[dict[str, Any]] = []
    try:
        from engine.coding.workspace import chat_worktree
        from engine.coding.workspace.copy_setup import load_copy_setup

        worktree = chat_worktree.current(context.services, context.conversation_id) if context is not None else None
        if worktree is not None and Path(worktree.path) == Path(root):
            config = load_copy_setup(worktree.source)
            if config is not None and config.setup:
                rows.append({"where": "worktree", "commands": list(config.setup), "status": worktree.setup or ""})
    except Exception as exc:                          # the record is an extra: a missing part never stops it
        logger.debug("Setup of the chat worktree not read: %s", exc)
    if sandbox.get("kind") == SESSION_CONTAINER:
        try:
            from engine.sandbox.core.container import image_of
            from engine.sandbox.session.declared import declaration

            declared = declaration(root, image_of(settings.agent), list)
            if declared.setup:
                rows.append({"where": "session-container", "commands": list(declared.setup), "status": "ok",
                             "network": bool(declared.setup_network)})
        except Exception as exc:
            logger.debug("Session container declaration not read: %s", exc)
    return rows


def rerunnable_commands(session: Any) -> list[dict[str, Any]]:
    """The passing test commands after the last edit, as argv with the work folder replaced by {work}."""
    evidence = getattr(session, "evidence", None)
    if evidence is None:
        return []
    generation = getattr(session, "generation", 0)
    work = str(getattr(session, "work_dir", "") or "")
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for record in evidence.runs("test"):
        if (record.cached or record.in_copy or not record.ok or record.no_tests or record.edit_generation < generation
                or record.source not in RERUNNABLE_SOURCES or not record.command or record.command.startswith("(")):
            continue
        try:
            argv = shlex.split(record.command)
        except ValueError:
            continue
        if work:
            argv = [arg.replace(work, WORK_PLACEHOLDER) for arg in argv]
        key = json.dumps(argv)
        if key in seen:
            continue
        seen.add(key)
        rows.append({"argv": argv, "command": shlex.join(argv)[:400], "source": record.source,
                     "framework": record.framework, "exit_code": record.exit_code,
                     "passed": len(record.passed) or int((record.counts or {}).get("passed", 0))})
    return rows[-MAX_COMMANDS:]


def green(card: dict, proof: dict | None) -> bool:
    """The tests ran after the last change and nothing failed (the proof's facts, never the model's words)."""
    tests = (proof or {}).get("tests") or {}
    return bool(proof) and card.get("status") in ("ok", "partial") and bool(tests.get("ran")) \
        and bool(tests.get("after_last_change")) and not tests.get("failed")


def build(card: dict, session: Any, context: Any, root: Path | str | None) -> dict[str, Any] | None:
    """The record of a green turn (None when the turn is not green or has no project)."""
    proof = card.get("proof") or {}
    if not root or not green(card, proof) or not Path(root).is_dir():
        return None
    root = Path(root).resolve()
    view: SettingsView = context.services
    settings = view.settings
    sandbox = sandbox_facts(settings, context)
    record: dict[str, Any] = {
        "id": new_id(), "recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "project": str(root), "conversation_id": str(getattr(context, "conversation_id", "") or ""),
        "tree": proof.get("tree", ""), "sandbox": sandbox, **_safe(runtime_facts, root),
        "lock_files": lock_hashes(root), "setup": setup_facts(settings, context, root, sandbox),
        "commands": rerunnable_commands(session), "content": _safe(content_snapshot, root)}
    return record


def _safe(function, *args) -> dict[str, Any]:
    try:
        return function(*args)
    except Exception as exc:                          # one part failing leaves the rest of the record
        logger.debug("Environment record part %s failed: %s", getattr(function, "__name__", "?"), exc)
        return {}


def summary(record: dict | None) -> str:
    """One line: sandbox · image · Python · managers (empty for no record)."""
    if not record:
        return ""
    sandbox = record.get("sandbox") or {}
    parts = [str(sandbox.get("kind") or "?")]
    container = sandbox.get("container") or {}
    if container.get("image"):
        parts.append(f"{container.get('runtime') or 'container'} {container['image']}")
    if sandbox.get("url"):
        parts.append(str(sandbox["url"]))
    python = record.get("python") or {}
    if python.get("version"):
        parts.append(f"Python {python['version']}")
    parts += [str(item) for item in (record.get("managers") or [])[:2]]
    return " · ".join(parts)


# --------------------------------------------------------------------------- #
# The project's store
# --------------------------------------------------------------------------- #

def store_dir(data_dir: Path | str) -> Path:
    return Path(data_dir).joinpath(*STORE_FOLDER)


def _store_file(data_dir: Path | str, project: str) -> Path:
    digest = hashlib.sha256(str(Path(project).resolve()).encode("utf-8")).hexdigest()[:16]
    return store_dir(data_dir) / f"{digest}.json"


def _read(path: Path) -> list[dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    records = data.get("records") if isinstance(data, dict) else None
    return [r for r in records or [] if isinstance(r, dict) and r.get("id")]


def save(data_dir: Path | str, record: dict) -> None:
    path = _store_file(data_dir, record["project"])
    with _store_lock:
        records = [record, *[r for r in _read(path) if r.get("id") != record["id"]]][:MAX_RECORDS]
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_text(json.dumps({"project": record["project"], "records": records}, ensure_ascii=False,
                                        indent=1), encoding="utf-8")
        temporary.replace(path)


def records_for(data_dir: Path | str, project: Path | str) -> list[dict]:
    """The project's records, newest first."""
    return _read(_store_file(data_dir, str(project)))


def find(data_dir: Path | str, record_id: str) -> dict | None:
    folder = store_dir(data_dir)
    if not record_id or not folder.is_dir():
        return None
    for path in sorted(folder.glob("*.json")):
        found = next((r for r in _read(path) if r.get("id") == record_id), None)
        if found is not None:
            return found
    return None


def latest_for(data_dir: Path | str, repo: Path | str) -> dict | None:
    """The newest record of the project at `repo` or of a project containing it (None when there is none)."""
    repo = Path(repo).resolve()
    for candidate in (repo, *repo.parents):
        records = records_for(data_dir, candidate)
        if records:
            return records[0]
    return None


def enabled(settings: Any) -> bool:
    return bool(getattr(getattr(settings, "agent", None), "verification_environment_record", True))


async def attach(card: dict, session: Any, context: Any, loop: Any) -> None:
    """The coordinator's step after the proof: card["proof"]["environment"], the run part, the project's store."""
    proof = card.get("proof")
    services = getattr(context, "services", None)
    settings = getattr(services, "settings", None)
    if not proof or settings is None or not enabled(settings):
        return
    root = getattr(context, "project_root", None) or getattr(context, "code_root", None)
    try:
        record = await asyncio.to_thread(build, card, session, context, root)
        if record is None:
            return
        proof["environment"] = record
        if getattr(context, "learn", True) is not False:          # a temporary chat keeps it in the proof only
            await asyncio.to_thread(save, settings.paths.data_dir, record)
    except Exception as exc:                          # the record is an extra: the card stays as it was
        logger.warning("Environment record not built: %s", exc, exc_info=True)
        return
    recorder = getattr(loop, "task_recorder", None)
    if recorder is not None:
        recorder.set_part("proof", proof)


__all__ = ["attach", "build", "content_snapshot", "find", "green", "latest_for", "local_sandbox", "records_for",
           "rerunnable_commands", "sandbox_facts", "save", "summary"]
