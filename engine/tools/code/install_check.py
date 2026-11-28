"""
install_package's checks around pip: what is already installed in the chat's interpreter (nothing is downloaded for
it) and the lines after the run that say where the packages went and what to do when pip stopped.

Live 2026-11-06/07 (chat 00000000, FACE_TAG): install_package was called for torch twice, each time a download of
more than 1 GB (torch 539 MB + cudnn 519 MB + nccl...) stopped by the time limit after 14 minutes with "Exit code: -1"
and the bare pip tail; the model then read "the environment is read-only". The result now names the interpreter,
says that the finished downloads stay in pip's cache (the same call goes on from there) and that a lighter library
already installed is the other way out.

    name_of(requirement)                 'opencv-python>=4' -> 'opencv-python' (normalised for comparison)
    installed(python, requirements)      {name: version} of the bare names already installed there (one subprocess)
    already_text(python, present)        the result line for them
    after_text(code, output, python, wanted, timeout_s)   the line after pip's tail
    package_for_module(module)           'cv2' -> 'opencv-python' (the name install_package wants)
    shell_preflight(command, context)    run_shell, before its dialog: a bare `pip install names` line is not run

Live 2026-11-17 (same chat): `pip install flask ultralytics ... torch | tail` in run_shell lost 417 s, and `pip install
ultralytics opencv-python-headless torch --quiet` 446 s, before the sandbox's read-only / time-limit errors; the same
install_package call then took 138 s. Such a line is now answered at once: the names already installed, and for the
others one install_package call to make (nothing is asked, nothing runs).
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import subprocess

logger = logging.getLogger(__name__)

CHECK_TIMEOUT_S = 20
BARE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.\-]*")
SPLIT = re.compile(r"[\[<>=!~;,\s]")
# Import names whose distribution name differs (engine/coding/assist/import_constraints.py keeps the long list)
EXTRA_DISTRIBUTIONS = {"ultralytics": "ultralytics", "torch": "torch", "skimage": "scikit-image",
                       "Bio": "biopython", "mediapipe": "mediapipe", "face_recognition": "face-recognition"}
SCRIPT = ("import json, sys\nfrom importlib import metadata\nfound = {}\n"
          "for name in json.loads(sys.argv[1]):\n    try:\n        found[name] = metadata.version(name)\n"
          "    except Exception:\n        pass\nprint(json.dumps(found))")
TIMED_OUT = re.compile(r"^Timed out after", re.MULTILINE)
READ_ONLY = re.compile(r"Read-only file system|File system in sola lettura|Errno 30|Permission denied", re.I)
NO_NETWORK = re.compile(r"NameResolutionError|Failed to resolve|Temporary failure in name resolution|"
                        r"Errore temporaneo nella risoluzione|Network is unreachable", re.I)
NOT_FOUND = re.compile(r"No matching distribution found for (\S+)", re.I)


def name_of(requirement: str) -> str:
    """The distribution name of a requirement, normalised as pip compares them."""
    return re.sub(r"[-_.]+", "-", SPLIT.split(str(requirement).strip(), 1)[0]).lower()


def installed(python: str, requirements: list[str]) -> dict[str, str]:
    """{normalised name: version} of the requirements that are bare names and are installed for `python`."""
    bare = [name_of(r) for r in requirements if BARE_NAME.fullmatch(str(r).strip())]
    if not python or not bare:
        return {}
    try:
        done = subprocess.run([python, "-c", SCRIPT, json.dumps(bare)], capture_output=True, text=True,
                              timeout=CHECK_TIMEOUT_S)
        line = (done.stdout or "").strip().splitlines()[-1:] or ["{}"]
        found = json.loads(line[0])
        return {name_of(k): str(v) for k, v in found.items()} if isinstance(found, dict) else {}
    except (OSError, ValueError, subprocess.SubprocessError) as exc:   # a help: pip decides as before
        logger.debug("Installed packages not checked: %s", exc)
        return {}


def already_text(python: str, present: dict[str, str]) -> str:
    listed = ", ".join(f"{name} {version}" for name, version in sorted(present.items()))
    return (f"Already installed in {python}: {listed}. Nothing downloaded for them. run_tests, run_python and "
            "`python` / `pip` in run_shell use this same interpreter: if an import of them still fails, read the "
            "error (a wrong module name, or a missing dependency of theirs), do not install them again.")


def after_text(code: int, output: str, python: str, wanted: list[str], timeout_s: float) -> str:
    """What the model is told after pip ran ("" when there is nothing to add to a success)."""
    text = output or ""
    if code == 0:
        return f"Installed into {python} (the interpreter of run_tests, run_python and run_shell's python / pip)."
    if TIMED_OUT.search(text) or code == -1:
        return (f"pip was stopped by the time limit ({timeout_s:.0f} s) before it finished: NOT installed. The "
                "downloads that completed stay in pip's cache, so the same install_package call continues from "
                "there. Large libraries (torch with CUDA is more than 2 GB) may need several calls: tell the user "
                "how big it is, or use a lighter library that is already installed (check it with run_python: "
                "importlib.util.find_spec('name')).")
    if NO_NETWORK.search(text):
        return "pip could not reach the package index (no network): NOT installed. Tell the user; do not retry blindly."
    missing = NOT_FOUND.search(text)
    if missing:
        return (f"pip found no distribution named {missing.group(1)}: the name to install often differs from the "
                "import name (cv2 -> opencv-python, PIL -> pillow, sklearn -> scikit-learn, yaml -> pyyaml).")
    if READ_ONLY.search(text):
        return (f"pip could not write into {python}'s environment: NOT installed. Make a virtual environment in "
                "the project (python -m venv .venv in run_shell): every tool of the chat uses it from then on.")
    return f"NOT installed into {python}: read pip's error above before another attempt."


async def shell_preflight(command: str, context) -> str:
    """The answer to a run_shell line that only pip-installs names ("" = run it as before: install_package missing)."""
    from engine.tools.code.shell_outcome import pip_requirements

    wanted = pip_requirements(command)
    services = getattr(context, "services", None)
    tools = getattr(services, "tools", None)
    if not wanted or tools is None or tools.get("install_package") is None:
        return ""
    from engine.tools.code.python_shims import interpreter
    python = interpreter(context) if getattr(services.settings.agent, "one_python", True) else ""
    present = await asyncio.to_thread(installed, python, wanted) if python else {}
    missing = [name for name in wanted if name_of(name) not in present]
    done = already_text(python, present) if present else ""
    if not missing:
        return f"pip was not run: {done}"
    return (f"pip was not run from the shell (the sandbox keeps its environment read-only and its time limit is the "
            f"command's). {done + ' ' if done else ''}Call install_package with packages={json.dumps(missing)} "
            "instead, once: it installs into the chat's interpreter with the installation time limit and keeps "
            "finished downloads in pip's cache. Do not retry pip in run_shell.")


def package_for_module(module: str) -> str:
    """The distribution to install for a missing top-level module."""
    from engine.coding.assist.import_constraints import PY_DISTRIBUTION

    top = (module or "").split(".", 1)[0]
    return PY_DISTRIBUTION.get(top) or EXTRA_DISTRIBUTIONS.get(top) or top.replace("_", "-")


__all__ = ["after_text", "already_text", "installed", "name_of", "package_for_module", "shell_preflight"]
