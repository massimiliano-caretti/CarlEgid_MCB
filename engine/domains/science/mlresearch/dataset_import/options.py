"""
The options of one dataset import, checked before anything is read. Every field changes the output, so every field
is part of the cache key (cache.py).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields

FORMATS = ("auto", "alpaca", "sharegpt", "messages", "prompt_response", "text")
DEDUPE_MODES = ("report", "exact", "near")         # report: count only; exact / near: also drop them
CHAT_TARGETS = ("system", "user", "assistant")
ALPACA_TARGETS = ("system", "instruction", "input", "output", "history")
# sharegpt turns with other keys and speaker names (LlamaFactory's dataset_info.json "tags", CA-6)
TAG_KEYS = ("role_tag", "content_tag", "user_tag", "assistant_tag", "system_tag", "observation_tag", "function_tag")
COLUMN_TARGETS = ("messages", "conversations", "text")
MAX_VALIDATION_RATIO = 0.5
RESERVED_FIELDS = ("id", "messages", "text", "tools")


class ImportOptionsError(ValueError):
    """An option is out of range or two options contradict each other (the message says which)."""


@dataclass(frozen=True)
class ImportOptions:
    """What the import does; the defaults convert an auto-detected file with a 10 % validation split."""
    format: str = "auto"                  # FORMATS; "auto" detects it from the first records
    mapping: dict[str, str] = field(default_factory=dict)   # target -> source column (see MAPPING_KINDS)
    system_prompt: str = ""               # a fixed system message put first in every conversation
    start: int = 0                        # row range over the source records, end exclusive (None: to the end)
    end: int | None = None
    validation_ratio: float = 0.1         # share of the rows that goes to validation.jsonl
    seed: int = 42                        # the split is a hash of each row's content and this seed: deterministic
    keep_given_splits: bool = True        # a source folder with train / validation files keeps its split
    dedupe: str = "report"                # DEDUPE_MODES
    near_threshold: float = 0.8           # Jaccard of character 5-shingles from which two rows are one
    near_max_rows: int = 200_000          # the near-duplicate check runs up to this many rows (0: off)
    max_seq: int = 2048                   # the token preview counts the rows longer than this
    tokenizer: str = ""                   # a LOCAL base model folder whose tokenizer measures the rows
    chunk_chars: int = 0                  # documents: characters per text record (0: from max_seq)
    sample_size: int = 20                 # rows written to sample.md for the owner to read before training
    name: str = ""                        # the dataset's name (card title, folder name)
    keep_fields: tuple[str, ...] = ()     # record fields copied into each example as they are (the data builder's
    #                                       provenance "meta"); left out of to_dict() when empty: the keys of before
    tags: dict[str, str] = field(default_factory=dict)   # sharegpt only: TAG_KEYS -> the source's key or speaker
    #                                       name ("role_tag": "from", "user_tag": "human"...); left out when empty

    def __post_init__(self) -> None:
        object.__setattr__(self, "keep_fields", tuple(self.keep_fields or ()))

    def check(self) -> None:
        if self.format not in FORMATS:
            raise ImportOptionsError(f"format must be one of {', '.join(FORMATS)} (not {self.format!r})")
        if self.dedupe not in DEDUPE_MODES:
            raise ImportOptionsError(f"dedupe must be one of {', '.join(DEDUPE_MODES)} (not {self.dedupe!r})")
        if self.start < 0 or (self.end is not None and self.end <= self.start):
            raise ImportOptionsError(f"row range {self.start}..{self.end}: start >= 0 and end > start")
        if not 0.0 <= self.validation_ratio <= MAX_VALIDATION_RATIO:
            raise ImportOptionsError(f"validation_ratio must be between 0 and {MAX_VALIDATION_RATIO}")
        if not 0.0 < self.near_threshold <= 1.0:
            raise ImportOptionsError("near_threshold must be in (0, 1]")
        if self.max_seq < 1 or self.sample_size < 0 or self.chunk_chars < 0 or self.near_max_rows < 0:
            raise ImportOptionsError("max_seq >= 1; sample_size, chunk_chars and near_max_rows >= 0")
        if not all(isinstance(name, str) and name.isidentifier() and name not in RESERVED_FIELDS
                   for name in self.keep_fields):
            raise ImportOptionsError(f"keep_fields: field names other than {', '.join(RESERVED_FIELDS)}")
        kind = mapping_kind(self.mapping, self.format)
        if self.tags:
            unknown = sorted(set(self.tags) - set(TAG_KEYS))
            if unknown or not all(isinstance(v, str) and v for v in self.tags.values()):
                raise ImportOptionsError(f"tags: {', '.join(TAG_KEYS)} with a non-empty name each"
                                         + (f" (unknown: {', '.join(unknown)})" if unknown else ""))
            if (kind or self.format) != "sharegpt":
                raise ImportOptionsError("tags describe sharegpt turns: format sharegpt or a conversations mapping")

    def to_dict(self) -> dict:
        data = asdict(self)
        if data["keep_fields"]:
            data["keep_fields"] = list(data["keep_fields"])
        else:
            del data["keep_fields"]                       # unused: the same import key as before the field existed
        if not data["tags"]:
            del data["tags"]
        return data

    @classmethod
    def from_dict(cls, data: dict) -> "ImportOptions":
        """Options from JSON (an HTTP body, a saved config); an unknown key is refused, never ignored."""
        known = {f.name for f in fields(cls)}
        unknown = sorted(set(data) - known)
        if unknown:
            raise ImportOptionsError(f"unknown option(s): {', '.join(unknown)} (known: {', '.join(sorted(known))})")
        return cls(**data)


# --------------------------------------------------------------------------- #
# Column mapping
# --------------------------------------------------------------------------- #

MAPPING_KINDS = {
    "prompt_response": "system / user / assistant columns",
    "alpaca": "instruction / input / output (+ system, history: earlier [instruction, answer] pairs) columns",
    "messages": "a column holding role / content messages",
    "sharegpt": "a column holding from / value turns (other keys and speaker names with tags; + a system column)",
    "text": "a column holding plain text",
}


def mapping_kind(mapping: dict[str, str], forced: str = "auto") -> str:
    """The record format a column mapping implies ("" without a mapping); a contradiction is refused."""
    if not mapping:
        return ""
    targets = set(mapping)
    if not all(isinstance(v, str) and v for v in mapping.values()):
        raise ImportOptionsError("mapping: every target needs a source column name")
    if targets <= set(CHAT_TARGETS) and {"user", "assistant"} <= targets:
        kind = "prompt_response"
    elif targets <= set(ALPACA_TARGETS) and {"instruction", "output"} <= targets:
        kind = "alpaca"
    elif targets == {"messages"}:
        kind = "messages"
    elif targets in ({"conversations"}, {"conversations", "system"}):
        kind = "sharegpt"
    elif targets == {"text"}:
        kind = "text"
    else:
        raise ImportOptionsError(
            "mapping: map user + assistant (+ system), or instruction + output (+ input, system, history), or "
            f"exactly one of messages / conversations (+ system) / text (got {', '.join(sorted(targets))})")
    if forced not in ("auto", kind):
        raise ImportOptionsError(f"mapping {sorted(targets)} means format {kind}, not {forced}")
    return kind
