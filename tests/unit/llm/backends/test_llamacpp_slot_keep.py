"""
RT-7, engines.slot_across_swaps (engine/llm/backends/llamacpp/slot_keep.py, OFF by default): a model's slot kept when
its llama-server stops for another model or for idleness, restored when it starts again with the same identity.

  1. the identity: options that only place the work (port, threads, GPU layers, context) never count; another
     weights file (same size, other bytes), another template text, another build, another cache type are refused;
  2. the decision on measured numbers only: unknown prompt speed, unknown save / restore speeds or size, a gain under
     MIN_GAIN_S, a disk without margin: nothing saved;
  3. through the real backend and the fake llama-server: stop (yield_to_chat) -> start of the same model restores the
     kept slot and removes the file; off: no slot request at all; a temporary chat's slot is never written; a record
     of another identity is refused and removed; the next start with the switch off removes every kept file.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.llm.backends.llamacpp import orphans, slot_keep
from engine.llm.backends.llamacpp.slot_keep import SlotKeeper, SlotRates, identity, options, worth_saving
from engine.llm.backends.llamacpp.slot_state import SLOT_DIR
from engine.llm.speeds import inference_metrics
from tests.unit.llm.backends.test_llamacpp_backend import (  # noqa: F401  (fixtures)
    collect, fake_binary, fake_ollama_url, gguf, no_conventional_binaries,
)
from tests.unit.llm.backends.test_perf_llamacpp_speed_context import run_backend

GB = 1 << 30


@pytest.fixture(autouse=True)
def fresh_metrics():
    inference_metrics.reset()
    yield
    inference_metrics.reset()


def command(tmp_path: Path, **changes) -> list[str]:
    binary, weights, template = tmp_path / "llama-server", tmp_path / "m.gguf", tmp_path / "t.jinja"
    for path, text in ((binary, "#!/bin/sh\n"), (weights, "GGUF" + "w" * 4096), (template, "{{ messages }}")):
        if not path.exists():
            path.write_text(text)
    args = {"--port": "4001", "-c": "16384", "--threads": "8", "-ngl": "999", "--n-cpu-moe": "3",
            "--cache-type-k": "q8_0", "--chat-template-file": str(template), "--slot-save-path": "/x"}
    args.update(changes)
    line = [str(binary), "-m", str(weights), "-a", "moe", "--jinja"]
    for name, value in args.items():
        line += [name, value] if value is not None else []
    return line


# --------------------------------------------------------------------------- #
# 1. Identity
# --------------------------------------------------------------------------- #

def test_options_keep_every_value_and_negative_numbers():
    assert options(["bin", "-ngl", "-1", "--lora-scaled", "a.gguf", "0.5", "--jinja"]) == [
        ("-ngl", ("-1",)), ("--lora-scaled", ("a.gguf", "0.5")), ("--jinja", ())]


def test_placement_never_counts_but_the_cache_template_weights_and_build_do(tmp_path):
    first = identity(command(tmp_path))
    assert first is not None and first["templates"] and first["weights"][0]["size"] == 4100
    moved = identity(command(tmp_path, **{"--port": "4999", "-c": "65536", "--threads": "4", "-ngl": "20",
                                          "--n-cpu-moe": "10"}))
    assert moved == first                                          # placed and sized otherwise: the same cache
    assert identity(command(tmp_path, **{"--cache-type-k": "f16"})) != first     # another cache type
    (tmp_path / "t.jinja").write_text("{{ other }}")                # the template's text, same path
    assert identity(command(tmp_path))["templates"] != first["templates"]
    (tmp_path / "t.jinja").write_text("{{ messages }}")
    (tmp_path / "m.gguf").write_text("GGUF" + "x" * 4096)           # the same size, other weights
    assert identity(command(tmp_path))["weights"] != first["weights"]
    (tmp_path / "m.gguf").write_text("GGUF" + "w" * 4096)
    os.utime(tmp_path / "llama-server", ns=(1, 1))                  # another build (its mtime)
    assert identity(command(tmp_path))["build"] != first["build"]
    assert identity(command(tmp_path, **{"--chat-template-file": str(tmp_path / "gone.jinja")})) is None
    assert identity([]) is None


# --------------------------------------------------------------------------- #
# 2. The decision
# --------------------------------------------------------------------------- #

def test_saved_only_on_measured_numbers_with_a_real_gain():
    rates = SlotRates()
    assert worth_saving(20000, 250.0, rates, 100 * GB)[0] is False         # save / restore never measured
    rates.measured("save", 10000, 2.0, 10000 * 50_000)
    assert worth_saving(20000, 250.0, rates, 100 * GB)[0] is False         # restore still unknown
    rates.measured("restore", 10000, 1.0)
    worth, numbers = worth_saving(20000, 250.0, rates, 100 * GB)
    assert worth and numbers["reread_s"] == 80 and numbers["save_s"] == 4 and numbers["restore_s"] == 2
    assert worth_saving(20000, None, rates, 100 * GB)[0] is False          # prompt speed unknown
    assert worth_saving(500, 250.0, rates, 100 * GB)[0] is False           # 2 s re-read: no gain worth it
    assert worth_saving(20000, 250.0, rates, int(1.5 * GB))[0] is False    # 1 GB file + 1 GB margin > free disk
    rates.measured("save", "?", 1.0)
    rates.measured("restore", 0, 1.0)                                      # unreadable numbers are ignored
    assert rates.seconds("save", 10000) == 2.0


def test_sweep_keeps_the_newest_unexpired_and_off_removes_every_kept_file(tmp_path):
    folder = tmp_path / SLOT_DIR
    folder.mkdir()
    now = time.time()
    for index, age in enumerate((10, 20, 30, 40, 50, slot_keep.MAX_AGE_S + 5)):
        name = f"kept-m{index}"
        (folder / f"{name}.bin").write_bytes(b"KV")
        (folder / f"{name}.json").write_text(json.dumps({"saved_at": now - age}))
        os.utime(folder / f"{name}.json", (now - age, now - age))
    (folder / "kept-orphan.bin").write_bytes(b"KV")
    (folder / "turn-x.bin").write_bytes(b"KV")                              # slot_state's own: never touched
    slot_keep.sweep(folder, now, on=True)
    assert sorted(path.stem for path in folder.glob("kept-*.json")) == ["kept-m0", "kept-m1", "kept-m2", "kept-m3"]
    assert not (folder / "kept-orphan.bin").exists() and (folder / "turn-x.bin").exists()
    assert orphans.drop_kept_slots(folder, keeping=False) == 8
    assert sorted(path.name for path in folder.iterdir()) == ["turn-x.bin"]


# --------------------------------------------------------------------------- #
# 3. Through the backend
# --------------------------------------------------------------------------- #

def slot_actions(fake_binary) -> list[dict]:
    lines = fake_binary[1].read_text().splitlines() if fake_binary[1].exists() else []
    return [entry for entry in map(json.loads, lines) if "slot" in entry]


def measured(keeper: SlotKeeper, monkeypatch) -> None:
    """The speeds this run would have measured: 50 prompt tokens/s, fast slot actions, a small file per token."""
    monkeypatch.setattr(slot_keep, "prompt_speed", lambda model: 50.0)
    keeper.rates.measured("save", 1000, 0.1, 1000 * 10)
    keeper.rates.measured("restore", 1000, 0.1)


def swap_and_back(keep: bool, monkeypatch, temporary: bool = False):
    async def scenario(client, backend):
        if keep:
            backend.slot_keeper = SlotKeeper(backend)
            measured(backend.slot_keeper, monkeypatch)
        if temporary:
            monkeypatch.setattr("engine.core.temporary_scope.keeps_nothing", lambda: True)
        await collect(client.chat_stream("moe", [{"role": "user", "content": "hi"}], options={"num_ctx": 16384}))
        monkeypatch.setattr("engine.core.temporary_scope.keeps_nothing", lambda: False)
        first = backend._server.base_url
        assert await backend.yield_to_chat("another-model", 0) == "moe"            # the GPU to another model
        kept = sorted(path.name for path in (backend._data_dir / SLOT_DIR).glob("kept-*"))
        await collect(client.chat_stream("moe", [{"role": "user", "content": "again"}], options={"num_ctx": 16384}))
        left = sorted(path.name for path in (backend._data_dir / SLOT_DIR).glob("kept-*"))
        return first, backend._server.base_url, kept, left, getattr(backend.slot_keeper, "last", None)
    return scenario


def test_a_swap_and_back_restores_the_kept_slot(tmp_path, gguf, fake_binary, fake_ollama_url, monkeypatch):
    first, second, kept, left, last = run_backend(tmp_path, gguf, fake_binary, fake_ollama_url,
                                                  swap_and_back(True, monkeypatch))
    assert first != second                                                    # a new server
    assert kept == ["kept-moe.bin", "kept-moe.json"] and left == []           # kept, then restored and removed
    actions = slot_actions(fake_binary)
    assert [(entry["slot"], entry["filename"]) for entry in actions] == [("save", "kept-moe.bin"),
                                                                         ("restore", "kept-moe.bin")]
    assert f":{actions[0]['port']}" in first and f":{actions[1]['port']}" in second
    assert last == {"action": "restore", "model": "moe", "refused": ""}


def test_off_never_asks_for_a_slot(tmp_path, gguf, fake_binary, fake_ollama_url, monkeypatch):
    *_, kept, left, last = run_backend(tmp_path, gguf, fake_binary, fake_ollama_url, swap_and_back(False, monkeypatch))
    assert kept == [] and left == [] and last is None and slot_actions(fake_binary) == []


def test_a_temporary_chats_slot_is_never_written(tmp_path, gguf, fake_binary, fake_ollama_url, monkeypatch):
    *_, kept, left, last = run_backend(tmp_path, gguf, fake_binary, fake_ollama_url,
                                       swap_and_back(True, monkeypatch, temporary=True))
    assert kept == [] and slot_actions(fake_binary) == []


def test_without_measured_speeds_nothing_is_saved(tmp_path, gguf, fake_binary, fake_ollama_url, monkeypatch):
    async def scenario(client, backend):
        backend.slot_keeper = SlotKeeper(backend)                             # nothing measured yet
        await collect(client.chat_stream("moe", [{"role": "user", "content": "hi"}], options={"num_ctx": 16384}))
        await backend.yield_to_chat("another-model", 0)
        return backend.slot_keeper.last
    last = run_backend(tmp_path, gguf, fake_binary, fake_ollama_url, scenario)
    assert last["worth"] is False and last["tokens"] == 168 and last["reread_s"] is None
    assert slot_actions(fake_binary) == []


def test_a_kept_slot_of_another_identity_is_refused_and_removed(tmp_path, gguf, fake_binary, fake_ollama_url,
                                                                 monkeypatch):
    async def scenario(client, backend):
        backend.slot_keeper = SlotKeeper(backend)
        folder = backend._data_dir / SLOT_DIR
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "kept-moe.bin").write_bytes(b"KV")
        other = {"build": {}, "weights": [{"path": "/elsewhere.gguf", "size": 1, "print": "x"}], "templates": [],
                 "options": []}
        (folder / "kept-moe.json").write_text(json.dumps({"model": "moe", "identity": other, "tokens": 100,
                                                          "saved_at": time.time()}))
        await collect(client.chat_stream("moe", [{"role": "user", "content": "hi"}], options={"num_ctx": 16384}))
        return sorted(path.name for path in folder.glob("kept-*")), backend.slot_keeper.last
    left, last = run_backend(tmp_path, gguf, fake_binary, fake_ollama_url, scenario)
    assert left == [] and last["refused"] == "its build differ" and slot_actions(fake_binary) == []


def test_the_first_start_with_the_switch_off_removes_kept_files(tmp_path, gguf, fake_binary, fake_ollama_url):
    folder = tmp_path / "data" / SLOT_DIR
    folder.mkdir(parents=True)
    (folder / "kept-moe.bin").write_bytes(b"KV")
    (folder / "kept-moe.json").write_text("{}")

    async def scenario(client, backend):
        await collect(client.chat_stream("moe", [{"role": "user", "content": "hi"}], options={"num_ctx": 16384}))
        return sorted(path.name for path in folder.glob("kept-*"))
    assert run_backend(tmp_path, gguf, fake_binary, fake_ollama_url, scenario) == []


def test_a_refused_save_leaves_nothing_and_never_fails_the_stop(tmp_path, monkeypatch):
    backend = SimpleNamespace(_data_dir=tmp_path)

    async def supported():
        return True

    async def refused(server, action, filename):
        (tmp_path / SLOT_DIR / filename).write_bytes(b"half")
        return None
    backend._slots_supported, backend._slot_action = supported, refused
    (tmp_path / SLOT_DIR).mkdir()
    keeper = SlotKeeper(backend)
    measured(keeper, monkeypatch)
    server = SimpleNamespace(model="moe", alive=True, args=command(tmp_path), started_at=0.0)
    store = inference_metrics.metrics()
    call = store.begin("moe")
    call.final = {"prompt_eval_count": 20000, "eval_count": 100}
    call.end("llama-server")
    assert asyncio.run(keeper.keep(server)) is False
    assert list((tmp_path / SLOT_DIR).iterdir()) == []
    backend._slots_supported = None                                         # raises inside: logged, never raised
    assert asyncio.run(keeper.keep(server)) is False
