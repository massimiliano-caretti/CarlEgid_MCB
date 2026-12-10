"""Review r10b (engine/llm/activation_steering): hostile .npy headers, huge layer ranges, the steered-model store never lost."""

from __future__ import annotations

import struct
from types import SimpleNamespace

import pytest

from engine.llm.activation_steering import directions
from engine.llm.activation_steering.backend import SteeringBackend


def test_truncated_or_oversized_npy_headers_are_clear_errors(tmp_path):
    short = tmp_path / "short.npy"
    short.write_bytes(b"\x93NUMPY\x01")                                  # cut inside the version
    with pytest.raises(directions.DirectionFileError):
        directions.check_size(short, 2, 4)
    huge = tmp_path / "huge.npy"
    huge.write_bytes(b"\x93NUMPY\x02\x00" + struct.pack("<I", 0xFFFFFFF0) + b"{")   # claims a 4 GB header
    with pytest.raises(directions.DirectionFileError, match="out of range"):
        directions.check_size(huge, 2, 4)


def test_a_huge_layer_range_is_refused_before_it_is_expanded():
    with pytest.raises(directions.LayerSpecError, match="out of range"):
        directions.parse_layers("0-999999999")
    assert directions.parse_layers("8-10,24") == [8, 9, 10, 24]


def test_unreadable_steered_model_store_is_kept_aside(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    store = data / "steering_models.json"
    store.write_text('{"models": [{"name": "mine", "path": "/models/x"', encoding="utf-8")   # cut short
    backend = SteeringBackend(SimpleNamespace(models=[]), SimpleNamespace(), data)
    assert backend.models() == []
    assert (data / "steering_models.json.unreadable").read_text(encoding="utf-8").startswith('{"models"')
    store.write_text('[1, 2]', encoding="utf-8")                          # another shape: no crash at start
    assert SteeringBackend(SimpleNamespace(models=[]), SimpleNamespace(), data).models() == []


# Review 2026-10-29 ----------------------------------------------------------------------------------------------

def test_a_failed_probe_is_not_cached_forever(tmp_path, monkeypatch):
    import asyncio

    from engine.llm.activation_steering import backend as module

    backend = SteeringBackend(SimpleNamespace(models=[], python=""), SimpleNamespace(), tmp_path)
    monkeypatch.setattr(backend, "worker_python", lambda: "/env/python")
    calls = []

    async def failing(*args, **kwargs):
        calls.append(args)
        raise OSError("disk busy")

    from engine.core.platform import spawn

    monkeypatch.setattr(spawn, "start", failing)
    assert asyncio.run(backend.probe())["ok"] is False
    assert asyncio.run(backend.probe())["ok"] is False
    assert len(calls) == 2                                                # asked again, not the cached failure
    assert backend._probe_cache == {}


def test_a_cancelled_stop_still_stops_the_worker(tmp_path):
    import asyncio

    stopped = []

    class Worker:
        async def stop(self):
            await asyncio.sleep(0.05)
            stopped.append(True)

    gpu = SimpleNamespace(remove_release_hook=lambda hook: None)
    backend = SteeringBackend(SimpleNamespace(models=[]), SimpleNamespace(gpu=gpu), tmp_path)

    async def scenario():
        backend._worker, backend._worker_model = Worker(), "m"
        task = asyncio.create_task(backend._stop_worker())
        await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await asyncio.sleep(0.1)

    asyncio.run(scenario())
    assert stopped == [True] and backend._worker is None                  # the handle dropped, the process stopped


def test_parameter_count_follows_the_weights_dtype():
    from engine.llm.activation_steering.model_files import ModelFolder

    assert ModelFolder("x", weight_bytes=8_000_000_000, torch_dtype="bfloat16").parameter_count() == 4e9
    assert ModelFolder("x", weight_bytes=8_000_000_000, torch_dtype="float32").parameter_count() == 2e9
