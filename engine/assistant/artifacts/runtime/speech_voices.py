"""
The voices the `speech` capability offers (runtime/speech.py): CarlEgid's own voices, read from what is on this
computer, never downloaded.

  piper    speech.tts_voices whose .onnx file exists (language from the file name: it_IT-paola-medium.onnx -> it)
  kokoro   every Kokoro-82M voice in the local Hugging Face cache (models--hexgrad--Kokoro-82M/snapshots/*/voices/
           <code>.pt) plus the speech.kokoro_voices ones found there; a code tells language and gender (if_sara: i
           Italian, f female). A voice that is not in the cache cannot speak offline, so it is not listed
  cloned   the viewer's own saved voices with a declaration of consent (engine/assistant/speech/cloned_voice.py), and
           only for the owner of the artifact; each one lists the engines that can speak it on this computer
           (engines: chatterbox, whisperspeech - clone_engines.py) and the one it was saved for (speaks_with)

  Voice                       id ("piper:paola", "kokoro:if_sara", "cloned:my_voice"), name, engine, language,
                              gender ("female" | "male" | ""), preview (a short sentence in its language)
  catalog(settings, data_dir, user_id, cloned, kokoro_installed, clone_engines)   [Voice], grouped by language (Italian first), then by name
  find(voices, wanted)        the Voice an id or a bare name ("sara", "Paola") names, else None
"""

from __future__ import annotations

import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

PIPER, KOKORO, CLONED = "piper", "kokoro", "cloned"
ENGINES = (PIPER, KOKORO, CLONED)
KOKORO_REPO_FOLDER = "models--hexgrad--Kokoro-82M"
# Kokoro's voice codes: the first letter is the language, the second the gender (Kokoro's own naming)
KOKORO_LANGUAGES = {"i": "it", "a": "en", "b": "en", "e": "es", "f": "fr", "p": "pt", "j": "ja", "z": "zh", "h": "hi"}
KOKORO_GENDERS = {"f": "female", "m": "male"}
# Piper voices whose speaker is known (the voice cards of the Piper project); others say nothing
PIPER_GENDERS = {"paola": "female", "riccardo": "male"}
LANGUAGE_ORDER = ("it", "en", "es", "fr", "de", "pt", "ja", "zh", "hi")
# The sentence a voice says when its preview button is pressed: data in the voice's own language (a voice reading
# another language mispronounces it). It names no one: a voice is not a person (the page labels it "Italian ·
# female 1", assets/voice_labels.js)
PREVIEWS = {
    "it": "Ciao. Posso leggere ad alta voce i tuoi testi, con calma e chiarezza.",
    "en": "Hello. I can read your texts aloud, calmly and clearly.",
    "es": "Hola. Puedo leer tus textos en voz alta, con calma y claridad.",
    "fr": "Bonjour. Je peux lire vos textes à voix haute, calmement et clairement.",
    "de": "Hallo. Ich kann deine Texte ruhig und deutlich vorlesen.",
    "pt": "Olá. Posso ler os seus textos em voz alta, com calma e clareza.",
    "ja": "こんにちは。あなたの文章を落ち着いてはっきりと読み上げます。",
    "zh": "你好。我可以清楚、平静地朗读你的文字。",
    "hi": "नमस्ते। मैं आपके लेख शांति और स्पष्टता से पढ़ सकती हूँ।",
}


@dataclass(frozen=True)
class Voice:
    id: str
    name: str
    engine: str
    language: str
    gender: str = ""
    preview: str = ""
    code: str = ""                     # Kokoro's voice code / Piper's name / the saved voice's file stem
    engines: tuple[str, ...] = ()      # a saved voice: the engines available to speak it
    speaks_with: str = ""              # a saved voice: its engine by default (the one chosen when it was cloned)

    def public(self) -> dict[str, Any]:
        shown = asdict(self)
        shown.pop("code")
        if self.engine == CLONED:
            shown["engines"] = list(self.engines)
        else:                                       # engines are a saved voice's choice only
            shown.pop("engines")
            shown.pop("speaks_with")
        return shown


def preview_sentence(language: str, name: str = "") -> str:
    """The preview sentence in `language` (English otherwise); `name` is not said (a voice is not a person)."""
    return PREVIEWS.get(language, PREVIEWS["en"])


def hub_caches() -> list[Path]:
    """The local Hugging Face hub folders (HF_HUB_CACHE, HF_HOME/hub, ~/.cache/huggingface/hub) that exist."""
    roots = []
    if os.environ.get("HF_HUB_CACHE"):
        roots.append(Path(os.environ["HF_HUB_CACHE"]))
    if os.environ.get("HF_HOME"):
        roots.append(Path(os.environ["HF_HOME"]) / "hub")
    roots.append(Path.home() / ".cache" / "huggingface" / "hub")
    return [root for root in dict.fromkeys(roots) if root.is_dir()]


def kokoro_cached_codes(roots: list[Path] | None = None) -> list[str]:
    """The Kokoro voice codes whose voice file is in a local cache (any snapshot)."""
    codes: set[str] = set()
    for root in hub_caches() if roots is None else roots:
        for path in (root / KOKORO_REPO_FOLDER / "snapshots").glob("*/voices/*.pt"):
            code = path.stem
            if len(code) > 3 and code[0] in KOKORO_LANGUAGES and code[1] in KOKORO_GENDERS and code[2] == "_" \
                    and code.replace("_", "").isalnum():
                codes.add(code)
    return sorted(codes)


# Kokoro languages that need extra packages in the voice environment; their voices are listed only once ALL are there.
# Measured 2026-11-16 with pyopenjtalk and ordered_set installed: Japanese speaks offline (kokoro_tts.py reads it with
# pyopenjtalk alone when misaki's cutlet reader, fugashi + mojimoji + unidic, is missing); Chinese still fails, misaki's
# zh reader imports pypinyin, jieba and cn2an too (and pypinyin_dict)
KOKORO_EXTRA_PACKAGES = {"j": ("pyopenjtalk",), "z": ("ordered_set", "pypinyin", "jieba", "cn2an", "pypinyin_dict")}


def voice_site_packages() -> list[Path]:
    """The site-packages folders of the voice environment (carlegid_voice), where Kokoro runs."""
    home = Path.home()
    return [*home.glob("miniforge3/envs/carlegid_voice/lib/python*/site-packages"),
            *home.glob("miniconda3/envs/carlegid_voice/lib/python*/site-packages"),
            *home.glob("anaconda3/envs/carlegid_voice/lib/python*/site-packages"),
            *home.glob("miniforge3/envs/carlegid_voice/Lib/site-packages")]


def kokoro_language_ready(code: str, sites: list[Path] | None = None) -> bool:
    """False for a Kokoro language with an extra package missing from the voice environment."""
    packages = KOKORO_EXTRA_PACKAGES.get(code[:1], ())
    folders = voice_site_packages() if sites is None else sites
    return all(any(_has(site, package) for site in folders) for package in packages)


def _has(site: Path, package: str) -> bool:
    return (site / package).is_dir() or any(site.glob(f"{package}*.py")) or any(site.glob(f"{package}-*.dist-info"))


def _kokoro_name(code: str) -> str:
    return code[3:].replace("_", " ").title()


def kokoro_voices(configured: dict[str, str], cached: list[str], installed: bool) -> list[Voice]:
    """Every cached Kokoro voice (named after speech.kokoro_voices when listed there); [] without Kokoro."""
    if not installed:
        return []
    names = {code: name for name, code in (configured or {}).items()}
    voices = []
    for code in cached:
        if not kokoro_language_ready(code):
            continue
        name = str(names.get(code) or _kokoro_name(code)).strip().title()
        language = KOKORO_LANGUAGES.get(code[0], "en")
        voices.append(Voice(f"{KOKORO}:{code}", name, KOKORO, language, KOKORO_GENDERS.get(code[1], ""),
                            preview_sentence(language, name), code))
    return voices


def piper_voices(configured: dict[str, Path]) -> list[Voice]:
    voices = []
    for name, path in (configured or {}).items():
        file = Path(path).expanduser()
        if not file.is_file():
            continue
        language = file.name[:2].lower() if file.name[:2].isalpha() else "en"
        shown = str(name).replace("_", " ").title()
        voices.append(Voice(f"{PIPER}:{name}", shown, PIPER, language, PIPER_GENDERS.get(str(name).lower(), ""),
                            preview_sentence(language, shown), str(name)))
    return voices


def cloned_voices(data_dir: Path, user_id: str | None, engines: tuple[str, ...] = ("chatterbox",)) -> list[Voice]:
    """The user's saved voices that carry a declaration of consent (multilingual: the preview is in Italian, the
    language the owner speaks; the page picks the language of each generation). `engines`: those available here;
    a voice saved for an engine that is missing now speaks with the first available one."""
    from engine.assistant.speech import clone_engines
    from engine.assistant.speech.cloned_voice import consented_voices, saved_voices_folder

    voices = []
    for stem in consented_voices(Path(data_dir), user_id):
        wanted = clone_engines.preferred(saved_voices_folder(Path(data_dir), user_id, stem), stem)
        default = wanted if wanted in engines else (engines[0] if engines else "")
        name = stem.replace("_", " ").title()
        voices.append(Voice(f"{CLONED}:{stem}", name, CLONED, "multi", "", preview_sentence("it", name), stem,
                            tuple(engines), default))
    return voices


def _order(voice: Voice) -> tuple:
    engine_rank = ENGINES.index(voice.engine)
    rank = LANGUAGE_ORDER.index(voice.language) if voice.language in LANGUAGE_ORDER else len(LANGUAGE_ORDER)
    return (0 if voice.engine == CLONED else 1, rank, voice.language, engine_rank, voice.name.lower())


def catalog(speech_settings: Any, data_dir: Path, user_id: str | None, cloned: bool, kokoro_installed: bool,
            roots: list[Path] | None = None, clone_engines: tuple[str, ...] = ("chatterbox",)) -> list[Voice]:
    """The voices this viewer may use: the saved ones first (owner only), then by language."""
    voices = piper_voices(getattr(speech_settings, "tts_voices", {}) or {})
    voices += kokoro_voices(getattr(speech_settings, "kokoro_voices", {}) or {}, kokoro_cached_codes(roots),
                            kokoro_installed)
    if cloned:
        voices += cloned_voices(data_dir, user_id, clone_engines)
    return sorted(voices, key=_order)


def find(voices: list[Voice], wanted: Any) -> Voice | None:
    """By id, else by a bare name or code (case and spaces ignored): "sara", "if_sara", "Paola"."""
    text = str(wanted or "").strip()
    if not text:
        return None
    for voice in voices:
        if voice.id == text:
            return voice
    plain = text.lower().replace(" ", "_")
    return next((voice for voice in voices if plain in (voice.code.lower(), voice.name.lower().replace(" ", "_"))),
                None)
