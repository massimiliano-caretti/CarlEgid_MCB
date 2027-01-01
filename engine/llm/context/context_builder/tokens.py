"""Token estimates of messages and texts, calibrated per model by the backend's real counts."""

from __future__ import annotations

import json
import logging
import math
import os
import re
from collections import deque
from functools import lru_cache
from pathlib import Path



logger = logging.getLogger("engine.llm.context.context_builder")

# Rough estimate: ~3.5 characters per token (ASCII text and code), ~800 tokens per image
CHARS_PER_TOKEN = 3.5
TOKENS_PER_IMAGE = 800
# Scripts the tokenizers split far more finely than English: CJK ideographs, kana, hangul and fullwidth forms take
# about one token per character; other non-ASCII letters (Cyrillic, Greek, Arabic, Hebrew, accented Latin...)
# about one token every 2 characters. Counting them at 3.5 characters per token underestimates a zh/ja/ru prompt
# 2-3.5x and Ollama would silently truncate it.
WIDE_CHARS = re.compile("[\u1100-\u11ff\u2e80-\u9fff\ua960-\ua97f\uac00-\ud7ff\uf900-\ufaff\ufe30-\ufe4f"
                        "\uff00-\uffef\U00020000-\U0003ffff]")
NON_ASCII_CHARS_PER_TOKEN = 2.0
# Learned correction (per model) of the estimate from the real prompt sizes Ollama reports (prompt_eval_count of
# a request vs. its estimate): the LARGEST recent ratio, never below 1 (a cached prefix makes the count smaller,
# never larger) and never above TOKEN_FACTOR_MAX. Small prompts (template overhead) and prompts with images
# (their cost varies) do not count; an implausible ratio (another prompt) is ignored.
TOKEN_FACTOR_MAX = 2.0
TOKEN_FACTOR_SAMPLES = 16
MIN_CALIBRATION_TOKENS = 512
# Character counts of the long message texts kept for the token estimates (see _char_counts)
TOKEN_COUNT_CACHE_SIZE = 2048
TOKEN_COUNT_CACHE_MIN_CHARS = 256


# ---------------------------------------------------------------------------
# Utility
# ---------------------------------------------------------------------------

def _count_chars(text: str) -> tuple[int, int, int]:
    """(ASCII, other non-ASCII, wide) characters of a text (see WIDE_CHARS); integers, so they add up exactly."""
    if text.isascii():
        return len(text), 0, 0
    ascii_chars = len(text.encode("ascii", "ignore"))
    wide = len(text) - len(WIDE_CHARS.sub("", text))
    return ascii_chars, len(text) - ascii_chars - wide, wide


@lru_cache(maxsize=TOKEN_COUNT_CACHE_SIZE)
def _cached_char_counts(text: str) -> tuple[int, int, int]:
    return _count_chars(text)


def _char_counts(text: str) -> tuple[int, int, int]:
    """
    _count_chars, remembered for long texts: every plan re-estimates the whole window (several times at a
    compaction) and the same message texts come back at every step of a turn; a non-ASCII text costs an encode and
    a regex pass each time otherwise. Short texts are cheaper to count than to look up.
    """
    return _cached_char_counts(text) if len(text) >= TOKEN_COUNT_CACHE_MIN_CHARS else _count_chars(text)


def _tokens_of_counts(ascii_chars: int, other: int, wide: int) -> float:
    if not other and not wide:
        return ascii_chars / CHARS_PER_TOKEN
    return ascii_chars / CHARS_PER_TOKEN + other / NON_ASCII_CHARS_PER_TOKEN + wide


def _text_tokens(text: str) -> float:
    """Estimated tokens of a text by script (see WIDE_CHARS): ASCII ~3.5 chars/token, CJK ~1, other non-ASCII ~2."""
    return _tokens_of_counts(*_char_counts(text))


_NO_TOOL_CALLS = _count_chars(json.dumps([]))


def estimate_tokens(message: dict) -> int:
    """Estimated tokens of a chat message: its text and its tool calls (as JSON), images, a small overhead."""
    calls = message.get("tool_calls")
    content = _char_counts(message.get("content") or "")
    extra = _count_chars(json.dumps(calls)) if calls else _NO_TOOL_CALLS
    counts = (content[0] + extra[0], content[1] + extra[1], content[2] + extra[2])
    if "thinking" in message:                      # a preserved reasoning (UNS-13): only messages that carry one
        return (int(_tokens_of_counts(*counts)) + TOKENS_PER_IMAGE * len(message.get("images") or []) + 4
                + int(_text_tokens(message["thinking"] or "")))
    return int(_tokens_of_counts(*counts)) + TOKENS_PER_IMAGE * len(message.get("images") or []) + 4


def estimate_text_tokens(text: str) -> int:
    return int(_text_tokens(text))


def clip_to_tokens(text: str, max_tokens: int) -> str:
    """The beginning of text that fits max_tokens by the estimate above ("" when max_tokens <= 0)."""
    if max_tokens <= 0:
        return ""
    for _ in range(8):
        tokens = _text_tokens(text)
        if tokens <= max_tokens:
            return text
        text = text[:max(0, int(len(text) * max_tokens / tokens) - 1)]
    return text


# Learned ratios real / estimated prompt tokens per model (see TOKEN_FACTOR_MAX)
_TOKEN_RATIOS: dict[str, deque] = {}
# File the learned ratios are kept in (configure_token_calibration; None = memory only, as in the tests): loaded when
# the engine starts, written only when a model's factor changes (rare), so a restart does not forget a tokenizer
# that counts more than the estimate and the first long prompts after it are sized right
_CALIBRATION_FILE: Path | None = None
CALIBRATION_FILE_VERSION = 1


def observe_prompt_tokens(model_name: str, estimated: int, actual: int) -> None:
    """A real prompt size (Ollama prompt_eval_count) for a prompt whose estimate was `estimated` tokens."""
    if not model_name or estimated < MIN_CALIBRATION_TOKENS or not actual or actual <= 0:
        return
    ratio = actual / estimated
    if ratio > TOKEN_FACTOR_MAX * 1.5:
        return                                    # not this prompt (or images): not a tokenizer ratio
    before = token_factor(model_name)
    _TOKEN_RATIOS.setdefault(model_name, deque(maxlen=TOKEN_FACTOR_SAMPLES)).append(ratio)
    if _CALIBRATION_FILE is not None and token_factor(model_name) != before:
        _save_token_calibration(_CALIBRATION_FILE)


def configure_token_calibration(path: Path | None) -> None:
    """
    Keeps the learned ratios in `path` (a small JSON file under data/): the ratios saved there are loaded now, and
    the file is rewritten whenever a model's factor changes. None = memory only. A missing or unreadable file starts
    empty.
    """
    global _CALIBRATION_FILE
    _CALIBRATION_FILE = Path(path) if path else None
    if _CALIBRATION_FILE is None:
        return
    try:
        data = json.loads(_CALIBRATION_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return
    except (OSError, ValueError) as exc:
        logger.warning("Token calibration not loaded from %s: %s", _CALIBRATION_FILE, exc)
        return
    models = data.get("models") if isinstance(data, dict) else None
    for name, ratios in (models if isinstance(models, dict) else {}).items():
        if not isinstance(name, str) or not isinstance(ratios, list):
            continue
        valid = [float(r) for r in ratios
                 if isinstance(r, (int, float)) and not isinstance(r, bool) and 0 < r <= TOKEN_FACTOR_MAX * 1.5]
        if valid:
            _TOKEN_RATIOS[name] = deque(valid[-TOKEN_FACTOR_SAMPLES:], maxlen=TOKEN_FACTOR_SAMPLES)


def _save_token_calibration(path: Path) -> None:
    """Writes the learned ratios (temporary file + rename: never a half-written file). Errors are only logged."""
    payload = {"version": CALIBRATION_FILE_VERSION,
               "models": {name: [round(r, 4) for r in ratios] for name, ratios in sorted(_TOKEN_RATIOS.items())}}
    temporary = path.with_name(path.name + ".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_text(json.dumps(payload, indent=1), encoding="utf-8")
        os.replace(temporary, path)
    except OSError as exc:
        logger.warning("Token calibration not saved to %s: %s", path, exc)


def token_factor(model_name: str | None) -> float:
    """Conservative correction of the token estimate for a model: 1.0 until a larger real size was observed."""
    samples = _TOKEN_RATIOS.get(model_name or "")
    return min(TOKEN_FACTOR_MAX, max(1.0, max(samples or (), default=1.0)))


def scaled_tokens(tokens: int, model_name: str | None) -> int:
    """An estimate corrected with the learned factor of the model (rounded up)."""
    return int(math.ceil(tokens * token_factor(model_name)))


def reset_token_calibration() -> None:
    """Forgets the learned ratios and stops keeping them in a file (tests)."""
    global _CALIBRATION_FILE
    _TOKEN_RATIOS.clear()
    _CALIBRATION_FILE = None
