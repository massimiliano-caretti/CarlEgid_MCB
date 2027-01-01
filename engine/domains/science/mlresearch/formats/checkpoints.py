"""PyTorch checkpoints through a restricted unpickler: nothing is ever imported or built."""

from __future__ import annotations

import math
import pickle
import zipfile
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator

from engine.domains.science.mlresearch.formats.common import (
    MAX_LISTED,
    MAX_PICKLE_BYTES,
    SAFE_GLOBALS,
    TORCH_STORAGES,
    FormatError,
)

# --------------------------------------------------------------------------- #
# PyTorch checkpoints (restricted unpickler: nothing is ever imported or built)
# --------------------------------------------------------------------------- #

class _Built:
    """
    Base of the stand-ins of every global of the pickle (find_class makes one subclass per name): calling it (REDUCE)
    or creating it (NEWOBJ) only records the arguments, BUILD / SETITEMS / APPENDS only record the state. Nothing of
    the file is imported or run.
    """

    qualified = "?"
    args: tuple = ()                    # class defaults: NEWOBJ creates the object without calling __init__
    state: Any = None

    def __init__(self, *args, **kwargs):
        self.args = args
        self.state: Any = None

    def __setstate__(self, state: Any) -> None:
        if isinstance(state, tuple) and len(state) == 2 and isinstance(state[0], dict):
            state = state[0]                                                  # (dict, slots)
        if isinstance(self.state, dict) and isinstance(state, dict):
            self.state.update(state)
        else:
            self.state = state

    def __setitem__(self, key: Any, value: Any) -> None:                    # SETITEMS on a dict subclass
        if not isinstance(self.state, dict):
            self.state = {}
        self.state[key] = value

    def append(self, value: Any) -> None:                                     # APPENDS on a list subclass
        if not isinstance(self.state, list):
            self.state = []
        self.state.append(value)

    def extend(self, values: Any) -> None:
        for value in values:
            self.append(value)


def _stand_in(qualified: str) -> type:
    return type("Global", (_Built,), {"qualified": qualified})


@dataclass
class TensorStub:
    dtype: str
    shape: tuple[int, ...]

    def numel(self) -> int:
        return math.prod(self.shape) if self.shape else 1


class _SafeUnpickler(pickle.Unpickler):
    def __init__(self, handle, globals_seen: set[str]):
        super().__init__(handle)
        self.globals_seen = globals_seen

    def find_class(self, module: str, name: str):                             # never imports
        qualified = f"{module}.{name}"
        self.globals_seen.add(qualified)
        if qualified == "collections.OrderedDict":
            return OrderedDict                                                # a plain container, no code
        return _stand_in(qualified)

    def persistent_load(self, pid):
        # ('storage', storage_type, key, location, numel)
        if isinstance(pid, tuple) and len(pid) >= 2 and pid[0] == "storage":
            storage = pid[1]
            name = str(getattr(storage, "qualified", storage)).rsplit(".", 1)[-1]
            return ("storage", TORCH_STORAGES.get(name, name))
        return ("storage", "unknown")


def _materialise(value: Any, depth: int = 0) -> Any:
    """Placeholders of tensor rebuilds -> TensorStub; containers walked (bounded depth)."""
    if depth > 40:
        return "<too deep>"
    if isinstance(value, _Built):
        if value.qualified in ("torch._utils._rebuild_tensor_v2", "torch._utils._rebuild_tensor_v3") and value.args:
            storage = value.args[0]
            dtype = storage[1] if isinstance(storage, tuple) and len(storage) > 1 else "unknown"
            shape = value.args[2] if len(value.args) > 2 else ()
            try:
                return TensorStub(str(dtype), tuple(int(v) for v in shape))
            except (TypeError, ValueError):
                return TensorStub(str(dtype), ())
        if value.qualified in ("torch._utils._rebuild_parameter", "torch._utils._rebuild_parameter_with_state") \
                and value.args:
            return _materialise(value.args[0], depth + 1)
        if value.qualified == "torch.Size" and value.args:
            return tuple(value.args[0]) if isinstance(value.args[0], (list, tuple)) else value.args
        if isinstance(value.state, dict):
            return {"<object>": value.qualified, **{str(k): _materialise(v, depth + 1)
                                                    for k, v in list(value.state.items())[:200]}}
        return f"<object {value.qualified}>"
    if isinstance(value, dict):
        return {str(k) if not isinstance(k, (str, int)) else k: _materialise(v, depth + 1)
                for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return type(value)(_materialise(v, depth + 1) for v in value) if len(value) < 100_000 else value
    if isinstance(value, type) and issubclass(value, _Built):
        return f"<{value.qualified}>"
    return value


def _tensors(value: Any, prefix: str = "") -> Iterator[tuple[str, TensorStub]]:
    if isinstance(value, TensorStub):
        yield prefix or "<tensor>", value
    elif isinstance(value, dict):
        for key, inner in value.items():
            yield from _tensors(inner, f"{prefix}.{key}" if prefix else str(key))
    elif isinstance(value, (list, tuple)):
        for i, inner in enumerate(value):
            yield from _tensors(inner, f"{prefix}[{i}]")


def _outline(value: Any, depth: int = 0) -> Any:
    """The structure without the tensors (what a checkpoint holds: epoch, optimizer, hyper-parameters...)."""
    if isinstance(value, TensorStub):
        return f"tensor {value.dtype} {list(value.shape)}"
    if depth >= 2:
        if isinstance(value, dict):
            return f"<dict of {len(value)}>"
        if isinstance(value, (list, tuple)):
            return f"<list of {len(value)}>"
    if isinstance(value, dict):
        items = list(value.items())
        shown = {str(k): _outline(v, depth + 1) for k, v in items[:25]}
        if len(items) > 25:
            shown["..."] = f"{len(items) - 25} more"
        return shown
    if isinstance(value, (list, tuple)):
        return [_outline(v, depth + 1) for v in value[:10]] + ([f"... {len(value) - 10} more"] if len(value) > 10 else [])
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value if not isinstance(value, str) or len(value) < 200 else value[:200] + "..."
    return str(value)[:200]


def read_torch(path: str | Path) -> dict:
    file = Path(path)
    size = file.stat().st_size
    if not zipfile.is_zipfile(file):
        with file.open("rb") as handle:
            start = handle.read(2)
        kind = "legacy PyTorch pickle (torch < 1.6)" if start[:1] == b"\x80" else "not a PyTorch zip checkpoint"
        return {"format": "torch", "file": str(file), "size_bytes": size, "zip": False, "safe_to_load": False,
                "note": (f"{kind}: its content was not parsed. A pickle runs code when loaded: load it only from a "
                         "trusted source, with torch.load(path, weights_only=True), or convert it to safetensors "
                         "in a trusted environment")}
    with zipfile.ZipFile(file) as archive:
        pickles = [n for n in archive.namelist() if n.endswith("data.pkl")]
        if not pickles:
            raise FormatError(f"{file.name}: zip without data.pkl (not a PyTorch checkpoint)")
        info = archive.getinfo(pickles[0])
        if info.file_size > MAX_PICKLE_BYTES:
            raise FormatError(f"{file.name}: data.pkl is {info.file_size} bytes: too large to inspect")
        globals_seen: set[str] = set()
        with archive.open(pickles[0]) as handle:
            try:
                root = _SafeUnpickler(handle, globals_seen).load()
            except Exception as exc:                                          # damaged / exotic pickle
                raise FormatError(f"{file.name}: data.pkl could not be read ({type(exc).__name__}: {exc})") from None
        version = archive.read(pickles[0].rsplit("/", 1)[0] + "/version").decode().strip() \
            if pickles[0].rsplit("/", 1)[0] + "/version" in archive.namelist() else ""
    value = _materialise(root)
    tensors = list(_tensors(value))
    params = sum(t.numel() for _, t in tensors)
    dtypes: dict[str, int] = {}
    for _, tensor in tensors:
        dtypes[tensor.dtype] = dtypes.get(tensor.dtype, 0) + tensor.numel()
    code_globals = sorted(g for g in globals_seen if g not in SAFE_GLOBALS)
    keys = list(value.keys()) if isinstance(value, dict) else []
    lightning = "state_dict" in keys and ("pytorch-lightning_version" in keys or "epoch" in keys)
    weights_key = next((k for k in ("state_dict", "model_state_dict", "model", "module", "ema")
                        if isinstance(value, dict) and isinstance(value.get(k), dict)), None)
    result = {"format": "torch", "file": str(file), "size_bytes": size, "zip": True, "archive_version": version,
              "kind": "Lightning checkpoint" if lightning else ("state_dict" if tensors and all(
                  isinstance(v, TensorStub) for v in (value.values() if isinstance(value, dict) else [])) else
                  "checkpoint dict" if isinstance(value, dict) else type(value).__name__),
              "tensors": len(tensors), "params": params, "dtypes": dtypes,
              **({"model_params": sum(t.numel() for _, t in _tensors(value[weights_key])),
                  "model_weights_key": weights_key} if weights_key else {}),
              "listed": [{"name": n, "dtype": t.dtype, "shape": list(t.shape)} for n, t in tensors[:MAX_LISTED]],
              "structure": _outline(value), "code_globals": code_globals,
              "safe_to_load": not code_globals}
    if code_globals:
        result["note"] = ("this checkpoint references code (" + ", ".join(code_globals[:12]) +
                          "): torch.load(weights_only=True) refuses it and a plain torch.load RUNS that code. Load "
                          "it only if the source is trusted; otherwise extract the tensors in a trusted environment")
    else:
        result["note"] = "only tensors and containers: torch.load(path, weights_only=True) loads it safely"
    return result
