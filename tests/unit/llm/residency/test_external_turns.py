"""
Another program on the same Ollama (engine/llm/residency/external_turns.py; live 2026-10-24: co_research on
qwen3-coder:30b and a CarlEgid chat on qwen3.5:4b evicted each other at every request, one answer took 12 minutes).
"""

from __future__ import annotations

import asyncio
import time
import types
from datetime import datetime, timezone

from engine.llm.residency import external_turns as ext
from engine.llm.residency.ollama_clients import Client


def _iso(seconds_from_now: float) -> str:
    return datetime.fromtimestamp(time.time() + seconds_from_now, timezone.utc).isoformat()


def _model(name, expires_at):
    return types.SimpleNamespace(name=name, expires_at=expires_at, is_embedding=False)


def test_a_model_another_program_just_used_is_in_use():
    ext.forget()
    warm = types.SimpleNamespace(owner=lambda name: None)
    fresh = [_model("qwen3-coder:30b", _iso(299))]                 # used a second ago (5-minute keep_alive)
    assert ext.others_in_use(fresh, "qwen3.5:4b", warm) == ["qwen3-coder:30b"]
    ext.forget()
    old = [_model("qwen3-coder:30b", _iso(120))]                   # last used three minutes ago
    assert ext.others_in_use(old, "qwen3.5:4b", warm) == []
    assert ext.others_in_use(old, "qwen3-coder:30b", warm) == []   # the model CarlEgid wants is never a rival


def test_a_longer_keep_alive_never_gives_a_last_use_in_the_future():
    """Review 2026-10-29: expires_at 8 minutes away (a 10-minute keep_alive, used 2 minutes ago) was guessed as used
    3 minutes from now, so the model counted as busy and CarlEgid waited for nobody."""
    ext.forget()
    now = time.time()
    later = _iso(480)
    assert ext.last_use("other", later, now) is None
    ext.forget()
    assert ext.others_in_use([_model("other", later)], "mine", types.SimpleNamespace(owner=lambda n: None), now) == []
    ext.forget()
    assert ext.last_use("other", _iso(300.5), now) <= now                          # clock jitter: clamped to now


def test_carlegids_own_use_is_never_waited_for():
    ext.forget()
    mine = types.SimpleNamespace(owner=lambda name: types.SimpleNamespace(at=time.time()))
    assert ext.others_in_use([_model("qwen3-coder:30b", _iso(299))], "qwen3.5:4b", mine) == []


def test_expires_at_moving_forward_is_a_new_use():
    ext.forget()
    warm = types.SimpleNamespace(owner=lambda name: None)
    now = time.time()
    first = _iso(100)
    assert ext.others_in_use([_model("other", first)], "mine", warm, now) == []        # idle for 200 s
    moved = _iso(300)
    assert ext.others_in_use([_model("other", moved)], "mine", warm, now + 3) == ["other"]   # it moved: used now
    assert ext.others_in_use([_model("other", moved)], "mine", warm, now + 30) == []         # quiet since


def _services(loaded_rounds, fits=False, limit=300):
    rounds = iter(loaded_rounds)
    residency = types.SimpleNamespace(enabled=True, fits_alongside=lambda name: asyncio.sleep(0, fits),
                                      loaded=lambda: asyncio.sleep(0, next(rounds, [])))
    return types.SimpleNamespace(residency=residency, ollama=types.SimpleNamespace(warm=None),
                                 settings=types.SimpleNamespace(residency=types.SimpleNamespace(external_wait_s=limit)))


def test_carlegid_waits_while_the_other_program_works_then_goes():
    ext.forget()
    statuses, sleeps = [], []
    busy = [_model("qwen3-coder:30b", _iso(299))]
    services = _services([busy, busy, []])                          # in use, in use, unloaded

    async def status(text):
        statuses.append(str(text))

    async def sleep(seconds):
        sleeps.append(seconds)

    asyncio.run(ext.wait_for_turn(services, "qwen3.5:4b", status, sleep))
    assert len(sleeps) == 2 and len(statuses) == 1 and "qwen3-coder:30b" in statuses[0]


def test_no_wait_when_it_fits_or_when_off():
    ext.forget()

    async def status(text):
        raise AssertionError("no status expected")

    busy = [_model("qwen3-coder:30b", _iso(299))]
    assert asyncio.run(ext.wait_for_turn(_services([busy], fits=True), "qwen3.5:4b", status)) == 0.0
    assert asyncio.run(ext.wait_for_turn(_services([busy], limit=0), "qwen3.5:4b", status)) == 0.0


def test_a_request_in_progress_of_another_process_is_seen(monkeypatch):
    """17:37 live: /api/ps showed nobody (expires_at moves when a request ends) while a judge script kept Ollama busy."""
    ext.forget()
    statuses, sleeps = [], []
    idle = [_model("qwen3.5:4b", _iso(1700))]                      # a 30-minute keep_alive: last use unknown
    services = _services([idle] * 6)
    services.ollama._base_url = "http://localhost:11434"
    answers = iter([[Client(42, "renaming_judge.py")], [Client(42, "renaming_judge.py")], []])
    monkeypatch.setattr(ext, "foreign_requests", lambda url: next(answers))

    async def status(text):
        statuses.append(str(text))

    async def sleep(seconds):
        sleeps.append(seconds)

    asyncio.run(ext.wait_for_turn(services, "lfm2.5:8b", status, sleep))
    assert len(sleeps) == 2 and len(statuses) == 1
    assert "renaming_judge.py" in statuses[0] and "qwen3.5:4b" in statuses[0]


def test_foreign_requests_needs_a_local_ollama_url():
    from engine.llm.residency.ollama_clients import _port, foreign_requests

    assert foreign_requests("") is None and foreign_requests("http://10.0.0.5:11434") is None
    assert _port("http://localhost:11500") == 11500 and _port("127.0.0.1") == 11434


def test_carlegids_own_side_job_seen_late_is_still_its_own():
    """Live 2026-10-25 00:10: CarlEgid's memory job on qwen3.5:4b at 00:08:57 (keep_alive 30m), seen moved at 00:10:56:
    taken for another program's, the chat turn waited for itself."""
    ext.forget()
    now = time.time()
    own = types.SimpleNamespace(owner=lambda name: types.SimpleNamespace(at=now - 120))
    before, after = _iso(1500), _iso(1680)                         # used two minutes ago with a 30-minute keep_alive
    assert ext.others_in_use([_model("qwen3.5:4b", before)], "lfm2.5:8b", own, now, keep_alive_s=1800) == []
    assert ext.others_in_use([_model("qwen3.5:4b", after)], "lfm2.5:8b", own, now + 2, keep_alive_s=1800) == []
    ext.forget()
    other = types.SimpleNamespace(owner=lambda name: types.SimpleNamespace(at=now - 3600))  # ours an hour ago
    ext.others_in_use([_model("qwen3.5:4b", before)], "lfm2.5:8b", other, now, keep_alive_s=1800)
    assert ext.others_in_use([_model("qwen3.5:4b", after)], "lfm2.5:8b", other, now + 2, keep_alive_s=1800) == \
        ["qwen3.5:4b"]
    assert ext.keep_alive_seconds("30m") == 1800 and ext.keep_alive_seconds("-1") is None


def test_the_ollama_command_line_pulling_a_model_is_not_a_turn(monkeypatch):
    from engine.llm.residency import ollama_clients

    class Process:
        def __init__(self, pid):
            self.pid = pid

        def cmdline(self):
            return ["/snap/ollama/143/bin/ollama", "pull", "lfm2.5:24b"]

    psutil = types.SimpleNamespace(Process=Process)
    assert ollama_clients._manages_models(psutil, 1)
    Process.cmdline = lambda self: ["python3", "renaming_judge.py"]
    assert not ollama_clients._manages_models(psutil, 1)


# --- 2026-11-17 (a live chat): a second Ollama of another application held 6.5 GB of the GPU ---------------

class _Proc:
    TABLE = {}

    def __init__(self, pid):
        if pid not in self.TABLE:
            raise LookupError(pid)
        self.pid = pid
        self._args, self._parent, self._env = self.TABLE[pid]

    def cmdline(self):
        return self._args

    def parent(self):
        return _Proc(self._parent) if self._parent else None

    def environ(self):
        if self._env is None:
            raise PermissionError("another user")
        return self._env


def test_runners_of_another_ollama_server_are_reported_as_foreign():
    from types import SimpleNamespace

    from engine.llm.residency import contention
    from engine.llm.residency.ollama_clients import foreign_ollama_runners, ollama_host_port

    _Proc.TABLE = {
        5292: (["/snap/ollama/144/bin/ollama", "serve"], 1, None),               # CarlEgid's (root: unreadable)
        1022818: (["/snap/ollama/144/lib/ollama/llama-server", "--model", "x"], 5292, None),
        1005882: (["/snap/ollama/current/bin/ollama", "serve"], 1, {"OLLAMA_HOST": "127.0.0.1:11435"}),
        1008754: (["/snap/ollama/144/lib/ollama/llama-server", "--model", "y"], 1005882, {}),
        7000: (["/usr/bin/ollama", "serve"], 1, {}),                           # default port = CarlEgid's
        7001: (["/usr/bin/ollama", "runner"], 7000, {}),
    }
    fake = SimpleNamespace(Process=_Proc)
    found = foreign_ollama_runners("http://127.0.0.1:11434", [1022818, 1008754, 7001, 424242], psutil=fake)
    assert found == {1008754: "another Ollama server (port 11435, pid 1005882)"}
    assert foreign_ollama_runners("http://remote-host:11434", [1008754], psutil=fake) == {}
    assert [ollama_host_port(h) for h in ("", "0.0.0.0", ":11435", "http://h:9", "127.0.0.1")] == [
        11434, 11434, 11435, 9, 11434]

    programs = [contention.GpuProgram(1008754, "/snap/ollama/144/lib/ollama/llama-server", 6582),
                contention.GpuProgram(1022818, "/snap/ollama/144/lib/ollama/llama-server", 526)]
    kept = contention.foreign_programs(programs, set(), found)
    assert [p.pid for p in kept] == [1008754]
    diagnosis = contention.Diagnosis(model="qwen3.5:9b", seconds=60, nvidia_smi=True, programs=kept)
    assert contention.describe_programs(diagnosis) == "another Ollama server (port 11435, pid 1005882, 6582 MB)"
    assert contention.foreign_programs(programs, set()) == []              # without the probe: as before


SS_SAMPLE = """0      0      127.0.0.1:50858 127.0.0.1:11434
\t cubic wscale:10,10 rto:201 bytes_sent:303 bytes_received:673 send 74898285714bps lastsnd:32538 lastrcv:32538 lastack:32538 app_limited
0      0      127.0.0.1:41000 127.0.0.1:11434
\t cubic rto:201 bytes_sent:900 lastsnd:1200 lastrcv:95000 lastack:1200
0      0      127.0.0.1:41002 127.0.0.1:11434
\t cubic rto:201 bytes_sent:900 lastsnd:60000 lastrcv:40 lastack:40
0      0      127.0.0.1:41004 127.0.0.1:11434
\t cubic rto:201 bytes_sent:900 lastack:40
0      0      127.0.0.1:41008 127.0.0.1:11434
\t cubic rto:201 bytes_sent:900 lastsnd:2100 lastrcv:2100 lastack:2100
0      0      127.0.0.1:41010 127.0.0.1:11434
\t cubic rto:201 bytes_sent:900 lastsnd:1500 lastrcv:300 lastack:300
0      0      127.0.0.1:41006 127.0.0.1:8080
\t cubic rto:201 lastsnd:90000 lastrcv:90000
"""


def test_an_idle_keep_alive_connection_is_not_a_request():
    """Live 2026-12-13: an idle pooled connection of the everyday CarlEgid held a bench's staging copy 240 s, twice."""
    from engine.llm.residency.ollama_clients import parse_idle
    idle = parse_idle(SS_SAMPLE, 11434)
    assert 50858 in idle                       # answered 32 s ago, nothing sent since: idle
    assert 41000 not in idle                   # sent after it last received: a request is waiting (queued, not streamed)
    assert 41002 not in idle                   # data came in 40 ms ago: an answer is streaming
    assert 41004 not in idle                   # figures missing: keeps counting, as before
    assert 41006 not in idle                   # another port
    assert 41008 in idle                       # asked 2.1 s ago, answered in the same ms: a quick look, done
    assert 41010 not in idle                   # asked 1.5 s ago, data still coming: a streaming answer


def test_foreign_requests_leave_out_idle_connections(monkeypatch):
    from types import SimpleNamespace
    from engine.llm.residency import ollama_clients
    conn = lambda pid, local: SimpleNamespace(pid=pid, laddr=SimpleNamespace(port=local),
                                              raddr=SimpleNamespace(port=11434), status="ESTABLISHED")
    fake = SimpleNamespace(CONN_ESTABLISHED="ESTABLISHED",
                           net_connections=lambda kind: [conn(101, 50858), conn(202, 41000)],
                           Process=lambda pid: SimpleNamespace(pid=pid, children=lambda recursive: [],
                                                               cmdline=lambda: ["python", "-m", f"app{pid}"]))
    monkeypatch.setitem(__import__("sys").modules, "psutil", fake)
    monkeypatch.setattr(ollama_clients, "idle_client_ports", lambda port: {50858})
    assert [c.pid for c in ollama_clients.foreign_requests("http://127.0.0.1:11434")] == [202]
    monkeypatch.setattr(ollama_clients, "idle_client_ports", lambda port: set())     # figures unreadable
    assert [c.pid for c in ollama_clients.foreign_requests("http://127.0.0.1:11434")] == [101, 202]
