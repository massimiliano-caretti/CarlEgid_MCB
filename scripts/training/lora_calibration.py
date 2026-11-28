"""
UNS-7 / I213 E1: the calibration text of an importance matrix (lora_imatrix.py), offline only. By default the run's
own training data (<data_dir>/train.jsonl of plan.json): each row's messages as plain text (role, content, tool
calls), rows in file order until MAX_BYTES; or a local text file the owner names (read as it is, MAX_FILE_BYTES at
most). Nothing is downloaded. The text's sha256 is half of the imatrix cache key.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

MAX_BYTES = 400_000                    # ~100k tokens: ~200 chunks of 512, the usual imatrix calibration size
MAX_FILE_BYTES = 64 * 1024 * 1024      # a named file larger than this is refused (the chunks cap applies anyway)
BYTES_PER_TOKEN = 4.0                  # a rough average for the estimate of the chunks (labelled as such)


@dataclass
class Calibration:
    source: str                        # "training data" or "file"
    path: str                          # the text llama-imatrix reads (written by write_text for the training data)
    sha256: str
    bytes: int
    rows: int = 0                      # training rows used (0 for a file)
    text: str = ""                     # the rendered training text, written once by write_text; never in a plan
    refusal: str = ""

    def tokens(self) -> int:
        return int(self.bytes / BYTES_PER_TOKEN)

    def public(self) -> dict:
        return {"source": self.source, "path": self.path, "sha256": self.sha256, "bytes": self.bytes,
                "rows": self.rows, "tokens_estimate": self.tokens()}


# --------------------------------------------------------------------------- #
# Training rows as plain text
# --------------------------------------------------------------------------- #

def _content(value) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):                              # multi-part content: its text parts
        return "\n".join(str(part.get("text") or "") for part in value if isinstance(part, dict))
    return ""


def row_text(row: dict) -> str:
    """One training row as plain text: messages (role, content, tool calls), else text / prompt + completion."""
    messages = row.get("messages") if isinstance(row.get("messages"), list) else None
    if messages is None:
        return "\n".join(str(row[key]) for key in ("text", "prompt", "completion") if isinstance(row.get(key), str))
    parts = []
    for message in messages:
        if not isinstance(message, dict):
            continue
        text = _content(message.get("content"))
        calls = [call.get("function", call) for call in message.get("tool_calls") or [] if isinstance(call, dict)]
        if calls:
            text = "\n".join([text, *(json.dumps(call, ensure_ascii=False, sort_keys=True) for call in calls)])
        if text.strip():
            parts.append(f"{message.get('role') or 'user'}: {text.strip()}")
    return "\n".join(parts)


def from_training(train_jsonl: Path, out_dir: Path, max_bytes: int = MAX_BYTES) -> Calibration:
    """The run's training rows as calibration text (in memory; write_text puts it at .path)."""
    train_jsonl = Path(train_jsonl)
    if not train_jsonl.is_file():
        return Calibration("training data", "", "", 0, refusal=f"the run's training data {train_jsonl} is missing: "
                                                               "give a local calibration text file")
    pieces, size, rows = [], 0, 0
    with train_jsonl.open(encoding="utf-8", errors="replace") as handle:
        for line in handle:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            text = row_text(row) if isinstance(row, dict) else ""
            if not text:
                continue
            encoded = len(text.encode("utf-8")) + 2
            if size + encoded > max_bytes and pieces:
                break
            pieces.append(text)
            size, rows = size + encoded, rows + 1
    text = "\n\n".join(pieces) + "\n"
    if not rows:
        return Calibration("training data", "", "", 0, refusal=f"{train_jsonl} has no text to calibrate with")
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    path = Path(out_dir) / f"calibration-{digest[:16]}.txt"
    return Calibration("training data", str(path), digest, len(text.encode("utf-8")), rows, text)


def from_file(path: Path) -> Calibration:
    """A local text file named by the owner, used as it is."""
    path = Path(path).expanduser()
    if not path.is_file():
        return Calibration("file", str(path), "", 0, refusal=f"calibration file {path} does not exist")
    size = path.stat().st_size
    if not size or size > MAX_FILE_BYTES:
        return Calibration("file", str(path), "", size, refusal=f"calibration file {path}: {size} bytes (1 byte to "
                                                                f"{MAX_FILE_BYTES // (1024 * 1024)} MB)")
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return Calibration("file", str(path.resolve()), digest.hexdigest(), size)


def write_text(calibration: Calibration) -> None:
    """The rendered training text at its path, once (the name carries its hash: an existing file is the same)."""
    if calibration.text and not Path(calibration.path).is_file():
        Path(calibration.path).parent.mkdir(parents=True, exist_ok=True)
        temporary = Path(calibration.path).with_suffix(".tmp")
        temporary.write_text(calibration.text, encoding="utf-8")
        temporary.replace(calibration.path)
