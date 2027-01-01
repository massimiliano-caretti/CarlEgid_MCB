"""
I213 E1: the GGUF quantisation of a merged export chosen by measure (lora_export.py `quantize: auto`, train_lora.py
--export-ollama --route merged --quantize auto). Standard library only; llama.cpp's binaries are found, never
installed (llama-perplexity beside llama-quantize: b12359 ships both).

From the merged model's f16 GGUF, each candidate type (CANDIDATES within what the installed llama-quantize lists,
lora_imatrix.installed_types; --types for others of lora_imatrix.OFFERED) is quantized (with the importance matrix
for the types it improves, when one is given), then llama-perplexity measures every file AND the f16 one on the same
held-out text: the run's validation.jsonl as plain text (lora_calibration.row_text: never trained on) or a local
file. CPU only by default (-ngl 0 with no CUDA device visible): the chat keeps the GPU.

The pre-registered rule (choose()): the SMALLEST file whose perplexity is within MARGIN (+2 %) of the f16 file's;
when none is, the one with the lowest perplexity. The chosen file is renamed model-auto.gguf (what the Modelfile
names); the other candidates (model-candidate-<type>.gguf: files this step wrote, never an earlier fixed-type
export's model-<type>.gguf) are removed unless --keep-candidates. Every number goes to
<export>/quant_choice.json.

    python scripts/training/lora_quant_choice.py --f16 <export>/model-f16.gguf --text held-out.txt
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lora_imatrix import IMATRIX_TYPES, OFFERED, default_threads  # noqa: E402

PERPLEXITY_BINARY = "llama-perplexity.exe" if sys.platform == "win32" else "llama-perplexity"
CANDIDATES = ("Q4_K_M", "Q5_K_M", "Q6_K", "Q8_0")       # the types Ollama itself offers (lora_export.OLLAMA_QUANTS)
MARGIN = 0.02                                          # perplexity at most 2 % above the f16 file's
CONTEXT, MAX_CHUNKS = 512, 40                          # ~20k tokens: a few minutes per type on the CPU (1.7B)
TEXT_BYTES = CONTEXT * MAX_CHUNKS * 4 + 4096           # the validation text kept for it (~4 bytes per token)
CHOICE_FILE, CHOSEN_NAME = "quant_choice.json", "model-auto.gguf"
CANDIDATE_PREFIX = "model-candidate-"                  # never a fixed-type export's model-<type>.gguf: an
                                                       # earlier export's file is never removed
MIN_TOKENS = 2 * CONTEXT                               # llama-perplexity needs at least two contexts
FINAL = re.compile(r"Final estimate:\s*PPL\s*=\s*([0-9]+(?:\.[0-9]+)?)(?:\s*\+/-\s*([0-9]+(?:\.[0-9]+)?))?")
RULE = (f"the smallest file whose perplexity is within {MARGIN:.0%} of the f16 file's on the same held-out text; "
        "when none is, the lowest perplexity")

Runner = Callable[[list[str], dict], tuple[int, str]]


def find_perplexity(quantize: Path | None) -> Path | None:
    if quantize is not None and (Path(quantize).parent / PERPLEXITY_BINARY).is_file():
        return Path(quantize).parent / PERPLEXITY_BINARY
    found = shutil.which(PERPLEXITY_BINARY)
    return Path(found) if found else None


def parse_perplexity(output: str) -> tuple[float | None, float | None]:
    """(PPL, its +/-) of llama-perplexity's 'Final estimate' line; (None, None) without one."""
    found = FINAL.findall(output or "")
    if not found:
        return None, None
    value, error = found[-1]
    return float(value), (float(error) if error else None)


def candidate_types(listed: tuple[str, ...], wanted: list[str] | None = None) -> list[str]:
    """The types to try, smallest first: `wanted` (else CANDIDATES) within OFFERED and the installed list."""
    names = [name.upper() for name in (wanted or CANDIDATES)]
    return sorted((name for name in dict.fromkeys(names) if name in OFFERED and name in listed),
                  key=lambda name: OFFERED[name])


def choose(rows: list[dict], f16_ppl: float | None, margin: float = MARGIN) -> dict:
    """The pre-registered rule over rows {"type", "ppl", "bytes"} (rows without a ppl never chosen)."""
    measured = [row for row in rows if row.get("ppl") is not None and row.get("bytes")]
    if not measured or not f16_ppl:
        return {"type": None, "why": "nothing measured" if measured else "no candidate measured"}
    limit = f16_ppl * (1 + margin)
    within = [row for row in measured if row["ppl"] <= limit]
    if within:
        best = min(within, key=lambda row: (row["bytes"], row["ppl"]))
        return {"type": best["type"], "within_margin": True, "limit_ppl": round(limit, 4),
                "why": f"the smallest file within {margin:.0%} of f16's perplexity ({f16_ppl:.4f} -> at most "
                       f"{limit:.4f})"}
    best = min(measured, key=lambda row: (row["ppl"], row["bytes"]))
    return {"type": best["type"], "within_margin": False, "limit_ppl": round(limit, 4),
            "why": f"no candidate within {margin:.0%} of f16's perplexity ({f16_ppl:.4f}): the lowest one"}


def quantize_command(binary: Path, f16: Path, output: Path, kind: str, imatrix: Path | None) -> list[str]:
    matrix = ["--imatrix", str(imatrix)] if imatrix and kind in IMATRIX_TYPES else []
    return [str(binary), *matrix, str(f16), str(output), kind]


def perplexity_command(binary: Path, model: Path, text: Path, threads: int, ngl: int, chunks: int = MAX_CHUNKS,
                       context: int = CONTEXT) -> list[str]:
    return [str(binary), "-m", str(model), "-f", str(text), "-c", str(context), "--chunks", str(chunks),
            "-t", str(threads), "-ngl", str(ngl)]


def _env(ngl: int) -> dict:
    """No CUDA device at -ngl 0: a CUDA build would otherwise still offload large batches to the GPU."""
    return {**os.environ, **({"CUDA_VISIBLE_DEVICES": ""} if ngl == 0 else {})}


def _run(command: list[str], env: dict) -> tuple[int, str]:          # pragma: no cover - runs a binary
    done = subprocess.run(command, capture_output=True, text=True, env=env)
    return done.returncode, (done.stdout or "") + (done.stderr or "")


def measure(f16: Path, text: Path, quantize: Path, perplexity: Path, types: list[str], imatrix: Path | None = None,
            threads: int = 0, ngl: int = 0, chunks: int = MAX_CHUNKS, margin: float = MARGIN,
            keep_candidates: bool = False, runner: Runner | None = None, log=print) -> dict:
    """Quantize, measure and choose (module docstring); the result is also written beside the f16 file."""
    runner, folder = runner or _run, Path(f16).parent
    threads = threads or default_threads()
    env = _env(ngl)
    result = {"f16": str(f16), "text": str(text), "types": types, "margin": margin, "rule": RULE, "context": CONTEXT,
              "chunks": chunks, "threads": threads, "ngl": ngl, "imatrix": str(imatrix) if imatrix else None,
              "rows": [], "started": time.time()}

    def ppl_of(model: Path) -> tuple[float | None, float | None, float, str]:
        started = time.time()
        code, output = runner(perplexity_command(perplexity, model, text, threads, ngl, chunks), env)
        value, error = parse_perplexity(output) if code == 0 else (None, None)
        return value, error, round(time.time() - started, 1), "" if value is not None else output.strip()[-300:]

    f16_ppl, f16_error, seconds, problem = ppl_of(Path(f16))
    result.update(f16_ppl=f16_ppl, f16_ppl_error=f16_error, f16_bytes=Path(f16).stat().st_size, f16_seconds=seconds)
    log(json.dumps({"type": "F16", "ppl": f16_ppl, "seconds": seconds}), flush=True)
    if f16_ppl is None:
        result.update(choice={"type": None, "why": f"the f16 file's perplexity failed: {problem}"}, finished=time.time())
        return _write(folder, result)
    for kind in types:
        output = folder / f"{CANDIDATE_PREFIX}{kind}{'-imatrix' if imatrix and kind in IMATRIX_TYPES else ''}.gguf"
        started = time.time()
        code, text_out = runner(quantize_command(quantize, Path(f16), output, kind, imatrix), env)
        row = {"type": kind, "file": str(output), "quantize_seconds": round(time.time() - started, 1)}
        if code != 0 or not output.is_file():
            row["error"] = f"llama-quantize failed: {text_out.strip()[-300:]}"
        else:
            row["bytes"] = output.stat().st_size
            row["ppl"], row["ppl_error"], row["ppl_seconds"], problem = ppl_of(output)
            if row["ppl"] is None:
                row["error"] = f"llama-perplexity failed: {problem}"
            else:
                row["ppl_vs_f16"] = round(row["ppl"] / f16_ppl - 1, 5)
        result["rows"].append(row)
        log(json.dumps({key: row.get(key) for key in ("type", "bytes", "ppl", "ppl_vs_f16", "error")}), flush=True)
    choice = choose(result["rows"], f16_ppl, margin)
    if choice["type"]:
        chosen = next(row for row in result["rows"] if row["type"] == choice["type"])
        target = folder / CHOSEN_NAME
        os.replace(chosen["file"], target)
        choice.update(file=str(target), bytes=chosen["bytes"], ppl=chosen["ppl"])
        chosen["file"] = str(target)
    if not keep_candidates:
        for row in result["rows"]:
            if row["type"] != choice["type"] and Path(row["file"]).is_file():
                Path(row["file"]).unlink()                     # a candidate this step wrote
                row["removed"] = True
    result.update(choice=choice, finished=time.time())
    return _write(folder, result)


def _write(folder: Path, result: dict) -> dict:
    path = Path(folder) / CHOICE_FILE
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(json.dumps(result, indent=1), encoding="utf-8")
    temporary.replace(path)
    return result


def main(argv: list[str] | None = None) -> int:                 # pragma: no cover - runs llama.cpp
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--f16", required=True, help="the merged model's f16 GGUF (the candidates go beside it)")
    parser.add_argument("--text", required=True, help="the held-out text llama-perplexity reads")
    parser.add_argument("--quantize-binary", default="", help="llama-quantize (default: on the PATH)")
    parser.add_argument("--types", default=",".join(CANDIDATES), help="comma-separated, within lora_imatrix.OFFERED")
    parser.add_argument("--margin", type=float, default=MARGIN)
    parser.add_argument("--imatrix", default="", help="an importance matrix for the types it improves")
    parser.add_argument("--threads", type=int, default=0)
    parser.add_argument("--ngl", type=int, default=0, help="layers on the GPU (default 0: the CPU only)")
    parser.add_argument("--chunks", type=int, default=MAX_CHUNKS)
    parser.add_argument("--keep-candidates", action="store_true", help="keep the files not chosen")
    args = parser.parse_args(argv)
    from lora_imatrix import installed_types
    quantize = Path(args.quantize_binary) if args.quantize_binary else (
        Path(shutil.which("llama-quantize")) if shutil.which("llama-quantize") else None)
    perplexity = find_perplexity(quantize)
    if quantize is None or perplexity is None:
        print("llama-quantize and llama-perplexity are both needed (nothing is installed)", file=sys.stderr)
        return 2
    types = candidate_types(installed_types(quantize), args.types.split(","))
    if not types:
        print(f"none of {args.types} is offered by {quantize}", file=sys.stderr)
        return 2
    result = measure(Path(args.f16), Path(args.text), quantize, perplexity, types,
                     Path(args.imatrix) if args.imatrix else None, args.threads, args.ngl, args.chunks, args.margin,
                     args.keep_candidates)
    print(json.dumps(result["choice"]), flush=True)
    return 0 if result["choice"].get("type") else 1


__all__ = ["CANDIDATES", "CANDIDATE_PREFIX", "CHOICE_FILE", "CHOSEN_NAME", "MARGIN", "MIN_TOKENS", "candidate_types", "choose", "find_perplexity",
           "measure", "parse_perplexity", "perplexity_command", "quantize_command"]


if __name__ == "__main__":
    sys.exit(main())
