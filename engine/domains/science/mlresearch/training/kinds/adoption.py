"""
finetune_run export of an embedding or voice run: what the trained model is and how it would be put to use. Nothing
is ever put to use by itself.

  embedding   the trained sentence-embedding folder (<run>/model) and the retrieval before / after. CarlEgid's own
              embedding model is NEVER swapped automatically: the memories, the knowledge index and the workflow
              examples were embedded with the current one, and another model's vectors are not comparable with them,
              so a swap means re-embedding all of them first. mlresearch.training_embedding_adopt (off) only decides
              whether the export also lists the adoption steps (GGUF conversion, the Ollama model, the settings
              lines, the re-embedding); with run: true nothing runs: the owner adopts it by hand
  voice       the trained Piper voice (<run>/voice/<name>.onnx + .onnx.json). Planned by default; run: true (asked)
              copies it into the voices store, <data_dir>/voices/<user>/trained/<name>.onnx with its record (the
              consent declaration, the run, the base), never over an existing voice. It speaks only when it is
              chosen: the settings line speech.tts_voices is given, nothing is changed
"""

from __future__ import annotations

import json
import shutil
import time
from pathlib import Path
from typing import Any

from engine.domains.science.mlresearch.training import run_files as files
from engine.domains.science.mlresearch.training.kinds import EMBEDDING

MODEL, VOICE_DIR, RETRIEVAL = "model", "voice", "retrieval.json"
NO_SWAP = ("CarlEgid's embedding model is never swapped by itself: the memories, the knowledge index and the workflow "
           "examples were embedded with the current model, so a new one needs all of them re-embedded first. "
           "mlresearch.training_embedding_adopt (off) lists the adoption steps; the owner makes them by hand.")


def _out(route: str, name: str, commands: list[str], ran: bool, **extra) -> dict:
    return {"operation": "export", "route": route, "name": name, "modelfile": "", "commands": commands, "ran": ran,
            **extra}


def retrieval(run_dir: Path) -> dict:
    """The run's measure before / after (metrics/retrieval.json), {} before the run measured it."""
    return files.read_json(Path(run_dir) / files.METRICS / RETRIEVAL)


def embedding_export(run_dir: Path, args: dict, settings: Any) -> dict:
    """The trained embedding model, its measure and (switch on) the adoption steps; ValueError when not ready."""
    from engine.domains.science.mlresearch import ml_settings

    folder = Path(run_dir) / MODEL
    if not (folder / "config.json").is_file():
        raise ValueError(f"{Path(run_dir).name} has no trained model yet (it is "
                         f"{files.read_json(Path(run_dir) / files.RUN).get('status') or 'not finished'})")
    if args.get("run"):
        raise ValueError("an embedding model is adopted by hand, never by an export run: " + NO_SWAP)
    name = str(args.get("name") or f"{Path(run_dir).name.lower()}-embed")
    measure = retrieval(run_dir)
    result = _out("embedding", name, [], False, model_dir=str(folder), retrieval=measure, note=NO_SWAP,
                  disk_mb=round(files.folder_mb(folder)))
    if not bool(getattr(ml_settings(settings), "training_embedding_adopt", False)):
        result["adoption"] = {"allowed": False, "setting": "mlresearch.training_embedding_adopt"}
        return result
    gguf = folder / f"{name}.gguf"
    result["commands"] = [f"python <llama.cpp>/convert_hf_to_gguf.py {folder} --outfile {gguf} --outtype f16",
                          f"ollama create {name} -f {folder / 'Modelfile'}  (Modelfile: FROM ./{gguf.name})"]
    result["adoption"] = {"allowed": True, "settings": [f"memory.embedding_model: {name}"],
                          "then": "re-embed every memory, the knowledge index and the workflow examples before "
                                  "the first turn with the new model",
                          "better": bool((measure.get("delta") or {}).get("ndcg@10", 0) > 0)}
    return result


def voices_store(settings: Any, user_id: str | None) -> Path:
    """<the user's voices folder>/trained, as the saved voices are laid out (engine/assistant/speech/voice_store.py:
    the media folder of his reference person, else CarlEgid's; the guest's: CarlEgid's media/voices)."""
    from engine.assistant.speech import voice_store

    return voice_store.folder(Path(settings.paths.data_dir), user_id) / "trained"


def voice_export(run_dir: Path, args: dict, settings: Any, user_id: str | None) -> dict:
    """The trained voice planned into the voices store, or (run) copied there; ValueError when it cannot be."""
    job = files.read_json(Path(run_dir) / files.PLAN)
    voice = job.get("voice") or {}
    name = str(voice.get("name") or "voice")
    source = Path(run_dir) / VOICE_DIR / f"{name}.onnx"
    if not source.is_file() or not source.with_suffix(".onnx.json").is_file():
        raise ValueError(f"{Path(run_dir).name} has no trained voice yet (it is "
                         f"{files.read_json(Path(run_dir) / files.RUN).get('status') or 'not finished'})")
    if voice.get("consent") not in ("own", "given"):
        raise ValueError("this run carries no declaration of consent: its voice is not stored")
    target = voices_store(settings, user_id) / f"{name}.onnx"
    choose = f"speech.tts_voices: {{{name}: {target}}}  (in config/settings.local.yaml: it speaks only once chosen)"
    result = _out("voice_store", name, [], False, voice=str(source), target=str(target), choose=choose,
                  consent=voice.get("consent"), disk_mb=round(source.stat().st_size / 1024 / 1024))
    if not args.get("run"):
        return result
    if target.exists():
        raise ValueError(f"a voice named {name} is already in the voices store: nothing is replaced (train again "
                         "with another voice_name)")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)
    shutil.copy2(source.with_suffix(".onnx.json"), target.with_suffix(".onnx.json"))
    record = {"name": name, "user_id": user_id, "engine": "piper", "consent": voice.get("consent"),
              "consent_declared_at": voice.get("declared_at"), "declared_by": voice.get("declared_by"),
              "run": Path(run_dir).name, "base_checkpoint": job.get("base_model"), "stored_at": time.time()}
    target.with_suffix(".json").write_text(json.dumps(record, indent=1), encoding="utf-8")
    result.update(ran=True, stored=True)
    return result


def export(kind: str, run_dir: Path, args: dict, settings: Any, user_id: str | None) -> dict:
    return embedding_export(run_dir, args, settings) if kind == EMBEDDING else \
        voice_export(run_dir, args, settings, user_id)



def describe(data: dict) -> str:
    """The export's answer in one paragraph."""
    if data["route"] == "voice_store":
        where = "stored in the voices store" if data["ran"] else "ready for the voices store (run: true stores it)"
        return f"Voice {data['name']} {where}: {data['target']}. To speak with it: {data['choose']}."
    measure = data.get("retrieval") or {}
    change = measure.get("delta") or {}
    told = (f"nDCG@10 {measure['before'].get('ndcg@10')} -> {measure['after'].get('ndcg@10')} "
            f"({change.get('ndcg@10', 0):+.4f}) on {measure['before'].get('queries')} held-out queries"
            if measure.get("before") and measure.get("after") else "retrieval not measured yet")
    steps = f" Adoption steps: {'; '.join(data['commands'])}." if data["commands"] else ""
    return f"Embedding model {data['model_dir']}: {told}. {data['note']}{steps}"
