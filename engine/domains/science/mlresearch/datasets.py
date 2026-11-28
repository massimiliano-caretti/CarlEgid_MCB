"""
Datasets of an experiment: splits found, records read, train / validation / test LEAKAGE measured, a dataset card.

  splits()     the split files of a path: a folder with train / val(idation) / dev / test sub-folders or file names
               (Hugging Face hub layout data/train-*.parquet, save_to_disk folders train/data-*.arrow), or the files
               given explicitly
  records()    .jsonl / .json (a list of objects) / .csv / .tsv / .txt (one record per line) in CarlEgid's process;
               .parquet / .arrow / .feather go through the agent's Python with pyarrow (the tool converts them to a
               JSONL copy first: engine/sandbox/helpers/ml_engine.py to_jsonl)
  stream_records()  the .jsonl / .csv / .tsv records one at a time (bounded memory, the dataset import); a malformed
               JSON line is skipped and reported instead of stopping the read when a problems list is given
  leakage()    between every pair of splits and inside each split: EXACT duplicates (sha1 of the normalised text of
               the chosen fields: lower case, whitespace collapsed) and NEAR duplicates (MinHash of character
               5-shingles, LSH banding, every candidate pair verified with its true Jaccard similarity >= threshold)
  card()       a dataset card (Markdown): splits and sizes, fields and their types, missing values, label balance,
               the content hash of every split, duplicates and leakage, the licence read from the README front
               matter / LICENSE file

Everything is computed here; numbers are never estimated.
"""

from __future__ import annotations

import csv
import hashlib
import json
import re
from collections import Counter
from pathlib import Path
from itertools import islice
from typing import Any, Iterable, Iterator

import numpy as np

SPLIT_NAMES = {"train": "train", "training": "train", "val": "validation", "valid": "validation",
               "validation": "validation", "dev": "validation", "test": "test", "testing": "test", "eval": "test"}
TEXT_SUFFIXES = (".jsonl", ".ndjson", ".json", ".csv", ".tsv", ".txt")
ARROW_SUFFIXES = (".parquet", ".arrow", ".feather")
STREAMED_SUFFIXES = (".jsonl", ".ndjson", ".csv", ".tsv")
MAX_RECORDS = 2_000_000
MINHASH_PERMUTATIONS = 64
BANDS = 16
SHINGLE = 5
MAX_EXAMPLES = 10
_PRIME = (1 << 31) - 1                 # a*x + b stays below 2^63 for 31-bit values: exact in uint64


class DatasetError(ValueError):
    """The data cannot be read (the message says why)."""


def split_of(path: Path) -> str | None:
    for part in [path.stem.lower(), *[p.lower() for p in reversed(path.parent.parts[-3:])]]:
        for token in re.split(r"[^a-z]+", part):
            if token in SPLIT_NAMES:
                return SPLIT_NAMES[token]
    return None


def splits(path: str | Path, explicit: dict[str, str] | None = None) -> dict[str, list[Path]]:
    if explicit:
        return {name: [Path(p)] for name, p in explicit.items()}
    root = Path(path)
    if root.is_file():
        return {split_of(root) or root.stem: [root]}
    found: dict[str, list[Path]] = {}
    for file in sorted(root.rglob("*")):
        if not file.is_file() or file.suffix.lower() not in (*TEXT_SUFFIXES, *ARROW_SUFFIXES):
            continue
        if file.name in ("dataset_info.json", "state.json", "dataset_dict.json") or file.name.startswith("."):
            continue
        name = split_of(file.relative_to(root))
        if name:
            found.setdefault(name, []).append(file)
    if not found:
        raise DatasetError(f"{root}: no train / validation / test files found (name the splits explicitly)")
    return found


def records(path: Path, limit: int = MAX_RECORDS) -> list[dict]:
    suffix = path.suffix.lower()
    out: list[dict] = []
    if suffix in ARROW_SUFFIXES:
        raise DatasetError(f"{path.name}: {suffix} files are read through the agent's Python (pyarrow)")
    if suffix in STREAMED_SUFFIXES:
        out = list(islice(stream_records(path), limit))
    elif suffix == ".json":
        value = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        if isinstance(value, dict):
            value = next((v for v in value.values() if isinstance(v, list)), [value])
        out = [v if isinstance(v, dict) else {"value": v} for v in value[:limit]]
    elif suffix == ".txt":
        with path.open(encoding="utf-8", errors="replace") as handle:
            out = [{"text": line.rstrip("\n")} for line, _ in zip(handle, range(limit)) if line.strip()]
    else:
        raise DatasetError(f"{path.name}: unsupported dataset format")
    return out


def stream_records(path: Path, problems: list[tuple[int, str]] | None = None) -> Iterator[dict]:
    """
    The records of a .jsonl / .ndjson / .csv / .tsv file one at a time (records() reads them through this). A
    malformed JSON line raises DatasetError, or, with a `problems` list, is appended to it as (line, reason) and skipped.
    """
    suffix = path.suffix.lower()
    if suffix in (".jsonl", ".ndjson"):
        with path.open(encoding="utf-8", errors="replace") as handle:
            for number, line in enumerate(handle, 1):
                if not line.strip():
                    continue
                try:
                    value = json.loads(line)
                except ValueError as exc:
                    if problems is None:
                        raise DatasetError(f"{path.name}:{number}: invalid JSON ({exc})") from None
                    problems.append((number, f"invalid JSON ({exc})"))
                    continue
                yield value if isinstance(value, dict) else {"value": value}
    elif suffix in (".csv", ".tsv"):
        with path.open(encoding="utf-8", errors="replace", newline="") as handle:
            reader = csv.DictReader(handle, delimiter="\t" if suffix == ".tsv" else ",")
            try:
                for row in reader:
                    yield dict(row)
            except csv.Error as exc:             # a field over the csv limit, a NUL byte...
                raise DatasetError(f"{path.name}: unreadable table ({exc})") from None
    else:
        raise DatasetError(f"{path.name}: not a streamed format (.jsonl, .ndjson, .csv, .tsv)")


def _text(record: dict, fields: list[str] | None) -> str:
    if fields:
        missing = [f for f in fields if f not in record]
        if len(missing) == len(fields):
            raise DatasetError(f"none of the fields {fields} is in the records (fields: {', '.join(record)})")
        parts = [record.get(f) for f in fields]
    else:
        parts = [record[k] for k in sorted(record)]
    text = " ␟ ".join(json.dumps(p, ensure_ascii=False, sort_keys=True) if not isinstance(p, str) else p
                           for p in parts)
    return " ".join(text.lower().split())        # = re.sub(r"\s+", " ", ...).strip() on every code point, 5x faster


def _shingles(text: str) -> set[int]:
    if len(text) <= SHINGLE:
        return {hash(text) & 0xFFFFFFFF} if text else set()
    return {int.from_bytes(hashlib.blake2b(text[i:i + SHINGLE].encode(), digest_size=8).digest(), "little")
            for i in range(len(text) - SHINGLE + 1)}


def _minhash(shingles: set[int], a: np.ndarray, b: np.ndarray) -> np.ndarray:
    if not shingles:
        return np.full(a.size, _PRIME, dtype=np.uint64)
    values = np.fromiter(shingles, dtype=np.uint64, count=len(shingles)) % np.uint64(_PRIME)
    return ((a[:, None] * values[None, :] + b[:, None]) % np.uint64(_PRIME)).min(axis=1)


def _jaccard(x: set[int], y: set[int]) -> float:
    if not x and not y:
        return 1.0
    return len(x & y) / len(x | y)


def leakage(split_records: dict[str, list[dict]], fields: list[str] | None = None, near: bool = True,
            threshold: float = 0.8, seed: int = 1, max_near_records: int = 200_000) -> dict:
    """Exact and near duplicates inside each split and across every pair of splits."""
    texts = {name: [_text(r, fields) for r in recs] for name, recs in split_records.items()}
    digests = {name: [hashlib.sha1(t.encode()).hexdigest() for t in items] for name, items in texts.items()}
    result: dict[str, Any] = {"fields": fields or "all fields", "normalisation": "lower case, whitespace collapsed",
                              "sizes": {name: len(items) for name, items in texts.items()},
                              "within": {}, "across": {}}
    for name, items in digests.items():
        counts = Counter(items)
        extra = sum(c - 1 for c in counts.values() if c > 1)
        result["within"][name] = {"exact_duplicates": extra,
                                  "share_percent": round(100 * extra / max(1, len(items)), 3)}
    names = list(digests)
    for i, first in enumerate(names):
        for second in names[i + 1:]:
            seen = {d: index for index, d in enumerate(digests[first])}
            hits = [(seen[d], j) for j, d in enumerate(digests[second]) if d in seen]
            result["across"][f"{first} / {second}"] = {
                "exact_overlap": len(hits),
                "share_of_" + second + "_percent": round(100 * len(hits) / max(1, len(digests[second])), 3),
                "examples": [{first: a, second: b} for a, b in hits[:MAX_EXAMPLES]]}
    if near:
        total = sum(len(t) for t in texts.values())
        if total > max_near_records:
            result["near_duplicates"] = (f"skipped: {total} records (more than {max_near_records}); exact check only")
        else:
            result["near_threshold"] = threshold
            _near(texts, threshold, seed, result)
    leaks = sum(v["exact_overlap"] for v in result["across"].values()) + sum(
        v.get("near_overlap", 0) for v in result["across"].values())
    result["verdict"] = ("LEAKAGE: records of one split appear in another (exact or near): the evaluation is "
                         "optimistic until they are removed" if leaks else "no overlap between the splits")
    return result


def _near(texts: dict[str, list[str]], threshold: float, seed: int, result: dict) -> None:
    rng = np.random.default_rng(seed)
    a = rng.integers(1, _PRIME - 1, MINHASH_PERMUTATIONS, dtype=np.uint64)
    b = rng.integers(0, _PRIME - 1, MINHASH_PERMUTATIONS, dtype=np.uint64)
    rows = MINHASH_PERMUTATIONS // BANDS
    entries: list[tuple[str, int, set[int]]] = []
    buckets: dict[tuple, list[int]] = {}
    for name, items in texts.items():
        for index, text in enumerate(items):
            shingles = _shingles(text)
            signature = _minhash(shingles, a, b)
            position = len(entries)
            entries.append((name, index, shingles))
            for band in range(BANDS):
                key = (band, signature[band * rows:(band + 1) * rows].tobytes())
                buckets.setdefault(key, []).append(position)
    pairs: set[tuple[int, int]] = set()
    for members in buckets.values():
        if 1 < len(members) <= 500:
            for i, x in enumerate(members):
                for y in members[i + 1:]:
                    pairs.add((x, y) if x < y else (y, x))
    near_within: Counter = Counter()
    near_across: dict[str, list] = {}
    for x, y in pairs:
        (n1, i1, s1), (n2, i2, s2) = entries[x], entries[y]
        if s1 == s2:
            continue                                                         # exact: already counted
        similarity = _jaccard(s1, s2)
        if similarity < threshold:
            continue
        if n1 == n2:
            near_within[n1] += 1
        else:
            key = f"{n1} / {n2}" if f"{n1} / {n2}" in result["across"] else f"{n2} / {n1}"
            near_across.setdefault(key, []).append({n1: i1, n2: i2, "jaccard": round(similarity, 3)})
    for name in texts:
        result["within"][name]["near_duplicate_pairs"] = near_within.get(name, 0)
    for key, value in result["across"].items():
        found = near_across.get(key, [])
        value["near_overlap"] = len(found)
        value["near_examples"] = found[:MAX_EXAMPLES]
    result["near_method"] = (f"MinHash ({MINHASH_PERMUTATIONS} permutations of character {SHINGLE}-shingles, "
                             f"{BANDS} LSH bands), every candidate verified with its exact Jaccard similarity")


# --------------------------------------------------------------------------- #
# Card
# --------------------------------------------------------------------------- #

def field_profile(recs: list[dict], label: str | None = None) -> dict:
    fields: dict[str, Counter] = {}
    missing: Counter = Counter()
    for record in recs:
        for key, value in record.items():
            fields.setdefault(key, Counter())[type(value).__name__] += 1
            if value in (None, "", [], {}):
                missing[key] += 1
    profile = {"fields": {k: dict(v) for k, v in fields.items()},
               "missing": {k: missing.get(k, 0) for k in fields}}
    if label:
        counts = Counter(str(r.get(label)) for r in recs)
        profile["labels"] = dict(counts.most_common(30))
    return profile


def read_licence(folder: Path) -> dict:
    """The licence of a dataset / model folder: README.md YAML front matter "license:", or a LICENSE file."""
    from engine.domains.science.mlresearch.licences import classify

    found: dict[str, Any] = {}
    readme = folder / "README.md"
    if readme.is_file():
        text = readme.read_text(encoding="utf-8", errors="replace")
        match = re.match(r"---\s*\n(.*?)\n---", text, re.S)
        if match:
            import yaml

            try:
                front = yaml.safe_load(match.group(1)) or {}
            except yaml.YAMLError:
                front = {}
            if isinstance(front, dict) and front.get("license"):
                found = {"licence": front.get("license"), "source": "README.md front matter",
                         "licence_name": front.get("license_name"), "licence_link": front.get("license_link")}
    if not found:
        for name in ("LICENSE", "LICENSE.txt", "LICENSE.md", "LICENCE", "COPYING"):
            file = folder / name
            if file.is_file():
                found = {"licence": _licence_from_text(file.read_text(encoding="utf-8", errors="replace")),
                         "source": name}
                break
    if not found:
        return {"licence": None, "source": None, "class": "unknown",
                "note": "no licence found: treat it as all rights reserved until the licence is known"}
    return {**found, **classify(str(found["licence"]))}


def _licence_from_text(text: str) -> str:
    head = text[:3000].lower()
    for needle, name in (("apache license", "apache-2.0"), ("mit license", "mit"),
                         ("permission is hereby granted, free of charge", "mit"),
                         ("gnu affero general public license", "agpl-3.0"),
                         ("gnu lesser general public license", "lgpl-3.0"), ("gnu general public license", "gpl-3.0"),
                         ("creative commons attribution-noncommercial", "cc-by-nc-4.0"),
                         ("creative commons attribution-sharealike", "cc-by-sa-4.0"),
                         ("creative commons attribution", "cc-by-4.0"), ("bsd 3-clause", "bsd-3-clause"),
                         ("redistribution and use in source and binary forms", "bsd-3-clause"),
                         ("llama 3", "llama3"), ("gemma terms of use", "gemma"), ("openrail", "openrail")):
        if needle in head:
            return name
    return "custom (read the LICENSE file)"


def card(name: str, split_records: dict[str, list[dict]], split_files: dict[str, list[Path]],
         leak: dict | None = None, label: str | None = None, licence: dict | None = None) -> str:
    lines = [f"# Dataset card: {name}", "", "Generated by CarlEgid from the files (every number computed).", "",
             "## Splits", "", "| split | records | files | sha256 (content) |", "|---|---|---|---|"]
    from engine.domains.science.mlresearch.registry import data_hash

    for split, recs in split_records.items():
        files = split_files.get(split, [])
        digest = data_hash(files)[:16] if files else "-"
        lines.append(f"| {split} | {len(recs)} | {', '.join(f.name for f in files[:3])}"
                     f"{' ...' if len(files) > 3 else ''} | {digest} |")
    first = next(iter(split_records.values()), [])
    profile = field_profile(first, label)
    lines += ["", "## Fields (first split)", "", "| field | types | missing |", "|---|---|---|"]
    for key, types in profile["fields"].items():
        lines.append(f"| {key} | {', '.join(f'{t}: {c}' for t, c in types.items())} | {profile['missing'][key]} |")
    if label:
        lines += ["", f"## Label balance ({label})", ""]
        for split, recs in split_records.items():
            counts = Counter(str(r.get(label)) for r in recs)
            total = sum(counts.values()) or 1
            lines.append(f"- {split}: " + ", ".join(f"{k} {v} ({100 * v / total:.1f}%)"
                                                    for k, v in counts.most_common(12)))
    if leak:
        lines += ["", "## Duplicates and leakage", "", f"Normalisation: {leak['normalisation']}; fields: "
                  f"{leak['fields']}.", ""]
        for split, value in leak["within"].items():
            lines.append(f"- inside {split}: {value['exact_duplicates']} exact duplicates"
                         + (f", {value['near_duplicate_pairs']} near-duplicate pairs"
                            if "near_duplicate_pairs" in value else ""))
        for pair, value in leak["across"].items():
            lines.append(f"- {pair}: {value['exact_overlap']} exact" +
                         (f", {value['near_overlap']} near (Jaccard >= {leak.get('near_threshold')})"
                          if "near_overlap" in value else ""))
        lines += ["", f"Verdict: {leak['verdict']}."]
    lines += ["", "## Licence", ""]
    if licence and licence.get("licence"):
        lines.append(f"{licence['licence']} ({licence.get('class', 'unknown')}; source: {licence.get('source')}). "
                     f"{licence.get('summary', '')}")
    else:
        lines.append("Not found: treat the data as all rights reserved until its licence is known.")
    lines += ["", "## To fill in by the author", "", "- Motivation and intended use", "- Collection process and "
              "annotators", "- Known biases and limitations", "- Personal data and consent", ""]
    return "\n".join(lines)


def iter_records(paths: Iterable[Path], limit: int = MAX_RECORDS) -> list[dict]:
    out: list[dict] = []
    for path in paths:
        out.extend(records(path, limit - len(out)))
        if len(out) >= limit:
            break
    return out
