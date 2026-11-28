"""
The text views of `carlegid train | export | list-checkpoints` (carlegid_cli/training.py): the runs and the queue, one
run's checkpoints, a start or a queued start, an export's commands; any other answer as "key: value" lines. --json
prints the engine's answer unchanged instead.
"""

from __future__ import annotations

import json
from typing import Any


def _number(value: Any, digits: int = 4) -> str:
    if value is None or value == "":
        return "-"
    if isinstance(value, float):
        return f"{value:.{digits}g}"
    return str(value)


def _table(rows: list[list[str]]) -> str:
    widths = [max(len(row[column]) for row in rows) for column in range(len(rows[0]))]
    return "".join("  ".join(cell.ljust(width) for cell, width in zip(row, widths)).rstrip() + "\n" for row in rows)


def _pairs(answer: dict, skip: tuple[str, ...] = ()) -> str:
    lines = []
    for key, value in answer.items():
        if key in skip or value in (None, "", [], {}):
            continue
        if isinstance(value, list) and all(isinstance(item, str) for item in value):
            lines.append(f"{key}:" + "".join(f"\n  {item}" for item in value))
        elif isinstance(value, (dict, list)):
            lines.append(f"{key}: {json.dumps(value, ensure_ascii=False)}")
        else:
            lines.append(f"{key}: {value}")
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------- #
# Views
# --------------------------------------------------------------------------- #

def runs_view(state: dict) -> str:
    runs = state.get("runs") or []
    if not runs:
        text = "No fine-tuning runs yet.\n"
    else:
        rows = [["HANDLE", "STATUS", "STEP", "LOSS", "CHECKPOINTS", "LATEST"]]
        for run in runs:
            step = f"{_number(run.get('step'))}/{_number(run.get('total_steps'))}"
            marker = " *" if run.get("handle") == state.get("active") else ""
            rows.append([f"{run.get('handle')}{marker}", str(run.get("status") or "-"), step, _number(run.get("loss")),
                         str(len(run.get("checkpoints") or [])), str(run.get("latest_checkpoint") or "-")])
        text = _table(rows) + ("* = on the GPU now\n" if state.get("active") else "")
    queue = state.get("queue") or []
    if queue:
        text += "\nQueue (one run on the GPU at a time):\n" + _table(
            [["ID", "STATE", "NAME", "REASON"]]
            + [[str(item.get("id")), str(item.get("state") or "-"), str(item.get("name") or item.get("data") or "-"),
                str(item.get("reason") or "")] for item in queue])
    return text + "One run's export sources: carlegid list-checkpoints HANDLE\n"


def checkpoints_view(answer: dict) -> str:
    rows = answer.get("checkpoints") or []
    text = f"Export sources of {answer.get('handle')}:\n"
    if rows:
        best = answer.get("best")
        text += _table([["NAME", "STEP", "TRAIN LOSS", "EVAL LOSS", "SIZE MB", "TIME"]]
                       + [[f"{row.get('name')}{' (best)' if row.get('name') == best else ''}", _number(row.get("step")),
                           _number(row.get("train_loss")), _number(row.get("eval_loss")), _number(row.get("size_mb")),
                           str(row.get("time") or "-")] for row in rows])
    else:
        text += "  none yet\n"
    if not answer.get("best") and answer.get("best_reason"):
        text += f"Best: none ({answer['best_reason']})\n"
    options = answer.get("export") or {}
    if options.get("quantize"):
        text += f"GGUF types here: {', '.join(options['quantize'])}\n"
    return text + f"Export one: carlegid export {answer.get('handle')} --checkpoint NAME\n"


def start_view(answer: dict) -> str:
    if answer.get("queued"):
        entry = answer["queued"]
        return (f"Queued as {entry.get('id')}: the GPU is busy, the run starts by itself when it is free "
                "(carlegid list-checkpoints shows the queue).\n")
    return "Started.\n" + _pairs(answer.get("started") or {}, skip=("operation",))


def catalog_view(answer: dict) -> str:
    text = ""
    for title, key in (("Base models", "models"), ("Datasets", "datasets"), ("Saved configurations", "configs")):
        items = answer.get(key) or []
        text += f"{title}:\n" + ("".join(f"  {item.get('name')}  {item.get('path') or ''}".rstrip() + "\n"
                                         for item in items) or "  none\n")
    fields = answer.get("fields") or []
    if fields:
        text += "Hyperparameters (--set KEY=VALUE):\n" + "".join(
            f"  {field.get('name')} ({field.get('kind')}): {field.get('summary')}\n" for field in fields)
    return text


def render(args, answer: Any) -> str:
    if not isinstance(answer, dict):
        return f"{answer}\n"
    if args.command == "list-checkpoints":
        return checkpoints_view(answer) if args.handle else runs_view(answer)
    if args.command == "train" and getattr(args, "catalog", False):
        return catalog_view(answer)
    if "started" in answer or "queued" in answer:
        return start_view(answer)
    return _pairs(answer, skip=("operation",))
