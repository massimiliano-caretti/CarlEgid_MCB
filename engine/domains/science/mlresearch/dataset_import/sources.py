"""
The sources of an import read as one stream of rows, with bounded memory where the format allows it.

  tables     .jsonl / .ndjson / .csv / .tsv streamed (datasets.stream_records); .json through datasets.records (a JSON
             array is parsed whole); one chat message per line joined into one chat per conversation (message_lines);
             .parquet streamed by batches with pyarrow in this Python, or, without it, converted by the ML helper
             (engine/sandbox/helpers/ml_engine.py to_jsonl) in a Python that has it
  documents  .pdf / .docx / .txt / .md and the other prose formats of DOCUMENT_SUFFIXES, read by CarlEgid's document
             readers (engine/knowledge/loaders/documents): the text joined and cut into text records at natural breaks
A folder is read whole (sorted); its files named train / validation / test keep that split (datasets.split_of).
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from engine.domains.science.mlresearch import datasets
from engine.domains.science.mlresearch.dataset_import import message_lines
from engine.domains.science.mlresearch.dataset_import.tally import Tally

RECORDS, DOCUMENT = "records", "document"
TABLE_SUFFIXES = (*datasets.STREAMED_SUFFIXES, ".json", *datasets.ARROW_SUFFIXES)
# Prose documents read by CarlEgid's document readers (images, mail, slides... are not training text)
DOCUMENT_SUFFIXES = (".pdf", ".docx", ".odt", ".rtf", ".txt", ".md", ".markdown", ".rst", ".tex", ".html", ".htm",
                     ".epub")
SKIPPED_NAMES = ("dataset_info.json", "state.json", "dataset_dict.json", "import_report.json", "manifest.json")
ARROW_BATCH = 4096
HELPER_TIMEOUT_S = 3600


class ImportSourceError(ValueError):
    """A source cannot be read (the message says why and, for a missing package, what would read it)."""


@dataclass(frozen=True)
class SourceFile:
    path: Path
    kind: str                     # RECORDS | DOCUMENT
    split: str = ""               # "train" / "validation" / "test" when the file's name says so (folders only)


@dataclass
class Row:
    source: str                   # the file's name, for the report
    number: int                   # 1-based record (or text chunk) number in its file
    split: str
    record: dict


# --------------------------------------------------------------------------- #
# Which files
# --------------------------------------------------------------------------- #

def _kind(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix in TABLE_SUFFIXES:
        return RECORDS
    if suffix not in DOCUMENT_SUFFIXES:
        return ""
    from engine.knowledge.loaders.documents.registry import is_supported_document

    return DOCUMENT if is_supported_document(path) else ""


def resolve(source: str | Path | list) -> list[SourceFile]:
    """The files of a source: one file, a list of files, or a folder (sorted, hidden files left out)."""
    items = [Path(s).expanduser() for s in source] if isinstance(source, (list, tuple)) else [Path(source).expanduser()]
    found: list[SourceFile] = []
    for item in items:
        if item.is_file():
            kind = _kind(item)
            if not kind:
                raise ImportSourceError(f"{item.name}: not a dataset or document format CarlEgid reads")
            found.append(SourceFile(item.resolve(), kind))
        elif item.is_dir():
            for file in sorted(item.rglob("*")):
                relative = file.relative_to(item)
                if not file.is_file() or any(p.startswith(".") for p in relative.parts) or file.name in SKIPPED_NAMES:
                    continue
                kind = _kind(file)
                if kind:
                    split = datasets.split_of(relative) if kind == RECORDS else None
                    found.append(SourceFile(file.resolve(), kind, split or ""))
        else:
            raise ImportSourceError(f"{item}: no such file or folder")
    if not found:
        raise ImportSourceError(f"{', '.join(map(str, items))}: no dataset or document file found")
    return found


# --------------------------------------------------------------------------- #
# Rows
# --------------------------------------------------------------------------- #

def rows(files: list[SourceFile], tally: Tally, chunk_chars: int, row_limit: int | None = None,
         arrow_python: str = "") -> Iterator[Row]:
    """Every record of every file in order; malformed lines and document warnings go to the tally."""
    for file in files:
        name = file.path.name
        if file.kind == DOCUMENT:
            records = _document_records(file.path, chunk_chars, tally)
        elif file.path.suffix.lower() in datasets.ARROW_SUFFIXES:
            records = _arrow_records(file.path, row_limit, arrow_python)
        else:
            records = _table_records(file.path, tally)
        for number, record in enumerate(records, 1):
            yield Row(name, number, file.split, record)


def _table_records(path: Path, tally: Tally) -> Iterator[dict]:
    """The file's records; one chat message per line (a chat export) joined per conversation (message_lines.py)."""
    yield from message_lines.grouped(_file_records(path, tally))


def _file_records(path: Path, tally: Tally) -> Iterator[dict]:
    try:
        if path.suffix.lower() == ".json":
            yield from datasets.records(path)
            return
        problems: list[tuple[int, str]] = []
        for record in datasets.stream_records(path, problems):
            yield record
            if problems:
                _malformed(problems, path, tally)
        _malformed(problems, path, tally)
    except (datasets.DatasetError, ValueError) as exc:
        raise ImportSourceError(f"{path.name}: {exc}") from None


def _malformed(problems: list[tuple[int, str]], path: Path, tally: Tally) -> None:
    for line, reason in problems:
        tally.drop("malformed line: " + reason.split(" (")[0], path.name, line, unit="line")
    problems.clear()


# --------------------------------------------------------------------------- #
# Parquet / Arrow
# --------------------------------------------------------------------------- #

def _arrow_records(path: Path, row_limit: int | None, arrow_python: str) -> Iterator[dict]:
    if importlib.util.find_spec("pyarrow") is not None:
        yield from _arrow_here(path)
        return
    if not arrow_python:
        raise ImportSourceError(f"{path.name}: reading {path.suffix} needs pyarrow, not installed in this Python; give "
                                "arrow_python (the training Python, mlresearch.python, has it)")
    with tempfile.TemporaryDirectory(prefix="carlegid_arrow_") as folder:
        converted = _helper_to_jsonl(path, Path(folder), row_limit, arrow_python)
        yield from datasets.stream_records(converted)


def _arrow_here(path: Path) -> Iterator[dict]:
    import pyarrow as pa
    import pyarrow.feather as feather
    import pyarrow.parquet as pq

    if path.suffix.lower() == ".parquet":
        batches = pq.ParquetFile(path).iter_batches(batch_size=ARROW_BATCH)      # one batch in memory at a time
    elif path.suffix.lower() == ".feather":
        batches = feather.read_table(path, memory_map=True).to_batches(ARROW_BATCH)
    else:
        with pa.memory_map(str(path)) as handle:
            try:
                table = pa.ipc.open_stream(handle).read_all()
            except pa.ArrowInvalid:
                handle.seek(0)
                table = pa.ipc.open_file(handle).read_all()
        batches = table.to_batches(ARROW_BATCH)
    for batch in batches:
        yield from batch.to_pylist()


def _helper_to_jsonl(path: Path, folder: Path, row_limit: int | None, python: str) -> Path:
    """The ML helper's to_jsonl in `python` (network not needed, writes only into `folder`): the JSONL copy."""
    from engine.domains.science.mlresearch import HELPER, MARKER

    request = {"operation": "to_jsonl", "args": {"paths": [str(path)], "max_rows": row_limit or 0},
               "outputs": str(folder)}
    try:
        done = subprocess.run([python, "-I", str(HELPER), json.dumps(request)], capture_output=True, text=True,
                              timeout=HELPER_TIMEOUT_S, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ImportSourceError(f"{path.name}: the Python {python} could not convert it ({exc})") from None
    for line in reversed(done.stdout.splitlines()):
        if line.startswith(MARKER):
            answer = json.loads(line[len(MARKER):])
            if answer.get("ok"):
                return Path(answer["result"][0]["jsonl"])
            raise ImportSourceError(f"{path.name}: {answer.get('error') or 'not converted'}")
    raise ImportSourceError(f"{path.name}: the Python {python} gave no answer (exit {done.returncode}): "
                            f"{(done.stderr or done.stdout).strip()[-400:]}")


# --------------------------------------------------------------------------- #
# Documents
# --------------------------------------------------------------------------- #

def _document_records(path: Path, chunk_chars: int, tally: Tally) -> Iterator[dict]:
    from engine.knowledge.loaders.documents.registry import load_document_full

    try:
        document = load_document_full(path)
    except Exception as exc:              # noqa: BLE001 - any reader failure is told, never a crash of the import
        raise ImportSourceError(f"{path.name}: cannot read its text ({exc})") from None
    if document.pages_without_text:
        tally.warn(f"{path.name}: {len(document.pages_without_text)} page(s) without a text layer (scanned?) were "
                   "not imported")
    text = "\n\n".join(section.text.strip() for section in document.sections if section.text.strip())
    if not text:
        tally.warn(f"{path.name}: no readable text")
    for piece in chunk_text(text, chunk_chars):
        yield {"text": piece}


def chunk_text(text: str, size: int) -> Iterator[str]:
    """Pieces of at most `size` characters, cut at a blank line, a line end or a sentence end; no overlap (an
    overlap would train the same text twice)."""
    from engine.knowledge.text_chunker import _split_point

    text = text.strip()
    while text:
        cut = len(text) if len(text) <= size else _split_point(text, size)
        piece, text = text[:cut].strip(), text[cut:].lstrip()
        if piece:
            yield piece
