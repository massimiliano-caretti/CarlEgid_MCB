"""
Helper run in the "carlegid_voice" environment: speech synthesis with multilingual
Chatterbox using a short sample of the desired voice as reference.

Usage:
    python voice_clone.py <text_file.txt> <sample.wav> <output.wav> [language] [device] [exaggeration]
    python voice_clone.py --serve [device]

The text is read from a file (it can be long); it is split into sentences and
generated piece by piece, then joined into a single WAV file.

--serve keeps the model loaded and synthesises the requests that arrive on stdin, one JSON
object per line ({"text", "reference", "output", "language", "exaggeration", "cfg_weight"}),
answering each with a line "@@RESULT {json}". It is used to read the answers aloud with a saved
voice (engine/assistant/speech/cloned_voice.py) and exits when stdin is closed. Chatterbox always applies
its audio watermark.

Offline at run time: the Hugging Face hub is put in offline mode (HF_HUB_OFFLINE=1 unless the caller sets it), so the
model comes from the local cache only; a missing model is reported instead of being downloaded silently (the one-time
download is the user's choice: run once with HF_HUB_OFFLINE=0).
"""

import json
import os
import re
import sys

MAX_CHARS_PER_PIECE = 280
RESULT_PREFIX = "@@RESULT "
DEFAULT_LANGUAGE = "en"


def split_text(text: str) -> list[str]:
    sentences = re.split(r"(?<=[.!?;:])\s+", text.strip())
    pieces, current = [], ""
    for sentence in sentences:
        if current and len(current) + len(sentence) > MAX_CHARS_PER_PIECE:
            pieces.append(current)
            current = sentence
        else:
            current = f"{current} {sentence}".strip()
    if current:
        pieces.append(current)
    return pieces


def offline_hub() -> None:
    """No network at run time: the model is read from the local Hugging Face cache (the caller may override)."""
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")


def pick_language(language, supported) -> str:
    """Two-letter code the model supports, DEFAULT_LANGUAGE otherwise."""
    code = str(language or DEFAULT_LANGUAGE).lower()[:2]
    return code if code in supported else DEFAULT_LANGUAGE


def synthesize(model, text: str, language: str, reference: str, exaggeration: float, cfg_weight: float,
               progress: bool = False):
    """One waveform for the whole text (generated sentence group by sentence group, then joined)."""
    import torch

    pieces = split_text(text)
    if not pieces:
        raise ValueError("empty text")
    waves = []
    for number, piece in enumerate(pieces, 1):
        if progress:
            print(f"piece {number}", flush=True)
        waves.append(model.generate(piece, language_id=language, audio_prompt_path=reference,
                                    exaggeration=exaggeration, cfg_weight=cfg_weight))
    return torch.cat(waves, dim=-1) if len(waves) > 1 else waves[0]


def cfg_for(exaggeration: float) -> float:
    """More expressive speech needs a lower CFG weight to keep a natural pace (Chatterbox advice)."""
    return 0.5 if exaggeration <= 0.5 else round(0.5 - (exaggeration - 0.5) * 0.4, 3)


def serve(device: str) -> None:
    """Persistent mode: one request per stdin line, one "@@RESULT" line per answer."""
    offline_hub()
    import torchaudio
    from chatterbox.mtl_tts import SUPPORTED_LANGUAGES, ChatterboxMultilingualTTS

    model = ChatterboxMultilingualTTS.from_pretrained(device=device)
    print(RESULT_PREFIX + json.dumps({"ready": True, "device": device}), flush=True)
    for line in sys.stdin:
        try:
            request = json.loads(line)
            language = pick_language(request.get("language"), SUPPORTED_LANGUAGES)
            exaggeration = min(1.0, max(0.0, float(request.get("exaggeration", 0.5))))
            cfg_weight = float(request.get("cfg_weight", cfg_for(exaggeration)))
            audio = synthesize(model, str(request["text"]), language, request["reference"], exaggeration, cfg_weight)
            torchaudio.save(request["output"], audio.cpu(), model.sr)
            print(RESULT_PREFIX + json.dumps({"ok": True}), flush=True)
        except Exception as exc:       # noqa: BLE001 - every failure is reported to the engine, the worker survives
            print(RESULT_PREFIX + json.dumps({"ok": False, "error": str(exc)[:300]}), flush=True)


def main() -> None:
    if len(sys.argv) > 1 and sys.argv[1] == "--serve":
        serve(sys.argv[2] if len(sys.argv) > 2 else "cpu")
        return
    text_file, reference, output = sys.argv[1], sys.argv[2], sys.argv[3]
    device = sys.argv[5] if len(sys.argv) > 5 else "cpu"
    exaggeration = min(1.0, max(0.0, float(sys.argv[6]))) if len(sys.argv) > 6 else 0.5

    offline_hub()
    import torchaudio
    from chatterbox.mtl_tts import SUPPORTED_LANGUAGES, ChatterboxMultilingualTTS

    language = pick_language(sys.argv[4] if len(sys.argv) > 4 else "", SUPPORTED_LANGUAGES)
    with open(text_file, encoding="utf-8") as handle:
        text = handle.read()
    model = ChatterboxMultilingualTTS.from_pretrained(device=device)
    audio = synthesize(model, text, language, reference, exaggeration, cfg_for(exaggeration), progress=True)
    torchaudio.save(output, audio.cpu(), model.sr)
    print("ok", flush=True)


if __name__ == "__main__":
    main()
