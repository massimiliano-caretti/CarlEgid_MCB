"""
CA-6: a dataset described in LlamaFactory's dataset_info.json, read as an import (a mapping onto the importer's own
options, no other trainer): a recipe's `dataset: name` and its data folder become the same train.jsonl /
validation.jsonl folder any other import gives.

  entries(info_file)               the names it describes, each with what can be imported or why not
  read_entry(info_file, name)      (the source files, the options fields: format, mapping, tags); ValueError naming
                                   what this importer does not take

What maps (the dataset README of LlamaFactory 0.9.x):
  formatting alpaca (the default)  columns prompt -> instruction, query -> input, response -> output, system,
                                   history (earlier [instruction, answer] pairs)
  formatting sharegpt              columns messages -> the conversations column, system; tags role_tag, content_tag
                                   and the speaker names (user / assistant / system / observation / function); the
                                   OpenAI layout is sharegpt with role / content tags
  file_name                        a file or a folder next to dataset_info.json (the importer reads JSON, JSONL,
                                   CSV, TSV and Parquet)
What is refused, by name: a hub, script or cloud source without a local file (nothing is downloaded); ranking
(chosen / rejected) and kto_tag rows (CarlEgid's DPO / KTO read their own pair and label files: lora_dpo.pair_of,
lora_prefs.kto_row); images, videos and audios columns (the vision import reads its own folder layout); tools.
"""

from __future__ import annotations

import json
from pathlib import Path

INFO_FILE = "dataset_info.json"
REMOTE = ("hf_hub_url", "ms_hub_url", "script_url", "cloud_file_name", "om_hub_url")
ALPACA = {"prompt": "instruction", "query": "input", "response": "output", "system": "system", "history": "history"}
SHAREGPT = {"messages": "conversations", "system": "system"}
UNSUPPORTED_COLUMNS = {"chosen": "ranking pairs", "rejected": "ranking pairs", "kto_tag": "KTO labels",
                       "images": "images", "videos": "videos", "audios": "audio", "tools": "tool definitions"}


def _info(info_file: str | Path) -> tuple[Path, dict]:
    path = Path(info_file).expanduser()
    if path.is_dir():
        path = path / INFO_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ValueError(f"{path}: no such dataset_info.json") from None
    except json.JSONDecodeError as exc:
        raise ValueError(f"{path}: not JSON ({exc.msg}, line {exc.lineno})") from None
    if not isinstance(data, dict):
        raise ValueError(f"{path}: a JSON object of dataset names is expected")
    return path, data


def _problem(entry: dict) -> str:
    """Why this importer cannot take the entry ("" when it can)."""
    if not isinstance(entry, dict):
        return "not an object"
    if not entry.get("file_name"):
        remote = next((key for key in REMOTE if entry.get(key)), "")
        return f"{remote}: a remote source (nothing is downloaded); put the file next to dataset_info.json" if remote \
            else "no file_name"
    if entry.get("ranking"):
        return "ranking: preference pairs (use the DPO / ORPO / SimPO pair files of the training page)"
    formatting = str(entry.get("formatting") or "alpaca").lower()
    if formatting not in ("alpaca", "sharegpt"):
        return f"formatting {formatting!r}: alpaca or sharegpt only"
    columns = entry.get("columns") or {}
    unsupported = sorted({UNSUPPORTED_COLUMNS[key] for key in columns if key in UNSUPPORTED_COLUMNS})
    if unsupported:
        return f"columns for {', '.join(unsupported)}: not a text-only conversation dataset"
    known = ALPACA if formatting == "alpaca" else SHAREGPT
    unknown = sorted(set(columns) - set(known))
    if unknown:
        return f"columns {', '.join(unknown)}: not part of the {formatting} layout"
    return ""


def entries(info_file: str | Path) -> list[dict]:
    """Every name of the file: {"name", "formatting", "file", "problem"} ("" problem: it can be imported)."""
    _, data = _info(info_file)
    return [{"name": name, "formatting": str((entry or {}).get("formatting") or "alpaca") if isinstance(entry, dict)
             else "", "file": str(entry.get("file_name") or "") if isinstance(entry, dict) else "",
             "problem": _problem(entry)} for name, entry in data.items()]


def read_entry(info_file: str | Path, name: str) -> tuple[list[Path], dict]:
    """(the source files, ImportOptions fields: format, mapping, tags) of one name of dataset_info.json."""
    path, data = _info(info_file)
    if name not in data:
        known = ", ".join(sorted(data)[:12]) or "none"
        raise ValueError(f"{path.name}: no dataset named {name!r} (names: {known})")
    entry = data[name]
    problem = _problem(entry)
    if problem:
        raise ValueError(f"{name}: {problem}")
    folder = path.parent.resolve()
    source = (folder / str(entry["file_name"])).resolve()
    if not source.is_relative_to(folder):
        raise ValueError(f"{name}: file_name {entry['file_name']!r} leaves the folder of dataset_info.json")
    if not source.exists():
        raise ValueError(f"{name}: {source} does not exist")
    formatting = str(entry.get("formatting") or "alpaca").lower()
    columns = entry.get("columns") or {}
    if formatting == "alpaca":
        # no columns: LlamaFactory's defaults are the importer's own alpaca detection (instruction, input, output,
        # system, history when present); columns given: those, instruction and output defaulting to their names
        given = {ALPACA[key]: str(value) for key, value in columns.items()}
        mapping = {"instruction": "instruction", "output": "output", **given} if given else {}
        fields: dict = {"format": "alpaca", "mapping": mapping, "tags": {}}
    else:
        mapping = {"conversations": str(columns.get("messages") or "conversations")}
        if columns.get("system"):
            mapping["system"] = str(columns["system"])
        tags = {key: str(value) for key, value in (entry.get("tags") or {}).items()}
        fields = {"format": "sharegpt", "mapping": mapping, "tags": tags}
    return ([source], fields)


__all__ = ["entries", "read_entry"]
