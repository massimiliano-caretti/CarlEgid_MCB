"""
Helper run in the "carlegid_whisperspeech" environment: speech synthesis with WhisperSpeech (Collabora, MIT), a second
voice-cloning engine next to Chatterbox (voice_clone.py). The voice comes from a speaker embedding (SpeechBrain's
ECAPA model) taken from a short sample of the desired voice; WhisperSpeech is strongest in English.

Usage:
    python whisperspeech_tts.py <text_file.txt> <sample.wav> <output.wav> [language] [device] [embedding.npy] [t2s]
    python whisperspeech_tts.py --serve [device] [t2s model file]

The text-to-semantic model is the small one (t2s-v1.95-small-8lang) unless the medium one is named
(t2s-v1.95-medium-7lang, the engine "whisperspeech_medium"); any other name falls back to the small one.

The text is split into sentence groups (voice_clone.split_text), generated piece by piece and joined into one 16-bit
mono WAV at 24 kHz.

--serve keeps the models loaded and synthesises the requests that arrive on stdin, one JSON object per line
({"text", "reference", "output", "language", "embedding" optional, "cps" optional}), answering each with a line
"@@RESULT {json}" ({"ok": true} or {"ok": false, "error"}); the first line is "@@RESULT {"ready": true}" (or
{"ready": false, "error"}). It exits when stdin is closed. On the GPU its memory is capped at the engine's budget and
given back after every request (voice_clone.cap_gpu_memory); a start or a request out of it answers "out_of_memory"
and the engine's worker starts again on the CPU.

"embedding" is a .npy file next to the saved voice: read when it is newer than the sample, else computed from the sample
and written there (a plain float array, never a pickle), so a voice is analysed once.

Offline at run time: HF_HUB_OFFLINE=1 unless the caller sets it; the models come from the local caches only (the
one-time download is the user's choice: docs/OPTIONAL_COMPONENTS.md).
"""

import json
import os
import sys
from pathlib import Path

try:                                   # run as a script: the helpers folder is on sys.path
    from voice_clone import cap_gpu_memory, failure, free_gpu_cache, prepare_gpu_budget, split_text
except ImportError:                    # imported by the engine's tests
    from engine.sandbox.helpers.voice_clone import (cap_gpu_memory, failure, free_gpu_cache, prepare_gpu_budget,
                                                    split_text)

RESULT_PREFIX = "@@RESULT "
SAMPLE_RATE = 24000
DEFAULT_LANGUAGE = "en"
DEFAULT_CPS = 15                       # WhisperSpeech's speaking rate (characters per second)
T2S_SMALL, T2S_MEDIUM = "t2s-v1.95-small-8lang.model", "t2s-v1.95-medium-7lang.model"
T2S_REF = f"collabora/whisperspeech:{T2S_SMALL}"
S2A_REF = "collabora/whisperspeech:s2a-v1.9-base-7lang.model"
SPEAKER_MODEL = "speechbrain/spkrec-ecapa-voxceleb"
# The languages the multilingual models were trained on (Collabora's 8lang / 7lang releases)
LANGUAGES = ("en", "pl", "de", "fr", "it", "nl", "es", "pt")


def offline_hub() -> None:
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")


def pick_language(language) -> str:
    code = str(language or DEFAULT_LANGUAGE).lower()[:2]
    return code if code in LANGUAGES else DEFAULT_LANGUAGE


def pick_cps(value) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return DEFAULT_CPS
    return min(25.0, max(8.0, number)) if number == number else DEFAULT_CPS


RESULTS = sys.stdout                   # --serve: the libraries' own output goes to stderr, only answers come here


def answer(data: dict) -> None:
    RESULTS.write("\n" + RESULT_PREFIX + json.dumps(data) + "\n")   # on a line of its own, whatever came before
    RESULTS.flush()


def speechbrain_dir() -> Path:
    """Where SpeechBrain links the speaker model's files (its savedir)."""
    return Path(os.path.expanduser("~/.cache/speechbrain/spkrec-ecapa-voxceleb"))


class Speaker:
    """Speaker embeddings, computed once per sample (in memory, and in the .npy cache the engine names)."""

    def __init__(self, device: str):
        self.device = device
        self._encoder = None
        self._memory: dict = {}

    def _encoder_model(self):
        if self._encoder is None:
            # From the local snapshot: SpeechBrain 0.5's own download path does not work with huggingface_hub 1+
            from huggingface_hub import snapshot_download
            from speechbrain.pretrained import EncoderClassifier
            source = snapshot_download(SPEAKER_MODEL, local_files_only=True)
            self._encoder = EncoderClassifier.from_hparams(source, savedir=str(speechbrain_dir()),
                                                           overrides={"pretrained_path": source},
                                                           run_opts={"device": self.device})
        return self._encoder

    def compute(self, reference: str):
        import torchaudio
        samples, rate = torchaudio.load(reference)
        samples = samples[:, :rate * 30]                       # the first 30 s, as WhisperSpeech's own pipeline
        encoder = self._encoder_model()
        normalized = encoder.audio_normalizer(samples[0], rate)
        return encoder.encode_batch(normalized.unsqueeze(0))[0, 0].float().cpu().numpy()

    def get(self, reference: str, cache: str = ""):
        import numpy as np
        import torch
        stamp = os.stat(reference).st_mtime_ns
        key = (reference, stamp)
        if key not in self._memory:
            vector = None
            if cache and os.path.isfile(cache) and os.stat(cache).st_mtime_ns >= stamp:
                vector = np.load(cache, allow_pickle=False)
            if vector is None or vector.shape != (192,):
                vector = self.compute(reference)
                if cache:
                    np.save(cache, vector.astype("float32"), allow_pickle=False)
            self._memory = {key: vector}                       # one voice at a time is enough
        return torch.tensor(self._memory[key], device=self.device)


def t2s_ref(name: str = "") -> str:
    """The text-to-semantic model to load: the medium one only when named, else the small one."""
    return f"collabora/whisperspeech:{T2S_MEDIUM}" if str(name or "").strip() == T2S_MEDIUM else T2S_REF


def load_pipeline(device: str, t2s: str = T2S_REF):
    offline_hub()
    prepare_gpu_budget()
    cap_gpu_memory(device)
    from whisperspeech.pipeline import Pipeline
    pipe = Pipeline(t2s_ref=t2s, s2a_ref=S2A_REF, device=device, optimize=True, torch_compile=False)
    if not hasattr(pipe, "t2s") or not hasattr(pipe, "s2a"):
        raise RuntimeError("WhisperSpeech models not in the local cache")
    return pipe


def synthesize(pipe, speaker, text: str, language: str, cps: float, progress: bool = False):
    """A float waveform (numpy, 24 kHz) of the whole text, sentence group by sentence group."""
    import numpy as np

    pieces = split_text(text)
    if not pieces:
        raise ValueError("empty text")
    waves = []
    for number, piece in enumerate(pieces, 1):
        if progress:
            print(f"piece {number}", flush=True)
        stoks = pipe.t2s.generate(piece, cps=cps, lang=language, show_progress_bar=False)[0]
        atoks = pipe.s2a.generate(stoks, speaker.unsqueeze(0), show_progress_bar=False)
        waves.append(pipe.vocoder.decode(atoks).float().cpu().numpy().reshape(-1))
    return np.concatenate(waves)


def write_wav(path: str, audio) -> None:
    import soundfile as sf
    sf.write(path, audio, SAMPLE_RATE, subtype="PCM_16")


def serve(device: str, t2s: str = T2S_REF, loader=None) -> None:
    sys.stdout = sys.stderr                     # progress bars and prints of the libraries never mix with answers
    try:
        pipe = (loader or load_pipeline)(device, t2s)
        speakers = Speaker(device)
    except Exception as exc:                        # not installed, the models not in the cache, out of the budget
        answer(failure(exc, "ready"))
        return
    answer({"ready": True, "device": device})
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            request = json.loads(line)
            speaker = speakers.get(str(request["reference"]), str(request.get("embedding") or ""))
            audio = synthesize(pipe, speaker, str(request["text"]), pick_language(request.get("language")),
                               pick_cps(request.get("cps")))
            write_wav(str(request["output"]), audio)
            answer({"ok": True})
        except Exception as exc:                    # one bad request never stops the worker
            answer(failure(exc))
        finally:
            if device.startswith("cuda"):
                free_gpu_cache()


def main(argv: list[str]) -> None:
    if len(argv) > 1 and argv[1] == "--serve":
        serve(argv[2] if len(argv) > 2 else "cpu", t2s_ref(argv[3] if len(argv) > 3 else ""))
        return
    if len(argv) < 4:
        sys.exit("usage: whisperspeech_tts.py <text_file> <sample.wav> <output.wav> [language] [device] [embedding.npy]"
                 " | --serve [cpu|cuda] [t2s model file]")
    text_file, reference, output = argv[1], argv[2], argv[3]
    language = pick_language(argv[4] if len(argv) > 4 else "")
    device = argv[5] if len(argv) > 5 else "cpu"
    cache = argv[6] if len(argv) > 6 else ""
    t2s = t2s_ref(argv[7] if len(argv) > 7 else "")
    with open(text_file, encoding="utf-8") as handle:
        text = handle.read()
    pipe = load_pipeline(device, t2s)
    speaker = Speaker(device).get(reference, cache)
    write_wav(output, synthesize(pipe, speaker, text, language, DEFAULT_CPS, progress=True))
    print("ok", flush=True)


if __name__ == "__main__":
    main(sys.argv)
