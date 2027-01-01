"""
Token lengths of the converted rows, measured with the base model's own tokenizer when a LOCAL folder is given.

Methods, best first (the report names the one used and whether it is exact):
  tokenizer + chat template   tokenizer.json read by the `tokenizers` library, every conversation rendered with the
                              folder's chat template (Jinja, sandboxed, as transformers renders it): the tokens the
                              training sees
  transformers                no tokenizer.json (a slow tokenizer): AutoTokenizer from the folder, local files only
  tokenizer, contents only    a tokenizer but no chat template: the template's own tokens are not counted
  estimate                    no local tokenizer: characters / CHARS_PER_TOKEN (train_lora.py's planning estimate)
Rows are measured in batches (the Rust tokenizer encodes a batch in parallel); only the lengths are kept.
"""

from __future__ import annotations

import importlib.util
import json
import math
from datetime import datetime
from pathlib import Path

import numpy as np

CHARS_PER_TOKEN = 3.5                       # the same estimate as scripts/training/train_lora.py
BATCH = 512


def plain_text(example: dict) -> str:
    """The row as plain text (role names and contents), for the estimate and the template-less count."""
    if "text" in example:
        return example["text"]
    return "\n".join(f"{m['role']}: {m.get('content') or ''}" for m in example["messages"])


class TokenCounter:
    """The character estimate; the subclasses measure."""
    method = f"estimate: characters / {CHARS_PER_TOKEN} (no local tokenizer)"
    exact = False

    def __init__(self) -> None:
        self.template_failures = 0

    def lengths(self, examples: list[dict]) -> list[int]:
        return [math.ceil(len(plain_text(e)) / CHARS_PER_TOKEN) for e in examples]


class _FastCounter(TokenCounter):
    def __init__(self, tokenizer, template, specials: dict) -> None:
        super().__init__()
        self.tokenizer, self.template, self.specials = tokenizer, template, specials
        self.exact = template is not None
        self.method = ("tokenizer + chat template of the base model" if self.exact else
                       "tokenizer of the base model, message contents only (no chat template: its tokens not counted)")

    def _render(self, example: dict) -> tuple[str, bool]:
        if "text" in example or self.template is None:
            return plain_text(example), True
        try:
            return self.template.render(messages=example["messages"], tools=example.get("tools"),
                                        add_generation_prompt=False, **self.specials), False
        except Exception:                   # noqa: BLE001 - a template that cannot render this row: contents only
            self.template_failures += 1
            return plain_text(example), True

    def lengths(self, examples: list[dict]) -> list[int]:
        rendered = [self._render(e) for e in examples]
        out = [0] * len(rendered)
        for special in (False, True):       # rendered templates carry their own special tokens
            picked = [i for i, (_, add) in enumerate(rendered) if add == special]
            if picked:
                encoded = self.tokenizer.encode_batch([rendered[i][0] for i in picked], add_special_tokens=special)
                for i, item in zip(picked, encoded):
                    out[i] = len(item.ids)
        return out


class _TransformersCounter(TokenCounter):
    method = "transformers tokenizer of the base model (local files only) with its chat template"
    exact = True

    def __init__(self, tokenizer) -> None:
        super().__init__()
        self.tokenizer = tokenizer

    def lengths(self, examples: list[dict]) -> list[int]:
        out = []
        for example in examples:
            try:
                if "text" in example:
                    out.append(len(self.tokenizer(example["text"])["input_ids"]))
                else:
                    ids = self.tokenizer.apply_chat_template(example["messages"], tools=example.get("tools"),
                                                             tokenize=True)
                    out.append(len(ids["input_ids"] if hasattr(ids, "keys") else ids))
            except Exception:                # noqa: BLE001 - counted, the row is measured by its contents
                self.template_failures += 1
                out.append(len(self.tokenizer(plain_text(example))["input_ids"]))
        return out


# --------------------------------------------------------------------------- #
# Choosing the counter
# --------------------------------------------------------------------------- #

def _config(folder: Path) -> dict:
    try:
        value = json.loads((folder / "tokenizer_config.json").read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def chat_template_text(folder: Path) -> str:
    """The folder's default chat template: chat_template.jinja, else tokenizer_config.json "chat_template"."""
    file = folder / "chat_template.jinja"
    if file.is_file():
        return file.read_text(encoding="utf-8", errors="replace")
    template = _config(folder).get("chat_template")
    if isinstance(template, list):
        named = {str(t.get("name")): str(t.get("template") or "") for t in template if isinstance(t, dict)}
        return named.get("default") or next(iter(named.values()), "")
    return str(template or "")


def _special(value) -> str:
    return str(value.get("content", "")) if isinstance(value, dict) else str(value or "")


def _template(folder: Path):
    text = chat_template_text(folder)
    if not text or importlib.util.find_spec("jinja2") is None:
        return None, {}
    from jinja2.sandbox import ImmutableSandboxedEnvironment

    def raise_exception(message):
        raise ValueError(message)

    environment = ImmutableSandboxedEnvironment(trim_blocks=True, lstrip_blocks=True,
                                                extensions=["jinja2.ext.loopcontrols"])
    environment.filters["tojson"] = lambda value, indent=None, **_: json.dumps(value, ensure_ascii=False,
                                                                                indent=indent)
    environment.globals.update(raise_exception=raise_exception,
                               strftime_now=lambda fmt: datetime.now().strftime(fmt))
    config = _config(folder)
    specials = {key: _special(config.get(key)) for key in ("bos_token", "eos_token", "pad_token", "unk_token")}
    try:
        return environment.from_string(text), specials
    except Exception:                        # noqa: BLE001 - a template Jinja cannot compile: contents only
        return None, {}


def open_counter(folder: str) -> tuple[TokenCounter, str]:
    """(the best counter for this base model folder, "" or why a better one is not used)."""
    if not folder:
        return TokenCounter(), "no base model folder given"
    path = Path(folder).expanduser()
    if not path.is_dir():
        return TokenCounter(), f"{path}: not a folder"
    if (path / "tokenizer.json").is_file():
        if importlib.util.find_spec("tokenizers") is None:
            return TokenCounter(), "the tokenizers package is not installed in this Python"
        from tokenizers import Tokenizer

        try:
            tokenizer = Tokenizer.from_file(str(path / "tokenizer.json"))
        except Exception as exc:              # noqa: BLE001 - an unreadable tokenizer: the estimate, with the reason
            return TokenCounter(), f"tokenizer.json not readable ({exc})"
        template, specials = _template(path)
        return _FastCounter(tokenizer, template, specials), "" if template else "no chat template rendered"
    if importlib.util.find_spec("transformers") is not None:
        try:
            from transformers import AutoTokenizer

            return _TransformersCounter(AutoTokenizer.from_pretrained(str(path), local_files_only=True)), ""
        except Exception as exc:              # noqa: BLE001
            return TokenCounter(), f"transformers could not load the tokenizer ({exc})"
    return TokenCounter(), f"{path.name}: no tokenizer.json, and transformers is not installed in this Python"


def tokenizer_files(folder: str) -> list[Path]:
    """The files that decide the token counts (part of the cache key)."""
    if not folder:
        return []
    path = Path(folder).expanduser()
    return [path / name for name in ("tokenizer.json", "tokenizer_config.json", "chat_template.jinja")
            if (path / name).is_file()]


# --------------------------------------------------------------------------- #
# Summary
# --------------------------------------------------------------------------- #

def summary(lengths: dict[str, list[int]], max_seq: int) -> dict:
    """min / median / p95 / max / mean over every row, and the rows longer than max_seq per split."""
    every = np.fromiter((n for values in lengths.values() for n in values), dtype=np.int64)
    over = {split: int(np.count_nonzero(np.asarray(values, dtype=np.int64) > max_seq))
            for split, values in lengths.items()}
    if not every.size:
        return {"rows": 0, "max_seq": max_seq, "over_max_seq": over}
    return {"rows": int(every.size), "min": int(every.min()), "median": float(np.median(every)),
            "p95": float(np.percentile(every, 95)), "max": int(every.max()), "mean": round(float(every.mean()), 1),
            "total": int(every.sum()), "max_seq": max_seq, "over_max_seq": over,
            "over_max_seq_total": sum(over.values())}
