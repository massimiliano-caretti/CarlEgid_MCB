"""
Ports of the hot pure functions (I217 M5): one name, one contract, a pure-Python REFERENCE and optional faster
implementations, chosen by import (docs/DEVELOPMENT_RULES.md "Ports of hot modules").

A port is a pure function (data in, data out: no services, no I/O, no global state). The reference stays in the
code where it was written and is the definition of the result; a faster version (a native wheel: Rust with PyO3 /
maturin, C++ with nanobind; or a library) is a CANDIDATE "module:attribute" tried in order. It is used only when it
imports, and only after tests/unit/core/test_ports_contract.py has run its golden and property cases against it like against
the reference: the same results, never "close enough". CARLEGID_REFERENCE_PORTS=1 forces every reference (a bug hunt,
a benchmark of the reference).

  resolve(name)          the implementation in use (cached): the LAST candidate that imports (candidates are listed
                         from the least to the most preferred), the reference when none does
  implementations(name)  [(label, function)]: the reference first, then every candidate that imports (contract tests)
  in_use()               {port: label} of the ports resolved so far, "not used yet" for the others: the read-out
                         never imports a module (the first /api/system/performance cost 227 ms when it did)

The native candidates are engine/core/native_ports.py, adapters over carlegid_native (Rust, native/carlegid_native,
built per user by scripts/install/build_native.py: engine/core/native_library.py), and the tokenizer's
engine/agents/virtual_context/native_tokens.py (it needs that package's stopwords). Not built, the adapters do not
import and resolve() returns the reference, at the cost of one failed import per port per process. Never a dependency
of the minimal profile.
"""

from __future__ import annotations

import importlib
import os
from dataclasses import dataclass
from typing import Callable

REFERENCE_ENV = "CARLEGID_REFERENCE_PORTS"


@dataclass(frozen=True)
class Port:
    name: str
    signature: str
    reference: str                              # "module:attribute"
    candidates: tuple[str, ...] = ()
    measured: str = ""                          # why it is a port: the measure that made it hot


PORTS: dict[str, Port] = {port.name: port for port in (
    Port("lcs_length", "(str, str) -> int: length of the longest common subsequence",
         "engine.agents.loop.echo_guard:lcs_length", ("engine.core.native_ports:lcs_length",),
         "echo guard bound, I218 P1-3: difflib seconds -> bit-parallel milliseconds at 6000 chars"),
    Port("matched_chars", "(str, str) -> int: the characters of difflib.SequenceMatcher(None, a, b, autojunk=False)'s "
         "matching blocks", "engine.agents.loop.echo_guard:matched_chars_reference",
         ("engine.core.native_ports:matched_chars",),
         "echo guard exact ratio, PERF-9: 371 ms on two near-identical 6000-char answers (study 2026-12-21)"),
    Port("minhash_signatures", "(list[str]) -> uint64 array (rows, 64): the dataset import's near-duplicate signatures",
         "engine.domains.science.mlresearch.dataset_import.near_index:signatures_reference",
         ("engine.core.native_ports:signatures",),
         "dataset import, PERF-12: the signatures were two thirds of a 10k-row import's near check"),
    Port("cosine_rows", "(Vector, VectorRows) -> list[float]: similarity.cosine of the query with every row, bit for bit",
         "engine.domains.framework.similarity:cosine_rows_reference", ("engine.core.native_ports:cosine_rows",),
         "agent offers, PERF-13: 100 cosines of 1024 values a turn, 1.8-3.2 ms on the event loop"),
    Port("tokenize", "(str) -> list[str]: code-aware BM25 tokens (identifiers whole and by parts, paths)",
         "engine.agents.virtual_context.index:tokenize_reference",
         ("engine.agents.virtual_context.index:tokenize_fast", "engine.agents.virtual_context.native_tokens:tokenize"),
         "chat archive index: up to 291 ms for a long chat's first search (2026-10-25); PERF-8 (2026-12-22)"),
    Port("dense_order", "(numpy float array, int k) -> indices of the k highest, highest first, ties by position",
         "engine.knowledge.index_search:dense_order_reference", ("carlegid_native:dense_order",),
         "knowledge search, I217 M1 c: 85 ms -> ~4 ms at 500k rows"),
)}


def _load(path: str) -> Callable | None:
    module, _, attribute = path.partition(":")
    try:
        return getattr(importlib.import_module(module), attribute)
    except (ImportError, AttributeError):
        return None


def implementations(name: str) -> list[tuple[str, Callable]]:
    port = PORTS[name]
    found = [("reference", _load(port.reference))]
    found += [(path, function) for path in port.candidates if (function := _load(path)) is not None]
    return [(label, function) for label, function in found if function is not None]


_CHOSEN: dict[str, tuple[str, Callable]] = {}


def _chosen(name: str) -> tuple[str, Callable]:
    found = _CHOSEN.get(name)
    if found is None:
        choices = implementations(name)
        forced = os.environ.get(REFERENCE_ENV, "").strip() in ("1", "true", "yes")
        found = _CHOSEN[name] = choices[0] if forced or len(choices) == 1 else choices[-1]
    return found


def forget() -> None:
    """Tests: choose again (an environment variable changed)."""
    _CHOSEN.clear()


def resolve(name: str) -> Callable:
    return _chosen(name)[1]


def in_use() -> dict[str, str]:
    return {name: _CHOSEN[name][0] if name in _CHOSEN else "not used yet" for name in PORTS}


__all__ = ["PORTS", "Port", "REFERENCE_ENV", "forget", "implementations", "in_use", "resolve"]
