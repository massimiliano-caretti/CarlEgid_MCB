"""Agent-loop wiring of the evidence ledger (TODO I220 P1 f, engine/coding/knowledge/evidence_hook.py): off = the
cutoff note as before; on = versioned claims, sources, checks, the turn-end note and the cache. No network."""

from __future__ import annotations

from types import SimpleNamespace

from engine.coding.assist.api.model import ApiInfo
from engine.coding.knowledge import evidence_hook
from engine.coding.knowledge.evidence_ledger import CONFIRMED, CONTRADICTED, END_TITLE, NOTE_TITLE, UNCERTAIN
from engine.coding.turn.project_knowledge import observe_call

CODE = "import pandas as pd\n\n\ndef run(df):\n    return pd.read_magic(df)\n"


class FakeLoop:
    def __init__(self, root, data_dir, on=True):
        agent = SimpleNamespace(evidence_ledger=on, api_cutoff_check=True, folder_instructions=False,
                                python_executable="", model_knowledge_cutoffs={"default": "2024-06"})
        self._services = SimpleNamespace(settings=SimpleNamespace(agent=agent, paths=SimpleNamespace(data_dir=data_dir)),
                                         guard=None)
        self._ctx = SimpleNamespace(project_root=root, model_name="qwen", conversation_id="")
        self._config = SimpleNamespace(coding=True)
        self.notes: list[str] = []
        self.decisions: list = []
        self.task_recorder = SimpleNamespace(decision=lambda kind, text="", **data: self.decisions.append((kind, text)))
        self.assist = None

    def add_note(self, text):
        self.notes.append(text)


def _project(tmp_path):
    root = tmp_path / "proj"
    site = root / ".venv" / "lib" / "python3.12" / "site-packages"
    (site / "pandas-2.2.1.dist-info").mkdir(parents=True)
    (site / "pandas-2.2.1.dist-info" / "METADATA").write_text("Name: pandas\nVersion: 2.2.1\n")
    (site / "pandas").mkdir()
    (site / "pandas" / "py.typed").write_text("")
    (root / "app.py").write_text(CODE)
    return root


def _edit(loop, root):
    observe_call(loop, {"name": "write_file", "arguments": {"path": "app.py", "content": CODE}}, SimpleNamespace(ok=True))


def _ok(output=""):
    return SimpleNamespace(ok=True, output=output)


def test_off_keeps_the_cutoff_note_and_creates_no_ledger(tmp_path):
    root = _project(tmp_path)
    loop = FakeLoop(root, tmp_path / "data", on=False)
    _edit(loop, root)
    assert len(loop.notes) == 1 and loop.notes[0].startswith("[Check the API before relying on it]")
    assert evidence_hook.STATE_ATTRIBUTE not in loop.__dict__
    assert not (tmp_path / "data").exists()


def test_on_the_edit_gets_versioned_uncertain_claims_with_sources(tmp_path):
    root = _project(tmp_path)
    loop = FakeLoop(root, tmp_path / "data")
    _edit(loop, root)
    assert len(loop.notes) == 1
    note = loop.notes[0]
    assert note.startswith(NOTE_TITLE)
    assert "pandas 2.2.1 (installed)" in note and "UNCERTAIN" in note
    assert "https://pypi.org/project/pandas/2.2.1/" in note and "py.typed" in note
    _edit(loop, root)                                          # the same claim is not repeated in a later note
    assert len(loop.notes) == 1


def test_a_targeted_run_confirms_and_the_fact_is_cached_for_the_next_turn(tmp_path):
    root = _project(tmp_path)
    loop = FakeLoop(root, tmp_path / "data")
    _edit(loop, root)
    observe_call(loop, {"name": "run_python", "arguments": {"code": "import pandas as pd; pd.read_magic([])"}},
                 _ok("done"))
    state = loop.__dict__[evidence_hook.STATE_ATTRIBUTE]
    assert [e.status for e in state.ledger.entries] == [CONFIRMED]
    assert evidence_hook.turn_end(loop) is False               # nothing open: no end note
    assert loop.decisions and loop.decisions[0][0] == "evidence"
    nxt = FakeLoop(root, tmp_path / "data")                    # next turn, same version and environment
    _edit(nxt, root)
    assert nxt.notes == []


def test_the_cache_is_dropped_when_the_environment_changes(tmp_path):
    root = _project(tmp_path)
    loop = FakeLoop(root, tmp_path / "data")
    _edit(loop, root)
    observe_call(loop, {"name": "run_python", "arguments": {"code": "pd.read_magic(1)"}}, _ok())
    (root / "uv.lock").write_text('[[package]]\nname = "pandas"\nversion = "2.2.1"\n')
    nxt = FakeLoop(root, tmp_path / "data")
    _edit(nxt, root)
    assert len(nxt.notes) == 1 and "UNCERTAIN" in nxt.notes[0]


def test_failing_check_contradicts_and_the_turn_end_note_says_so(tmp_path):
    root = _project(tmp_path)
    loop = FakeLoop(root, tmp_path / "data")
    _edit(loop, root)
    observe_call(loop, {"name": "run_shell", "arguments": {"command": "python app.py"}},
                 SimpleNamespace(ok=True, output="AttributeError: module 'pandas' has no attribute 'read_magic'\nExit code: 1"))
    state = loop.__dict__[evidence_hook.STATE_ATTRIBUTE]
    assert state.ledger.entries[0].status == CONTRADICTED
    assert evidence_hook.turn_end(loop) is True
    assert loop.notes[-1].startswith(END_TITLE) and "CONTRADICTED" in loop.notes[-1]
    assert evidence_hook.turn_end(loop) is False               # once per turn


def test_sources_from_lookup_api_docs_and_the_api_card(tmp_path):
    root = _project(tmp_path)
    loop = FakeLoop(root, tmp_path / "data")
    _edit(loop, root)
    observe_call(loop, {"name": "lookup_api", "arguments": {"name": "pandas.read_magic"}},
                 _ok("pandas.read_magic (function, version 2.2.1)\nSignature: read_magic(n)"))
    observe_call(loop, {"name": "fetch_webpage", "arguments": {"url": "https://pandas.pydata.org/docs/reference/"}}, _ok())
    entry = loop.__dict__[evidence_hook.STATE_ATTRIBUTE].ledger.entries[0]
    kinds = [(s.kind, s.version) for s in entry.sources]
    assert kinds == [("installed_signature", "2.2.1"), ("official_doc", "")]
    assert entry.status == UNCERTAIN                            # sources, no check yet
    cache = SimpleNamespace(results={("py", entry.symbol): ApiInfo(entry.symbol, "python", "missing")})
    loop.assist = SimpleNamespace(api_cache=cache)
    observe_call(loop, {"name": "read_file", "arguments": {"path": "README.md"}}, _ok())
    assert entry.status == CONTRADICTED


def test_lookup_api_missing_attribute_contradicts_but_a_missing_module_does_not(tmp_path):
    root = _project(tmp_path)
    loop = FakeLoop(root, tmp_path / "data")
    _edit(loop, root)
    entry = loop.__dict__[evidence_hook.STATE_ATTRIBUTE].ledger.entries[0]
    observe_call(loop, {"name": "lookup_api", "arguments": {"name": "pandas.read_magic"}},
                 SimpleNamespace(ok=False, output="No module named 'pandas'"))
    assert entry.status == UNCERTAIN
    observe_call(loop, {"name": "lookup_api", "arguments": {"name": "pandas.read_magic"}},
                 SimpleNamespace(ok=False, output="module 'pandas' has no attribute 'read_magic'"))
    assert entry.status == CONTRADICTED and entry.check.kind == "api_resolution"


def test_go_and_rust_calls_resolve_their_modules(tmp_path):
    root = tmp_path / "g"
    root.mkdir()
    (root / "go.mod").write_text("module x\n\nrequire github.com/spf13/cobra v1.8.0\n")
    text = 'package main\n\nimport (\n\t"fmt"\n\t"github.com/spf13/cobra"\n)\n\nfunc main() { cobra.Command{}; cobra.OnInitialize(f); fmt.Println() }\n'
    assert evidence_hook.added_dependency_calls(root, "main.go", text, text, "") == \
        {"github.com/spf13/cobra": {"github.com/spf13/cobra.Command", "github.com/spf13/cobra.OnInitialize"}}
    (root / "Cargo.toml").write_text('[dependencies]\nserde_json = "1"\n')
    rust = "use serde_json::from_str;\nfn f() { let v = serde_json::to_value(1); std::mem::drop(v); }\n"
    assert evidence_hook.added_dependency_calls(root, "src/main.rs", rust, rust, "") == \
        {"serde_json": {"serde_json::from_str", "serde_json::to_value"}}


def test_the_async_hook_keeps_the_ledgers_file_work_off_the_event_loop(tmp_path, monkeypatch):
    """(merge review 2026-10-29) observe_call_async moved the project walk to a worker thread; with the ledger on its
    claims (symbol_known's walk, the fingerprint, the versions) and its sources / checks must not run on the loop
    thread either; the notes stay on the loop thread, the same as the synchronous hook's."""
    import asyncio
    import threading

    from engine.coding.turn import project_knowledge as pk

    root = _project(tmp_path)
    loop = FakeLoop(root, tmp_path / "data")
    noted_in: list[int] = []
    loop.add_note = lambda text: (loop.notes.append(text), noted_in.append(threading.get_ident()))
    ran_in: list[tuple[str, int]] = []
    real = evidence_hook.observe

    def spy(the_loop, call, *args):
        ran_in.append((call["name"], threading.get_ident()))
        return real(the_loop, call, *args)

    monkeypatch.setattr(evidence_hook, "observe", spy)

    async def turn():
        await pk.observe_call_async(loop, {"name": "write_file", "arguments": {"path": "app.py", "content": CODE}},
                                    SimpleNamespace(ok=True))
        await pk.observe_call_async(loop, {"name": "run_python", "arguments": {"code": "import pandas as pd; "
                                                                                       "pd.read_magic([])"}},
                                    _ok("done"))
        return threading.get_ident()

    loop_thread = asyncio.run(turn())
    assert [name for name, _ in ran_in] == ["write_file", "run_python"]
    assert all(ident != loop_thread for _, ident in ran_in)
    assert len(loop.notes) == 1 and loop.notes[0].startswith(NOTE_TITLE) and noted_in == [loop_thread]
    assert [e.status for e in loop.__dict__[evidence_hook.STATE_ATTRIBUTE].ledger.entries] == [CONFIRMED]
    off = FakeLoop(root, tmp_path / "data_off", on=False)            # off: the cutoff note, as the sync hook
    asyncio.run(pk.observe_call_async(off, {"name": "write_file", "arguments": {"path": "app.py", "content": CODE}},
                                      SimpleNamespace(ok=True)))
    sync_off = FakeLoop(root, tmp_path / "data_off2", on=False)
    _edit(sync_off, root)
    assert off.notes == sync_off.notes and len(off.notes) == 1
    assert evidence_hook.STATE_ATTRIBUTE not in off.__dict__


def test_the_turns_own_value_wins_over_the_setting(tmp_path):
    """The coding bench's paired arms set the ledger per request (engine/core/settings/agent_coding.turn_setting)."""
    root = _project(tmp_path)
    loop = FakeLoop(root, tmp_path / "data", on=False)
    loop._config.agent_overrides = {"evidence_ledger": True}
    _edit(loop, root)
    assert loop.notes[0].startswith(NOTE_TITLE) and evidence_hook.STATE_ATTRIBUTE in loop.__dict__
    loop = FakeLoop(root, tmp_path / "data2", on=True)
    loop._config.agent_overrides = {"evidence_ledger": False}
    _edit(loop, root)
    assert loop.notes[0].startswith("[Check the API before relying on it]")
    assert evidence_hook.STATE_ATTRIBUTE not in loop.__dict__
