"""
Inputs of the `carlegid` commands: the question with standard input attached, the JSON schema of --output-schema,
the --params of a recipe and which form of `carlegid run` a command line is (carlegid_cli/app.py runs the commands;
the model form: carlegid_cli/model_run.py).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import TextIO

MODEL_REFERENCE = re.compile(r"^(?:hf\.co/|huggingface\.co/)?[A-Za-z0-9][\w.\-]*(?:/[\w.\-]+)*(?::[\w.\-]+)?$")
MAX_STDIN_CHARS = 30_000          # longer input: the start and the end are kept (the model context is limited)


# --------------------------------------------------------------------------- #
# The question and standard input
# --------------------------------------------------------------------------- #

def stdin_context(text: str) -> str:
    """Text read from stdin, shortened (start + end) when it is too long for the model context."""
    text = text.rstrip("\n")
    if len(text) > MAX_STDIN_CHARS:
        head, tail = MAX_STDIN_CHARS // 3, MAX_STDIN_CHARS * 2 // 3
        omitted = len(text) - head - tail
        text = f"{text[:head]}\n[... {omitted} characters omitted ...]\n{text[-tail:]}"
    return text


def compose_prompt(words: list[str], stdin: TextIO) -> str:
    """The question from the arguments; with "-" the standard input is attached as context."""
    if words and words[0] == "-":
        question = " ".join(words[1:]).strip()
        data = stdin_context(stdin.read())
        if not data.strip():
            return question
        # the fence is longer than any run of backticks in the input, so the input cannot close it
        ticks = "`" * max(3, max((len(run) for run in re.findall(r"`+", data)), default=0) + 1)
        context = f"Input (from stdin):\n{ticks}\n{data}\n{ticks}"
        return f"{question}\n\n{context}" if question else context
    return " ".join(words).strip()


# --------------------------------------------------------------------------- #
# --output-schema and --params
# --------------------------------------------------------------------------- #

def load_output_schema(path: str) -> dict:
    """The JSON schema of --output-schema (ValueError when it is not a readable JSON object)."""
    try:
        schema = json.loads(Path(path).expanduser().read_text(encoding="utf-8"))
    except OSError as exc:
        raise ValueError(f"output schema not readable: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"output schema is not valid JSON: {exc}") from exc
    if not isinstance(schema, dict) or not schema:
        raise ValueError("the output schema must be a JSON object")
    return schema


def recipe_params(items: list[list[str]] | None) -> dict[str, str]:
    """--params k=v [k2=v2 ...] (the flag may repeat) as a dict; ValueError on an item without '='."""
    params: dict[str, str] = {}
    for item in [value for group in items or [] for value in group]:
        key, sep, value = item.partition("=")
        if not sep or not key.strip():
            raise ValueError(f"parameter '{item}' is not key=value")
        params[key.strip()] = value
    return params


# --------------------------------------------------------------------------- #
# The forms of `carlegid run`
# --------------------------------------------------------------------------- #

def model_reference(words: list[str] | None) -> str | None:
    """The first word when it names a model in full (NAME:TAG, hf.co/ORG/REPO:QUANT), else None: a bare word stays the
    usage error of a coding task without --project, as before."""
    first = (words or [""])[0].strip()
    return first if first and MODEL_REFERENCE.match(first) and explicit_model(first) else None


def check_run(parser, args) -> None:
    """Which form of `carlegid run` this is (args.model_form) and its usage errors (parser.error exits with 2)."""
    args.model_form = not args.project and not args.recipe
    if args.model_form and not model_reference(args.prompt):
        parser.error("run requires --project PATH or --cwd DIR (or --recipe FILE), or a model: carlegid run "
                     "NAME:TAG (e.g. llama3.2:latest)")
    if args.params and not args.recipe:
        parser.error("--params needs --recipe FILE")
    if args.recipe and (args.image or args.output_schema):
        parser.error("--image and --output-schema are not used with --recipe")


def explicit_model(name: str) -> bool:
    """A full reference that cannot be an English word typed as a task: NAME:TAG or a repository path."""
    return ":" in name or "/" in name
