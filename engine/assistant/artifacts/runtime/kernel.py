"""
The `kernel` capability: a CodiCEBook (the notebook kind) runs its Python cells on this machine, in a Jupyter kernel
of the agent's environment under python_session's sandbox plan (engine/tools/code/notebook_kernel.py); its Julia and R
cells too, with interface.notebook_julia_r on (off by default), through the same host, helper and rules (IJulia,
IRkernel: engine/tools/code/notebook_languages.py builds their command from the settings).

OFF unless ALL hold, checked on every call:
  - interface.notebook_kernel is on (off by default: a feature that runs code; the owner turns it on after a live
    check), and the artifact is a CodiCEBook (only the notebook kind's own page code calls it);
  - the artifact declared `kernel` (the notebook kind always does) AND its owner switched it on for THIS notebook:
    the "Run cells" switch in its header (runtime/kernel_switch.py), off by default for every notebook; switching it
    on is his consent (the permission record in artifact_permissions, ask.Permissions), switching it off revokes it
    and shuts down the running kernel;
  - the viewer IS the owner: a viewer who is not never runs it, and his page never shows the control (state() tells
    it so, without the kernel's details);
  - the notebook's language (metadata.kernelspec / language_info, one per notebook) picks the kernel: Python, or
    Julia / R with interface.notebook_julia_r on and their kernel installed (what is missing is said by name, state()
    ["languages"], and the kernel is refused with it); a running kernel of another language is closed first.
Nothing runs on open, ever: a run starts only from the page's Run, the owner's click. A cell whose code the
destructive-action guard flags (deletes, overwrites, git, kill...) is not run until the owner confirms it in the
interface's own dialog (needs_confirmation; a page can never confirm it itself); Julia and R cells are read by
engine/security/guards/destructive_julia_r.py.

Output: streamed (the events of the kernel, a long poll), capped at the source (the helper: STREAM_CHARS per run, the
rest kept whole in the notebook's folder, codicebook_outputs/, and saved with output_text()); a single output above
interface.notebook_output_mb leaves the .ipynb: its large parts become assets of the artifact (large_outputs) and the
output keeps their addresses in metadata.codicebook.assets; a part the asset store refuses (HTML, SVG) becomes a file of
codicebook_outputs/, named there; a smaller one stays base64 in the file.

Where a cell's files go: data/codicebook/<artifact id>/, the kernel's working folder and the only one it can write
(a saved CSV, a trained model); kept by the backups, shown to the owner in the notebook's header. What the owner opens
for one notebook (the network, a folder read-only) is runtime/kernel_access.py; the results of runs that finished
with no page open are written into the notebook by runtime/kernel_results.py.

The run records (runtime/provenance.py, read by runtime/provenance_view.py): every run of a kernel started here is
recorded by the engine (code, files, outputs, environment, the runs it depended on), interface.notebook_run_records per
notebook; the page reads them for its stale marks, "where this came from" and "redo this", which only say what would
run: the owner's click runs it, through execute, as any run.

Packages (runtime/kernel_env.py, interface.notebook_environments): a notebook that declares its packages runs in its
own environment, built once after the owner's approval; CarlEgid's own environment is never installed into, and a
cell's `!pip install` is never run (switch on or off: execute refuses it, naming the packages to declare).

Completion (complete): the kernel's own (IPython's, jedi) for the owner's cell editor, only while a kernel of this
notebook runs (never starts one), never while a cell runs (the kernel would answer only after it), within
COMPLETE_TIMEOUT_S; the page keeps its word list meanwhile and drops an answer older than its cursor.

The browser kernel (state()["browser"], interface.notebook_browser_kernel): the same cells run in the viewer's browser
instead (runtime/browser_kernel.py); nothing of it runs here.

Widgets (state()["widgets"], interface.notebook_widgets): ipywidgets drawn by the page over the kernel's comms; the
page's messages to them are runtime/kernel_widgets.py.

The assistant (state()["assistant"], interface.notebook_assistant): the owner's editor may also ask the completion
model (the interface's bridge, POST /api/editor/complete); its suggestion is never the kernel's and the page shows it so.
Rate limits, in memory: EXEC_PER_MINUTE runs, OPEN_PER_MINUTE kernel starts and COMPLETE_PER_MINUTE completions
per notebook.
"""

from __future__ import annotations

import ast
import asyncio
import base64
import builtins
import contextlib
import hashlib
import json
import logging
import os
import re
from dataclasses import replace
from pathlib import Path
from typing import Any

from engine.assistant.artifacts.runtime import KERNEL
from engine.assistant.artifacts.runtime.access import Opened, RuntimeRefused, core, require
from engine.assistant.artifacts.runtime.ask import (PERMISSION_ALLOWED, PERMISSION_UNSET, AskLimiter,
                                                    Permissions)
from engine.assistant.artifacts.store import ArtifactError
from engine.core.i18n import mark, msg
from engine.core.service_views import ConversationStorage

logger = logging.getLogger(__name__)

FOLDER = "codicebook"
LANGUAGES = ("python", "julia", "r")
JULIA_R_OFF = mark("Running Julia and R CodiCEBook cells is off on this CarlEgid (Settings: interface.notebook_julia_r)")
EXEC_PER_MINUTE, EXEC_PER_HOUR = 240, 5000
OPEN_PER_MINUTE, OPEN_PER_HOUR = 6, 60
COMPLETE_PER_MINUTE, COMPLETE_PER_HOUR = 600, 20000
MAX_COMPLETE_CHARS = 200_000
MAX_CODE_CHARS = 1_000_000
MAX_GRAPH_CHARS = 4_000_000
MAX_WAIT_S = 20.0
MAX_OUTPUT_TEXT = 32 * 1024 * 1024
KEPT_INLINE = 64 * 1024                 # a part of a large output under this stays in the file
BINARY = ("image/png", "image/jpeg", "image/gif", "image/webp", "application/pdf")
EXTENSIONS = {"image/png": "png", "image/jpeg": "jpg", "image/gif": "gif", "image/webp": "webp",
              "application/pdf": "pdf", "image/svg+xml": "svg", "text/html": "html", "application/json": "json"}
EXEC_LIMITER = AskLimiter(EXEC_PER_MINUTE, EXEC_PER_HOUR)
OPEN_LIMITER = AskLimiter(OPEN_PER_MINUTE, OPEN_PER_HOUR)
COMPLETE_LIMITER = AskLimiter(COMPLETE_PER_MINUTE, COMPLETE_PER_HOUR)
MAGIC = re.compile(r"^\s*(?:[%!]|\?|[\w.]+\?\??\s*$)")
BUILTINS = frozenset(dir(builtins)) | {"display", "get_ipython", "In", "Out", "_", "__", "___"}


def _interface(services: ConversationStorage) -> Any:
    return getattr(services.settings, "interface", None)


def enabled(services: ConversationStorage) -> bool:
    return bool(getattr(_interface(services), "notebook_kernel", False))


def julia_r(services: ConversationStorage) -> bool:
    return bool(getattr(_interface(services), "notebook_julia_r", False))


def languages(services: ConversationStorage) -> dict[str, str]:
    """{python, julia, r: "" when its cells may run here, else why not (the switch, or what is missing, by name)}."""
    if not julia_r(services):
        return {"python": "", "julia": msg(JULIA_R_OFF), "r": msg(JULIA_R_OFF)}
    from engine.tools.code.notebook_languages import available
    return {"python": "", **available(_interface(services))}


def language_kernel(services: ConversationStorage, language: str) -> Any:
    """None for Python; the Julia or R kernel to start (notebook_languages.LanguageKernel), else RuntimeRefused."""
    if language not in LANGUAGES:
        raise RuntimeRefused(403, msg("CodiCEBook runs Python, Julia and R cells: {language} is not one of them",
                                      language=str(language)[:40]))
    if language == "python":
        return None
    if not julia_r(services):
        raise RuntimeRefused(403, msg(JULIA_R_OFF))
    from engine.tools.code.notebook_languages import KernelMissing, kernel_for
    try:
        return kernel_for(language, _interface(services))
    except KernelMissing as missing:
        raise RuntimeRefused(503, missing.message) from missing


def language_of(kernel: Any) -> str:
    found = getattr(kernel, "language_kernel", None)
    return found.language if found is not None else "python"


def assistant(services: ConversationStorage, opened: Opened) -> bool:
    """The model in the owner's cell editor and the cells' code actions (interface.notebook_assistant, off by default):
    independent of the kernel switch, for the owner of a CodiCEBook only."""
    return (bool(getattr(_interface(services), "notebook_assistant", False)) and opened.viewer.is_owner
            and str(opened.artifact.get("kind") or "") == "notebook" and KERNEL in opened.declared)


def check(services: ConversationStorage, opened: Opened) -> None:
    """RuntimeRefused unless the notebook may run at all for this viewer (the switch, the kind, the owner)."""
    require(opened, KERNEL)
    if str(opened.artifact.get("kind") or "") != "notebook":
        raise RuntimeRefused(403, msg("Only a CodiCEBook runs cells on this machine"))
    if not enabled(services):
        raise RuntimeRefused(403, msg("Running CodiCEBook cells is off on this CarlEgid (Settings: interface.notebook_kernel)"))
    if not opened.viewer.is_owner:
        raise RuntimeRefused(403, msg("Only the owner runs this CodiCEBook, on the owner's own machine"))


def check_allowed(services: ConversationStorage, opened: Opened) -> None:
    """check(), and the notebook's own switch on (runtime/kernel_switch.py): off, nothing runs and nothing loads."""
    check(services, opened)
    from engine.assistant.artifacts.runtime.kernel_switch import SWITCHED_OFF, is_on
    if not is_on(services, opened.artifact_id):
        raise RuntimeRefused(403, msg(SWITCHED_OFF))


def folder_of(services: ConversationStorage, artifact_id: str) -> Path:
    return Path(services.settings.paths.data_dir) / FOLDER / artifact_id


def _limits(services: ConversationStorage) -> Any:
    from engine.tools.code.notebook_kernel import KernelLimits
    return KernelLimits.from_settings(_interface(services))


def _loaded():
    """The kernel host's module, None while no notebook ever ran (nothing kernel-related imported until then)."""
    import sys
    return sys.modules.get("engine.tools.code.notebook_kernel")


def state(services: ConversationStorage, opened: Opened) -> dict[str, Any]:
    """What the page shows: whether it may run, why not, and the kernel when one runs. A viewer who is not the owner
    learns only that he cannot run it, and why."""
    from engine.assistant.artifacts.runtime.browser_kernel import describe as browser
    from engine.assistant.artifacts.runtime.kernel_widgets import describe as widgets
    from engine.assistant.artifacts.runtime.kernel_switch import describe as switch
    found = {"enabled": enabled(services), "is_owner": opened.viewer.is_owner, "can_run": False, "reason": "",
             "permission": PERMISSION_UNSET, "kernel": None, "holder": None, "assistant": assistant(services, opened),
             "browser": browser(services, opened),            # the second kernel, in the viewer's browser
             **switch(services, opened),                      # the notebook's Run cells switch (kernel_switch.py)
             **widgets(services, opened.viewer.is_owner)}     # the widgets drawn (runtime/kernel_widgets.py)
    try:
        check(services, opened)
    except RuntimeRefused as refusal:
        return {**found, "reason": refusal.message}
    found["permission"] = Permissions(services.database).state(opened.artifact_id, KERNEL)
    found["can_run"] = found["switch"]["on"]
    module = _loaded()
    kernel = module.host().get(opened.artifact_id) if module else None
    if kernel is not None:
        found["kernel"] = kernel.describe()
    if found["can_run"]:                      # switched off: nothing of the kernel host is imported to answer
        holders = module.host().holders(opened.artifact_id) if module else []
        limits = _limits(services)
        if len(holders) >= limits.budget:
            found["holder"] = {"key": holders[0].key, "title": holders[0].title, "busy": holders[0].busy}
        found["limits"] = {"memory_mb": limits.memory_mb, "cell_s": limits.cell_s, "idle_s": limits.idle_s,
                           "budget": limits.budget, "output_bytes": limits.output_bytes}
    found["folder"] = str(folder_of(services, opened.artifact_id))
    found["languages"] = languages(services)
    from engine.assistant.artifacts.runtime.kernel_access import describe
    from engine.assistant.artifacts.runtime.kernel_env import enabled as environments
    found.update(describe(services, opened.artifact_id))
    found["environments"] = environments(services)
    return found


def running(artifact_id: str) -> Any:
    """The notebook's kernel while it is alive, else None (nothing imported while no notebook ever ran)."""
    module = _loaded()
    kernel = module.host().get(artifact_id) if module else None
    return kernel if kernel is not None and kernel.alive else None


async def shut_down(artifact_id: str, reason: str) -> bool:
    module = _loaded()
    return bool(module) and await module.host().close(artifact_id, reason)


def keep_in_folder(folder: Path, payload: bytes, extension: str) -> str:
    """One part of an output as a file beside the cut outputs' texts, named by its content (the same result again is
    the same file); its path in the notebook's folder. The cells write in that folder too: a link they left in the
    place of the folder or of the file is never followed (OSError)."""
    from engine.sandbox.helpers.notebook_kernel import OUTPUT_FOLDER
    name = f"output-{hashlib.sha256(payload).hexdigest()[:16]}.{extension}"
    target = folder / OUTPUT_FOLDER
    target.mkdir(parents=True, exist_ok=True)
    if target.is_symlink():
        raise OSError(f"{OUTPUT_FOLDER} is a link")
    held = None
    if os.open in os.supports_dir_fd and os.unlink in os.supports_dir_fd:      # not on Windows: by its path
        held = os.open(target, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        where = name if held is not None else str(target / name)
        with contextlib.suppress(FileNotFoundError):
            os.unlink(where, dir_fd=held)
        descriptor = os.open(where, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600, dir_fd=held)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(payload)
    finally:
        if held is not None:
            os.close(held)
    return f"{OUTPUT_FOLDER}/{name}"


def large_outputs(services: ConversationStorage, opened: Opened, limit: int):
    """The hook that moves the large parts of an output above `limit` bytes into the artifact's assets; a part the
    store refuses (HTML, SVG, a full store) into the notebook's folder."""
    async def hook(output: dict) -> dict:
        data = output.get("data") or {}
        sizes = {mime: len(value if isinstance(value, str) else json.dumps(value)) for mime, value in data.items()}
        if sum(sizes.values()) <= limit:
            return output
        backend, kept, moved = core(services), {}, {}
        for mime, value in data.items():
            if mime == "text/plain" or sizes[mime] < KEPT_INLINE:
                kept[mime] = value
                continue
            text = "".join(value) if isinstance(value, list) else value if isinstance(value, str) else json.dumps(value)
            extension = EXTENSIONS.get(mime, "txt")
            try:
                payload = base64.b64decode(text) if mime in BINARY else text.encode("utf-8", "replace")
                try:
                    name = f"output-{len(moved) + 1}.{extension}"
                    asset = await asyncio.to_thread(backend.add_asset, opened.artifact, name, payload, mime,
                                                    opened.viewer.user_id)
                    moved[mime] = {"id": asset["id"], "url": asset["url"], "bytes": len(payload)}
                except ArtifactError:                 # not a file for the asset store, or the store is full
                    folder = folder_of(services, opened.artifact_id)
                    file = await asyncio.to_thread(keep_in_folder, folder, payload, extension)
                    moved[mime] = {"file": file, "bytes": len(payload)}
            except Exception as exc:                  # a bad payload, a full disk: said, never silent
                logger.warning("CodiCEBook output not kept: %s", exc)
                moved[mime] = {"bytes": sizes[mime], "error": str(getattr(exc, "message", exc))[:200]}
        metadata = {**(output.get("metadata") or {}), "codicebook": {"assets": moved}}
        return {**output, "data": kept, "metadata": metadata}
    return hook


async def open_kernel(services: ConversationStorage, opened: Opened, code: str = "",
                      language: str = "python") -> dict[str, Any]:
    """The notebook's kernel, started now if none runs (`code`: the notebook's code, only to know if it wants the GPU,
    as python_session decides it)."""
    check_allowed(services, opened)
    chosen = await asyncio.to_thread(language_kernel, services, language)     # None: Python
    from engine.tools.code import notebook_kernel as nk
    found = nk.host().get(opened.artifact_id)
    if found is not None and found.alive and language_of(found) == language:
        return found.describe()
    if found is not None and found.alive:                    # the notebook's language changed (it had no code)
        await nk.host().close(opened.artifact_id, msg("The notebook's language changed: its kernel was closed"))
    if not OPEN_LIMITER.take(opened.artifact_id, opened.viewer.key):
        raise RuntimeRefused(429, msg("Too many kernel starts for this CodiCEBook: try again in a minute"))
    from engine.assistant.artifacts.runtime.kernel_access import access_for
    from engine.assistant.artifacts.runtime.kernel_results import results_writer
    from engine.tools.code.notebook_sandbox import sandbox_plan
    limits, folder = _limits(services), folder_of(services, opened.artifact_id)
    access = access_for(services, opened.artifact_id)
    python = Path(str(services.settings.agent.python_executable)).expanduser()
    from engine.assistant.artifacts.runtime.kernel_env import enabled as packages_on, kernel_environment
    environment = (await asyncio.to_thread(kernel_environment, services, opened.artifact_id)
                   if packages_on(services) and chosen is None else None)   # None: the agent's, read-only
    if environment is not None:
        access, python = replace(access, environment=environment.cache), environment.python
    try:
        kernel = await nk.host().open(
            opened.artifact_id, owner=opened.viewer.user_id, title=str(opened.artifact.get("title") or ""),
            python=python, folder=folder, limits=limits, spec=chosen.spec() if chosen is not None else None,
            plan_factory=lambda: sandbox_plan(services, folder, limits, opened.viewer.user_id, code[:MAX_CODE_CHARS],
                                              access, chosen),
            on_output=large_outputs(services, opened, limits.output_bytes), access=access,
            on_unseen=results_writer(services, opened.artifact_id, opened.viewer.user_id))
    except nk.KernelRefused as refused:
        raise RuntimeRefused(refused.status, refused.message) from refused
    if not hasattr(kernel, "language_kernel"):              # Julia, R: their versions (provenance), their guard
        kernel.language_kernel = chosen
    if not hasattr(kernel, "notebook_environment"):         # the environment it started in (runtime/kernel_env.py)
        kernel.notebook_environment = environment.record() if environment is not None else None
    if getattr(kernel, "recorder", None) is None:          # its runs recorded (runtime/provenance.py)
        from engine.assistant.artifacts.runtime.provenance import attach
        attach(services, opened.artifact_id, kernel)
    return kernel.describe()


def _kernel(opened: Opened) -> Any:
    module = _loaded()
    kernel = module.host().get(opened.artifact_id) if module else None
    if kernel is None or not kernel.alive:
        raise RuntimeRefused(409, msg("The kernel is not running: run the cell again to start it"))
    return kernel


async def _assess(services: ConversationStorage, folder: Path, code: str, language: str = "python") -> dict | None:
    """The destructive-action guard on the cell (as python_session and edit_notebook): None, or what to confirm."""
    from engine.security.guards.destructive_guard import Assessment, Finding, GuardEnv, T_GENERIC, assess_candidates
    from engine.security.guards.destructive_julia_r import language_candidates
    from engine.security.guards.destructive_notebook import notebook_candidates
    from engine.security.guards.user_files import guard_enabled

    env = GuardEnv(cwd=folder, workspace=folder, services=services, deletion_guard=guard_enabled(services))
    found = (lambda: notebook_candidates([code])) if language == "python" else \
        (lambda: language_candidates(language, [code]))
    try:
        assessment = await asyncio.to_thread(lambda: assess_candidates(found(), env))
    except Exception as exc:                          # fail closed: an analysis error is not "nothing destructive"
        logger.warning("Destructive guard failed on a CodiCEBook cell: %s", exc)
        assessment = Assessment([Finding("unknown", code[:120], msg(T_GENERIC, command=code[:120]))])
    return assessment.preview() if assessment.requires_confirmation else None


async def execute(services: ConversationStorage, opened: Opened, cell_id: str, code: Any,
                  confirmed: bool = False) -> dict[str, Any]:
    check_allowed(services, opened)
    if not isinstance(code, str) or len(code) > MAX_CODE_CHARS:
        raise RuntimeRefused(413, msg("The cell is longer than {limit} characters", limit=MAX_CODE_CHARS))
    from engine.assistant.artifacts.runtime.kernel_env import refuse_install
    refuse_install(services, code)                          # never a silent !pip install: declare it instead
    kernel = _kernel(opened)
    if not confirmed and (found := await _assess(services, kernel.folder, code, language_of(kernel))) is not None:
        return {"needs_confirmation": True, "confirm": found, "cell": str(cell_id)[:80]}
    if not EXEC_LIMITER.take(opened.artifact_id, opened.viewer.key):
        raise RuntimeRefused(429, msg("Too many runs from this CodiCEBook: try again in a minute"))
    from engine.assistant.artifacts.runtime.provenance import expect
    from engine.tools.code.notebook_kernel import KernelRefused
    expect(kernel, code)                                    # its hashes and names, for its run's record
    try:
        run = await kernel.execute(str(cell_id), code)
    except KernelRefused as refused:
        raise RuntimeRefused(refused.status, refused.message) from refused
    return {"run": run.run_id, "cell": run.cell_id, "code_hash": run.code_hash, "session": kernel.info.get("session", "")}


async def complete(services: ConversationStorage, opened: Opened, code: Any, pos: Any) -> dict[str, Any]:
    """The running kernel's completion at `pos` (code points) for the owner's editor; {running: false} with no kernel
    (none is started for it)."""
    check_allowed(services, opened)
    text = code if isinstance(code, str) else ""
    at = max(0, min(int(pos) if isinstance(pos, int) else 0, len(text)))
    kernel = running(opened.artifact_id)
    if kernel is None or len(text) > MAX_COMPLETE_CHARS:
        return {"matches": [], "start": at, "end": at, "types": [], "running": kernel is not None, "busy": False}
    if not COMPLETE_LIMITER.take(opened.artifact_id, opened.viewer.key):
        raise RuntimeRefused(429, msg("Too many completions from this CodiCEBook: try again in a minute"))
    return await kernel.complete(text, at)


async def interrupt(services: ConversationStorage, opened: Opened) -> dict[str, Any]:
    check(services, opened)
    kernel = _kernel(opened)
    await kernel.interrupt()
    return kernel.describe()


async def close(services: ConversationStorage, opened: Opened, holder: str = "") -> dict[str, Any]:
    """The notebook's kernel closed (Shut down / Restart), or the one that holds the budget (`holder`: the owner's,
    from the notebook it refused)."""
    check(services, opened)
    module = _loaded()
    if module is None:
        return {"closed": False}
    key = str(holder or opened.artifact_id)
    other = module.host().get(key)
    if other is None or (other.owner != opened.viewer.user_id and key != opened.artifact_id):
        return {"closed": False}
    return {"closed": await module.host().close(key, msg("Shut down by the owner"))}


async def events(services: ConversationStorage, opened: Opened, after: int, wait: float) -> dict[str, Any]:
    check(services, opened)
    module = _loaded()
    kernel = module.host().get(opened.artifact_id) if module else None
    if kernel is None:
        return {"resync": False, "events": [], "seq": 0, "closed": True}
    answer = await kernel.wait(int(after), max(0.0, min(float(wait), MAX_WAIT_S)))
    return {**answer, "closed": not kernel.alive, "reason": kernel.closed}


def acknowledge(services: ConversationStorage, opened: Opened, runs: list[str]) -> dict[str, Any]:
    check(services, opened)
    module = _loaded()
    kernel = module.host().get(opened.artifact_id) if module else None
    return {"acknowledged": kernel.acknowledge([str(run) for run in runs][:1000]) if kernel else 0}


def output_text(services: ConversationStorage, opened: Opened, file: str) -> dict[str, Any]:
    """The whole text of a cut output (a file of the notebook's folder named by the kernel)."""
    check(services, opened)
    from engine.sandbox.helpers.notebook_kernel import OUTPUT_FOLDER
    folder = folder_of(services, opened.artifact_id)
    path = (folder / str(file)).resolve()
    if path.parent != (folder / OUTPUT_FOLDER).resolve() or not path.is_file():
        raise RuntimeRefused(404, msg("That output is no longer kept"))
    size = path.stat().st_size
    if size > MAX_OUTPUT_TEXT:
        raise RuntimeRefused(413, msg("The output is larger than {limit} MB: open it in the notebook's folder",
                                      limit=MAX_OUTPUT_TEXT // 1048576))
    return {"name": path.name, "text": path.read_text(encoding="utf-8", errors="replace"), "size": size}


# ----- the dependency graph (reactive awareness: the page marks, nothing re-runs) ------------------------------------

SCOPES = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp, ast.Lambda)


def _walk(node: ast.AST):
    """ast.walk without entering a comprehension or a lambda (their names are their own)."""
    yield node
    for child in ast.iter_child_nodes(node):
        if not isinstance(child, SCOPES):
            yield from _walk(child)


def _local(node: ast.AST) -> set[str]:
    """The names a comprehension, a lambda or a function's parameters bind for themselves."""
    names = {arg.arg for arg in ast.walk(node) if isinstance(arg, ast.arg)}
    for scope in ast.walk(node):
        if isinstance(scope, SCOPES):
            names |= {child.id for child in ast.walk(scope) if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Store)}
    return names


def _stores(node: ast.AST) -> set[str]:
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return {node.name}
    if isinstance(node, (ast.Import, ast.ImportFrom)):
        return {(alias.asname or alias.name).split(".")[0] for alias in node.names if alias.name != "*"}
    names: set[str] = set()
    for child in _walk(node):
        if isinstance(child, ast.Name) and isinstance(child.ctx, (ast.Store, ast.Del)):
            names.add(child.id)
        elif isinstance(child, (ast.Global, ast.Nonlocal)):
            names.update(child.names)
    return names


def _loads(node: ast.AST) -> set[str]:
    found = {child.id for child in ast.walk(node) if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Load)}
    return found - _local(node)


def cell_names(code: str) -> dict[str, Any]:
    """{defines, uses, parsed}: the top-level names a Python cell binds, and the ones it reads before binding them
    (IPython's magics and shell lines left out; a %% cell magic is opaque)."""
    if code.lstrip().startswith("%%"):
        return {"defines": [], "uses": [], "parsed": False}
    text = "\n".join("" if MAGIC.match(line) else line for line in code.split("\n"))
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return {"defines": [], "uses": [], "parsed": False}
    defined: set[str] = set()
    used: set[str] = set()
    for statement in tree.body:
        if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            inner = set().union(*(_stores(child) for child in statement.body)) if statement.body else set()
            used |= {name for name in _loads(statement) - inner if name not in defined}
        else:
            used |= {name for name in _loads(statement) if name not in defined}
        defined |= _stores(statement)
    return {"defines": sorted(defined), "uses": sorted(used - BUILTINS), "parsed": True}


def graph(services: ConversationStorage, opened: Opened, cells: list[dict]) -> dict[str, Any]:
    from engine.assistant.artifacts.runtime.browser_kernel import check_graph
    check_graph(services, opened)                           # the machine kernel's check, or the browser kernel on
    if sum(len(str(cell.get("code") or "")) for cell in cells) > MAX_GRAPH_CHARS:
        raise RuntimeRefused(413, msg("The notebook is too large to follow its dependencies"))
    return {"cells": {str(cell.get("id"))[:80]: cell_names(str(cell.get("code") or "")) for cell in cells[:5000]}}


__all__ = ["KERNEL", "PERMISSION_ALLOWED", "check", "check_allowed", "complete", "events", "execute",
           "graph", "interrupt", "open_kernel", "output_text", "running", "shut_down", "state"]
