"""
Deterministic done-detectors of the "To do for you" items beyond Ollama tuning, programs on PATH and paths. Each reads
the file system only (no command, no network, no model): bounded, offline, safe to run on every listing.

  python_package  {"name", "env"?}        a distribution's .dist-info / .egg-info in the environment's site-packages,
                                          or its conda-meta record (conda / mamba installs)
                                          (env: a conda / mamba environment name or a prefix / python path; without
                                          one, CarlEgid's own interpreter and the python3 on PATH)
  file_contains   {"path", "text"}        a file now present with the expected text (first MAX_READ bytes)
  sysctl          {"key", "value"}        /proc/sys/<key> holds the value (Linux kernel settings)
  setting         {"key", "value"}        a CarlEgid setting (dotted path in the settings) has the value
  service         {"name", "user"?}       a systemd unit with live processes (cgroup v2 cgroup.procs not empty)
  ollama_model    {"name"}                the model's manifest in Ollama's model store (a pulled model)

probe(check, settings) -> (template, params) when the item looks done, False when not, None when the kind is not
one of these or cannot be told on this computer (no cgroup v2, no /proc/sys). Templates are marked for the catalogs.
"""

from __future__ import annotations

import os
import re
import shutil
import sys
from pathlib import Path
from typing import Any

from engine.core.i18n import mark

MAX_READ = 1_000_000
CONDA_BASES = ("miniforge3", "mambaforge", "miniconda3", "anaconda3", "micromamba")
OLLAMA_STORES = ("~/.ollama/models", "/usr/share/ollama/.ollama/models", "/var/snap/ollama/common/models",
                 "/var/lib/ollama/models")
CGROUP_ROOT = Path("/sys/fs/cgroup")
PROC_SYS = Path("/proc/sys")

PACKAGE_IN_ENV = mark("{package} is installed in the {env} environment")
PACKAGE_INSTALLED = mark("{program} is now installed")
FILE_CONTAINS = mark("{path} now contains the expected text")
VALUE_SET = mark("{key} is now {value}")
SERVICE_RUNNING = mark("The {service} service is running")
MODEL_PULLED = mark("The {model} model is downloaded")

KINDS = ("python_package", "file_contains", "sysctl", "setting", "service", "ollama_model")


def normalized_package(name: str) -> str:
    """PEP 503 name: runs of -, _ and . as one -, lowercase."""
    return re.sub(r"[-_.]+", "-", str(name or "")).strip("-").lower()


# --------------------------------------------------------------------------- #
# Python packages
# --------------------------------------------------------------------------- #

def env_prefix(env: str) -> Path | None:
    """The prefix of an environment given by name (conda / mamba) or path (a prefix or its python executable)."""
    env = str(env or "").strip()
    if not env:
        return None
    if "/" in env or "\\" in env or env.startswith("~"):
        path = Path(env).expanduser()
        if path.name.startswith("python") and path.parent.name in ("bin", "Scripts"):
            path = path.parent.parent
        return path if path.is_dir() else None
    bases = [Path(os.environ["CONDA_EXE"]).parent.parent] if os.environ.get("CONDA_EXE") else []
    bases += [Path.home() / name for name in CONDA_BASES]
    for base in bases:
        if env == "base" and (base / "conda-meta").is_dir():
            return base
        if (base / "envs" / env).is_dir():
            return base / "envs" / env
    return (Path.home() / ".conda" / "envs" / env) if (Path.home() / ".conda" / "envs" / env).is_dir() else None


def site_packages(prefix: Path) -> list[Path]:
    return sorted(prefix.glob("lib/python3*/site-packages")) + [path for path in (prefix / "Lib" / "site-packages",)
                                                                 if path.is_dir()]


def installed_in(prefix: Path, name: str) -> bool:
    """A Python distribution (.dist-info / .egg-info) or a conda package (conda-meta/<name>-<version>-<build>.json)."""
    wanted = normalized_package(name)
    for record in prefix.glob("conda-meta/*.json"):
        if normalized_package(record.stem.rsplit("-", 2)[0]) == wanted:
            return True
    for folder in site_packages(prefix):
        for entry in folder.glob("*-info"):
            stem = entry.name[: -len(entry.suffix)]
            if entry.suffix in (".dist-info", ".egg-info") and normalized_package(stem.split("-")[0]) == wanted:
                return True
    return False


def _default_prefixes() -> list[Path]:
    prefixes = [Path(sys.prefix)]
    python = shutil.which("python3")
    if python:
        prefixes.append(Path(python).resolve().parent.parent)
    return list(dict.fromkeys(prefixes))


def _python_package(check: dict) -> tuple | bool | None:
    name, env = str(check.get("name") or ""), str(check.get("env") or "")
    if not normalized_package(name):
        return None
    if env:
        prefix = env_prefix(env)
        if prefix is None:
            return False                        # the environment itself is not there yet
        return (PACKAGE_IN_ENV, {"package": name, "env": env}) if installed_in(prefix, name) else False
    found = any(installed_in(prefix, name) for prefix in _default_prefixes())
    return (PACKAGE_INSTALLED, {"program": name}) if found else False


# --------------------------------------------------------------------------- #
# Files and settings
# --------------------------------------------------------------------------- #

def _file_contains(check: dict) -> tuple | bool | None:
    raw, text = str(check.get("path") or ""), str(check.get("text") or "")
    if not raw or not text:
        return None
    path = Path(raw).expanduser()
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            found = text in handle.read(MAX_READ)
    except OSError:
        return False
    return (FILE_CONTAINS, {"path": raw}) if found else False


def same_value(actual: Any, wanted: Any) -> bool:
    """Equal as settings: booleans and numbers by value, text without surrounding blanks, whitespace runs as one."""
    def norm(value: Any) -> str:
        if isinstance(value, bool):
            return str(value).lower()
        return " ".join(str(value).split()).lower()
    return norm(actual) == norm(wanted)


def _sysctl(check: dict) -> tuple | bool | None:
    key, value = str(check.get("key") or ""), check.get("value")
    if not re.fullmatch(r"[a-z0-9_]+(?:[./][a-z0-9_-]+)+", key) or value is None:
        return None
    path = PROC_SYS / key.replace(".", "/")
    if not PROC_SYS.is_dir():
        return None
    try:
        actual = path.read_text(encoding="utf-8").strip()
    except OSError:
        return False
    return (VALUE_SET, {"key": key, "value": str(value)}) if same_value(actual, value) else False


def _setting(check: dict, settings: Any) -> tuple | bool | None:
    key, value = str(check.get("key") or ""), check.get("value")
    if settings is None or not re.fullmatch(r"\w+(?:\.\w+)+", key) or value is None:
        return None
    current: Any = settings
    for part in key.split("."):
        if part.startswith("_") or not hasattr(current, part):
            return None
        current = getattr(current, part)
    return (VALUE_SET, {"key": key, "value": str(value)}) if same_value(current, value) else False


# --------------------------------------------------------------------------- #
# Services and models
# --------------------------------------------------------------------------- #

def unit_name(name: str) -> str:
    name = str(name or "").strip()
    return name if re.search(r"\.(service|socket|timer|scope)$", name) else f"{name}.service"


def _service(check: dict) -> tuple | bool | None:
    name = str(check.get("name") or "")
    if not re.fullmatch(r"[\w@.:-]{1,120}", name) or not (CGROUP_ROOT / "cgroup.controllers").is_file():
        return None                             # cgroup v2 only: otherwise it cannot be told
    unit = unit_name(name)
    if check.get("user"):
        uid = os.getuid() if hasattr(os, "getuid") else 0
        manager = CGROUP_ROOT / "user.slice" / f"user-{uid}.slice" / f"user@{uid}.service"
        candidates = [manager / "app.slice" / unit, manager / unit]
    else:
        candidates = [CGROUP_ROOT / "system.slice" / unit]
    for folder in candidates:
        try:
            if (folder / "cgroup.procs").read_text(encoding="utf-8").strip():
                return SERVICE_RUNNING, {"service": name}
        except OSError:
            continue
    return False


def manifest_parts(name: str) -> tuple[str, ...] | None:
    """(host, namespace..., model, tag) of an Ollama model name, as its manifest path ("qwen3:8b" -> library)."""
    name = str(name or "").strip()
    if not re.fullmatch(r"[\w.\-/]+(?::[\w.\-]+)?", name):
        return None
    model, _, tag = name.partition(":")
    parts = model.split("/")
    host = parts.pop(0) if len(parts) > 1 and "." in parts[0] else "registry.ollama.ai"
    if len(parts) == 1:
        parts.insert(0, "library")
    return (host, *parts, tag or "latest")


def ollama_stores() -> list[Path]:
    stores = [Path(os.environ["OLLAMA_MODELS"]).expanduser()] if os.environ.get("OLLAMA_MODELS") else []
    return stores + [Path(path).expanduser() for path in OLLAMA_STORES]


def _ollama_model(check: dict) -> tuple | bool | None:
    name = str(check.get("name") or "")
    parts = manifest_parts(name)
    if parts is None:
        return None
    stores = [store for store in ollama_stores() if (store / "manifests").is_dir()]
    if not stores:
        return False
    found = any((store / "manifests").joinpath(*parts).is_file() for store in stores)
    return (MODEL_PULLED, {"model": name}) if found else False


def probe(check: dict, settings: Any = None) -> tuple[str, dict] | bool | None:
    """The outcome of one of the KINDS checks (see the module docstring); None for any other kind."""
    kind = check.get("kind") if isinstance(check, dict) else None
    if kind == "python_package":
        return _python_package(check)
    if kind == "file_contains":
        return _file_contains(check)
    if kind == "sysctl":
        return _sysctl(check)
    if kind == "setting":
        return _setting(check, settings)
    if kind == "service":
        return _service(check)
    if kind == "ollama_model":
        return _ollama_model(check)
    return None
