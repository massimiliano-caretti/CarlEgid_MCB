"""The shared card's check offline (scripts/bench/shared_card_check.py: no GPU, no Ollama): its rule and its refusals."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import signal
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "bench"))
import shared_card_check as check  # noqa: E402


def row(arm, share=1.0, tps=50.0, later_loads=0):
    return {"arm": arm, "share": share, "tps": tps, "later_loads": later_loads}


def test_the_rule():
    off = [row("off", 0.7, 9.0), row("off", 0.7, 11.0)]
    assert check.decide([*off, row("on"), row("on")])[0] == "adopt"
    assert check.decide([row("off"), row("on")])[0] == "keep_off"                     # nothing to gain
    assert check.decide([*off, row("on"), row("on", 0.8)])[0] == "keep_off"           # one arm still split
    assert check.decide([*off, row("on", later_loads=1)])[0] == "keep_off"            # it loads again and again
    assert check.decide([*off, row("on", tps=11.0)])[0] == "keep_off"                 # not faster
    assert check.decide(off)[0] == "not_measured"


@pytest.mark.parametrize("models, free, chats, said", [
    ([{"name": "qwen3.5:4b", "size_vram": 3 << 30}], 7600, 0, "another model"),
    ([{"name": "qwen3.5:9b", "size_vram": 5 << 30}], 7600, 0, "another model"),      # somebody else's 9B
    ([], 5000, 0, "5000 MB free"),
    ([], 7600, 1, "a chat"),
])
def test_it_is_refused_while_somebody_uses_the_card(monkeypatch, tmp_path, models, free, chats, said):
    monkeypatch.setattr(check, "loaded", lambda: models)
    monkeypatch.setattr(check, "free_mb", lambda: free)
    monkeypatch.setattr(check, "chats", lambda: chats)
    monkeypatch.setattr(check, "http", lambda *a, **k: pytest.fail("nothing may be loaded or unloaded"))
    monkeypatch.setattr(check.Check, "unload", lambda self: pytest.fail("the model of somebody else is left alone"))
    with pytest.raises(check.Busy, match=said):
        check.Check(argparse.Namespace(model="qwen3.5:9b", hold_mb=3000, need_free_mb=7300)).guard(first=True)


def test_without_run_it_only_says_its_plan(capsys, monkeypatch):
    monkeypatch.setattr(check, "http", lambda *a, **k: pytest.fail("no request"))
    assert check.main([]) == 0 and "Rule, fixed before the run" in capsys.readouterr().out


# ---- the whole check on a simulated Ollama ------------------------------------------------------------------- #

MB = 1 << 20
NAME = "qwen3.5:9b"
INFO = {"general.architecture": "qwen35", "qwen35.block_count": 32, "qwen35.attention.head_count": 16,
        "qwen35.attention.head_count_kv": 4, "qwen35.attention.key_length": 256, "qwen35.attention.value_length": 256,
        "qwen35.embedding_length": 4096, "qwen35.full_attention_interval": 4, "qwen35.ssm.state_size": 128,
        "qwen35.context_length": 262144}


class Simulated:
    """Ollama on the 8 GB card as measured on 2026-12-29 (MB): 5704 at 24576 tokens, 88 a step of 4096, 1063 beside them;
    it sees 151 less than what is free and wants 1927 beyond a projection 240 under the size. A split load is reported
    739 larger, 43% on the GPU while 3000 are taken."""

    FREE = 7826

    def __init__(self):
        self.foreign, self.entry, self.loads = 0, None, []

    def free(self):
        return int(self.FREE - self.foreign - (self.entry["size_vram"] / MB + 1063 if self.entry else 0))

    def load(self, ctx):
        if self.entry and self.entry["context_length"] == ctx:
            return
        self.entry = None
        size, room = 5176 + 88 * ctx / 4096, self.free() - 151 - 1927 + 240
        self.loads.append(ctx)
        total, vram = (size, size) if size <= room else (size + 739, room)
        self.entry = {"name": NAME, "model": NAME, "context_length": ctx, "size": int(total * MB),
                      "size_vram": int(vram * MB)}

    def answer(self, path, body):
        if path == "/api/ps":
            return {"models": [self.entry] if self.entry else []}
        if path == "/api/tags":
            return {"models": [{"name": NAME, "model": NAME, "size": 6550 * 10 ** 6, "details": {
                "parameter_size": "9.7B", "family": "qwen35", "quantization_level": "Q4_K_M"}}]}
        if path == "/api/show":
            return {"model_info": INFO, "details": {}, "capabilities": ["completion"]}
        if path == "/api/generate" and body.get("keep_alive") == 0:
            self.entry = None
        elif path == "/api/generate":
            self.load(int(body["options"]["num_ctx"]))
            whole = self.entry["size"] == self.entry["size_vram"]
            return {"done": True, "eval_count": 96, "eval_duration": int(96e9 / (50 if whole else 7)), "load_duration": 0}
        return {"done": True}


@pytest.fixture
def simulated(monkeypatch):
    from engine.llm.residency import memory_planner as mp

    card = Simulated()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
            data = json.dumps(card.answer(self.path, body)).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        do_GET = do_POST

    async def gpu(*args, **kwargs):
        return mp.GpuMemory(8192, 8192 - card.free(), card.free(), True)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(check, "OLLAMA", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setattr(check, "free_mb", card.free)
    monkeypatch.setattr(check, "chats", lambda: 0)
    monkeypatch.setattr(check.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(check.Check, "hold", lambda self: setattr(card, "foreign", 3000))
    monkeypatch.setattr(check.Check, "release", lambda self: setattr(card, "foreign", 0))
    monkeypatch.setattr(mp.planner, "query_gpu_memory", gpu)
    monkeypatch.setattr(mp.policy, "ollama_kv_cache_type", lambda: "f16")
    monkeypatch.setattr(mp.policy, "ollama_num_parallel", lambda: 1)
    yield card
    server.shutdown()
    server.server_close()


def test_on_a_card_of_those_sizes_the_check_sees_the_repair(simulated):
    """2026-12-29: the check loaded the model beside the planner's client, which went on answering "nothing is loaded":
    the whole load was never measured and the repair, that needs it, was judged as not working. The second run measured
    it, and the repair refused by 23 MB a load that fits."""
    rows = asyncio.run(check.Check(argparse.Namespace(model=NAME, hold_mb=3000, need_free_mb=7300)).run())
    assert [(r["arm"], r["share"] == 1.0, r["later_loads"]) for r in rows] == [
        ("off", False, 0), ("on", True, 0), ("on", True, 0), ("off", False, 0)]
    assert check.decide(rows)[0] == "adopt"


def test_stopped_at_its_cap_it_frees_the_card_and_keeps_the_finished_rounds(simulated, monkeypatch, tmp_path):
    """2026-12-30: on a loaded processor the cap came in the fourth round; the model stayed on the card and the three
    finished rounds were only in the log."""
    ask, finished = check.Check.ask, []

    def stopped_in_the_fourth_round(self, *args):
        if len(self.rows) == 3:
            finished.append(True)
            os.kill(os.getpid(), signal.SIGTERM)
        return ask(self, *args)

    monkeypatch.setattr(check.Check, "ask", stopped_in_the_fourth_round)
    before = signal.getsignal(signal.SIGTERM)
    try:
        code = check.main(["--run", "--model", NAME, "--out", str(tmp_path), "--facts", str(tmp_path / "facts.json")])
    finally:
        signal.signal(signal.SIGTERM, before)
    report = json.loads((tmp_path / "shared-card.json").read_text())
    assert (code, finished, simulated.entry, simulated.foreign) == (3, [True], None, 0)
    assert (report["verdict"], report["why"]) == ("not_measured", "stopped after 3 of 4 rounds")
    assert [row["arm"] for row in report["rows"]] == ["off", "on", "on"]
    assert json.loads((tmp_path / "facts.json").read_text())["status"] == "not_measured"
