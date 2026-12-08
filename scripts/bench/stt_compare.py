"""
Speech-to-text engines compared on a small Italian set: faster-whisper small and large-v3 (the engine's two
qualities, the same options as engine/assistant/speech/speech_to_text.py: VAD, beam 5) against NVIDIA
Parakeet-TDT-0.6B-v3 (its worker in the carlegid_vllm environment, engine/assistant/speech/parakeet_worker.py).

  WER / CER   Levenshtein distance over words / characters divided by the reference length, summed over the set,
              after a light normalisation (Unicode NFC, lower case, punctuation removed, apostrophes split, whitespace
              collapsed; accents kept)
  load s      seconds to load the model (Parakeet: the worker's start, which includes its environment's imports)
  RTF         seconds of work per second of audio over the whole set (lower is faster), the first clip excluded
              (warm-up)

The set: a folder of clip.wav + clip.txt pairs (--set DIR, e.g. real recordings), or one made here (--make-set DIR)
by the installed Italian voices reading SENTENCES: Piper paola / riccardo (in this Python) and Kokoro sara / nicola
(the carlegid_voice environment), 16 kHz mono. Synthetic speech is clean: it ranks the engines, a real recording set
measures them.

    python scripts/bench/stt_compare.py --make-set DIR
    CUDA_VISIBLE_DEVICES="" python scripts/bench/stt_compare.py --set DIR [--engines small,large-v3,parakeet]
        [--device cpu|cuda|auto] [--json out.json]

Nothing is downloaded: the faster-whisper models are read from ~/00_MODELLI_LLM/faster-whisper-<name> (or the
Hugging Face cache), Parakeet from ~/00_MODELLI_LLM/parakeet-tdt-0.6b-v3; an engine whose files are missing is
reported as skipped.
"""

from __future__ import annotations

import argparse
import io
import json
import re
import sys
import time
import unicodedata
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

MODELS = Path.home() / "00_MODELLI_LLM"
SAMPLE_RATE = 16000
SENTENCES = (
    "Buongiorno, oggi il cielo sopra Bologna è coperto e nel pomeriggio è prevista pioggia.",
    "Perché la riunione di martedì è stata spostata alle undici e mezza?",
    "Il treno per Milano parte dal binario sette con venti minuti di ritardo.",
    "Ricordami di comprare il pane, le uova e una bottiglia di olio d'oliva.",
    "La funzione restituisce un elenco ordinato dei file modificati nell'ultima settimana.",
    "Mia nonna preparava i tortellini a mano ogni domenica mattina.",
    "Secondo l'ultimo rapporto, la produzione industriale è cresciuta del tre per cento.",
    "Puoi tradurre questo paragrafo in inglese e poi riassumerlo in due frasi?",
)
PIPER_VOICES = {"paola": Path.home() / "piper-voices" / "it" / "it_IT-paola-medium.onnx",
                "riccardo": Path.home() / "piper-voices" / "it" / "it_IT-riccardo-x_low.onnx"}
KOKORO_VOICES = {"sara": "if_sara", "nicola": "im_nicola"}
KOKORO_PYTHON = Path.home() / "miniforge3" / "envs" / "carlegid_voice" / "bin" / "python"


# -- scoring --------------------------------------------------------------------------------------------------------

def normalise(text: str) -> str:
    text = unicodedata.normalize("NFC", text).lower().replace("’", "'").replace("'", " ")
    text = re.sub(r"[^\w\s]", " ", text)
    return " ".join(text.split())


def distance(reference: list, hypothesis: list) -> int:
    previous = list(range(len(hypothesis) + 1))
    for i, ref in enumerate(reference, 1):
        current = [i] + [0] * len(hypothesis)
        for j, hyp in enumerate(hypothesis, 1):
            current[j] = min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (ref != hyp))
        previous = current
    return previous[-1]


def error_rates(pairs: list[tuple[str, str]]) -> tuple[float, float]:
    """(WER, CER) over the whole set."""
    words = sum(distance(normalise(r).split(), normalise(h).split()) for r, h in pairs)
    chars = sum(distance(list(normalise(r)), list(normalise(h))) for r, h in pairs)
    return (words / max(1, sum(len(normalise(r).split()) for r, _ in pairs)),
            chars / max(1, sum(len(normalise(r)) for r, _ in pairs)))


# -- the set --------------------------------------------------------------------------------------------------------

def to_16k_wav(audio: bytes) -> bytes:
    from engine.assistant.speech.speech_to_text import decode_audio

    samples = decode_audio(audio)
    out = io.BytesIO()
    with wave.open(out, "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(SAMPLE_RATE)
        file.writeframes((np.clip(samples, -1, 1) * 32767).astype(np.int16).tobytes())
    return out.getvalue()


def make_set(folder: Path) -> int:
    folder.mkdir(parents=True, exist_ok=True)
    made = 0
    for name, path in PIPER_VOICES.items():
        if not path.is_file():
            print(f"Piper {name}: voice file missing, skipped")
            continue
        from piper import PiperVoice

        voice = PiperVoice.load(str(path))
        for index, sentence in enumerate(SENTENCES):
            out = io.BytesIO()
            with wave.open(out, "wb") as file:
                voice.synthesize_wav(sentence, file)
            made += _save(folder, f"piper_{name}_{index:02d}", to_16k_wav(out.getvalue()), sentence)
    from engine.assistant.speech.kokoro_voice import KokoroWorker

    kokoro = KokoroWorker(KOKORO_PYTHON, idle_s=0)
    if kokoro.installed:
        try:
            for name, code in KOKORO_VOICES.items():
                for index, sentence in enumerate(SENTENCES):
                    made += _save(folder, f"kokoro_{name}_{index:02d}", to_16k_wav(kokoro.synthesize(sentence, code)),
                                  sentence)
        finally:
            kokoro.stop()
    else:
        print("Kokoro: not installed in carlegid_voice, skipped")
    print(f"{made} clips in {folder}")
    return made


def _save(folder: Path, stem: str, wav: bytes, text: str) -> int:
    (folder / f"{stem}.wav").write_bytes(wav)
    (folder / f"{stem}.txt").write_text(text + "\n", encoding="utf-8")
    return 1


def load_set(folder: Path) -> list[tuple[str, np.ndarray, str]]:
    from engine.assistant.speech.speech_to_text import decode_audio

    clips = []
    for wav in sorted(folder.glob("*.wav")):
        text = wav.with_suffix(".txt")
        if text.is_file():
            clips.append((wav.stem, decode_audio(wav.read_bytes()), text.read_text(encoding="utf-8").strip()))
    return clips


# -- engines --------------------------------------------------------------------------------------------------------

def whisper_folder(name: str) -> str | None:
    folder = MODELS / f"faster-whisper-{name}"
    if (folder / "model.bin").is_file():
        return str(folder)
    from engine.assistant.speech.speech_to_text import local_model_path

    return local_model_path(name)


def run_whisper(name: str, clips, device: str) -> dict:
    folder = whisper_folder(name)
    if folder is None:
        return {"engine": name, "skipped": "model not on this computer"}
    from faster_whisper import WhisperModel

    started = time.monotonic()
    model = WhisperModel(folder, device="cuda" if device == "cuda" else "cpu",
                         compute_type="int8" if device != "cuda" else "int8_float16", local_files_only=True)
    load = time.monotonic() - started

    def read(samples):
        segments, _ = model.transcribe(samples, language="it", vad_filter=True, beam_size=5)
        return " ".join(segment.text.strip() for segment in segments)
    return _measure(f"whisper {name}", clips, read, load)


def run_parakeet(clips, device: str) -> dict:
    from engine.assistant.speech import parakeet_worker

    worker = parakeet_worker.ParakeetWorker(folder=MODELS / parakeet_worker.MODEL_FOLDER, idle_s=0, device=device)
    reason = worker.missing()
    if reason:
        return {"engine": parakeet_worker.LABEL, "skipped": f"{reason} missing ({worker.folder})"}
    started = time.monotonic()
    if not worker.warm():
        return {"engine": parakeet_worker.LABEL, "skipped": "the worker did not start (see the engine log)"}
    load = time.monotonic() - started

    def read(samples):
        return " ".join(segment["text"] for segment in worker.transcribe(samples))
    try:
        result = _measure(parakeet_worker.LABEL, clips, read, load)
        result["device"] = worker.device
        return result
    finally:
        worker.stop()


def _measure(label: str, clips, read, load: float) -> dict:
    pairs, rows, work, audio = [], [], 0.0, 0.0
    for index, (stem, samples, reference) in enumerate(clips):
        started = time.monotonic()
        hypothesis = read(samples)
        seconds = time.monotonic() - started
        if index:                                       # the first clip warms up
            work += seconds
            audio += samples.size / SAMPLE_RATE
        pairs.append((reference, hypothesis))
        rows.append({"clip": stem, "seconds": round(seconds, 3), "text": hypothesis,
                     "wer": round(error_rates([(reference, hypothesis)])[0], 4)})
    wer, cer = error_rates(pairs)
    return {"engine": label, "clips": len(clips), "wer": round(wer, 4), "cer": round(cer, 4),
            "load_s": round(load, 2), "rtf": round(work / audio, 4) if audio else None, "rows": rows}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--make-set", type=Path, help="write the synthetic Italian set to this folder and exit")
    parser.add_argument("--set", type=Path, help="folder of clip.wav + clip.txt pairs")
    parser.add_argument("--engines", default="small,large-v3,parakeet")
    parser.add_argument("--device", default="cpu", choices=("cpu", "cuda", "auto"))
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    if args.make_set:
        return 0 if make_set(args.make_set) else 1
    if not args.set:
        parser.error("--set DIR (or --make-set DIR first)")
    clips = load_set(args.set)
    if not clips:
        print(f"no clip.wav + clip.txt pairs in {args.set}")
        return 1
    total = sum(samples.size for _, samples, _ in clips) / SAMPLE_RATE
    print(f"{len(clips)} clips, {total:.1f} s of audio, device {args.device}")
    results = []
    for engine in [name.strip() for name in args.engines.split(",") if name.strip()]:
        result = run_parakeet(clips, args.device) if engine == "parakeet" else run_whisper(engine, clips, args.device)
        results.append(result)
        if result.get("skipped"):
            print(f"{result['engine']:<24} skipped: {result['skipped']}")
        else:
            print(f"{result['engine']:<24} WER {result['wer']:.3f}  CER {result['cer']:.3f}  "
                  f"load {result['load_s']:.1f} s  RTF {result['rtf']}")
    if args.json:
        args.json.write_text(json.dumps({"clips": len(clips), "audio_s": round(total, 1), "device": args.device,
                                         "results": results}, indent=1, ensure_ascii=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
