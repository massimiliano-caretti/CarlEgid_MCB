"""
`carlegid run MODEL [question]` (UNS-18): chat with one local model through the running engine, which also serves it
to coding clients at <engine>/v1. `carlegid run --project PATH "task"` (a coding task) and `--recipe` are unchanged:
the model form is taken only when neither --project / --cwd nor --recipe is given.

A model that is not installed is NEVER downloaded silently. The owner is shown what the download is: its size and
licence and whether it fits this machine (the engine's model catalogue, engine/llm/catalogue/model_catalogue.py, the
same numbers as the first-run model guide), and the free disk where Ollama keeps its models; only the word "yes"
typed on the terminal starts `ollama pull` (--yes does not count, and without a terminal nothing is downloaded: the
command is printed instead). A name that is neither installed, nor in the catalogue, nor a full NAME:TAG / hf.co
reference is refused, so a mistyped coding task never reaches a download; on the command line the model form needs
NAME:TAG or a repository path (`carlegid run task` stays a usage error).

Exit codes: those of ask / chat; 1 error (engine not running, Ollama missing, not enough disk, the pull failed),
2 the download was not agreed.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Any, Callable

from carlegid_cli.inputs import explicit_model

EXIT_OK, EXIT_ERROR, EXIT_DENIED = 0, 1, 2
GB = 1000 ** 3
DISK_MARGIN_GB = 1.0                 # kept free beyond the model itself
UNKNOWN_LICENCE = "unknown: read the model's card before agreeing"


# --------------------------------------------------------------------------- #
# What is installed, what a download would be
# --------------------------------------------------------------------------- #

def installed_name(client, name: str) -> str | None:
    """The installed model this name means (NAME or NAME:latest), None when Ollama does not have it."""
    names = {str(item.get("name")) for item in client.get("/api/models?check=true") or [] if isinstance(item, dict)}
    for candidate in (name, f"{name}:latest", name.removesuffix(":latest")):
        if candidate in names:
            return candidate
    return None


def catalogue_entry(client, name: str) -> dict | None:
    report = client.get("/api/system/model-catalogue") or {}
    for entry in report.get("models") or []:
        if entry.get("name") in (name, name.removesuffix(":latest")):
            return entry
    return None


def ollama_models_folder(environ: dict | None = None) -> Path:
    """Where Ollama keeps its models (OLLAMA_MODELS, else the first known folder that exists, else the home)."""
    environ = os.environ if environ is None else environ
    configured = environ.get("OLLAMA_MODELS")
    candidates = [Path(configured).expanduser()] if configured else []
    candidates += [Path.home() / ".ollama" / "models", Path("/usr/share/ollama/.ollama/models"),
                   Path("/var/snap/ollama/common/models")]
    return next((path for path in candidates if path.exists()), Path.home())


def consent_text(name: str, entry: dict | None, free_gb: float) -> str:
    if entry is None:
        size, licence, fit = "unknown (not in CarlEgid's model catalogue)", UNKNOWN_LICENCE, "unknown"
    else:
        size = f"about {entry.get('size_gb')} GB (approximate)"
        licence = str(entry.get("licence") or UNKNOWN_LICENCE)
        result = entry.get("fit") or {}
        fit = {"gpu": "whole on the GPU", "split": "split between GPU and RAM (slower)", "cpu": "on the CPU only",
               "too_big": "does NOT fit this machine"}.get(result.get("verdict"), str(result.get("verdict") or "?"))
        if result.get("usable_ctx"):
            fit += f", context up to {result['usable_ctx']} tokens"
    return (f"{name} is not installed. Downloading it with `ollama pull {name}`:\n"
            f"  size:     {size}\n  licence:  {licence}\n  fit here: {fit}\n  free disk: {free_gb:.1f} GB\n"
            "By typing yes you agree to download it and to its licence.\n")


# --------------------------------------------------------------------------- #
# The download, only after "yes"
# --------------------------------------------------------------------------- #

def offer_download(session, name: str, prompter: Callable[[str], Any] | None, *, runner=None, which=None,
                   disk_free: Callable[[Path], int] | None = None) -> int:
    """EXIT_OK once the model was pulled with the owner's typed consent; otherwise why not, and nothing downloaded."""
    from carlegid_cli.client import EngineError

    runner, which = runner or subprocess.call, which or shutil.which

    try:
        entry = catalogue_entry(session.client, name)
    except EngineError as exc:
        if exc.status == 403:
            session.error(f"{name} is not installed, and only the owner of CarlEgid can add models")
            return EXIT_DENIED
        raise
    if entry is None and not explicit_model(name):
        session.error(f"'{name}' is neither an installed model nor in CarlEgid's model catalogue (a model is "
                      "NAME:TAG or hf.co/ORG/REPO:QUANT). For a coding task: carlegid run --project PATH \"task\"")
        return EXIT_ERROR
    folder = ollama_models_folder()
    free = (disk_free or (lambda path: shutil.disk_usage(path).free))(folder) / GB
    session.err.write(consent_text(name, entry, free))
    size = float((entry or {}).get("size_gb") or 0)
    if size and free < size + DISK_MARGIN_GB:
        session.error(f"not enough disk in {folder}: {free:.1f} GB free, about {size + DISK_MARGIN_GB:.1f} GB needed")
        return EXIT_ERROR
    if prompter is None:
        session.error(f"nothing downloaded: the download is agreed only on a terminal. To add it yourself: "
                      f"ollama pull {name}")
        return EXIT_DENIED
    if (prompter("Download it? Type yes to agree: ") or "").strip().lower() != "yes":
        session.error("nothing downloaded")
        return EXIT_DENIED
    program = which("ollama")
    if not program:
        session.error("the ollama program is not on the PATH: install Ollama first (CarlEgid never installs it)")
        return EXIT_ERROR
    code = runner([program, "pull", name])
    if code != 0:
        session.error(f"ollama pull {name} failed (exit {code})")
        return EXIT_ERROR
    session.client.post("/api/models/refresh")
    return EXIT_OK


# --------------------------------------------------------------------------- #
# Command
# --------------------------------------------------------------------------- #

def _prompter(session):
    """The terminal's prompter even with --yes or --json (they never approve a download, the typed yes does)."""
    if session.options.prompter is not None:
        return session.options.prompter
    try:
        interactive = session.err.isatty()
    except (AttributeError, ValueError):
        interactive = False
    if not interactive:
        return None
    from carlegid_cli.turn import tty_prompter

    return tty_prompter()


def cmd_run_model(session, args, stdin) -> int:
    """carlegid run MODEL [question]: one answer with the question, else the interactive chat, on that model."""
    from carlegid_cli.app import cmd_ask, cmd_chat

    name, rest = args.prompt[0], list(args.prompt[1:])
    found = installed_name(session.client, name)
    if found is None:
        code = offer_download(session, name, _prompter(session))
        if code != EXIT_OK:
            return code
        found = installed_name(session.client, name) or name
    session.model = found
    args.prompt = rest
    session.info(f"model: {found} (coding clients reach it too: {session.client.base_url}/v1, model {found})")
    return cmd_ask(session, args, stdin) if rest else cmd_chat(session, args)
