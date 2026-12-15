"""
A CodiCEBook's own environment (packages, "the gap that becomes an advantage"): interface.notebook_environments, off
by default, with interface.notebook_kernel only. The machine kernel (runtime/kernel.py) runs in it.

  declared     the notebook names what it needs in its own file: metadata.codicebook_environment.requirements, Python
               requirement lines ("numpy>=1.26", "pandas[parquet]==2.2.3"): a name, extras, versions; never a URL, a
               path or a pip option (refused, and said). It travels with the notebook, so somebody else's notebook says
               what it needs. Julia (Project.toml / Manifest.toml) and R (renv.lock / DESCRIPTION) manifests are
               watched by engine/sandbox/core/dependency_watch.py, so their setup keys follow them too.
  environment  one of engine/sandbox/environments/ (base "host": bubblewrap and a cache folder). Its "project" is
               data/codicebook/<id>.environment/, holding the declared list as requirements.txt (written by the
               engine), so the setup key hashes the list (setup.setup_key): a changed list is a new key, built once and
               cached (~/.cache/carlegid/environments/<project>-codicebook-<key>/; the older keys' folders are removed
               after a build). The setup makes a venv over the agent's interpreter (--system-site-packages: what
               CarlEgid's environment has is used read-only, not downloaded again) and installs the list into THAT
               venv only, in the task sandbox: the cache folder its only writable place, the agent's environment
               read-only, the network the `registries` policy (engine/sandbox/network/proxy.py: package registries
               only, GET only) for the setup's process only. The kernel then runs offline again (its own plan: the
               network only if the owner opened it to this notebook).
  approval     a build needs the owner's ONE approval of that exact list (the interface's dialog: a page never
               approves), recorded in <id>.environment/approvals.json: who, when, what (the list, its key, what was
               missing). An approved key asks nothing more when it is built again.
  the kernel   declared and built: it starts with the venv's interpreter (the cache read-only, VIRTUAL_ENV set);
               declared and not built: it does not start, and says what is missing; nothing declared (or the switch
               off): the agent's environment, read-only, as before. A build shuts down a kernel running in another
               environment: the next run starts in the new one.
  run records  the environment's key, its list and its venv's packages go into the run record (runtime/provenance.py
               environment_of), so "Redo this" names an environment difference.

HARD RULE: CarlEgid's own environment (the agent's interpreter, the engine's) is NEVER installed into. Enforced here
(refuse_agent_environment: the venv an install writes must lie outside every protected prefix; pip runs from the
venv's interpreter with --require-virtualenv, PIP_USER=0 and PYTHONNOUSERSITE=1) and by the sandbox (the agent's
environment bound read-only in the setup and in the kernel). A cell's `!pip install` / `%pip install` (conda, mamba,
uv, subprocess) is never run, the switch on or off: it is a request to declare (install_requests), refused with the
packages it named.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shlex
import shutil
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from engine.assistant.artifacts.runtime.access import Opened, RuntimeRefused
from engine.core.i18n import msg
from engine.core.service_views import ConversationStorage

logger = logging.getLogger(__name__)

METADATA = "codicebook_environment"     # the notebook's own metadata key: {"requirements": [...]}
SUFFIX = ".environment"                 # data/codicebook/<id>.environment/: the declared list and the approvals
MANIFEST, APPROVALS = "requirements.txt", "approvals.json"
NAME = "codicebook"                     # the environment's name (its project folder tells the notebooks apart)
MAX_REQUIREMENTS, MAX_LINE, MAX_APPROVALS, MAX_NAMED = 100, 200, 50, 12
LOG_CHARS = 6000
VENV = "venv"
# pip, whatever the person's own configuration says: the venv only, no user site, no question
PIP_SETTINGS = (("PIP_DISABLE_PIP_VERSION_CHECK", "1"), ("PIP_NO_INPUT", "1"), ("PIP_REQUIRE_VIRTUALENV", "1"),
                ("PIP_USER", "0"), ("PYTHONNOUSERSITE", "1"))
SETUP = ("set -e\n"
         "{python} -m venv --without-pip --system-site-packages \"$CARLEGID_ENV_CACHE/venv\"\n"
         "\"$CARLEGID_ENV_CACHE/venv/bin/python\" -m pip install --require-virtualenv --prefer-binary --no-cache-dir "
         "-r " + MANIFEST + "\n")
_OP = r"(?:===|==|!=|<=|>=|~=|<|>)\s*[A-Za-z0-9.*+!_-]+"
REQUIREMENT = re.compile(r"^([A-Za-z0-9](?:[A-Za-z0-9._-]{0,98}[A-Za-z0-9])?)\s*"
                         r"(\[\s*[A-Za-z0-9._-]+(?:\s*,\s*[A-Za-z0-9._-]+)*\s*\])?\s*"
                         rf"({_OP}(?:\s*,\s*{_OP})*)?$")
SEPARATOR = re.compile(r"[-_.]+")
# a cell's install line: !pip install, %pip install, !python -m pip install, conda / mamba / uv, also uninstall
INSTALL = re.compile(r"^\s*[!%]{1,2}\s*(?:(?:python3?(?:\.\d+)?|py)\s+-m\s+)?"
                     r"(?:pip3?(?:\.\d+)?|uv\s+pip|uv|conda|mamba|micromamba)\s+(?:install|uninstall|remove|add)\b(.*)$",
                     re.IGNORECASE)
# ... and from Python: subprocess.run([sys.executable, "-m", "pip", "install", ...]), os.system("pip install ..."),
# get_ipython().run_line_magic("pip", "install ...") (a string that only mentions pip install is left alone)
PY_INSTALL = re.compile(r"""["'](?:-m["']\s*,\s*["'])?pip3?["']\s*,\s*["'](?:install|uninstall)\b|"""
                        r"""(?:system|popen|getoutput|getstatusoutput|run|call|check_call|check_output|Popen)\s*\(\s*"""
                        r"""[fr]?["'][^"'\n]*\bpip3?\s+(?:install|uninstall)\b""")
SHELL_CELL = re.compile(r"^\s*%%(?:bash|sh|system|script\b)")
VALUED = {"-r", "--requirement", "-c", "--constraint", "-e", "--editable", "-i", "--index-url", "--extra-index-url",
          "-f", "--find-links", "-t", "--target", "--prefix", "--root", "-n", "--name", "-p"}
RUNNER = None                           # the setup's CommandRunner (tests: a fake one); None = the real processes
_BUILDS: dict[str, asyncio.Task] = {}
_LAST: dict[str, dict[str, Any]] = {}   # artifact id -> the outcome of its last build {key, ok, detail, seconds}


def enabled(services: ConversationStorage) -> bool:
    return bool(getattr(getattr(services.settings, "interface", None), "notebook_environments", False))


def canonical(name: str) -> str:
    return SEPARATOR.sub("-", name).lower()


# --------------------------------------------------------------------------- #
# What the notebook declares, and what a cell asks
# --------------------------------------------------------------------------- #

def parse_requirements(raw: Any) -> tuple[list[str], list[str]]:
    """(the valid requirement lines, normalised, one per package, sorted; the lines refused as they were)."""
    if raw is None:
        return [], []
    if not isinstance(raw, list):
        return [], [str(raw)[:MAX_LINE]]
    found: dict[str, str] = {}
    refused: list[str] = []
    for item in raw[:MAX_REQUIREMENTS * 2]:
        line = item.strip() if isinstance(item, str) else ""
        match = REQUIREMENT.match(line) if len(line) <= MAX_LINE else None
        name = canonical(match.group(1)) if match else ""
        if not name or (name not in found and len(found) >= MAX_REQUIREMENTS):
            refused.append(str(item)[:MAX_LINE])
            continue
        extras = re.sub(r"\s+", "", match.group(2) or "").lower()
        found[name] = name + extras + re.sub(r"\s+", "", match.group(3) or "")
    return sorted(found.values()), refused


def declared_of(text: str) -> tuple[list[str], list[str]]:
    """What a notebook's text declares: (requirement lines, lines refused)."""
    from engine.formats import ipynb
    if not text:
        return [], []
    try:
        metadata = ipynb.parse(text).data.get("metadata") or {}
    except Exception:
        return [], []
    block = metadata.get(METADATA) if isinstance(metadata, dict) else None
    if block is None:
        return [], []
    return parse_requirements(block.get("requirements") if isinstance(block, dict) else block)


def install_requests(code: str) -> list[str] | None:
    """The packages a cell's install lines name ([] when it names none it can tell), None when it installs nothing."""
    lowered = code.lower()
    if "install" not in lowered and "remove" not in lowered and "add" not in lowered:
        return None                     # every verb below has one of these words: most cells stop here
    lines = code.split("\n")
    shell = bool(lines) and bool(SHELL_CELL.match(lines[0]))
    named: list[str] = []
    hit = False
    for line in lines[1:] if shell else lines:
        found = INSTALL.match("!" + line if shell else line)
        if found is None:
            hit = hit or bool(PY_INSTALL.search(line))
            continue
        hit = True
        rest = re.split(r"&&|\|\||;|\||#", found.group(1))[0]
        try:
            tokens = shlex.split(rest)
        except ValueError:
            tokens = rest.split()
        skip = False
        for token in tokens:
            if skip:
                skip = False
            elif token.startswith("-"):
                skip = token in VALUED
            elif token not in named and len(named) < MAX_NAMED:
                named.append(token[:MAX_LINE])
    return named if hit else None


def refuse_install(services: ConversationStorage, code: str) -> None:
    """A cell that installs packages is never run (the switch on or off): RuntimeRefused(409) naming them."""
    named = install_requests(code)
    if named is None:
        return
    names = ", ".join(named) or "?"
    if enabled(services):
        raise RuntimeRefused(409, msg("This cell installs packages ({names}): CarlEgid never installs from a cell. "
                                      "Declare them in Packages, in the header: this CodiCEBook's own environment is "
                                      "built once, after your approval", names=names))
    raise RuntimeRefused(409, msg("This cell installs packages ({names}): CarlEgid never installs from a cell and its "
                                  "own environment is never changed. Per-notebook environments are off (Settings: "
                                  "interface.notebook_environments)", names=names))


# --------------------------------------------------------------------------- #
# The hard rule: CarlEgid's own environment is never installed into
# --------------------------------------------------------------------------- #

def protected_prefixes(agent_python: Path) -> list[Path]:
    """The environments nothing may install into: the agent's interpreter's and the engine's own."""
    from engine.tools.code.python_session import python_prefix
    found: list[Path] = []
    for prefix in (python_prefix(agent_python), Path(os.path.realpath(sys.prefix)),
                   Path(os.path.realpath(sys.base_prefix))):
        if prefix not in found:
            found.append(prefix)
    return found


def refuse_agent_environment(target: Path, agent_python: Path) -> None:
    """RuntimeRefused(409) when `target` (where an install would write) is, holds or lies in a protected prefix."""
    real = Path(os.path.realpath(target))
    for prefix in protected_prefixes(agent_python):
        if real == prefix or real.is_relative_to(prefix) or prefix.is_relative_to(real):
            raise RuntimeRefused(409, msg("Refused: CarlEgid's own environment ({path}) is never installed into",
                                          path=str(prefix)))


# --------------------------------------------------------------------------- #
# The environment of a notebook
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class NotebookEnvironment:
    key: str
    requirements: tuple[str, ...]
    cache: Path

    @property
    def python(self) -> Path:
        return self.cache / VENV / "bin" / "python"

    def record(self) -> dict[str, Any]:
        """What a kernel started in it carries (runtime/provenance.py environment_of)."""
        return {"key": self.key, "requirements": list(self.requirements), "venv": str(self.cache / VENV)}


def agent_python(services: ConversationStorage) -> Path:
    return Path(os.path.expanduser(str(services.settings.agent.python_executable)))


def folder_of(services: ConversationStorage, artifact_id: str) -> Path:
    from engine.assistant.artifacts.runtime.kernel import FOLDER
    return Path(services.settings.paths.data_dir) / FOLDER / f"{artifact_id}{SUFFIX}"


def _log_dir(services: ConversationStorage) -> Path:
    return Path(services.settings.paths.data_dir) / "environments" / "logs"


def spec_for(python: Path) -> Any:
    from engine.sandbox.environments.spec import HOST, NETWORK_REGISTRIES, EnvironmentSpec
    return EnvironmentSpec(NAME, HOST, SETUP.format(python=shlex.quote(str(python))), env=PIP_SETTINGS,
                           network=NETWORK_REGISTRIES)


def _write_manifest(folder: Path, requirements: list[str]) -> None:
    from engine.core.atomic_write import atomic_write
    text = "".join(line + "\n" for line in requirements)
    path = folder / MANIFEST
    try:
        if path.read_text(encoding="utf-8") == text:
            return
    except OSError:
        pass
    folder.mkdir(parents=True, exist_ok=True)
    atomic_write(path, text)


def resolve(services: ConversationStorage, artifact_id: str) -> dict[str, Any]:
    """{requirements, refused, key, cache, built} of the SAVED notebook (key "" and cache None: nothing declared)."""
    from engine.assistant.artifacts.runtime.provenance_view import _notebook
    from engine.sandbox.environments import setup
    requirements, refused = declared_of(_notebook(services, artifact_id))
    found: dict[str, Any] = {"requirements": requirements, "refused": refused, "key": "", "cache": None, "built": False}
    if not requirements:
        return found
    folder, python = folder_of(services, artifact_id), agent_python(services)
    _write_manifest(folder, requirements)
    spec = spec_for(python)
    key = setup.setup_key(spec, folder)
    cache = setup.cache_folder(spec, folder, key)
    built = (cache / setup.READY_MARKER).is_file() and (cache / VENV / "pyvenv.cfg").is_file()
    return {**found, "key": key, "cache": cache, "built": built, "spec": spec, "folder": folder}


def kernel_environment(services: ConversationStorage, artifact_id: str) -> NotebookEnvironment | None:
    """The environment a kernel of this notebook starts in: None = the agent's (the switch off, nothing declared);
    RuntimeRefused(409) when the notebook declares packages its environment does not have yet."""
    if not enabled(services):
        return None
    found = resolve(services, artifact_id)
    if not found["requirements"]:
        return None
    if not found["built"]:
        raise RuntimeRefused(409, msg("This CodiCEBook declares packages its own environment does not have yet "
                                      "({names}): build it first, from Packages in the header",
                                      names=", ".join(found["requirements"][:MAX_NAMED])))
    refuse_agent_environment(found["cache"] / VENV, agent_python(services))
    return NotebookEnvironment(found["key"], tuple(found["requirements"]), found["cache"])


def present(services: ConversationStorage, artifact_id: str) -> dict[str, Any]:
    """The environment a kernel of this notebook would have now (for "Redo this": runtime/provenance_view.py)."""
    from engine.assistant.artifacts.runtime import provenance as records
    try:
        found = kernel_environment(services, artifact_id)
    except RuntimeRefused:
        found = None                                # declared and not built: only the agent's is there
    return records.environment_of(agent_python(services), found.record() if found is not None else None)


# --------------------------------------------------------------------------- #
# The approvals: who, when, what
# --------------------------------------------------------------------------- #

def approvals(folder: Path) -> list[dict[str, Any]]:
    try:
        found = json.loads((folder / APPROVALS).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    kept = found.get("approvals") if isinstance(found, dict) else None
    return [item for item in kept if isinstance(item, dict)] if isinstance(kept, list) else []


def approval_of(folder: Path, key: str) -> dict[str, Any] | None:
    return next((item for item in reversed(approvals(folder)) if item.get("key") == key), None)


def _approve(folder: Path, entry: dict[str, Any]) -> None:
    from engine.core.atomic_write import atomic_write
    kept = [*approvals(folder), entry][-MAX_APPROVALS:]
    folder.mkdir(parents=True, exist_ok=True)
    atomic_write(folder / APPROVALS, json.dumps({"approvals": kept}, ensure_ascii=False, indent=1))


def _split(requirements: list[str], python: Path) -> tuple[list[str], list[str]]:
    """(missing from CarlEgid's environment, already in it) by name and version (unknown versions count missing)."""
    from engine.assistant.artifacts.runtime import provenance as records
    installed = records.environment(python).get("packages") or {}
    missing, there = [], []
    for line in requirements:
        match = REQUIREMENT.match(line)
        version = installed.get(canonical(match.group(1))) if match else None
        wanted = (match.group(3) or "") if match else ""
        ok = version is not None
        if ok and wanted:
            try:
                from packaging.specifiers import SpecifierSet
                ok = SpecifierSet(wanted).contains(version, prereleases=True)
            except Exception:
                ok = False
        (there if ok else missing).append(line)
    return missing, there


# --------------------------------------------------------------------------- #
# The routes' work: the state, the build
# --------------------------------------------------------------------------- #

def _state(services: ConversationStorage, artifact_id: str) -> dict[str, Any]:
    from engine.assistant.artifacts.runtime.kernel import running
    from engine.sandbox.environments import setup
    if not enabled(services):
        return {"enabled": False, "reason": msg("Per-notebook environments are off on this CarlEgid (Settings: "
                                                 "interface.notebook_environments)")}
    found = resolve(services, artifact_id)
    task = _BUILDS.get(artifact_id)
    building = task is not None and not task.done()
    last = _LAST.get(artifact_id) or {}
    kernel = running(artifact_id)
    answer: dict[str, Any] = {
        "enabled": True, "declared": found["requirements"], "refused": found["refused"], "key": found["key"],
        "built": found["built"], "building": building, "network": "registries",
        "running": None if kernel is None else str((getattr(kernel, "notebook_environment", None) or {}).get("key") or "")}
    if last.get("key") == found["key"] or building:
        answer.update(ok=last.get("ok"), detail=str(last.get("detail") or ""), seconds=last.get("seconds"))
    if found["requirements"]:
        answer["missing"], answer["present"] = _split(found["requirements"], agent_python(services))
        answer["approved"] = approval_of(found["folder"], found["key"])
        answer["approvals"] = len(approvals(found["folder"]))
        if building or answer.get("ok") is False:
            answer["log"] = setup.read_log(setup.log_path(_log_dir(services), found["folder"], found["spec"]), LOG_CHARS)
    return answer


async def state(services: ConversationStorage, opened: Opened) -> dict[str, Any]:
    from engine.assistant.artifacts.runtime import kernel as kernels
    kernels.check(services, opened)
    return await asyncio.to_thread(_state, services, opened.artifact_id)


async def build(services: ConversationStorage, opened: Opened) -> dict[str, Any]:
    """The owner's approval of the declared list (recorded) and its build, started in the background (the page polls
    the state); a build already running is not started twice."""
    from engine.assistant.artifacts.runtime import kernel as kernels
    kernels.check(services, opened)
    if not enabled(services):
        raise RuntimeRefused(403, msg("Per-notebook environments are off on this CarlEgid (Settings: "
                                      "interface.notebook_environments)"))
    artifact_id = opened.artifact_id
    found = await asyncio.to_thread(resolve, services, artifact_id)
    if found["refused"]:
        raise RuntimeRefused(400, msg("Not valid package lines: {lines}. A line names a package, its extras and its "
                                      "versions, never a URL, a path or an option",
                                      lines=", ".join(found["refused"][:MAX_NAMED])))
    if not found["requirements"]:
        raise RuntimeRefused(400, msg("This CodiCEBook declares no packages: save the list first"))
    python = agent_python(services)
    refuse_agent_environment(found["cache"] / VENV, python)
    task = _BUILDS.get(artifact_id)
    if task is None or task.done():
        if approval_of(found["folder"], found["key"]) is None:
            missing, _ = await asyncio.to_thread(_split, found["requirements"], python)
            await asyncio.to_thread(_approve, found["folder"], {
                "key": found["key"], "requirements": found["requirements"], "missing": missing,
                "by": opened.viewer.author, "at": _now()})
        _LAST[artifact_id] = {"key": found["key"], "ok": None}
        _BUILDS[artifact_id] = asyncio.ensure_future(_build(services, artifact_id, found, python))
    return await asyncio.to_thread(_state, services, artifact_id)


def _now() -> str:
    from engine.core.ids import utc_now_iso
    return utc_now_iso()


async def _build(services: ConversationStorage, artifact_id: str, found: dict[str, Any], python: Path) -> None:
    from engine.assistant.artifacts.runtime import kernel as kernels
    from engine.sandbox.environments import setup
    from engine.sandbox.environments.spec import EnvironmentUnusable
    from engine.tools.code.python_session import python_prefix
    started = time.monotonic()
    try:
        result = await setup.ensure_setup(found["spec"], found["folder"], agent=services.settings.agent,
                                          log_dir=_log_dir(services), runner=RUNNER, readable=[python_prefix(python)])
        ok = result.ok and (found["cache"] / VENV / "pyvenv.cfg").is_file()
        outcome = {"ok": ok, "detail": result.detail or ("" if ok else "the setup made no venv")}
    except EnvironmentUnusable as exc:
        outcome = {"ok": False, "detail": str(exc)}
    except Exception as exc:                            # said on the page, never silent
        logger.exception("CodiCEBook %s: its environment could not be built", artifact_id)
        outcome = {"ok": False, "detail": f"{type(exc).__name__}: {str(exc)[:200]}"}
    _LAST[artifact_id] = {"key": found["key"], **outcome, "seconds": round(time.monotonic() - started, 1)}
    if not outcome["ok"]:
        return
    kernel = kernels.running(artifact_id)
    if kernel is not None and (getattr(kernel, "notebook_environment", None) or {}).get("key") != found["key"]:
        await kernels.shut_down(artifact_id, msg("The environment was rebuilt: the next run starts in it"))
    await asyncio.to_thread(_forget_other_keys, found["spec"], found["folder"], found["key"])


def _forget_other_keys(spec: Any, folder: Path, key: str) -> int:
    """The cache folders of this notebook's earlier lists (CarlEgid's own cache, never a user folder)."""
    from engine.sandbox.environments import setup
    keep = setup.cache_folder(spec, folder, key)
    gone = 0
    for path in setup.cache_root().glob(f"{setup.project_hash(folder)}-{spec.name}-*"):
        if path != keep and path.is_dir() and not path.is_symlink():
            shutil.rmtree(path, ignore_errors=True)
            gone += 1
    return gone
