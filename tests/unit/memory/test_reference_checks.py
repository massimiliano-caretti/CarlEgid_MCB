"""
SG-8, memories checked before use (engine/memory/reference_checks): the extractor (Italian and English memories, every
kind of reference, the false positives it must leave alone), the probes (a file that exists or is gone, a function in
its file or module, a setting whose value changed or that no longer exists, a missing program, a local address down or
gone, a public address never fetched), the marking, the cache, the ignore store and the cost of a turn.
"""

from __future__ import annotations

import asyncio
import http.server
import socket
import threading
import time
from dataclasses import dataclass
from types import SimpleNamespace

import pytest

from engine.core.settings.data import MemorySettings
from engine.memory.reference_checks import checker, probes
from engine.memory.reference_checks.extract import FILE, PROGRAM, SETTING, SYMBOL, URL, references
from engine.memory.reference_checks.ignored import IgnoredChecks

SECTIONS = checker.settings_sections()


def kinds(text: str) -> list[tuple[str, str]]:
    return [(reference.kind, reference.ref) for reference in references(text, SECTIONS)]


def settings(**memory) -> SimpleNamespace:
    """A settings object with the real memory section (dataclass) and an agent section."""
    from engine.core.settings.agent import AgentSettings

    return SimpleNamespace(memory=MemorySettings(**memory), agent=AgentSettings())


@pytest.fixture(autouse=True)
def fresh_caches(monkeypatch):
    monkeypatch.setattr(checker, "MEMORY_BUDGET_S", 30.0)      # what a check finds, not how busy this computer is
    checker._results.clear()
    checker._extracted.clear()
    probes._programs.clear()
    yield


def run(coroutine):
    return asyncio.run(coroutine)


# --------------------------------------------------------------------------- #
# Extractor
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("text,expected", [
    ("The repo is in /srv/app/src and the notes in ~/notes/todo.md.",
     [(FILE, "/srv/app/src"), (FILE, "~/notes/todo.md")]),
    ("Il progetto è in /home/u/PYTHON CODE/Progetto e la config in config/settings.yaml.",
     [(FILE, "/home/u/PYTHON CODE/Progetto"), (FILE, "config/settings.yaml")]),
    ("Note in `~/My Docs/a file.txt`.", [(FILE, "~/My Docs/a file.txt")]),
    ("Run ./scripts/dev/x.sh, then ../other/y.py.", [(FILE, "./scripts/dev/x.sh"), (FILE, "../other/y.py")]),
    ("See engine/memory/turn_recall.py:recall.", [(SYMBOL, "engine/memory/turn_recall.py:recall")]),
    ("The function `dated_query` in engine/memory/turn_recall.py builds the query.",
     [(SYMBOL, "engine/memory/turn_recall.py:dated_query")]),
    ("La funzione `with_corrected_names` nel file engine/memory/name_corrections.py corregge i nomi.",
     [(SYMBOL, "engine/memory/name_corrections.py:with_corrected_names")]),
    ("Use `engine.memory.turn_recall.recall` for it.", [(SYMBOL, "engine.memory.turn_recall.recall")]),
    ("memory.recall_top_k is 6 and `agent.coding_lean_mode` = on.",
     [(SETTING, "memory.recall_top_k"), (SETTING, "agent.coding_lean_mode")]),
    ("L'impostazione memory.min_similarity vale 0.45.", [(SETTING, "memory.min_similarity")]),
    ("Use the ffmpeg program; il comando `pandoc`; run `make test`; `rsync -av a b`.",
     [(PROGRAM, "ffmpeg"), (PROGRAM, "pandoc"), (PROGRAM, "make"), (PROGRAM, "rsync")]),
    ("Ollama answers at http://127.0.0.1:11434/api/tags (docs: https://example.com/x).",
     [(URL, "http://127.0.0.1:11434/api/tags"), (URL, "https://example.com/x")]),
])
def test_references_of_every_kind(text, expected):
    assert kinds(text) == expected


@pytest.mark.parametrize("text", [
    "Open 24/7, and/or at 50 km/h, half is 1/2, born 2026/12/18.",
    "e.g. i.e. python3.11 v1.2.3 3.14 U.S. a@b.com TCP/IP input/output",
    "Il file memory.md e agent.log; the README.md.",
    "The main program, il programma principale, the following command, il comando per uscire.",
    "The function `recall` runs every turn; the tool `update_memory` saves it.",
    "L'utente ama i gatti e vive a Bologna. He prefers short answers.",
    "Visit example.com and www.example.org for news.",
])
def test_no_false_positives(text):
    assert kinds(text) == []


def test_a_settings_key_and_its_stated_value():
    found = references("memory.recall_top_k = 8, `memory.labelled_types` is `true`, memory.gone_key setting", SECTIONS)
    assert [(r.name, r.value, r.strong, r.named) for r in found] == [
        ("memory.recall_top_k", "8", True, False), ("memory.labelled_types", "true", True, True),
        ("memory.gone_key", None, False, True)]


def test_the_marker_goes_after_the_reference():
    text = "Config in `config/gone.yaml` here."
    reference = references(text, SECTIONS)[0]
    assert text[:reference.end] == "Config in `config/gone.yaml`"


# --------------------------------------------------------------------------- #
# Probes
# --------------------------------------------------------------------------- #

def findings(text: str, context) -> list[tuple[str, str, str]]:
    return [(f.ref, f.status, f.code) for f in run(checker.check("m", text, context))]


def test_files_exist_or_are_gone(tmp_path):
    (tmp_path / "keep.txt").write_text("x")
    (tmp_path / "with space").mkdir()
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.py").write_text("x")
    context = probes.ProbeContext(roots=(tmp_path,))
    text = (f"{tmp_path}/keep.txt and {tmp_path}/gone.txt, {tmp_path}/with space is a folder; "
            "src/main.py and src/old.py, other/thing.py")
    assert findings(text, context) == [
        (f"{tmp_path}/keep.txt", "ok", ""), (f"{tmp_path}/gone.txt", "stale", "file_missing"),
        (f"{tmp_path}/with", "ok", ""), ("src/main.py", "ok", ""), ("src/old.py", "stale", "file_missing")]
    # other/ is in no known folder: not checkable, nothing said
    remote = probes.ProbeContext(roots=(tmp_path,), files=False)            # a remote workspace: nothing probed
    assert findings(f"{tmp_path}/gone.txt", remote) == []


def test_functions_in_their_file_or_module(tmp_path):
    package = tmp_path / "pkg"
    package.mkdir()
    (package / "__init__.py").write_text("")
    (package / "tools.py").write_text("class Box:\n    def open(self):\n        pass\n\nasync def fetch(x):\n    pass\n")
    (tmp_path / "app.js").write_text("export function render(a) {}\nconst load = async () => 1;\n")
    context = probes.ProbeContext(roots=(tmp_path,))
    text = ("pkg/tools.py:fetch, pkg/tools.py:Box.open, pkg/tools.py:gone, `pkg.tools.Box`, `pkg.tools.vanished`, "
            "`pkg.missing.thing`, app.js#render, the function `load` in app.js, app.js:paint, nope/x.py:f, "
            "`os.path.join`")
    assert findings(text, context) == [
        ("pkg/tools.py:fetch", "ok", ""), ("pkg/tools.py:Box.open", "ok", ""),
        ("pkg/tools.py:gone", "stale", "symbol_missing"), ("pkg.tools.Box", "ok", ""),
        ("pkg.tools.vanished", "stale", "symbol_missing"), ("pkg.missing.thing", "stale", "module_missing"),
        ("app.js:render", "ok", ""), ("app.js:load", "ok", ""), ("app.js:paint", "stale", "symbol_missing")]
    marked = checker.marked(text, run(checker.check("m", text, context)))
    assert "pkg/tools.py:gone [stale: gone is no longer in pkg/tools.py]" in marked
    assert "`pkg.missing.thing` [stale: module pkg.missing not found]" in marked


def test_settings_values_and_removed_keys():
    context = probes.ProbeContext(settings=settings(recall_top_k=6, labelled_types=False, summary_model="qwen3.5:4b"))
    text = ("memory.recall_top_k is 6. memory.labelled_types = on. `memory.summary_model` = `other:1b`. "
            "memory.min_similarity vale 0.45. Setting memory.gone_key. memory.unknown_word here.")
    assert findings(text, context) == [
        ("memory.recall_top_k", "ok", ""), ("memory.labelled_types", "stale", "setting_changed"),
        ("memory.summary_model", "stale", "setting_changed"), ("memory.min_similarity", "ok", ""),
        ("memory.gone_key", "stale", "setting_missing")]
    marked = checker.marked(text, run(checker.check("m", text, context)))
    assert "memory.labelled_types [stale: the setting is now false] = on" in marked
    assert "`memory.summary_model` [stale: the setting is now qwen3.5:4b]" in marked


def test_a_secret_setting_value_is_never_shown():
    context = probes.ProbeContext(settings=SimpleNamespace(memory=SimpleNamespace(), integrations={
        "telegram": {"bot_token": "real-secret"}}))
    found = run(checker.check("m", "The `integrations.telegram.bot_token` = `old-one`", context))
    assert [(f.status, f.code) for f in found] == [("stale", "setting_secret_changed")]
    assert "real-secret" not in found[0].text()


def test_programs(monkeypatch):
    monkeypatch.setattr(probes.shutil, "which", lambda name, path=None: "/usr/bin/x" if name == "git" else None)
    text = "Use the git command, then il programma `fooxyz`."
    assert findings(text, probes.ProbeContext()) == [("git", "ok", ""), ("fooxyz", "stale", "program_missing")]


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_HEAD(self):
        self.send_response(404 if self.path.startswith("/gone") else 200)
        self.end_headers()

    def log_message(self, *args):
        pass


def test_local_addresses_are_probed_and_public_ones_never(monkeypatch):
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    with socket.socket() as closed:                    # a port this process opened, then closed: nothing answers
        closed.bind(("127.0.0.1", 0))
        down = closed.getsockname()[1]
    port = server.server_address[1]
    fetched = []
    real = probes.is_local_address

    def watched(url, context):
        local = real(url, context)
        fetched.append((url, local))
        return local
    monkeypatch.setattr(probes, "is_local_address", watched)
    text = (f"Up at http://127.0.0.1:{port}/ok, gone at http://localhost:{port}/gone, "
            f"down at http://127.0.0.1:{down}/x, docs at https://example.com/page and http://8.8.4.4.nip.io/x.")
    try:
        found = findings(text, probes.ProbeContext())
    finally:
        server.shutdown()
        server.server_close()
    assert found == [(f"http://127.0.0.1:{port}/ok", "ok", ""), (f"http://localhost:{port}/gone", "stale", "url_gone"),
                     (f"http://127.0.0.1:{down}/x", "stale", "url_down"),
                     ("https://example.com/page", "unchecked", "public_url"),
                     ("http://8.8.4.4.nip.io/x", "unchecked", "public_url")]
    # the public ones were classified as not local: never resolved, never fetched (the suite's network guard agrees)
    assert ("https://example.com/page", False) in fetched


def test_a_configured_private_service_counts_as_local():
    context = checker.context_for(SimpleNamespace(memory=MemorySettings(), comfyui=SimpleNamespace(),
                                                  ollama=_Url("http://192.168.1.20:11434"),
                                                  cloud=_Url("https://api.example.com/v1")))
    assert context.local_origins == frozenset({"http://192.168.1.20:11434"})
    assert probes.is_local_address("http://192.168.1.20:11434/api/tags", context)
    assert not probes.is_local_address("http://192.168.1.21:11434/api/tags", context)
    assert not probes.is_local_address("https://api.example.com/v1/models", context)


@dataclass
class _Url:
    base_url: str


# --------------------------------------------------------------------------- #
# Cache, turn marking, ignore, cost
# --------------------------------------------------------------------------- #

def services_for(tmp_path, **memory):
    return SimpleNamespace(settings=SimpleNamespace(memory=MemorySettings(**memory), paths=SimpleNamespace(
        memory_dir=tmp_path / "memory")))


def test_the_turn_marks_only_stale_references_and_copies(tmp_path):
    (tmp_path / "keep.txt").write_text("x")
    services = services_for(tmp_path)
    fresh = {"id": "a", "content": f"Notes in {tmp_path}/keep.txt."}
    stale = {"id": "b", "content": f"Old notes in {tmp_path}/gone.txt, new in {tmp_path}/keep.txt."}
    plain = {"id": "c", "content": "Likes cats."}
    out = run(checker.for_turn(services, [fresh, stale, plain], user_id=None, computer=True))
    assert out[0] is fresh and out[2] is plain                             # unchanged: the same objects
    assert out[1]["content"] == (f"Old notes in {tmp_path}/gone.txt [stale: no longer exists], new in "
                                 f"{tmp_path}/keep.txt.")
    assert stale["content"].startswith("Old notes in") and "[stale" not in stale["content"]   # the stored one intact
    # no computer access (a network user), or the switch off: nothing probed, nothing marked
    assert run(checker.for_turn(services, [stale], user_id="u", computer=False))[0] is stale
    off = services_for(tmp_path, reference_checks=False)
    assert run(checker.for_turn(off, [stale], user_id=None, computer=True))[0] is stale


def test_ignore_holds_for_the_same_text_only(tmp_path):
    services = services_for(tmp_path)
    memory = {"id": "b", "content": f"Old notes in {tmp_path}/gone.txt."}
    digest = checker.ignore(services, "u1", memory)
    assert run(checker.for_turn(services, [memory], user_id="u1", computer=True))[0] is memory
    assert "[stale:" in run(checker.for_turn(services, [memory], user_id="u2", computer=True))[0]["content"]
    edited = {**memory, "content": memory["content"] + " Still there?"}
    assert "[stale:" in run(checker.for_turn(services, [edited], user_id="u1", computer=True))[0]["content"]
    store = IgnoredChecks(tmp_path / "memory" / "reference_checks_ignored.json")       # a new process reads it back
    assert store.has("u1", "b", digest) and not store.has("u1", "b", "other")


def test_the_panel_report(tmp_path):
    services = services_for(tmp_path)
    memories = [{"id": "a", "content": f"In {tmp_path}/gone.txt; docs https://example.com/x"},
                {"id": "b", "content": "Likes cats."}]
    report = run(checker.report(services, memories, user_id=None, computer=True))
    entry = report["memories"]["a"]
    assert report["checked"] is True and list(report["memories"]) == ["a"] and entry["ignored"] is False
    assert [(f["ref"], f["code"]) for f in entry["stale"]] == [(f"{tmp_path}/gone.txt", "file_missing")]
    assert [(f["ref"], f["code"]) for f in entry["unchecked"]] == [("https://example.com/x", "public_url")]
    assert run(checker.report(services, memories, user_id="u", computer=False)) == {"checked": False, "memories": {}}


def test_results_are_cached_and_fresh_checks_again(tmp_path):
    services = services_for(tmp_path)
    memory = {"id": "a", "content": f"In {tmp_path}/later.txt"}
    assert "[stale:" in run(checker.for_turn(services, [memory], user_id=None, computer=True))[0]["content"]
    (tmp_path / "later.txt").write_text("x")
    assert "[stale:" in run(checker.for_turn(services, [memory], user_id=None, computer=True))[0]["content"]  # cached
    report = run(checker.report(services, [memory], user_id=None, computer=True, fresh=True))
    assert report["memories"] == {}
    assert run(checker.for_turn(services, [memory], user_id=None, computer=True))[0] is memory


def test_a_probe_budget_and_a_failure_never_break_the_turn(tmp_path, monkeypatch):
    services = services_for(tmp_path)
    memory = {"id": "a", "content": f"In {tmp_path}/gone.txt"}

    def broken(*args, **kwargs):
        raise RuntimeError("boom")
    monkeypatch.setattr(checker, "probe", broken)
    assert run(checker.for_turn(services, [memory], user_id=None, computer=True))[0] is memory


def test_past_its_budget_a_memory_keeps_the_rest_unchecked(tmp_path, monkeypatch):
    monkeypatch.setattr(checker, "MEMORY_BUDGET_S", -1.0)
    context = probes.ProbeContext(roots=(tmp_path,))
    assert findings(f"In {tmp_path}/gone.txt", context) == [(f"{tmp_path}/gone.txt", "unchecked", "budget")]


def test_cost_of_a_turn(tmp_path):
    """Measured: memories naming nothing checkable cost microseconds; cached checkable ones too."""
    (tmp_path / "keep.txt").write_text("x")
    services = services_for(tmp_path)
    plain = [{"id": str(n), "content": f"The user likes topic {n}; he prefers short answers in Italian."}
             for n in range(6)]
    named = [{"id": f"f{n}", "content": f"Notes in {tmp_path}/keep.txt and memory.recall_top_k is 6."}
             for n in range(6)]

    def per_turn_us(memories, rounds=200):
        run(checker.for_turn(services, memories, user_id=None, computer=True))           # warm
        started = time.perf_counter()
        for _ in range(rounds):
            asyncio.run(checker.for_turn(services, memories, user_id=None, computer=True))
        return (time.perf_counter() - started) / rounds * 1e6

    def loop_us(rounds=200):
        started = time.perf_counter()
        for _ in range(rounds):
            asyncio.run(asyncio.sleep(0))
        return (time.perf_counter() - started) / rounds * 1e6
    overhead = loop_us()
    plain_us, named_us = per_turn_us(plain) - overhead, per_turn_us(named) - overhead
    print(f"\nSG-8 cost per turn of 6 memories: no references {plain_us:.0f} us, cached references {named_us:.0f} us")
    assert plain_us < 2000 and named_us < 4000                 # generous bounds for a loaded machine
