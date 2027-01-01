"""
One pass over the sources: rows read in order, the row range applied, each row converted and checked, exact
duplicates counted (or dropped), the split drawn, the row written and measured. Then the near-duplicate check and
the small fix-ups that need every row (the near drops, a validation split that came out empty).
"""

from __future__ import annotations

import time
from array import array
from collections import Counter
from dataclasses import dataclass, field
from itertools import chain, islice
from pathlib import Path

from engine.domains.science.mlresearch import datasets
from engine.domains.science.mlresearch.dataset_import import dedupe, formats, sources, tokens
from engine.domains.science.mlresearch.dataset_import.near_index import NearIndex
from engine.domains.science.mlresearch.dataset_import.options import ImportOptions, ImportOptionsError
from engine.domains.science.mlresearch.dataset_import.outputs import Reservoir, SplitFiles
from engine.domains.science.mlresearch.dataset_import.tally import Tally

SPLITS = ("train", "validation")
CHUNK_SHARE = 0.9                     # a document chunk aims at 90 % of max_seq (estimated), room for the template


@dataclass
class Converted:
    """What the pass produced (the rows themselves are in the split files)."""
    layout: formats.Layout
    tally: Tally
    writer: SplitFiles
    sample: list[dict]
    lengths: dict[str, array]
    counter: tokens.TokenCounter
    counter_note: str
    split_method: str
    dedupe: dict
    leak: dict
    timings: dict = field(default_factory=dict)


def chunk_size(options: ImportOptions) -> int:
    return options.chunk_chars or max(200, int(options.max_seq * tokens.CHARS_PER_TOKEN * CHUNK_SHARE))


def _layout(head: list[sources.Row], files: list[sources.SourceFile], options: ImportOptions) -> formats.Layout:
    kinds = {f.kind for f in files}
    if kinds == {sources.DOCUMENT}:
        if options.format not in ("auto", "text") or options.mapping:
            raise ImportOptionsError("documents become text records: format text, no column mapping")
        return formats.Layout("text", {"text": "text"}, "document text, cut at natural breaks", True)
    if len(kinds) > 1:
        raise ImportOptionsError("documents and tables in one import: import them separately")
    return formats.detect([row.record for row in head], options.format, options.mapping, options.tags)


class _Pass:
    def __init__(self, options: ImportOptions, folder: Path | None, given_split: bool) -> None:
        self.options, self.given_split = options, given_split
        self.tally = Tally()
        self.writer = SplitFiles(folder)
        self.sample = Reservoir(options.sample_size, options.seed)
        self.counter, self.counter_note = tokens.open_counter(options.tokenizer)
        self.lengths = {split: array("l") for split in SPLITS}
        self.pending: list[tuple[str, dict]] = []
        self.seen: dict[bytes, str] = {}
        self.exact = {"found": 0, "dropped": 0, "within": Counter(), "across": 0}
        self.lowest: tuple[float, int] | None = None   # the train row that moves when validation stays empty
        # the near index: one entry per kept row (its split, its line in that split, its id)
        self.near = NearIndex(options.near_threshold, folder=folder) if options.near_max_rows else None
        self.near_rows: list[tuple[str, int, str]] = []

    def add(self, row: sources.Row, layout: formats.Layout) -> None:
        example, reason, empty = formats.convert(row.record, layout, self.options.system_prompt,
                                                 self.options.keep_fields)
        self.tally.empty_turns += empty
        if example is None:
            self.tally.drop(reason, row.source, row.number)
            return
        norm = dedupe.normalised(dedupe.comparison_text(example))
        digest = dedupe.digest(norm)
        first = self.seen.get(digest)
        if first is not None:
            self.exact["found"] += 1
            if self.options.dedupe != "report":
                self.exact["dropped"] += 1
                self.tally.drop("exact duplicate", row.source, row.number)
                return
        score = dedupe.split_score(digest, self.options.seed)
        if self.given_split:
            split = "validation" if row.split == "validation" else "train"
        else:
            split = "validation" if score < self.options.validation_ratio else "train"
        if first is None:
            self.seen[digest] = split
        elif first == split:
            self.exact["within"][split] += 1
        else:
            self.exact["across"] += 1
        example = {"id": f"{row.source}:{row.number}", **example}
        position = self.writer.counts[split]
        if split == "train" and (self.lowest is None or score < self.lowest[0]):
            self.lowest = (score, position)
        self.writer.write(split, example)
        self.tally.kept += 1
        self.sample.offer(example)
        self.pending.append((split, example))
        if len(self.pending) >= tokens.BATCH:
            self.measure()
        if self.near is not None:
            if len(self.near) < self.options.near_max_rows:
                self.near.add(norm)
                self.near_rows.append((split, position, example["id"]))
            else:                                       # too many rows for the near check: freed
                self.near.close()
                self.near, self.near_rows = None, []

    def measure(self) -> None:
        if self.pending:
            for (split, _), length in zip(self.pending, self.counter.lengths([e for _, e in self.pending])):
                self.lengths[split].append(length)
            self.pending = []


def run(files: list[sources.SourceFile], options: ImportOptions, folder: Path | None, given_split: bool,
        arrow_python: str = "") -> Converted:
    started = time.perf_counter()
    work = _Pass(options, folder, given_split)
    stream = sources.rows(files, work.tally, chunk_size(options), options.end, arrow_python)
    head = list(islice(stream, formats.DETECT_SAMPLE))
    layout = _layout(head, files, options)
    try:
        for index, row in enumerate(chain(head, stream)):
            if options.end is not None and index >= options.end:
                work.tally.stopped_at_end = True
                break
            work.tally.read += 1
            if index < options.start:
                work.tally.before_start += 1
                continue
            work.add(row, layout)
        work.measure()
    finally:
        work.writer.close()
    timings = {"convert": round(time.perf_counter() - started, 3)}
    if not given_split:
        _fill_validation(work)
    started = time.perf_counter()
    try:
        near, pairs = _near(work)
    finally:
        if work.near is not None:
            work.near.close()
    timings["near"] = round(time.perf_counter() - started, 3)
    method = ("as given by the source's file names" if given_split else
              f"hash of each row's normalised content with seed {options.seed}, ratio {options.validation_ratio} "
              "(exact duplicates always share a split)")
    found = work.exact
    report = {"mode": options.dedupe, "normalisation": "lower case, whitespace collapsed (datasets.py)",
              "exact_found": found["found"], "exact_dropped": found["dropped"],
              "exact_kept_within": dict(found["within"]), "exact_kept_across_splits": found["across"], **near}
    if layout.kind == formats.TEXT_KIND:
        work.tally.warn("text-only rows ({\"text\"}): for continued pre-training (objective cpt: every token "
                        "learned, no chat template); the sft objective trains on chat messages. No question / answer "
                        "pair was invented.")
    return Converted(layout, work.tally, work.writer, sorted(work.sample.items, key=_order), work.lengths,
                     work.counter, work.counter_note, method, report, _leak(work, pairs), timings)


def _order(example: dict) -> tuple[str, int]:
    source, number = example["id"].rsplit(":", 1)        # "<file>:<number>"
    return source, int(number)


# --------------------------------------------------------------------------- #
# After the pass
# --------------------------------------------------------------------------- #

def _fill_validation(work: _Pass) -> None:
    """A ratio above 0 that left validation empty (a tiny dataset): the train row with the lowest score moves."""
    counts = work.writer.counts
    if work.options.validation_ratio <= 0 or counts["validation"] or counts["train"] < 2 or work.lowest is None:
        return
    position = work.lowest[1]
    work.writer.move_line(position, "train", "validation")
    work.lengths["validation"].append(work.lengths["train"].pop(position))
    for index, (split, line, row_id) in enumerate(work.near_rows):
        if split == "train" and line >= position:
            work.near_rows[index] = ("validation", 0, row_id) if line == position else ("train", line - 1, row_id)
    work.tally.warn("validation came out empty with this ratio: one row was moved there")


def _near(work: _Pass) -> tuple[dict, list[tuple[int, int, float]]]:
    """The near-duplicate part of the report and the pairs left in the data (the near drops applied)."""
    if work.near is None:
        if not work.options.near_max_rows:
            return {"near": "off (near_max_rows 0)"}, []
        reason = (f"skipped: {work.tally.kept} rows (more than near_max_rows {work.options.near_max_rows}); exact "
                  "check only")
        work.tally.warn(f"near-duplicate check {reason}")
        return {"near": reason}, []
    pairs = work.near.pairs()
    method = (f"one-permutation MinHash ({datasets.MINHASH_PERMUTATIONS} bins) of character {datasets.SHINGLE}-shingles "
              f"in {datasets.BANDS} LSH bands, every candidate verified with its exact Jaccard similarity >= "
              f"{work.options.near_threshold} (near_index.py)")
    if work.options.dedupe != "near":
        return {"near": method, "near_found": len(pairs), "near_dropped": 0}, pairs
    drops = dedupe.near_drops(pairs)
    for split in SPLITS:
        lines = {work.near_rows[i][1] for i in drops if work.near_rows[i][0] == split}
        if lines:
            work.writer.remove_lines(split, lines)
            work.lengths[split] = array("l", (n for i, n in enumerate(work.lengths[split]) if i not in lines))
    gone = {work.near_rows[i][2] for i in drops}
    work.sample.items = [e for e in work.sample.items if e["id"] not in gone]
    for index in sorted(drops):
        source, number = work.near_rows[index][2].rsplit(":", 1)
        work.tally.drop("near duplicate", source, int(number))
    work.tally.kept -= len(drops)
    return {"near": method, "near_found": len(pairs), "near_dropped": len(drops)}, []


def _leak(work: _Pass, pairs: list[tuple[int, int, float]]) -> dict:
    """datasets.leakage()'s result shape (what datasets.card() prints) for the final splits."""
    counts = work.writer.counts
    within = {split: {"exact_duplicates": work.exact["within"][split],
                      "share_percent": round(100 * work.exact["within"][split] / max(1, counts[split]), 3)}
              for split in SPLITS}
    across = {"exact_overlap": work.exact["across"],
              "share_of_validation_percent": round(100 * work.exact["across"] / max(1, counts["validation"]), 3),
              "examples": []}
    leak = {"fields": ["text"], "normalisation": "lower case, whitespace collapsed", "sizes": dict(counts),
            "within": within, "across": {"train / validation": across}}
    if work.near is None:
        leak["near_duplicates"] = "skipped: exact check only"
    else:
        rows = work.near_rows
        crossing = [(x, y, j) for x, y, j in pairs if rows[x][0] != rows[y][0]]
        for split in SPLITS:
            within[split]["near_duplicate_pairs"] = sum(1 for x, y, _ in pairs if rows[x][0] == rows[y][0] == split)
        across["near_overlap"] = len(crossing)
        across["near_examples"] = [{rows[x][0]: rows[x][1], rows[y][0]: rows[y][1], "jaccard": j}
                                   for x, y, j in crossing[:10]]
        leak["near_threshold"] = work.options.near_threshold
    leaks = work.exact["across"] + across.get("near_overlap", 0)
    leak["verdict"] = ("LEAKAGE: records of one split appear in another (exact or near): the evaluation is optimistic "
                       "until they are removed" if leaks else "no overlap between the splits")
    return leak
