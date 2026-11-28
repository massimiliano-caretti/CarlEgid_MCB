"""
Speculation per turn kind (engine/llm/backends/llamacpp/speculation_kind.py, engine/llm/context/request_kind.py,
engine/llm/speeds/speculation.py; TODO_LIST.md INF-6, llamacpp.speculation_per_turn).

  1. the choice: n-gram args kept on edit / quote, dropped on chat and outside a turn; a model's own draft (MTP) and
     a draft model never changed; off = the args exactly as before, whatever the kind;
  2. the start: with the fake llama-server, a chat turn's start has no --spec-type, an edit turn's start has it,
     off has it for both (as before); the running server keeps its mode for a later turn of another kind;
  3. the measurement: each answered request adds its timings to <kind>/<mode> (exact totals, acceptance and tokens/s
     derived), nothing written when off or without timings.
"""

from __future__ import annotations

import asyncio
import contextvars
import json
from dataclasses import replace
from types import SimpleNamespace

from engine.core.settings import LlamaCppSettings
from engine.llm.backends.llamacpp import LlamaCppBackend
from engine.llm.backends.llamacpp.speculation_kind import for_kind, is_ngram, mode_of
from engine.llm.context import request_kind
from engine.llm.residency.gpu_coordinator import GpuCoordinator
from engine.llm.speeds import speculation
from tests.unit.llm.backends.test_llamacpp_backend import (  # noqa: F401  (fixtures)
    collect, fake_binary, fake_ollama_url, gguf, no_conventional_binaries, run_with_fake_server,
)

NGRAM = ["--spec-type", "ngram-mod"]
MTP = ["--spec-type", "draft-mtp", "--model-draft", "/m/mtp.gguf"]
DRAFT = ["--model-draft", "/m/small.gguf", "--spec-draft-n-max", "8"]
TIMINGS = {"predicted_n": 200, "predicted_ms": 10000.0, "draft_n": 120, "draft_n_accepted": 48}


def in_kind(kind, function, *args):
    """function(*args) inside a turn of `kind` (each turn runs in its own task: its own context)."""
    context = contextvars.copy_context()
    context.run(request_kind.set_kind, kind)
    return context.run(function, *args)


def backend(tmp_path, **overrides) -> LlamaCppBackend:
    return LlamaCppBackend(replace(LlamaCppSettings(), **overrides), SimpleNamespace(gpu=GpuCoordinator(), dispatch=None),
                           tmp_path / "data")


# --------------------------------------------------------------------------- #
# 1. The choice
# --------------------------------------------------------------------------- #

def test_ngrams_only_on_edit_and_quote_a_draft_never_changed():
    assert [mode_of(a) for a in (NGRAM, MTP, DRAFT, [])] == ["ngram-mod", "draft-mtp", "draft", "none"]
    assert is_ngram(NGRAM) and not is_ngram(MTP) and not is_ngram(DRAFT) and not is_ngram([])
    assert for_kind(NGRAM, request_kind.EDIT) == NGRAM and for_kind(NGRAM, request_kind.QUOTE) == NGRAM
    assert for_kind(NGRAM, request_kind.CHAT) == [] and for_kind(NGRAM, None) == []
    for kind in (*request_kind.KINDS, None):
        assert for_kind(MTP, kind) == MTP and for_kind(DRAFT, kind) == DRAFT and for_kind([], kind) == []


def test_an_unknown_kind_counts_as_chat():
    assert in_kind("poetry", request_kind.current) == request_kind.CHAT
    assert in_kind(None, request_kind.current) is None


def test_off_leaves_the_args_as_before_whatever_the_kind(tmp_path):
    off = backend(tmp_path)
    assert in_kind(request_kind.CHAT, off._speculation_for_turn, NGRAM) == (NGRAM, None)
    on = backend(tmp_path, speculation_per_turn=True)
    assert in_kind(request_kind.CHAT, on._speculation_for_turn, NGRAM) == ([], request_kind.CHAT)
    assert in_kind(request_kind.EDIT, on._speculation_for_turn, NGRAM) == (NGRAM, request_kind.EDIT)
    assert in_kind(request_kind.CHAT, on._speculation_for_turn, MTP) == (MTP, request_kind.CHAT)   # the 27B's MTP


# --------------------------------------------------------------------------- #
# 2. The start (fake llama-server)
# --------------------------------------------------------------------------- #

def started_args(tmp_path, gguf, fake_binary, fake_ollama_url, kinds, **overrides) -> tuple[list[list[str]], list]:
    """The args of each llama-server start when turns of `kinds` send a request in turn (the server stopped
    between them when restart is True), and the running server's mode after each."""
    async def scenario(client, backend):
        async def ngrams(features):
            return list(NGRAM)                         # what speculative: auto picks on a build that lists ngram-mod

        backend.speculation = ngrams
        modes = []
        for kind, restart in kinds:
            if restart and backend._server is not None:
                async with backend._lock:
                    await backend._stop_server()

            async def one_turn(kind=kind):
                request_kind.set_kind(kind)
                await collect(client.chat_stream("moe", [{"role": "user", "content": "hi"}],
                                                 options={"num_ctx": 4096}))

            await asyncio.create_task(one_turn())      # its own task: its own context, as a chat turn
            modes.append((backend._server.speculation, backend._server.speculation_kind))
        return modes

    modes = run_with_fake_server(tmp_path, gguf, fake_binary, fake_ollama_url, scenario, **overrides)
    lines = (fake_binary[1].parent / (fake_binary[1].name + ".args")).read_text().splitlines()
    return [json.loads(line) for line in lines], modes


def test_a_chat_start_has_no_ngrams_an_edit_start_has_them(tmp_path, gguf, fake_binary, fake_ollama_url):
    starts, modes = started_args(tmp_path, gguf, fake_binary, fake_ollama_url,
                                 [(request_kind.CHAT, False), (request_kind.EDIT, False), (request_kind.EDIT, True)],
                                 speculation_per_turn=True)
    assert len(starts) == 2                            # the edit turn on the running chat server: no restart for it
    assert "--spec-type" not in starts[0]
    assert starts[1][starts[1].index("--spec-type"):][:2] == NGRAM
    assert modes == [("none", "chat"), ("none", "chat"), ("ngram-mod", "edit")]


def test_off_starts_with_ngrams_as_before(tmp_path, gguf, fake_binary, fake_ollama_url):
    starts, modes = started_args(tmp_path, gguf, fake_binary, fake_ollama_url, [(request_kind.CHAT, False)])
    assert starts[0][starts[0].index("--spec-type"):][:2] == NGRAM and modes == [("ngram-mod", None)]


# --------------------------------------------------------------------------- #
# 3. The measurement
# --------------------------------------------------------------------------- #

def observed(tmp_path, kind, timings, **overrides):
    speculation.forget()
    engine = backend(tmp_path, **overrides)
    engine._server = SimpleNamespace(speculation="ngram-mod", speculation_kind=kind, speed_machine="m1")
    context = contextvars.copy_context()
    context.run(request_kind.set_kind, kind)
    for _ in range(2):
        context.run(asyncio.run, engine._speculation_observe("coder", timings))
    return tmp_path / "data" / speculation.FILE_NAME


def test_each_answer_adds_its_drafts_under_its_kind_and_mode(tmp_path):
    file = observed(tmp_path, request_kind.EDIT, TIMINGS, speculation_per_turn=True)
    cell = json.loads(file.read_text())["coder|m1"]["edit/ngram-mod"]
    assert cell == {"requests": 2, "drafted": 240, "accepted": 96, "tokens": 400, "seconds": 20.0}
    speculation.forget()
    summary = speculation.stats_at(tmp_path / "data").summary()["coder|m1"]["edit/ngram-mod"]
    assert summary["acceptance"] == 0.4 and summary["tokens_per_s"] == 20.0


def test_nothing_is_recorded_when_off_or_without_timings(tmp_path):
    assert not observed(tmp_path, request_kind.CHAT, TIMINGS).exists()
    assert not observed(tmp_path, request_kind.CHAT, {}, speculation_per_turn=True).exists()
    stats = speculation.SpeculationStats()
    assert not stats.record("coder", "m1", "chat", "none", {"predicted_n": 0, "predicted_ms": 1.0})
    assert stats.record("coder", "m1", None, "none", {"predicted_n": 5, "predicted_ms": 1000.0})
    assert stats.summary()["coder|m1"]["none/none"]["acceptance"] is None    # nothing drafted: no ratio


def test_the_status_names_the_switch_and_the_running_mode(tmp_path):
    engine = backend(tmp_path, speculation_per_turn=True)
    assert engine.speculation_state() == {"per_turn": True, "running": None, "chosen_by": None}
    engine._server = SimpleNamespace(speculation="none", speculation_kind="chat")
    assert engine.speculation_state() == {"per_turn": True, "running": "none", "chosen_by": "chat"}
