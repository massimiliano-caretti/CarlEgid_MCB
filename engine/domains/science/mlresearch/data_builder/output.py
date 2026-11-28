"""
The output of a recipe: each kept row mapped to one example in the format the recipe chose, then the whole run turned
into a training-ready dataset BY THE DATASET IMPORTER (dataset_import.import_dataset), so the folder is exactly an
import's: train.jsonl / validation.jsonl, sample.md (read before the first training: I213 F1), DATASET_CARD.md,
manifest.json, import_report.json, in a NEW folder of the training datasets (an existing one is never written into or
replaced), with the importer's split, token preview and exact / near dedupe of the final examples. Each example keeps
its provenance ("meta", ImportOptions.keep_fields); recipe.yaml beside it says what made the dataset.

  messages         system / user / assistant templates, or a list of {role, content} turns
  alpaca           instruction / input / output (+ system)
  prompt_response  prompt / response (+ system)
  text             text: plain text for continued pre-training (the importer warns that it is not chat data)
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterator

from engine.domains.science.mlresearch.data_builder import templates
from engine.domains.science.mlresearch.data_builder.recipe import OUTPUT_FIELDS, dump

RECORDS = "records.jsonl"
RECIPE_FILE = "recipe.yaml"
META = "meta"


def record_of(spec: dict, context: dict) -> dict:
    """The example of one row (its templates rendered with the row's values)."""
    form = spec["format"]
    if form == "messages" and isinstance(spec.get("messages"), list):
        turns = [{"role": t["role"], "content": templates.render(t["content"], context)} for t in spec["messages"]]
        return {"messages": [t for t in turns if t["role"] != "system" or t["content"].strip()]}
    rendered = {key: templates.render(spec[key], context) for key in OUTPUT_FIELDS[form]
                if isinstance(spec.get(key), str)}
    if form == "messages":
        turns = [{"role": "system", "content": rendered.get("system", "")},
                 {"role": "user", "content": rendered["user"]}, {"role": "assistant", "content": rendered["assistant"]}]
        return {"messages": [t for t in turns if t["role"] != "system" or t["content"].strip()]}
    if form == "alpaca":
        return {"instruction": rendered["instruction"], "input": rendered.get("input", ""),
                "output": rendered["output"], **({"system": rendered["system"]} if rendered.get("system") else {})}
    if form == "prompt_response":
        return {"prompt": rendered["prompt"], "response": rendered["response"],
                **({"system": rendered["system"]} if rendered.get("system") else {})}
    return {"text": rendered["text"]}


# --------------------------------------------------------------------------- #
# The dataset
# --------------------------------------------------------------------------- #

def write_records(journal: Iterator[dict], path: Path) -> int:
    """The kept rows' examples, streamed from the run's journal into records.jsonl; how many."""
    count = 0
    with path.open("w", encoding="utf-8") as handle:
        for row in journal:
            if row.get("kept") and row.get("record"):
                handle.write(json.dumps(row["record"], ensure_ascii=False) + "\n")
                count += 1
    return count


def import_options(recipe: dict) -> Any:
    from engine.domains.science.mlresearch.dataset_import import ImportOptions

    spec = recipe["output"]
    return ImportOptions(format=spec["format"], validation_ratio=float(spec["validation_ratio"]),
                         seed=int(recipe["seed"]),
                         dedupe=spec["dedupe"], near_threshold=float(spec["near_threshold"]),
                         sample_size=int(spec["sample_size"]), max_seq=int(spec["max_seq"]),
                         name=spec["name"] or recipe["name"] or "synthetic", keep_fields=(META,))


def finalise(records: Path, recipe: dict, datasets_root: Path) -> dict:
    """records.jsonl -> a NEW dataset folder through the importer; returns its folder and the import's report."""
    from engine.domains.science.mlresearch.dataset_import import import_dataset
    from engine.domains.science.mlresearch.dataset_import.outputs import write_text

    result = import_dataset(records, import_options(recipe), root=datasets_root)
    folder = Path(result.folder)
    if result.written:
        write_text(folder / RECIPE_FILE, dump(recipe))
    report = result.report
    return {"folder": str(folder), "cached": result.cached, "rows": report["rows"], "splits": report["splits"],
            "dedupe": report["dedupe"], "warnings": report["warnings"], "tokens": report.get("tokens") or {}}
