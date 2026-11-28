"""
Speech synthesis (text -> voice) with Piper, local voices (Italian ones in the default configuration), and the Kokoro
voices (speech.kokoro_voices, engine/assistant/speech/kokoro_voice.py) when Kokoro is installed in the voice environment.

Before the synthesis the text is "cleaned" of Markdown: code blocks
are not read, links and emphasis become plain text; emoji are never read (owner 2026-11-11). Then, once the engine is
known, the pronunciation dictionary says its words as written in it (pronunciation.py, UNS-24: an empty dictionary
leaves the text byte-identical); the written chat text is never changed. That module is imported at the first
reading (lexicon()), not at start: the container names the dictionary's folder (install_lexicon) and the module
installs it when it is imported.
"""

from __future__ import annotations

import io
import logging
import re
import sys
import threading
import time
import wave
from pathlib import Path

from engine.core.i18n import msg
from engine.core.settings import SpeechSettings

logger = logging.getLogger(__name__)

MAX_TTS_CHARS = 4000
MIN_SPEED, MAX_SPEED = 0.5, 2.0       # speaking rate of the voice personalities (1 = natural)
MIN_PITCH, MAX_PITCH = 0.7, 1.4

# Sentences pronounced by the voice itself. They must be in the language of the voice (an Italian voice mispronounces
# English), so this is multilingual data: the key is the language code that opens the name of the Piper
# voice file (e.g. "it_IT-paola-medium.onnx" -> "it"). Voices of other languages use English.
DEFAULT_SPOKEN_LANGUAGE = "en"
# Kokoro voice codes start with the language: i Italian, a / b English, e Spanish, f French, p Portuguese, j Japanese,
# z Chinese, h Hindi
KOKORO_LANGUAGES = {"i": "it", "a": "en", "b": "en", "e": "es", "f": "fr", "p": "pt", "j": "ja", "z": "zh", "h": "hi"}
SPOKEN_PHRASES = {
    "en": {"code_block": "a code block follows, you can find it in the chat", "no_text": "No text to read."},
    "it": {"code_block": "segue un blocco di codice, lo trovi nella chat", "no_text": "Nessun testo da leggere."},
}


# Emoji (owner 2026-11-11: "non deve leggere anche gli emoji"): the pictograph blocks and the scattered emoji
# symbols (Unicode's Extended_Pictographic, by block: newer emoji are covered too; not ©, ®, ™, ‼, ⁉, which read as
# text), skin tones and flag letters (inside 1F000-1FAFF), tag characters, variation selectors, the zero-width joiner
# and the keycap mark (a keycap's digit stays). Letters, digits, punctuation, currency signs and arrows stay.
EMOJI = re.compile(
    "[\U0001F000-\U0001FAFF\U0001FC00-\U0001FFFD\u2600-\u27BF\u2139\u2194-\u2199\u21A9\u21AA\u231A\u231B"
    "\u2328\u23CF\u23E9-\u23F3\u23F8-\u23FA\u24C2\u25AA\u25AB\u25B6\u25C0\u25FB-\u25FE\u2934\u2935"
    "\u2B05-\u2B07\u2B1B\u2B1C\u2B50\u2B55\u3030\u303D\u3297\u3299\U000E0020-\U000E007F\uFE0E\uFE0F"
    "\u200D\u20E3]+")
# ...and the text faces (owner 2026-11-11, "le emojicon"): ":)", ";-)", ":D", "<3", "^_^", "xD". A face needs a
# non-word before it (not ":" or "/" either), so "10:30", "punto 8)" and the URLs stay
TEXT_FACE = re.compile(r"(?<![\w:/])(?:[:;=][-'^o]?[)(\]\[DPpOo3|*]+|<3+|\^_*\^|[xX]D+)(?!\w)")


# ----- the pronunciation dictionary, on first use -------------------------------------------------------------------

LEXICON_MODULE = "engine.assistant.speech.pronunciation"
_lexicon = None                         # the pronunciation module, once imported
_lexicon_home: Path | None = None       # the dictionary's folder, until that module is imported


def lexicon():
    """The pronunciation dictionary module (UNS-24): imported at its first use, a global lookup afterwards."""
    global _lexicon
    if _lexicon is None:
        from engine.assistant.speech import pronunciation

        _lexicon = pronunciation
    return _lexicon


def install_lexicon(data_dir: Path) -> None:
    """The dictionary every voice reads with (data_dir/pronunciation.json; engine/app/container.py at start): installed
    now when the module is already imported, otherwise when it is (pronunciation.py takes it with take_lexicon_home)."""
    global _lexicon_home
    module = sys.modules.get(LEXICON_MODULE)
    if module is None:
        _lexicon_home = Path(data_dir)
        return
    _lexicon_home = None
    module.install(module.Book(data_dir))


def take_lexicon_home() -> Path | None:
    """The folder install_lexicon left for the module to install (once: then it is forgotten)."""
    global _lexicon_home
    home, _lexicon_home = _lexicon_home, None
    return home


def spoken_phrases(language: str | None) -> dict[str, str]:
    return SPOKEN_PHRASES.get((language or "")[:2].lower(), SPOKEN_PHRASES[DEFAULT_SPOKEN_LANGUAGE])


def markdown_to_speech_text(text: str, language: str | None = None) -> str:
    """Makes a Markdown text suitable for reading aloud (`language`: the language of the voice that will read it)."""
    text = EMOJI.sub(" ", text)
    text = re.sub(r"```.*?```", f" ({spoken_phrases(language)['code_block']}) ", text, flags=re.DOTALL)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"^#{1,6}\s*", "", text, flags=re.MULTILINE)
    text = re.sub(r"^\s*[-*+]\s+", "", text, flags=re.MULTILINE)
    text = re.sub(r"[*_~|>]+", "", text)
    text = re.sub(r"https?://\S+", "link", text)
    text = TEXT_FACE.sub(" ", text)
    return re.sub(r"\s+", " ", text).strip()[:MAX_TTS_CHARS]


def kokoro_engine(voice_code: str) -> str:
    """How a Kokoro voice takes the dictionary's phonemes: its English voices (a, b) through misaki's own mark."""
    words = lexicon()
    return words.KOKORO_EN if voice_code[:1] in ("a", "b") else words.PLAIN


def piper_engine(voice) -> str:
    """An espeak Piper voice of piper-tts >= 1.3 reads raw phonemes ([[ ... ]]); any other one the respelling."""
    kind = getattr(getattr(voice, "config", None), "phoneme_type", None)
    espeak = str(getattr(kind, "value", kind) or "").lower() == "espeak"
    words = lexicon()
    return words.PIPER if espeak and hasattr(voice, "synthesize_wav") else words.PLAIN


class TextToSpeech:
    def __init__(self, settings: SpeechSettings, aligned_dir: Path | None = None, lexicon_dir: Path | None = None,
                 aligned_legacy: Path | None = None):
        if lexicon_dir is not None:                # the pronunciation dictionary every voice reads with (UNS-24)
            install_lexicon(lexicon_dir)
        self._settings = settings
        self._aligned_dir = aligned_dir            # Piper voices patched to tell their phonemes' timings (lip-sync)
        self._aligned_legacy = aligned_legacy      # the copies made before the media folders, still used
        self._voices: dict = {}
        self._lock = threading.Lock()
        self._used: dict[str, float] = {}          # P2-6: voice -> last use; freed after speech.tts_idle_s unused
        self._timer: threading.Timer | None = None

    def available_voices(self) -> list[str]:
        piper = [name for name, path in self._settings.tts_voices.items() if path.exists()]
        return piper + [name for name in self._kokoro_names() if name not in piper]

    def _kokoro_names(self) -> list[str]:
        voices = getattr(self._settings, "kokoro_voices", None) or {}
        return list(voices) if voices and self._kokoro().installed else []

    @property
    def kokoro_installed(self) -> bool:
        """Kokoro is installed in the voice environment (checked once, blocking: call it in a thread)."""
        return self._kokoro().installed

    def synthesize_kokoro(self, text: str, voice_code: str, speed: float = 1.0, pitch: float = 1.0) -> bytes:
        """A WAV of `text` with any Kokoro voice code on this computer (if_sara...), listed in speech.kokoro_voices or
        not (the artifacts' voice studio offers every cached one). Blocking: call it in a thread."""
        language = KOKORO_LANGUAGES.get(voice_code[:1])
        clean_text = markdown_to_speech_text(text, language) or spoken_phrases(language)["no_text"]
        speed = min(MAX_SPEED, max(MIN_SPEED, speed or 1.0))
        pitch = min(MAX_PITCH, max(MIN_PITCH, pitch or 1.0))
        clean_text = lexicon().spoken(clean_text, language, kokoro_engine(voice_code))
        return self._kokoro_wav(clean_text, voice_code, speed, pitch)

    def _kokoro_wav(self, text: str, code: str, speed: float, pitch: float, timed: bool = False,
                    prosody=None) -> bytes:
        worker = self._kokoro()
        if timed and hasattr(worker, "synthesize_timed"):
            audio, timings = worker.synthesize_timed(text, code, speed / pitch, timings=True)
        else:
            audio, timings = worker.synthesize(text, code, speed / pitch), None
        shifted = abs(pitch - 1.0) > 0.005
        audio = shift_pitch(audio, pitch) if shifted else audio
        audio, cut = _shaped(audio, prosody)
        self._note_timings(audio, timings, pitch if shifted else 1.0, cut)
        return audio

    def _kokoro(self):
        if getattr(self, "_kokoro_worker", None) is None:
            from engine.assistant.speech.kokoro_voice import KokoroWorker
            from engine.tools.media.voices import VOICE_PYTHON

            python = getattr(self._settings, "voice_python", "") or str(VOICE_PYTHON)
            self._kokoro_worker = KokoroWorker(Path(python).expanduser(),
                                               idle_s=float(getattr(self._settings, "tts_idle_s", 900) or 0))
        return self._kokoro_worker

    def _load_voice(self, name: str):
        with self._lock:
            if name not in self._voices:
                from piper import PiperVoice

                path = self._settings.tts_voices.get(name)
                if not path or not path.exists():
                    raise FileNotFoundError(msg("Piper voice not found: {name} ({path})", name=name, path=path))
                logger.info("Loading the Piper voice '%s'", name)
                self._voices[name] = PiperVoice.load(str(path))
            self._used[name] = time.monotonic()
            idle = float(getattr(self._settings, "tts_idle_s", 900) or 0)
            if idle > 0 and self._timer is None:
                self._timer = threading.Timer(idle, self._idle_check)
                self._timer.daemon = True
                self._timer.start()
            return self._voices[name]

    def _idle_check(self) -> None:
        idle = float(getattr(self._settings, "tts_idle_s", 900) or 0)
        with self._lock:
            self._timer = None
            now = time.monotonic()
            for name in [n for n in self._voices if idle > 0 and now - self._used.get(n, 0.0) >= idle]:
                logger.info("Freeing the Piper voice '%s' (idle)", name)
                del self._voices[name]
            if self._voices and idle > 0:                 # the others: look again when the oldest may be idle
                wait = max(1.0, idle - (now - min(self._used.get(n, now) for n in self._voices)))
                self._timer = threading.Timer(wait, self._idle_check)
                self._timer.daemon = True
                self._timer.start()

    def release_voices(self) -> int:
        """Frees every loaded voice (a synthesis in progress keeps its own reference); the count freed."""
        worker = getattr(self, "_kokoro_worker", None)
        if worker is not None:
            worker.stop()                                  # the Kokoro worker process too
        with self._lock:
            count = len(self._voices)
            self._voices.clear()
            return count

    def resolve_voice(self, voice_name: str | None) -> str:
        """The requested voice if it is installed; otherwise (empty, "default", a made-up name) the default voice."""
        default = self._settings.tts_default_voice
        if not voice_name or voice_name == default:
            return default
        path = self._settings.tts_voices.get(voice_name)
        if path and path.exists():
            return voice_name
        if voice_name in self._kokoro_names():
            return voice_name
        logger.info("Voice '%s' is not installed: using the default voice '%s'", voice_name, default)
        return default

    def _voice_language(self, name: str) -> str | None:
        """Language of a voice, read from the name of its Piper file (e.g. "it_IT-paola-medium.onnx" -> "it")."""
        path = self._settings.tts_voices.get(name)
        if path:
            return path.name[:2]
        code = (getattr(self._settings, "kokoro_voices", None) or {}).get(name)
        return KOKORO_LANGUAGES.get(code[0]) if code else None

    def synthesize(self, text: str, voice_name: str | None = None, speed: float = 1.0, pitch: float = 1.0,
                   phoneme_timings: bool = False, prosody=None) -> bytes:
        """
        Returns a WAV file in memory (blocking operation: call it in a thread).
        speed/pitch (1 = natural, used by the voice personalities): the speed is Piper's length scale; the pitch
        is raised or lowered by declaring a different sample rate, with the length scale compensating the tempo.
        phoneme_timings: the voice also tells when it says each phoneme, kept for the avatar's lip-sync
        (engine/integrations/lipsync/store.py): Kokoro from its worker, Piper from its patched copy
        (piper_alignment.py); the saved voices do not (their text may be aligned to the audio later).
        prosody (R15.14, voice_prosody.py; None = as before): Piper's prosody range (noise_scale) and, for every
        voice, the onset / trailing silence and the gain of the moment; speed and pitch come in already shaped.
        """
        name = self.resolve_voice(voice_name)
        language = self._voice_language(name)
        clean_text = markdown_to_speech_text(text, language) or spoken_phrases(language)["no_text"]
        speed = min(MAX_SPEED, max(MIN_SPEED, speed or 1.0))
        pitch = min(MAX_PITCH, max(MIN_PITCH, pitch or 1.0))
        kokoro_code = (getattr(self._settings, "kokoro_voices", None) or {}).get(name)
        if kokoro_code and name not in self._settings.tts_voices:
            # Kokoro sets the tempo itself; the pitch shift also speeds it up by `pitch`: compensated in the tempo
            clean_text = lexicon().spoken(clean_text, language, kokoro_engine(kokoro_code))
            return self._kokoro_wav(clean_text, kokoro_code, speed, pitch, phoneme_timings, prosody)
        aligned = self._aligned_voice(name) if phoneme_timings else None
        voice = aligned or self._load_voice(name)
        clean_text = lexicon().spoken(clean_text, language, piper_engine(voice))
        buffer = io.BytesIO()
        alignments = None
        with wave.open(buffer, "wb") as wav_file:
            config = self._synthesis_config(voice, speed, pitch, getattr(prosody, "variation", 1.0))
            if aligned is not None:                       # the same voice, also telling each phoneme's length
                alignments = voice.synthesize_wav(clean_text, wav_file, syn_config=config, include_alignments=True)
            elif hasattr(voice, "synthesize_wav"):          # piper-tts >= 1.3
                voice.synthesize_wav(clean_text, wav_file, syn_config=config)
            else:                                          # earlier versions
                voice.synthesize(clean_text, wav_file)
        audio = buffer.getvalue()
        shifted = abs(pitch - 1.0) > 0.005
        audio = shift_pitch(audio, pitch) if shifted else audio
        audio, cut = _shaped(audio, prosody)
        if alignments:
            from engine.assistant.speech.piper_alignment import timings

            self._note_timings(audio, timings(alignments, voice.config.sample_rate), pitch if shifted else 1.0, cut)
        return audio

    def prepare_aligned(self):
        """Every Piper voice's aligned copy made ahead, in a background thread at the lowest priority (lip-sync:
        engine/app/warm_up.py at the engine's start); None when nothing is to be made."""
        if self._aligned_dir is None:
            return None
        from engine.assistant.speech.piper_alignment import start_preparing
        from engine.tools.media.voices import VOICE_PYTHON

        python = Path(getattr(self._settings, "voice_python", "") or str(VOICE_PYTHON)).expanduser()
        return start_preparing(list(self._settings.tts_voices.values()), self._aligned_dir, python,
                               self._aligned_legacy)

    def _aligned_voice(self, name: str):
        """The Piper voice `name` from its patched copy (piper_alignment.py), loaded once; None when unavailable."""
        path = self._settings.tts_voices.get(name)
        if self._aligned_dir is None or not path or not path.exists():
            return None
        key = f"{name}#aligned"
        with self._lock:
            if key in self._voices:
                self._used[key] = time.monotonic()
                return self._voices[key]
        from engine.assistant.speech.piper_alignment import aligned_copy
        from engine.tools.media.voices import VOICE_PYTHON

        python = Path(getattr(self._settings, "voice_python", "") or str(VOICE_PYTHON)).expanduser()
        copy = aligned_copy(path, self._aligned_dir, python, legacy_dir=self._aligned_legacy)
        if copy is None:
            return None
        try:
            from piper import PiperVoice

            loaded = PiperVoice.load(str(copy))
        except Exception as exc:                           # a damaged copy: the plain voice, no timings
            logger.info("Aligned Piper voice '%s' not loaded: %s", name, exc)
            return None
        with self._lock:
            self._voices[key] = loaded
            self._used[key] = time.monotonic()
        return loaded

    @staticmethod
    def _note_timings(audio: bytes, timings: dict | None, pitch: float, cut: float = 0.0) -> None:
        """A voice's phoneme timings kept for the avatar's mouth; the pitch shift plays it `pitch` times faster, and
        `cut` seconds of leading silence were removed (voice_prosody.shape)."""
        if not timings:
            return
        from engine.integrations.lipsync import store

        scale = 1.0 / pitch
        start = timings.get("start", 0.0) * scale - cut
        store.note_timings(audio, {"phonemes": timings["phonemes"], "start": start,
                                   "durations": [d * scale for d in timings["durations"]]})

    @staticmethod
    def _synthesis_config(voice, speed: float, pitch: float, variation: float = 1.0):
        """Piper settings for a speed/pitch other than the natural ones (None = the voice defaults); `variation`
        scales noise_scale, the variance of the voice's prosody (how much its pitch and energy vary, R15.14)."""
        varied = abs((variation or 1.0) - 1.0) >= 0.005
        if abs(speed - 1.0) < 0.005 and abs(pitch - 1.0) < 0.005 and not varied:
            return None
        try:
            from piper.config import SynthesisConfig
        except ImportError:
            return None
        base = getattr(getattr(voice, "config", None), "length_scale", None) or 1.0
        if not varied:
            return SynthesisConfig(length_scale=base * pitch / speed)
        noise = getattr(getattr(voice, "config", None), "noise_scale", None) or 0.667     # Piper's own default
        return SynthesisConfig(length_scale=base * pitch / speed, noise_scale=noise * variation)


def _shaped(audio: bytes, prosody) -> tuple[bytes, float]:
    """The clip with the moment's pauses and gain (voice_prosody.shape); unchanged without a prosody."""
    if prosody is None:
        return audio, 0.0
    from engine.assistant.speech.voice_prosody import shape

    return shape(audio, prosody)


def shift_pitch(wav_bytes: bytes, factor: float) -> bytes:
    """Same samples declared at a different rate: pitch and tempo both change by `factor` (cheap, no resampling)."""
    with wave.open(io.BytesIO(wav_bytes), "rb") as source:
        params = source.getparams()
        frames = source.readframes(params.nframes)
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as target:
        target.setnchannels(params.nchannels)
        target.setsampwidth(params.sampwidth)
        target.setframerate(int(round(params.framerate * factor)))
        target.writeframes(frames)
    return buffer.getvalue()
