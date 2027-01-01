"""ONNX models: graph, inputs / outputs, operators and initialisers from the protobuf wire format."""

from __future__ import annotations

import math
import mmap
from pathlib import Path
from typing import Any

from engine.domains.science.mlresearch.formats.common import ONNX_TYPES, FormatError
from engine.domains.science.mlresearch.formats.protobuf import _packed_ints, _signed, _text, fields

# --------------------------------------------------------------------------- #
# ONNX
# --------------------------------------------------------------------------- #

def _onnx_value_info(data: Any, span: tuple[int, int]) -> dict:
    name, elem, dims = "", None, []
    for number, wire, value in fields(data, *span):
        if number == 1 and wire == 2:
            name = _text(data, value)
        elif number == 2 and wire == 2:                                       # TypeProto
            for n2, w2, v2 in fields(data, *value):
                if n2 == 1 and w2 == 2:                                       # tensor_type
                    for n3, w3, v3 in fields(data, *v2):
                        if n3 == 1 and w3 == 0:
                            elem = ONNX_TYPES.get(v3, str(v3))
                        elif n3 == 2 and w3 == 2:                             # TensorShapeProto
                            for n4, w4, v4 in fields(data, *v3):
                                if n4 == 1 and w4 == 2:
                                    dim: Any = "?"
                                    for n5, w5, v5 in fields(data, *v4):
                                        if n5 == 1 and w5 == 0:
                                            dim = _signed(v5)
                                        elif n5 == 2 and w5 == 2:
                                            dim = _text(data, v5)
                                    dims.append(dim)
    return {"name": name, "type": elem, "shape": dims}


def read_onnx(path: str | Path) -> dict:
    file = Path(path)
    size = file.stat().st_size
    with file.open("rb") as handle, mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as data:
        model: dict[str, Any] = {"opset": {}, "metadata": {}}
        graph_span = None
        try:
            for number, wire, value in fields(data):
                if number == 1 and wire == 0:
                    model["ir_version"] = value
                elif number == 2 and wire == 2:
                    model["producer"] = _text(data, value)
                elif number == 3 and wire == 2:
                    model["producer_version"] = _text(data, value)
                elif number == 7 and wire == 2:
                    graph_span = value
                elif number == 8 and wire == 2:
                    domain, version = "ai.onnx", 0
                    for n2, w2, v2 in fields(data, *value):
                        if n2 == 1 and w2 == 2:
                            domain = _text(data, v2) or "ai.onnx"
                        elif n2 == 2 and w2 == 0:
                            version = v2
                    model["opset"][domain] = version
                elif number == 14 and wire == 2:
                    entry = {n2: _text(data, v2) for n2, w2, v2 in fields(data, *value) if w2 == 2}
                    model["metadata"][entry.get(1, "")] = entry.get(2, "")
        except FormatError as exc:
            raise FormatError(f"{file.name}: not a valid ONNX model ({exc})") from None
        if graph_span is None or "ir_version" not in model:
            raise FormatError(f"{file.name}: not an ONNX model (no graph)")
        ops: dict[str, int] = {}
        initializers, params, inputs, outputs, external = 0, 0, [], [], False
        for number, wire, value in fields(data, *graph_span):
            if number == 1 and wire == 2:                                     # NodeProto
                op = next((_text(data, v2) for n2, w2, v2 in fields(data, *value) if n2 == 4 and w2 == 2), "?")
                ops[op] = ops.get(op, 0) + 1
            elif number == 2 and wire == 2:
                model["graph_name"] = _text(data, value)
            elif number == 5 and wire == 2:                                   # TensorProto initializer
                dims: list[int] = []
                for n2, w2, v2 in fields(data, *value):
                    if n2 == 1 and w2 == 0:
                        dims.append(_signed(v2))
                    elif n2 == 1 and w2 == 2:
                        dims.extend(_signed(v) for v in _packed_ints(data, v2))
                    elif n2 == 14 and w2 == 0 and v2 == 1:                    # data_location EXTERNAL
                        external = True
                initializers += 1
                params += math.prod(dims) if dims else 1
            elif number == 11 and wire == 2:
                inputs.append(_onnx_value_info(data, value))
            elif number == 12 and wire == 2:
                outputs.append(_onnx_value_info(data, value))
    initializer_names = set()
    model.update({"format": "onnx", "file": str(file), "size_bytes": size, "nodes": sum(ops.values()),
                  "operators": dict(sorted(ops.items(), key=lambda item: -item[1])), "initializers": initializers,
                  "params": params, "inputs": [i for i in inputs if i["name"] not in initializer_names][:20],
                  "outputs": outputs[:20], "external_data": external, "safe_to_load": True,
                  "note": "ONNX is a protobuf graph: no code (custom operators need their own runtime)"})
    return model
