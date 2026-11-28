"""
Local machine translation drafts, only with what is already installed on this computer (nothing is downloaded).

Engines, tried in this order unless one is asked for:
  argos     Argos Translate (MIT; OpenNMT models through CTranslate2, CPU): the language packages the user installed
            (argospm install translate-en_it); pivots through English when the package set allows it
  opus_mt   OPUS-MT models (Helsinki-NLP, CC-BY 4.0) converted for CTranslate2: a folder per direction under
            translation.opus_mt_dir (default ~/.local/opt/opus-mt/<src>-<tgt>/ with model.bin, source.spm and
            target.spm), run with ctranslate2 + sentencepiece on the CPU

Placeholders, tags and escapes are protected before translation (placeholders.protect: ⟦n⟧ markers) and put back
afterwards; a marker the engine lost is reported for that segment. Every result is a DRAFT: the callers mark the
units draft=True and the tool says so.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from engine.domains.humanities.translation.memory import primary
from engine.domains.humanities.translation.placeholders import protect, restore

MAX_SEGMENTS = 2000
ENGINES = ("argos", "opus_mt")


class MachineTranslationUnavailable(ValueError):
    """No installed engine can translate this language pair (the message names what is missing)."""


@dataclass
class Draft:
    text: str
    lost: list[str]


def _module(name: str) -> bool:
    import importlib.util

    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def opus_dir(configured: str = "") -> Path:
    return Path(os.path.expanduser(configured or "~/.local/opt/opus-mt"))


def opus_model(source: str, target: str, configured: str = "") -> Path | None:
    folder = opus_dir(configured) / f"{primary(source)}-{primary(target)}"
    return folder if (folder / "model.bin").is_file() and (folder / "source.spm").is_file() else None


def argos_pairs() -> list[str]:
    if not _module("argostranslate"):
        return []
    import argostranslate.translate as argos

    languages = argos.get_installed_languages()
    pairs = []
    for source in languages:
        for target in languages:
            if source.code != target.code and source.get_translation(target) is not None:
                pairs.append(f"{source.code}-{target.code}")
    return pairs


def engines_status(opus_configured: str = "") -> dict:
    """What is installed: the engines and the language directions each one has."""
    folder = opus_dir(opus_configured)
    opus = sorted(p.name for p in folder.iterdir() if (p / "model.bin").is_file()) if folder.is_dir() else []
    return {"argos": {"installed": _module("argostranslate"), "directions": argos_pairs()},
            "opus_mt": {"installed": _module("ctranslate2") and _module("sentencepiece"), "folder": str(folder),
                        "directions": opus}}


def choose(source: str, target: str, wanted: str = "auto", opus_configured: str = "") -> str:
    """The engine that can translate source -> target here, or MachineTranslationUnavailable."""
    pair = f"{primary(source)}-{primary(target)}"
    order = ENGINES if wanted in ("", "auto") else (wanted,)
    reasons = []
    for engine in order:
        if engine == "argos":
            if not _module("argostranslate"):
                reasons.append("Argos Translate is not installed")
            elif pair not in argos_pairs():
                reasons.append(f"Argos Translate has no {pair} language package installed")
            else:
                return "argos"
        elif engine == "opus_mt":
            if not (_module("ctranslate2") and _module("sentencepiece")):
                reasons.append("OPUS-MT needs ctranslate2 and sentencepiece")
            elif opus_model(source, target, opus_configured) is None:
                reasons.append(f"no OPUS-MT model for {pair} in {opus_dir(opus_configured)}")
            else:
                return "opus_mt"
        else:
            reasons.append(f"unknown engine {engine!r} ({', '.join(ENGINES)})")
    raise MachineTranslationUnavailable("; ".join(reasons))


def _argos(texts: list[str], source: str, target: str) -> list[str]:
    import argostranslate.translate as argos

    languages = {language.code: language for language in argos.get_installed_languages()}
    translation = languages[primary(source)].get_translation(languages[primary(target)])
    return [translation.translate(text) for text in texts]


def _opus(texts: list[str], source: str, target: str, configured: str) -> list[str]:
    import ctranslate2
    import sentencepiece

    folder = opus_model(source, target, configured)
    encoder = sentencepiece.SentencePieceProcessor(model_file=str(folder / "source.spm"))
    decoder = sentencepiece.SentencePieceProcessor(model_file=str(folder / ("target.spm" if (
        folder / "target.spm").is_file() else "source.spm")))
    translator = ctranslate2.Translator(str(folder), device="cpu")
    batch = [encoder.encode(text, out_type=str) + ["</s>"] for text in texts]
    results = translator.translate_batch(batch, max_batch_size=16)
    return [decoder.decode([t for t in result.hypotheses[0] if t != "</s>"]) for result in results]


def translate(texts: list[str], source: str, target: str, engine: str, opus_configured: str = "") -> list[Draft]:
    """Drafts of texts (placeholders protected); empty texts stay empty."""
    if len(texts) > MAX_SEGMENTS:
        raise ValueError(f"at most {MAX_SEGMENTS} segments per call")
    masked, found = [], []
    for text in texts:
        text_masked, tokens = protect(text)
        masked.append(text_masked)
        found.append(tokens)
    todo = [i for i, text in enumerate(masked) if text.strip()]
    outputs = [""] * len(texts)
    if todo:
        batch = [masked[i] for i in todo]
        translated = _argos(batch, source, target) if engine == "argos" else _opus(batch, source, target,
                                                                                 opus_configured)
        for index, text in zip(todo, translated):
            outputs[index] = text
    drafts = []
    for text, tokens in zip(outputs, found):
        restored, lost = restore(text, tokens)
        drafts.append(Draft(restored, lost))
    return drafts
