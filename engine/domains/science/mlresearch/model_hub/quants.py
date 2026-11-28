"""
The quantisations a Hugging Face repository offers (UNS-9): its GGUF files grouped into choices.

  choices(files)   one choice per quantisation: the label read from the file name (Q4_K_M, IQ4_XS, UD-Q5_K_XL,
                   BF16...), its files (a split model "-00001-of-00003.gguf" is one choice of three files), the total
                   size, the bits per weight it means (when the parameter count is known), and its place in a
                   quality order (more bits = closer to the original); projector files (mmproj) are listed apart,
                   as what a vision model also needs
  weights(files)   the safetensors (or pickle) weight files of an unquantised repo, for the fine-tuning estimate

The label is only the file name's word: the GGUF header (read on request) says what the file really holds.
"""

from __future__ import annotations

import re
from collections import OrderedDict

SPLIT = re.compile(r"-(\d{5})-of-(\d{5})\.gguf$", re.IGNORECASE)
LABEL = re.compile(r"(?:^|[-_.])((?:UD-)?(?:I?Q\d(?:_[0-9A-Z]+)*|BF16|F16|F32|FP16|FP32|MXFP4(?:_MOE)?|TQ\d_\d))"
                   r"(?=[-_.]|$)", re.IGNORECASE)
NOMINAL_BITS = {"Q2": 2.6, "Q3": 3.5, "Q4": 4.6, "Q5": 5.5, "Q6": 6.6, "Q8": 8.5, "IQ1": 1.8, "IQ2": 2.4, "IQ3": 3.3,
                "IQ4": 4.3, "BF16": 16.0, "F16": 16.0, "FP16": 16.0, "F32": 32.0, "FP32": 32.0, "MXFP4": 4.25,
                "TQ1": 1.7, "TQ2": 2.1}


def label_of(name: str) -> str:
    stem = SPLIT.sub(".gguf", name.rsplit("/", 1)[-1])
    stem = stem[:-5] if stem.lower().endswith(".gguf") else stem
    found = LABEL.findall(stem)
    return found[-1].upper() if found else "GGUF"


def _family(label: str) -> str:
    bare = label.removeprefix("UD-")
    match = re.match(r"(I?Q\d|BF16|FP?16|FP?32|MXFP4|TQ\d)", bare)
    return match.group(1) if match else ""


def is_projector(name: str) -> bool:
    base = name.rsplit("/", 1)[-1].lower()
    return base.startswith("mmproj") or "-mmproj" in base or ".mmproj" in base or "projector" in base


def choices(files: list[dict], params: int = 0) -> dict:
    """{"choices": [...], "projectors": [...]} from the repo's file rows (name, size, sha256)."""
    groups: "OrderedDict[str, dict]" = OrderedDict()
    projectors = []
    for row in files:
        name = str(row.get("name") or "")
        if not name.lower().endswith(".gguf"):
            continue
        if is_projector(name):
            projectors.append({"name": name, "size": int(row.get("size") or 0), "label": label_of(name)})
            continue
        folder = name.rsplit("/", 1)[0] if "/" in name else ""
        label = label_of(name)
        key = f"{folder}|{label}|{SPLIT.sub('', name.rsplit('/', 1)[-1]) if SPLIT.search(name) else name}"
        group = groups.setdefault(key, {"label": label, "files": [], "size": 0, "parts": 0, "folder": folder})
        group["files"].append(name)
        group["size"] += int(row.get("size") or 0)
        match = SPLIT.search(name)
        group["parts"] = int(match.group(2)) if match else 1
    rows = []
    for group in groups.values():
        complete = len(group["files"]) >= group["parts"]
        family = _family(group["label"])
        bits = round(group["size"] * 8 / params, 2) if params else NOMINAL_BITS.get(family, 0.0)
        rows.append({**group, "files": sorted(group["files"]), "complete": complete, "bits": bits,
                     "bits_measured": bool(params)})
    rows.sort(key=lambda row: (-row["bits"], row["size"]))
    for rank, row in enumerate(rows):
        row["quality_rank"] = rank + 1
    return {"choices": rows, "projectors": sorted(projectors, key=lambda row: row["size"])}


def weights(files: list[dict]) -> dict:
    """The weight files of an unquantised repo: safetensors first, else the pickle-format ones (flagged)."""
    safetensors = [row for row in files if str(row.get("name", "")).endswith(".safetensors")]
    pickles = [row for row in files if str(row.get("name", "")).endswith((".bin", ".pt", ".pth", ".ckpt"))
               and "/" not in str(row.get("name", "")) and "training_args" not in str(row.get("name", ""))]
    chosen = safetensors or pickles
    return {"format": "safetensors" if safetensors else "pickle" if pickles else "",
            "files": [row["name"] for row in chosen], "size": sum(int(row.get("size") or 0) for row in chosen)}
