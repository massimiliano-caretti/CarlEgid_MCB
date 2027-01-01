"""
Public benchmark adapters of Argus (docs/ARGUS.md section 8; the data lives OUTSIDE the repository, in
<data>/eval/argus_public/<dataset>/ with its README.txt: source, licence, date).

  load(dataset, folder)        rows {id, dataset, lang, text, gold: [dataset labels], control: bool}
                                 logic          LOGIC test split (Jin et al. 2022), one fallacy per sentence
                                 logic_climate  LogicClimate test (climate-news passages)
                                 mafalda        MAFALDA gold standard (Helwe et al. 2024), spans; "nothing" = control
                                 ptc            SemEval-2020 Task 11 PTC (Da San Martino et al. 2020), one row per
                                                article line, its span labels (task 2 files); a line no span
                                                touches = control
                                 semeval2023    SemEval-2023 Task 3 subtask 3 (Piskorski et al. 2023), one row per
                                                paragraph line, English and Italian only (Argus's lexicons); a line
                                                with no technique = control
  label_map()                  eval/argus/public_label_map.json: dataset label -> Argus ids that count as finding it
  sample(rows, size, seed)     stratified by gold label (controls a stratum of their own), seeded, reproducible
  score(results, dataset)      per dataset label TP / FP / FN, precision, recall; controls' false alarms; the labels
                               no Argus technique maps to (counted, never a hit)

A prediction of label L = any detected technique (confidence >= min_confidence) in L's mapped set. A control is a
FALSE ALARM when its score reaches the threshold (20) or a model finding reaches min_confidence (0.45 = medium).
"""

from __future__ import annotations

import csv
import json
import random
import re
from collections import Counter, defaultdict
from functools import cache
from pathlib import Path

MAP_FILE = Path(__file__).resolve().parents[4] / "eval" / "argus" / "public_label_map.json"
DATASETS = ("logic", "logic_climate", "mafalda", "ptc", "semeval2023")
LANGUAGES = ("en", "it")                         # SemEval-2023 has nine; Argus's lexical layer reads two
# PTC's 18 original technique names -> the 14 merged classes of the task 2 release (the label map's keys)
PTC_MERGED = {"Bandwagon": "Bandwagon,Reductio_ad_hitlerum", "Reductio_ad_hitlerum": "Bandwagon,Reductio_ad_hitlerum",
              "Whataboutism": "Whataboutism,Straw_Men,Red_Herring", "Straw_Men": "Whataboutism,Straw_Men,Red_Herring",
              "Red_Herring": "Whataboutism,Straw_Men,Red_Herring"}
SEMEVAL_LANG = {"english": "en", "italian": "it", "en": "en", "it": "it"}
QUESTION = re.compile(r"\s*This is an example of what kind of logical fallacy\?\s*$", re.IGNORECASE)
CONTROL = "(control)"


@cache
def label_map() -> dict:
    data = json.loads(MAP_FILE.read_text(encoding="utf-8"))
    for name, entry in list(data.items()):
        if isinstance(entry, dict) and entry.get("same_as"):
            data[name] = data[entry["same_as"]]
    return data


def default_folder(settings=None) -> Path:
    if settings is not None:
        return Path(settings.paths.data_dir) / "eval" / "argus_public"
    return Path(__file__).resolve().parents[4] / "data" / "eval" / "argus_public"


def _csv(path: Path) -> list[dict]:
    previous = csv.field_size_limit(10_000_000)          # process-wide: put back, other readers rely on the default
    try:
        with path.open(encoding="utf-8", newline="") as handle:
            return list(csv.DictReader(handle))
    finally:
        csv.field_size_limit(previous)


def load(dataset: str, folder: Path) -> list[dict]:
    if dataset == "logic":
        rows = []
        for index, row in enumerate(_csv(folder / "logic" / "edu_test.csv")):
            text = QUESTION.sub("", str(row.get("source_article") or "")).strip().strip("'\"").strip()
            if text and row.get("updated_label"):
                rows.append({"id": f"logic-{index}", "dataset": dataset, "lang": "en", "text": text,
                             "gold": [row["updated_label"].strip()], "control": False})
        return rows
    if dataset == "logic_climate":
        rows = []
        for index, row in enumerate(_csv(folder / "logic" / "climate_test.csv")):
            labels = [part.strip() for part in str(row.get("logical_fallacies") or "").split(",") if part.strip()]
            text = str(row.get("source_article") or "").strip()
            if text and labels:
                rows.append({"id": f"climate-{index}", "dataset": dataset, "lang": "en", "text": text,
                             "gold": labels, "control": False})
        return rows
    if dataset == "mafalda":
        rows = []
        lines = (folder / "mafalda" / "gold_standard_dataset.jsonl").read_text(encoding="utf-8").splitlines()
        for index, line in enumerate(lines):
            if not line.strip():
                continue
            item = json.loads(line)
            labels = sorted({str(span[2]) for span in item.get("labels") or [] if len(span) >= 3} - {"nothing"})
            rows.append({"id": f"mafalda-{index}", "dataset": dataset, "lang": "en", "text": str(item["text"]).strip(),
                         "gold": labels, "control": not labels})
        return rows
    if dataset == "ptc":
        return _ptc(folder / "ptc")
    if dataset == "semeval2023":
        return _semeval2023(folder / "semeval2023")
    raise ValueError(f"unknown public dataset {dataset!r} (known: {', '.join(DATASETS)})")


def _lines(text: str) -> list[tuple[int, int, str]]:
    """(start, end, line) of every line of an article, offsets in the whole text."""
    out, start = [], 0
    for line in text.split("\n"):
        out.append((start, start + len(line), line))
        start += len(line) + 1
    return out


def _ptc(root: Path) -> list[dict]:
    """Every *.labels file with 4 tab columns (article id, technique, start, end; task 2 format) next to the
    article<ID>.txt files found anywhere under root (train / dev folders as released). Task 1 files (3 columns, no
    technique) are skipped. Each non-empty line of an article is one row with the techniques of the spans that
    overlap it."""
    articles = {path.stem.removeprefix("article"): path for path in root.rglob("article*.txt")}
    spans: dict[str, list[tuple[str, int, int]]] = defaultdict(list)
    for path in sorted(root.rglob("*.labels")):
        for raw in path.read_text(encoding="utf-8").splitlines():
            parts = raw.split("\t")
            if len(parts) == 4 and parts[2].isdigit() and parts[3].isdigit():
                label = PTC_MERGED.get(parts[1].strip(), parts[1].strip())
                spans[parts[0].strip()].append((label, int(parts[2]), int(parts[3])))
    rows = []
    for article in sorted(spans):
        if article not in articles:
            continue
        text = articles[article].read_text(encoding="utf-8")
        for number, (start, end, line) in enumerate(_lines(text), 1):
            if not line.strip():
                continue
            labels = sorted({label for label, a, b in spans[article] if a < end and b > start})
            rows.append({"id": f"ptc-{article}-{number}", "dataset": "ptc", "lang": "en", "text": line.strip(),
                         "gold": labels, "control": not labels})
    return rows


def _semeval2023(root: Path) -> list[dict]:
    """data/<language>/<split>-labels-subtask-3.txt (article id, line number from 1, comma list of techniques) and
    the article<ID>.txt files of <split>-articles-subtask-3 beside it; English and Italian only."""
    rows = []
    for path in sorted(root.rglob("*-labels-subtask-3.txt")):
        lang = SEMEVAL_LANG.get(path.parent.name.lower())
        if lang not in LANGUAGES:
            continue
        articles = path.parent / path.name.replace("-labels-subtask-3.txt", "-articles-subtask-3")
        cache_text: dict[str, list[str]] = {}
        for raw in path.read_text(encoding="utf-8").splitlines():
            parts = raw.split("\t")
            if len(parts) < 2 or not parts[1].strip().isdigit():
                continue
            article, number = parts[0].strip(), int(parts[1])
            if article not in cache_text:
                file = articles / f"article{article}.txt"
                cache_text[article] = file.read_text(encoding="utf-8").split("\n") if file.exists() else []
            lines = cache_text[article]
            text = lines[number - 1].strip() if 0 < number <= len(lines) else ""
            if not text:
                continue
            labels = sorted({part.strip() for part in (parts[2] if len(parts) > 2 else "").split(",") if part.strip()})
            rows.append({"id": f"semeval2023-{lang}-{article}-{number}", "dataset": "semeval2023", "lang": lang,
                         "text": text, "gold": labels, "control": not labels})
    return rows


def sample(rows: list[dict], size: int, seed: int = 7) -> list[dict]:
    """About `size` rows, every gold label (and the controls) represented in proportion, at least one each."""
    if size <= 0 or size >= len(rows):
        return list(rows)
    strata: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        strata[CONTROL if row["control"] else row["gold"][0]].append(row)
    generator = random.Random(seed)
    keys = sorted(strata)
    exact = {key: size * len(strata[key]) / len(rows) for key in keys}
    quota = {key: max(1, int(exact[key])) for key in keys}               # largest remainder, one each at least
    for key in sorted(keys, key=lambda k: exact[k] - int(exact[k]), reverse=True):
        if sum(quota.values()) >= size:
            break
        if quota[key] < len(strata[key]):
            quota[key] += 1
    chosen: list[dict] = []
    for key in keys:
        items = strata[key][:]
        generator.shuffle(items)
        chosen += items[:quota[key]]
    generator.shuffle(chosen)
    return chosen


def predicted(report: dict, mapping: dict, min_confidence: float) -> set[str]:
    found = {row["id"] for row in report["detected_techniques"] if row["confidence"] >= min_confidence}
    return {label for label, ids in mapping.items() if ids and found & set(ids)}


def score(results: list, dataset: str, min_confidence: float = 0.45, threshold: int = 20) -> dict:
    mapping = label_map()[dataset]["labels"]
    counts: dict[str, Counter] = defaultdict(Counter)
    controls, alarms, hits, texts = 0, 0, 0, 0
    unmapped = Counter()
    for row, report in results:
        guess = predicted(report, mapping, min_confidence)
        if row["control"]:
            controls += 1
            model_findings = [r for r in report["detected_techniques"]           # a rule signal alone is judged
                              if r["confidence"] >= min_confidence and r["source"] == "model"]   # by the score
            alarms += 1 if report["overall_manipulation_score"] >= threshold or model_findings else 0
            for label in guess:
                counts[label]["fp"] += 1
            continue
        texts += 1
        gold = set(row["gold"])
        unmapped.update(label for label in gold if not mapping.get(label))
        hits += 1 if guess & gold else 0
        for label in gold | guess:
            if not mapping.get(label):
                continue
            counts[label]["tp" if label in gold and label in guess else "fp" if label in guess else "fn"] += 1
    total = Counter()
    for value in counts.values():
        total.update(value)

    def prf(c: Counter) -> dict:
        p = c["tp"] / (c["tp"] + c["fp"]) if c["tp"] + c["fp"] else None
        r = c["tp"] / (c["tp"] + c["fn"]) if c["tp"] + c["fn"] else None
        return {"tp": c["tp"], "fp": c["fp"], "fn": c["fn"], "precision": None if p is None else round(p, 3),
                "recall": None if r is None else round(r, 3)}

    return {"dataset": dataset, "texts": texts, "min_confidence": min_confidence, "micro": prf(total),
            "per_label": {label: prf(c) for label, c in sorted(counts.items())},
            "texts_with_a_correct_label": hits, "hit_rate": round(hits / texts, 3) if texts else None,
            "controls": {"texts": controls, "false_alarms": alarms,
                         "false_alarm_rate": round(alarms / controls, 3) if controls else None},
            "gold_labels_unmapped": dict(unmapped)}


def coverage(dataset: str, rows: list[dict]) -> dict:
    """How many gold labels (and label occurrences) of the rows the map covers."""
    mapping = label_map()[dataset]["labels"]
    occurrences = Counter(label for row in rows for label in row["gold"])
    mapped = {label for label in occurrences if mapping.get(label)}
    return {"labels": len(occurrences), "mapped_labels": len(mapped),
            "occurrences": sum(occurrences.values()),
            "mapped_occurrences": sum(n for label, n in occurrences.items() if label in mapped),
            "unmapped": sorted(set(occurrences) - mapped), "not_in_map": sorted(set(occurrences) - set(mapping)),
            "controls": sum(1 for row in rows if row["control"])}
