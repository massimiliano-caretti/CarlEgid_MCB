"""
`carlegid train | export | list-checkpoints`: fine-tuning from the terminal (UNS-18).

Every command calls the RUNNING engine's Training routes (engine/api/routes/system/training.py), which call the same
finetune_read / finetune_run operations as the chat and the Training page: the same strict arguments, path rules,
owner-only access, VRAM and disk checks, audit row and the one-GPU queue (a start while a run holds the GPU waits in
the queue). Nothing here trains, converts or loads a model itself, and no engine is ever started: an engine that does
not answer is a clear refusal ("start it with: carlegid start").

Consent: start, resume and an export that runs its commands are asked first. The engine answers 428 with what it would
do; the CLI prints it and asks "[y/N]" on the terminal, or takes --yes; without a terminal and without --yes nothing
runs (exit 2). A plan (--plan), an export without --run and list-checkpoints never need consent.

  carlegid train --base-model DIR --data DIR [--config FILE|NAME] [--rank N ...] [--set KEY=VALUE ...] [--plan]
  carlegid train --resume HANDLE | --stop HANDLE | --catalog
  carlegid export HANDLE [--route adapter|merged] [--checkpoint final|latest|best|NAME] [--quantize TYPE] [--run]
  carlegid list-checkpoints [HANDLE]

Exit codes: 0 done, 1 error (engine not running, refused by the tools), 2 consent not given (or a usage error).
"""

from __future__ import annotations

import argparse
import json
import urllib.parse
from pathlib import Path
from typing import Any, Callable, TextIO

COMMANDS = ("train", "export", "list-checkpoints")
EXIT_OK, EXIT_ERROR, EXIT_DENIED = 0, 1, 2
ROUTES = ("adapter", "merged")
LOG_TARGETS = ("none", "tensorboard", "wandb_offline", "both")
NEEDS_CONSENT = 428
PLAN_TIMEOUT_S = 120.0
NOT_RUNNING = ("CarlEgid's engine is not running: start it with `carlegid start` (the CLI never starts a second "
               "engine to train)")

Prompter = Callable[[str], "str | None"]


# --------------------------------------------------------------------------- #
# Arguments
# --------------------------------------------------------------------------- #

def _shared(command: argparse.ArgumentParser) -> None:
    command.add_argument("--engine", metavar="URL", help="engine address (default: from config/settings.yaml)")
    command.add_argument("--json", action="store_true", help="print the engine's answer as JSON")


def add_parsers(commands) -> None:
    train = commands.add_parser(
        "train", help="start, plan, resume or stop a LoRA fine-tuning run on the running engine",
        description="Fine-tuning through the running engine: the same checks, consent and one-GPU queue as the "
                    "Training page and the chat's finetune_run. A start while the GPU is busy waits in the queue.")
    _shared(train)
    train.add_argument("--base-model", metavar="DIR", help="local base model folder")
    train.add_argument("--data", metavar="DIR", help="local dataset folder or file")
    train.add_argument("--config", metavar="FILE|NAME", help="a YAML configuration file, or a saved configuration's name")
    for name, kind in (("rank", int), ("epochs", int), ("max-seq", int), ("seed", int)):
        train.add_argument(f"--{name}", type=kind, metavar="N", help=f"{name.replace('-', ' ')} (default: the plan's)")
    train.add_argument("--name", help="name of the run")
    train.add_argument("--log-to", choices=LOG_TARGETS, help="offline training logs (default: none)")
    train.add_argument("--set", metavar="KEY=VALUE", action="append", default=[],
                       help="a hyperparameter (repeatable): --set learning_rate=1e-4 --set target_modules=q_proj,v_proj")
    action = train.add_mutually_exclusive_group()
    action.add_argument("--plan", action="store_true", help="only the plan for this hardware and data (nothing runs)")
    action.add_argument("--resume", metavar="HANDLE", help="continue a stopped run from its last checkpoint")
    action.add_argument("--stop", metavar="HANDLE", help="stop a run (a checkpoint first, the GPU freed)")
    action.add_argument("--catalog", action="store_true", help="the local base models, datasets and saved configurations")
    train.add_argument("--yes", "-y", action="store_true", help="confirm the start or resume without asking")

    export = commands.add_parser(
        "export", help="a finished run into Ollama (plan the commands, or run them with --run)",
        description="Exports a run through finetune_run export: the adapter on its Ollama base, or merged and "
                    "converted to GGUF. Without --run only the Modelfile and the commands are shown.")
    _shared(export)
    export.add_argument("handle", help="the run's handle (see carlegid list-checkpoints)")
    export.add_argument("--route", choices=ROUTES, help="adapter (default) or merged")
    export.add_argument("--checkpoint", metavar="WHICH", help="final (default), latest, best or a checkpoint's name")
    export.add_argument("--quantize", metavar="TYPE", help="merged route: GGUF quantisation (e.g. Q4_K_M)")
    export.add_argument("--imatrix", action="store_true", help="merged route: importance-matrix quantisation")
    export.add_argument("--calibration", metavar="FILE", help="imatrix: a local text file (default: the run's data)")
    export.add_argument("--name", help="name of the new Ollama model")
    export.add_argument("--ollama-base", metavar="MODEL", help="adapter route: the Ollama model of the same base")
    export.add_argument("--base-model", metavar="DIR", help="local base model folder (default: the run's)")
    export.add_argument("--run", action="store_true", help="run the commands, ending with ollama create (asks first)")
    export.add_argument("--yes", "-y", action="store_true", help="confirm --run without asking")

    listing = commands.add_parser(
        "list-checkpoints", help="the runs and their checkpoints, or one run's export sources",
        description="Without a handle: every run, newest first, with status, step, loss and checkpoints, and the "
                    "queue. With a handle: its checkpoints (step, losses, size), the best one and the GGUF types.")
    _shared(listing)
    listing.add_argument("handle", nargs="?", help="one run's handle")


# --------------------------------------------------------------------------- #
# Consent
# --------------------------------------------------------------------------- #

def confirmed_post(client, path: str, body: dict, *, yes: bool, prompter: Prompter | None, err: TextIO,
                   question: str) -> Any:
    """POST without consent; on 428 show what would run and POST again confirmed when the owner agrees.
    Returns the engine's answer, or None when consent was not given."""
    from carlegid_cli.client import EngineError

    try:
        return client.post(path, {**body, "confirm": False})
    except EngineError as exc:
        if exc.status != NEEDS_CONSENT:
            raise
        summary = exc.detail.removeprefix("confirm first:").strip()
    err.write(f"{summary}\n")
    if not yes:
        if prompter is None:
            err.write("not confirmed: add --yes, or run it in a terminal to be asked\n")
            return None
        answer = (prompter(f"{question} [y/N] ") or "").strip().lower()
        if answer not in ("y", "yes"):
            err.write("not confirmed: nothing was started\n")
            return None
    return client.post(path, {**body, "confirm": True})


# --------------------------------------------------------------------------- #
# Arguments of a run
# --------------------------------------------------------------------------- #

def _local_path(value: str | None) -> str | None:
    """A path given on this computer, made absolute (the engine runs elsewhere in the file system)."""
    if not value:
        return value
    path = Path(value).expanduser()
    return str(path.resolve()) if path.exists() else value


def _value(text: str, kind: str) -> Any:
    if kind == "modules":
        return [part.strip() for part in text.split(",") if part.strip()]
    if kind == "boolean":
        if text.lower() not in ("true", "false", "1", "0", "yes", "no", "on", "off"):
            raise ValueError(f"not true or false: {text}")
        return text.lower() in ("true", "1", "yes", "on")
    if kind == "integer":
        return int(text)
    if kind == "number":
        return float(text)
    return text


def hyperparameters(pairs: list[str], fields: list[dict]) -> dict:
    """--set KEY=VALUE pairs typed by the engine's own field catalogue (ValueError naming the wrong one)."""
    kinds = {field["name"]: field.get("kind") or "text" for field in fields}
    values = {}
    for pair in pairs:
        key, sep, text = pair.partition("=")
        key = key.strip()
        if not sep or not key:
            raise ValueError(f"--set {pair}: write KEY=VALUE")
        if key not in kinds:
            raise ValueError(f"--set {key}: unknown (known: {', '.join(sorted(kinds))})")
        try:
            values[key] = _value(text.strip(), kinds[key])
        except ValueError:
            raise ValueError(f"--set {key}: {text!r} is not a {kinds[key]}") from None
    return values


def run_arguments(client, args: argparse.Namespace) -> dict:
    """The start's arguments: the configuration (file or saved name), then the flags, then --set."""
    merged: dict[str, Any] = {}
    if args.config:
        file = Path(args.config).expanduser()
        if file.is_file():
            merged.update(client.post("/api/training/config/parse", {"text": file.read_text(encoding="utf-8")})["args"])
        else:
            merged.update(client.get(f"/api/training/config/{urllib.parse.quote(args.config)}")["args"])
    flags = {"base_model": _local_path(args.base_model), "data": _local_path(args.data), "rank": args.rank,
             "epochs": args.epochs, "max_seq": args.max_seq, "seed": args.seed, "name": args.name,
             "log_to": args.log_to}
    merged.update({key: value for key, value in flags.items() if value is not None})
    if args.set:
        merged.update(hyperparameters(args.set, client.get("/api/training/catalog").get("fields") or []))
    return merged


# --------------------------------------------------------------------------- #
# Commands
# --------------------------------------------------------------------------- #

def _quote(handle: str) -> str:
    return urllib.parse.quote(handle, safe="")


def cmd_train(client, args, out: TextIO, err: TextIO, prompter: Prompter | None) -> tuple[int, Any]:
    if args.catalog:
        return EXIT_OK, client.get("/api/training/catalog")
    if args.stop:
        return EXIT_OK, client.post(f"/api/training/runs/{_quote(args.stop)}/stop")
    if args.resume:
        answer = confirmed_post(client, f"/api/training/runs/{_quote(args.resume)}/resume", {}, yes=args.yes,
                                prompter=prompter, err=err, question="Resume this run?")
        return (EXIT_DENIED, None) if answer is None else (EXIT_OK, answer)
    run = run_arguments(client, args)
    if args.plan:
        return EXIT_OK, client.post("/api/training/plan", {"args": run})
    if not (run.get("base_model") and run.get("data")):
        err.write("error: train needs --base-model DIR and --data DIR (or a --config that names them)\n")
        return EXIT_DENIED, None
    answer = confirmed_post(client, "/api/training/start", {"args": run}, yes=args.yes, prompter=prompter, err=err,
                            question="Start this fine-tuning run?")
    return (EXIT_DENIED, None) if answer is None else (EXIT_OK, answer)


def cmd_export(client, args, out: TextIO, err: TextIO, prompter: Prompter | None) -> tuple[int, Any]:
    body = {"route": args.route, "checkpoint": args.checkpoint, "quantize": args.quantize, "name": args.name,
            "ollama_base": args.ollama_base, "base_model": _local_path(args.base_model),
            "calibration": _local_path(args.calibration), "imatrix": args.imatrix, "run": args.run}
    body = {key: value for key, value in body.items() if value not in (None, "")}
    path = f"/api/training/runs/{_quote(args.handle)}/export"
    if not args.run:
        return EXIT_OK, client.post(path, body)
    answer = confirmed_post(client, path, body, yes=args.yes, prompter=prompter, err=err,
                            question="Run these export commands?")
    return (EXIT_DENIED, None) if answer is None else (EXIT_OK, answer)


def cmd_list(client, args, out: TextIO, err: TextIO, prompter: Prompter | None) -> tuple[int, Any]:
    if args.handle:
        return EXIT_OK, client.get(f"/api/training/runs/{_quote(args.handle)}/checkpoints")
    return EXIT_OK, client.get("/api/training/state")


HANDLERS = {"train": cmd_train, "export": cmd_export, "list-checkpoints": cmd_list}


def run_command(client, args: argparse.Namespace, out: TextIO, err: TextIO, prompter: Prompter | None,
                connectors: Any = None) -> int:
    """One of COMMANDS against the running engine; the answer printed (as JSON with --json). `carlegid mcp ...` goes
    to the connectors module (carlegid_cli/connectors.py) the caller passes."""
    if connectors is not None and args.command == connectors.COMMAND:
        return connectors.run_command(client, args, out, err)
    from carlegid_cli.client import EngineError
    from carlegid_cli.training_view import render

    client.timeout = max(client.timeout, PLAN_TIMEOUT_S)    # a plan reads a data sample; a start writes the run folder
    try:
        code, answer = HANDLERS[args.command](client, args, out, err, prompter)
    except EngineError as exc:
        err.write(f"error: {NOT_RUNNING if exc.status == 0 else exc.detail}\n")
        return EXIT_ERROR
    except (OSError, ValueError) as exc:
        err.write(f"error: {exc}\n")
        return EXIT_ERROR
    if answer is not None:
        out.write(json.dumps(answer, ensure_ascii=False, indent=2) + "\n" if args.json else render(args, answer))
        out.flush()
    return code
