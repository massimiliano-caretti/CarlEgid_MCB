"""One entry point: the reader chosen from the file name / magic."""

from __future__ import annotations

from pathlib import Path

from engine.domains.science.mlresearch.formats.checkpoints import read_torch
from engine.domains.science.mlresearch.formats.common import FormatError
from engine.domains.science.mlresearch.formats.onnx_models import read_onnx
from engine.domains.science.mlresearch.formats.tensorboard_events import read_tensorboard
from engine.domains.science.mlresearch.formats.weights import read_gguf, read_safetensors


def inspect(path: str | Path) -> dict:
    """Dispatch on the file name / magic."""
    file = Path(path)
    name = file.name.lower()
    if file.is_dir():
        if any(file.rglob("events.out.tfevents.*")):
            return read_tensorboard(file)
        raise FormatError(f"{file}: a folder (use the registry / dataset actions for run and dataset folders)")
    if name.startswith("events.out.tfevents"):
        return read_tensorboard(file)
    suffix = file.suffix.lower()
    if suffix == ".safetensors":
        return read_safetensors(file)
    if suffix == ".gguf":
        return read_gguf(file)
    if suffix == ".onnx":
        return read_onnx(file)
    if suffix in (".pt", ".pth", ".ckpt", ".bin", ".tar"):
        return read_torch(file)
    with file.open("rb") as handle:
        magic = handle.read(8)
    if magic[:4] == b"GGUF":
        return read_gguf(file)
    if magic[:2] == b"PK":
        return read_torch(file)
    raise FormatError(f"{file.name}: not a model file this agent reads (.safetensors, .gguf, .onnx, .pt / .pth / "
                      ".ckpt / .bin, TensorBoard events)")
