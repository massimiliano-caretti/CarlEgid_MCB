"""
A Strata server's GET /metrics JSON in CarlEgid's names (engine/maintenance/strata_metrics.py), checked against a
trimmed copy of a real answer (tests/fixtures/strata/metrics_idle.json, strata-inkling 0.1.73, idle, drafting off):

- the model, version, drafter and its note; the mean speeds; the context in use (idle: the fullest slot's held
  tokens) against the model's window; the totals' prompt cache and speeds; the machine as Strata reads it;
- the expert cache fields of a model that fits on the card stay None (unknown, never 0), and so does the acceptance
  of nothing drafted; a busy server reports its live speed and the running request's context;
- the address hook (strata_base_url) and the reader: unreachable, refused, too large or not JSON is None.
"""

from __future__ import annotations

import asyncio
import copy
import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from engine.maintenance import strata_metrics
from engine.maintenance.strata_metrics import normalise, read, strata_base_url

SAMPLE = json.loads((Path(__file__).parents[2] / "fixtures" / "strata" / "metrics_idle.json").read_text("utf-8"))


def test_a_real_idle_answer_maps_to_carlegid_s_names():
    view = normalise(SAMPLE)
    assert view["model"] == "Inkling-2-Mini-SQ-10.strata" and view["version"] == "strata-inkling-0.1.73"
    assert view["state"] == "idle" and view["drafter"] == "dspark" and view["drafting"] == "off"
    assert view["drafting_note"].startswith("DFlash 2 not loaded") and len(view["drafting_note"]) <= 400
    assert view["live_tokens_per_s"] is None and view["mean_tokens_per_s"] == pytest.approx(27.58, abs=0.01)
    assert view["live_prompt_tokens_per_s"] == 55.1
    assert view["context"] == {"used": 5768.0, "max": 131072.0, "fill": 0.044, "reused": None}
    totals = view["totals"]
    assert totals["requests"] == 16 and totals["cache_hit_rate"] == 0.4984 and totals["fresh_tokens"] == 11208
    assert totals["prompt_tokens_per_s"] == 334.5 and totals["tokens_per_s"] == 27.7
    assert view["gpu_temp_c"] == 86 and view["gpu_power_limit_w"] == pytest.approx(95.767)
    assert view["pcie_rx_mb_s"] == pytest.approx(59.08, abs=0.01) and view["cpu_percent"] == 57.8
    assert view["conversation_cache"] == {"parked": 0, "parks": 0, "restores": 0, "evictions": 0}


def test_what_strata_does_not_know_stays_unknown():
    view = normalise(SAMPLE)
    for key in ("hit_rate", "pcie_share", "ram_blobs", "file_blobs", "file_mb", "acceptance"):
        assert view[key] is None, key                     # a model that fits on the card; nothing drafted
    newest = view["requests"][0]
    assert newest["ttft_ms"] == 12663.0 and newest["duration_ms"] == 26300.0 and newest["tokens_per_s"] == 27.7
    assert newest["fresh_tokens"] == 5385 and newest["prompt_tokens_per_s"] == pytest.approx(435.2, abs=0.1)
    assert newest["hit_rate"] is None and newest["acceptance"] is None
    assert normalise({})["model"] is None and normalise({})["context"]["fill"] is None
    assert normalise({"requests": "not a list", "live": [], "totals": 3})["requests"] == []


def test_a_busy_answer_gives_the_live_speed_and_the_running_context():
    busy = copy.deepcopy(SAMPLE)
    busy["live"].update(state="generating", prompt_tokens=6000, generated=96, tok_s=31.5)
    busy["requests"][0].update(hit_rate=0.82, pcie_share=0.11, ram_blobs=40, file_blobs=2, drafts_offered=50,
                               drafts_accepted=35)
    view = normalise(busy)
    assert view["live_tokens_per_s"] == 31.5 and view["context"]["used"] == 6096
    assert view["hit_rate"] == 0.82 and view["pcie_share"] == 0.11 and view["ram_blobs"] == 40
    assert view["requests"][0]["acceptance"] == 0.7


def test_the_address_comes_from_remote_models_strata():
    def settings(section):
        return SimpleNamespace(remote_models=SimpleNamespace(strata=section))

    assert strata_base_url(SimpleNamespace()) is None
    assert strata_base_url(settings(None)) is None
    assert strata_base_url(settings({"enabled": False, "url": "http://127.0.0.1:8797/v1"})) is None
    assert strata_base_url(settings({"enabled": True, "url": "http://127.0.0.1:8797/v1/"})) == "http://127.0.0.1:8797"
    assert strata_base_url(settings(SimpleNamespace(enabled=True, url=""))) == strata_metrics.DEFAULT_URL


def answering(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def test_the_reader_answers_none_when_strata_cannot_be_read(monkeypatch):
    asked = []

    def good(request):
        asked.append(str(request.url))
        return httpx.Response(200, json=SAMPLE)

    view = asyncio.run(read("http://127.0.0.1:8797/", client=answering(good)))
    assert asked == ["http://127.0.0.1:8797/metrics"] and view["model"] == "Inkling-2-Mini-SQ-10.strata"
    assert asyncio.run(read(client=answering(lambda request: httpx.Response(503)))) is None
    assert asyncio.run(read(client=answering(lambda request: httpx.Response(200, text="<html>")))) is None
    assert asyncio.run(read(client=answering(lambda request: httpx.Response(200, json=[1, 2])))) is None
    monkeypatch.setattr(strata_metrics, "MAX_BYTES", 100)
    assert asyncio.run(read(client=answering(good))) is None

    def down(request):
        raise httpx.ConnectError("refused")

    assert asyncio.run(read(client=answering(down))) is None
