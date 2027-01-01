"""
A static scan of pickle data (UNS-23): the opcodes are read with the standard library's pickletools, nothing is ever
unpickled, imported or built. Every global the pickle would import (GLOBAL, INST, STACK_GLOBAL with the strings it
takes from the stack or the memo) is collected and judged:

  dangerous   a module or callable that runs commands, code or I/O when called (os, subprocess, builtins.eval /
              exec / getattr / __import__, runpy, socket, shutil, ctypes, pickle itself, marshal...)
  review      any other global outside the allowlist (an unknown class: torch.load(weights_only=True) would refuse it)
  safe        tensors, storages, dtypes, containers and the numpy array rebuilders (the weights_only allowlist)

Opcodes that reach the copyreg extension registry (EXT1 / EXT2 / EXT4) make the data "review": their target is not
written in the file. scan_stream() reads one or more pickles one after the other (a legacy torch file is several),
stopping at MAX_PICKLES, at the first byte that is not a pickle, or after max_bytes.
"""

from __future__ import annotations

import io
import pickletools
from dataclasses import dataclass, field
from typing import IO, Iterable

MAX_PICKLES = 6
MAX_BYTES = 512 * 1024 * 1024
PROTOCOL_OPCODE = 0x80

DANGEROUS_MODULES = frozenset({
    "os", "posix", "nt", "subprocess", "sys", "socket", "shutil", "runpy", "pty", "commands", "webbrowser",
    "importlib", "pickle", "_pickle", "cPickle", "dill", "marshal", "ctypes", "code", "codeop", "pdb", "timeit",
    "multiprocessing", "asyncio", "threading", "_thread", "signal", "tempfile", "glob", "pathlib", "io", "_io",
    "http", "httplib", "urllib", "urllib2", "requests", "httpx", "aiohttp", "ftplib", "smtplib", "telnetlib",
    "platform", "sqlite3", "zipimport", "pkgutil", "site", "distutils", "setuptools", "pip", "torch.hub",
    "torch.jit", "torch._dynamo", "torch.package", "types", "inspect", "gc",
})
DANGEROUS_CALLABLES = frozenset({
    "builtins.eval", "builtins.exec", "builtins.compile", "builtins.open", "builtins.__import__",
    "builtins.getattr", "builtins.setattr", "builtins.delattr", "builtins.globals", "builtins.locals",
    "builtins.vars", "builtins.input", "builtins.breakpoint", "builtins.apply", "builtins.execfile",
    "__builtin__.eval", "__builtin__.exec", "__builtin__.compile", "__builtin__.open", "__builtin__.__import__",
    "__builtin__.getattr", "__builtin__.execfile", "operator.attrgetter", "operator.methodcaller",
    "functools.partial", "functools.reduce", "copyreg._reconstructor", "numpy.load", "numpy.testing._private.utils.runstring",
    "torch.load", "torch.serialization.load", "torch._C._load_for_lite_interpreter",
})
SAFE_GLOBALS = frozenset({
    "torch._utils._rebuild_tensor", "torch._utils._rebuild_tensor_v2", "torch._utils._rebuild_tensor_v3",
    "torch._utils._rebuild_parameter", "torch._utils._rebuild_parameter_with_state",
    "torch._utils._rebuild_qtensor", "torch._utils._rebuild_sparse_tensor", "torch._utils._rebuild_device_tensor_from_numpy",
    "torch._tensor._rebuild_from_type_v2", "torch.Size", "torch.device", "torch.strided", "torch.sparse_coo",
    "torch.serialization._get_layout", "torch.per_tensor_affine", "torch.per_channel_affine",
    "collections.OrderedDict", "collections.defaultdict", "builtins.set", "builtins.frozenset", "builtins.slice",
    "builtins.bytearray", "builtins.complex", "builtins.int", "builtins.float", "builtins.dict", "builtins.list",
    "builtins.tuple", "builtins.str", "builtins.bytes", "builtins.bool", "builtins.range", "_codecs.encode",
    *(f"__builtin__.{name}" for name in ("set", "frozenset", "slice", "bytearray", "complex", "int", "long", "float",
                                         "dict", "list", "tuple", "str", "unicode", "bytes", "bool")),
    "numpy.core.multiarray._reconstruct", "numpy._core.multiarray._reconstruct", "numpy.ndarray", "numpy.dtype",
    "numpy.core.multiarray.scalar", "numpy._core.multiarray.scalar", "numpy.dtypes.Float32DType",
    "numpy.dtypes.Float64DType", "numpy.dtypes.Int64DType", "numpy.dtypes.Int32DType", "numpy.dtypes.Float16DType",
    "numpy.dtypes.UInt8DType", "numpy.dtypes.BoolDType",
    *(f"torch.{name}" for name in ("FloatStorage", "DoubleStorage", "HalfStorage", "BFloat16Storage", "LongStorage",
                                   "IntStorage", "ShortStorage", "CharStorage", "ByteStorage", "BoolStorage",
                                   "ComplexFloatStorage", "ComplexDoubleStorage", "Float8_e4m3fnStorage",
                                   "Float8_e5m2Storage", "UntypedStorage", "TypedStorage")),
    *(f"torch.{name}" for name in ("float32", "float64", "float16", "bfloat16", "int64", "int32", "int16", "int8",
                                   "uint8", "bool", "complex64", "complex128", "float8_e4m3fn", "float8_e5m2")),
})
STRING_OPS = frozenset({"SHORT_BINUNICODE", "BINUNICODE", "BINUNICODE8", "UNICODE", "STRING", "BINSTRING",
                        "SHORT_BINSTRING"})
EXTENSION_OPS = frozenset({"EXT1", "EXT2", "EXT4"})


@dataclass
class PickleReport:
    """What a static read of the opcodes found (globals in the order met, each once)."""

    pickles: int = 0
    opcodes: int = 0
    globals: list[str] = field(default_factory=list)
    dangerous: list[str] = field(default_factory=list)
    review: list[str] = field(default_factory=list)
    calls: int = 0                                   # REDUCE / NEWOBJ / INST / OBJ: objects the load would build
    extensions: int = 0
    error: str = ""

    @property
    def verdict(self) -> str:
        if self.dangerous:
            return "dangerous"
        return "review" if self.review or self.extensions or (self.error and not self.pickles) else "safe"

    def to_dict(self) -> dict:
        return {"verdict": self.verdict, "pickles": self.pickles, "opcodes": self.opcodes, "globals": self.globals[:200],
                "dangerous": self.dangerous[:50], "review": self.review[:50], "calls": self.calls,
                "extensions": self.extensions, "error": self.error}


def judge(qualified: str) -> str:
    """dangerous | review | safe for one 'module.name' global."""
    module, _, name = qualified.rpartition(".")
    if qualified in SAFE_GLOBALS:
        return "safe"
    if qualified in DANGEROUS_CALLABLES:
        return "dangerous"
    parts = module.split(".") if module else [name]
    if any(".".join(parts[:index]) in DANGEROUS_MODULES for index in range(1, len(parts) + 1)):
        return "dangerous"
    if module in ("builtins", "__builtin__") and name.startswith("_"):
        return "dangerous"
    return "review"


def _note(report: PickleReport, qualified: str) -> None:
    if qualified in report.globals:
        return
    report.globals.append(qualified)
    verdict = judge(qualified)
    if verdict == "dangerous":
        report.dangerous.append(qualified)
    elif verdict == "review":
        report.review.append(qualified)


def _one(stream, report: PickleReport) -> None:
    """The opcodes of ONE pickle (to its STOP); STACK_GLOBAL takes its two strings from the pushes and the memo."""
    pushed: list[object] = []                       # the recent pushes: a string or None (anything else)
    memo: dict[int, object] = {}
    for opcode, argument, _ in pickletools.genops(stream):
        report.opcodes += 1
        name = opcode.name
        if name in STRING_OPS:
            pushed.append(argument if isinstance(argument, str) else
                          argument.decode("latin-1") if isinstance(argument, bytes) else None)
        elif name == "MEMOIZE":
            memo[len(memo)] = pushed[-1] if pushed else None
        elif name in ("PUT", "BINPUT", "LONG_BINPUT"):
            memo[int(argument)] = pushed[-1] if pushed else None
        elif name in ("GET", "BINGET", "LONG_BINGET"):
            pushed.append(memo.get(int(argument)))
        elif name in ("GLOBAL", "INST"):
            module, _, attribute = str(argument).partition(" ")
            _note(report, f"{module}.{attribute}")
            report.calls += name == "INST"
            pushed.append(None)
        elif name == "STACK_GLOBAL":
            module, attribute = (pushed[-2], pushed[-1]) if len(pushed) >= 2 else (None, None)
            if isinstance(module, str) and isinstance(attribute, str):
                _note(report, f"{module}.{attribute}")
            else:
                _note(report, "<STACK_GLOBAL from a computed value>")
            pushed.append(None)
        elif name in EXTENSION_OPS:
            report.extensions += 1
            pushed.append(None)
        elif name in ("REDUCE", "NEWOBJ", "NEWOBJ_EX", "OBJ", "BUILD"):
            report.calls += name != "BUILD"
            pushed.append(None)
        elif name == "STOP":
            break
        else:
            pushed.append(None)
        if len(pushed) > 64:
            del pushed[:-16]
    report.pickles += 1


class _Bounded(io.RawIOBase):
    """A read-only view of a stream that ends after `limit` bytes (a huge file is never read whole)."""

    def __init__(self, stream: IO[bytes], limit: int):
        self._stream, self._left = stream, limit

    def readable(self) -> bool:
        return True

    def readinto(self, buffer) -> int:
        if self._left <= 0:
            return 0
        data = self._stream.read(min(len(buffer), self._left))
        buffer[:len(data)] = data
        self._left -= len(data)
        return len(data)


class _Opcodes:
    """What pickletools.genops reads from: read and readline only (no tell: positions are not needed)."""

    def __init__(self, buffered: io.BufferedReader):
        self.read, self.readline, self.peek = buffered.read, buffered.readline, buffered.peek


def scan_stream(stream: IO[bytes], max_bytes: int = MAX_BYTES, max_pickles: int = MAX_PICKLES,
                lenient: bool = False) -> PickleReport:
    """Every pickle at the start of `stream` one after the other (see the module docstring); `lenient`: the first
    one may be an old protocol 0 / 1 pickle (no protocol opcode), as a .pkl file can be."""
    report = PickleReport()
    bounded = _Opcodes(io.BufferedReader(_Bounded(stream, max_bytes), buffer_size=1 << 16))
    while report.pickles < max_pickles:
        head = bounded.peek(2)[:2]
        old_style = lenient and not report.pickles and bool(head)
        if not head or (head[0] != PROTOCOL_OPCODE and not old_style):
            if not report.pickles and head:
                report.error = "not a pickle (no protocol opcode at the start)"
            break
        try:
            _one(bounded, report)
        except Exception as exc:                                  # a damaged or hostile stream: what was read stays
            report.error = f"{type(exc).__name__}: {exc}"[:200]
            break
    return report


def scan_bytes(data: bytes, max_pickles: int = MAX_PICKLES, lenient: bool = False) -> PickleReport:
    return scan_stream(io.BytesIO(data), len(data), max_pickles, lenient)


def worst(reports: Iterable[PickleReport]) -> str:
    order = {"safe": 0, "review": 1, "dangerous": 2}
    return max((report.verdict for report in reports), key=order.__getitem__, default="safe")
