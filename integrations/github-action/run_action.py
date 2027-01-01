"""
The step of the CarlEgid GitHub Action (action.yml): builds the `carlegid ask` / `carlegid run` command from the
action's inputs (INPUT_* environment variables set by action.yml), runs it headless and writes the step outputs.

    result           the answer's text
    json             the CLI's final JSON object (--output-format json), or the JSON lines (stream-json)
    conversation-id  the chat the turn went into (it appears in CarlEgid's history)
    exit-code        0 ok, 1 error, 2 permission denied (the CLI's codes)

The token is never on the command line: it reaches the CLI as CARLEGID_TOKEN only. Nothing is pushed, committed
or commented by this step: what is done with the answer is the workflow's next steps (examples/review-pr.yml).
Standard library only.
"""

from __future__ import annotations

import json
import os
import secrets
import subprocess
import sys
from pathlib import Path

ACTION_DIR = Path(__file__).resolve().parent
CLI_DIR = ACTION_DIR.parent / "cli"                       # the carlegid_cli package next to this action
COMMANDS = ("ask", "run")
PERMISSION_MODES = ("ask", "accept_edits", "plan", "full")
OUTPUT_FORMATS = ("text", "json", "stream-json")


# --------------------------------------------------------------------------- #
# Inputs -> command
# --------------------------------------------------------------------------- #

def _input(env: dict[str, str], name: str, default: str = "") -> str:
    return (env.get(f"INPUT_{name.upper().replace('-', '_')}") or default).strip()


def build_command(env: dict[str, str]) -> list[str]:
    """The CLI's argv for these inputs (ValueError naming a wrong input)."""
    prompt = _input(env, "prompt")
    if not prompt:
        raise ValueError("the input 'prompt' is required")
    command = _input(env, "command", "ask")
    if command not in COMMANDS:
        raise ValueError(f"command must be one of {', '.join(COMMANDS)}")
    mode = _input(env, "permission-mode", "ask")
    if mode not in PERMISSION_MODES:
        raise ValueError(f"permission-mode must be one of {', '.join(PERMISSION_MODES)}")
    output = _input(env, "output-format", "json")
    if output not in OUTPUT_FORMATS:
        raise ValueError(f"output-format must be one of {', '.join(OUTPUT_FORMATS)}")
    engine = _input(env, "engine-url")
    if not engine:
        raise ValueError("the input 'engine-url' is required (the engine the runner reaches)")
    python = _input(env, "python", sys.executable or "python3")
    argv = [python, "-m", "carlegid_cli", command]
    if _input(env, "context-file"):
        argv.append("-")                                  # the file arrives on stdin as context
    argv += [prompt, "--engine", engine, "--permission-mode", mode,
             "--output-format", "stream-json" if output == "stream-json" else "json"]
    for flag, name in (("--model", "model"), ("--max-turns", "max-turns"), ("--cwd", "cwd"),
                       ("--allowed-tools", "allowed-tools"), ("--disallowed-tools", "disallowed-tools"),
                       ("--append-system-prompt", "append-system-prompt"), ("--resume", "resume")):
        value = _input(env, name)
        if value:
            argv += [flag, value]
    if _input(env, "max-turns") and not _input(env, "max-turns").isdigit():
        raise ValueError("max-turns must be a whole number")
    return argv


def cli_environment(env: dict[str, str]) -> dict[str, str]:
    """The CLI's environment: the token as CARLEGID_TOKEN, the CLI package on PYTHONPATH."""
    child = {key: value for key, value in env.items() if not key.startswith("INPUT_")}
    token = _input(env, "token")
    if token:
        child["CARLEGID_TOKEN"] = token
    child["PYTHONPATH"] = os.pathsep.join(filter(None, [str(CLI_DIR), env.get("PYTHONPATH", "")]))
    return child


# --------------------------------------------------------------------------- #
# Output -> step outputs
# --------------------------------------------------------------------------- #

def parse_output(stdout: str, output_format: str) -> dict[str, str]:
    """result / json / conversation-id from what the CLI printed."""
    if output_format == "stream-json":
        text, conversation = "", ""
        for line in stdout.splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if not isinstance(event, dict):
                continue
            if event.get("type") == "token":
                text += str(event.get("text") or "")
            elif event.get("type") == "message_end":
                text = str((event.get("message") or {}).get("content") or text)
            elif event.get("type") == "conversation":
                conversation = str((event.get("conversation") or {}).get("id") or "")
        return {"result": text, "json": stdout.strip(), "conversation-id": conversation}
    lines = [line for line in stdout.splitlines() if line.strip()]
    try:
        final = json.loads(lines[-1]) if lines else {}
    except ValueError:
        final = {}
    if not isinstance(final, dict):
        final = {}
    return {"result": str(final.get("result") or ""), "json": json.dumps(final, ensure_ascii=False) if final else "",
            "conversation-id": str(final.get("conversation_id") or "")}


def write_outputs(path: str, outputs: dict[str, str]) -> None:
    """GITHUB_OUTPUT, every value with its own random delimiter (multi-line answers stay whole)."""
    with open(path, "a", encoding="utf-8") as handle:
        for name, value in outputs.items():
            delimiter = f"CARLEGID_{secrets.token_hex(8)}"
            handle.write(f"{name}<<{delimiter}\n{value}\n{delimiter}\n")


# --------------------------------------------------------------------------- #
# The step
# --------------------------------------------------------------------------- #

def main(env: dict[str, str] | None = None) -> int:
    env = dict(os.environ if env is None else env)
    try:
        argv = build_command(env)
    except ValueError as exc:
        print(f"::error::{exc}", file=sys.stderr)
        return 1
    context = _input(env, "context-file")
    stdin = Path(context).read_text(encoding="utf-8", errors="replace") if context else ""
    done = subprocess.run(argv, input=stdin, capture_output=True, text=True, env=cli_environment(env))
    sys.stderr.write(done.stderr)
    output_format = _input(env, "output-format", "json")
    outputs = {**parse_output(done.stdout, output_format), "exit-code": str(done.returncode)}
    print(outputs["result"] if output_format == "text" else outputs["json"])
    if env.get("GITHUB_OUTPUT"):
        write_outputs(env["GITHUB_OUTPUT"], outputs)
    if _input(env, "fail-on-error", "true").lower() == "false":
        return 0
    return done.returncode


if __name__ == "__main__":
    sys.exit(main())
