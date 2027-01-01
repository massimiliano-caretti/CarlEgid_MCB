"""
scripts/dev/staging.py: the staging copy reads the live data folder only, never carries its PID files, never points
back to it, runs on its own ports with the outward services off, and stops only its own processes. Nothing here
starts an engine.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "dev"))

import staging  # noqa: E402

PORTS = {"engine": 8783, "interface": 8784, "artifacts": 8785}


def _digest(folder: Path) -> dict[str, str]:
    return {str(p.relative_to(folder)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(folder.rglob("*")) if p.is_file()}


def _live_data(tmp_path: Path) -> Path:
    live = tmp_path / "live" / "data"
    (live / "run").mkdir(parents=True)
    (live / "run" / "engine.pid").write_text(str(os.getpid()))
    (live / "logs").mkdir()
    (live / "logs" / "engine.log").write_text("log")
    (live / "sandbox").mkdir()
    (live / "sandbox" / "seccomp.sh").write_text(f"exec {live}/sandbox/run\n")
    (live / "notes.json").write_text(json.dumps({"path": f"{live}/TEMPORARY_CHAT/x"}))
    with closing(sqlite3.connect(live / "chat_history.sqlite3")) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, content TEXT, blob BLOB)")
        db.execute("INSERT INTO messages (content, blob) VALUES (?, ?)", (f"saved in {live}/outputs/a.txt", b"\x00x"))
        db.commit()
    return live


def _args(tmp_path: Path, live: Path, **extra) -> argparse.Namespace:
    local = tmp_path / "settings.local.yaml"
    local.write_text(yaml.safe_dump({"server": {"engine_port": 8780, "interface_port": 8781, "artifacts_port": 8782},
                                     "integrations": {"mcp_serve": {"http_port": 8789}}}))
    values = {"name": "t", "root": str(tmp_path / "stages"), "source_data": str(live), "local_config": str(local),
              "engine_port": 8783, "interface_port": 8784, "artifacts_port": 8785, "keep_feature": [], "set": []}
    return argparse.Namespace(**{**values, **extra})


def test_a_closed_database_is_copied_without_creating_side_files_in_the_live_folder(tmp_path):
    live = _live_data(tmp_path)
    before = _digest(live)
    staging.create(_args(tmp_path, live))
    assert _digest(live) == before                   # not even an empty -wal / -shm: SQLite never opened the original


def test_the_copy_reads_the_live_folder_only_and_never_points_back(tmp_path):
    live = _live_data(tmp_path)
    writer = sqlite3.connect(live / "chat_history.sqlite3")      # the live engine, writing: the new row is in the WAL
    try:
        writer.execute("PRAGMA wal_autocheckpoint=0")
        writer.execute("INSERT INTO messages (content) VALUES ('only in the wal')")
        writer.commit()
        assert (live / "chat_history.sqlite3-wal").stat().st_size > 0
        before = _digest(live)
        marker = staging.create(_args(tmp_path, live))
        assert _digest(live) == before                               # the live folder is unchanged, byte for byte
    finally:
        writer.close()
    copy = Path(marker["data_dir"])
    assert not (copy / "run").exists() and not (copy / "logs").exists()      # no PID file: a stop finds nothing live
    assert not list(copy.glob("*-wal")) and not list(copy.glob("*-shm"))
    assert str(live) not in (copy / "notes.json").read_text() and str(copy) in (copy / "notes.json").read_text()
    assert str(live) not in (copy / "sandbox" / "seccomp.sh").read_text()
    with closing(sqlite3.connect(copy / "chat_history.sqlite3")) as db:
        rows = db.execute("SELECT content, blob FROM messages ORDER BY id").fetchall()
    assert rows == [(f"saved in {copy}/outputs/a.txt", b"\x00x"), ("only in the wal", None)]
    assert not (copy / "chat_history.sqlite3-wal").exists()      # folded in: the copy stands alone
    assert str(live).encode() not in (copy / "chat_history.sqlite3").read_bytes()    # not even in a free page
    assert marker["copy"]["rewritten_values"] == {"chat_history.sqlite3": 1}


def test_the_configuration_has_its_own_ports_data_and_the_outward_services_off(tmp_path):
    live = _live_data(tmp_path)
    marker = staging.create(_args(tmp_path, live, set=["ollama.default_model=qwen3.5:4b"], keep_feature=["browser"]))
    config = yaml.safe_load(Path(marker["config"]).read_text())
    assert config["server"]["engine_port"] == 8783 and config["server"]["interface_port"] == 8784
    assert config["server"]["artifacts_port"] == 8785 and config["server"]["lan_access"] is False
    assert config["paths"]["data_dir"] == marker["data_dir"]
    assert config["ollama"]["default_model"] == "qwen3.5:4b"
    assert config["residency"]["warm_up_default_model"] is False and config["comfyui"]["autostart"] is False
    assert config["integrations"]["telegram"]["enabled"] is False and config["integrations"]["mcp_serve"]["http"] is False
    assert {"channels", "automations", "desktop"} <= set(config["features"]["disabled"])
    assert "browser" not in config["features"]["disabled"]
    # the sibling overlay is empty: the engine, the interface and the CLI all read the one merged file
    assert yaml.safe_load(Path(marker["config"]).with_name("settings.local.yaml").read_text()) is None
    env = staging.environment(Path(marker["config"]).parents[1], marker)
    assert env["CARLEGID_ENGINE_URL"] == "http://127.0.0.1:8783" and env["CARLEGID_STAGING"] == "1"
    assert Path(env["CARLEGID_CLI_CONFIG"]).parent == Path(marker["config"]).parents[1]   # never ~/.config/carlegid


@pytest.mark.parametrize("ports, word", [({**PORTS, "engine": 8775}, "8770-8779"),
                                         ({**PORTS, "engine": 8780}, "live instance"),
                                         ({**PORTS, "interface": 8789}, "live instance"),
                                         ({**PORTS, "interface": 8783}, "differ")])
def test_forbidden_and_live_ports_are_refused(ports, word):
    with pytest.raises(staging.StagingError, match=word):
        staging.check_ports(ports, {8780, 8781, 8782, 8786, 8789})


def test_create_refuses_an_existing_copy_and_a_folder_inside_the_live_data(tmp_path):
    live = _live_data(tmp_path)
    staging.create(_args(tmp_path, live))
    with pytest.raises(staging.StagingError, match="already holds"):
        staging.create(_args(tmp_path, live))
    with pytest.raises(staging.StagingError, match="overlaps"):
        staging.create(_args(tmp_path, live, root=str(live), name="inside"))
    with pytest.raises(staging.StagingError, match="does not exist"):
        staging.create(_args(tmp_path, live, name="other", source_data=str(tmp_path / "missing")))


def test_stop_only_knows_processes_started_with_this_staging_configuration(tmp_path):
    marker = {"data_dir": str(tmp_path / "data"), "config": str(tmp_path / "config" / "settings.yaml")}
    (tmp_path / "data" / "run").mkdir(parents=True)
    (tmp_path / "data" / "run" / "engine.pid").write_text(str(os.getpid()))     # a live process, not an engine
    assert staging.process_of(marker, "engine") is None
    (tmp_path / "data" / "run" / "engine.pid").write_text("not a pid")
    assert staging.process_of(marker, "engine") is None


def test_the_command_line_reports_a_refusal_in_words(tmp_path, capsys):
    code = staging.main(["status", "--root", str(tmp_path), "--name", "none"])
    assert code == 2 and "not a staging copy" in capsys.readouterr().err


def test_a_copy_inside_a_hidden_folder_is_flagged(tmp_path):
    # Inside a .folder every file is a sensitive path: reading a chat's own attachment would ask (T54 S4)
    live = _live_data(tmp_path)
    marker = staging.create(_args(tmp_path, live, root=str(tmp_path / ".cache" / "stages")))
    assert "hidden folder .cache" in marker["warning"]
    assert "warning" not in staging.create(_args(tmp_path, live, root=str(tmp_path / "visible")))
    assert staging.hidden_part(staging.DEFAULT_ROOT) is None
    assert staging.hidden_part(tmp_path / "a" / ".." / "b") is None


def test_the_copy_never_notifies_the_owners_devices(tmp_path):
    # Web Push is wired whatever the features say: the copied subscriptions are removed from the COPY only
    live = _live_data(tmp_path)
    with closing(sqlite3.connect(live / "chat_history.sqlite3")) as db:
        db.execute("CREATE TABLE push_subscriptions (endpoint TEXT PRIMARY KEY, user_id TEXT)")
        db.execute("INSERT INTO push_subscriptions VALUES ('https://push.example/phone', NULL)")
        db.commit()
    before = _digest(live)
    marker = staging.create(_args(tmp_path, live))
    assert _digest(live) == before
    assert marker["copy"]["push_subscriptions_removed"] == 1
    with closing(sqlite3.connect(Path(marker["data_dir"]) / "chat_history.sqlite3")) as db:
        assert db.execute("SELECT COUNT(*) FROM push_subscriptions").fetchone()[0] == 0
    config = yaml.safe_load(Path(marker["config"]).read_text())
    assert config["agent"]["notify_command"] == ""


def test_a_failed_start_stops_what_it_started(tmp_path, monkeypatch):
    # The engine exits at once: nothing of the copy is left running on the shared machine
    live = _live_data(tmp_path)
    args = _args(tmp_path, live, no_interface=True, engine_port=18783, interface_port=18784, artifacts_port=18785)
    staging.create(args)
    launched = []
    # Nothing is really started: Popen is a stand-in, and the engine is seen as gone at once
    monkeypatch.setattr(staging.subprocess, "Popen",
                        lambda command, **_: launched.append(command) or argparse.Namespace(pid=999999999))
    monkeypatch.setattr(staging, "process_of", lambda marker, name: None)
    monkeypatch.setattr(staging, "port_in_use", lambda port: False)
    monkeypatch.setattr(staging, "http", lambda *_a, **_k: None)
    stopped = []
    monkeypatch.setattr(staging, "stop", lambda a: stopped.append(a.name) or {"stopped": {"engine": "not running"}})
    with pytest.raises(staging.StagingError, match="exited.*stopped"):
        staging.start(args)
    assert stopped == ["t"] and len(launched) == 1


def test_start_on_an_existing_copy_writes_its_set_items_into_the_configuration(tmp_path):
    """Live 2026-12-12: a resumed trial run reused copies made with older settings; --set was ignored by `start`."""
    import json as _json

    import yaml as _yaml

    stage = tmp_path / "copy"
    (stage / "config").mkdir(parents=True)
    config = stage / "config" / "settings.yaml"
    config.write_text("# CarlEgid STAGING configuration\n# merged\nresidency:\n  external_wait_s: 300\n",
                      encoding="utf-8")
    marker = {"config": str(config), "set": ["agent.x=true"]}
    (stage / staging.MARKER).write_text(_json.dumps(marker), encoding="utf-8")
    assert staging.reapply_sets(stage, marker, ["residency.external_wait_s=0"]) == ["residency.external_wait_s=0"]
    text = config.read_text(encoding="utf-8")
    assert text.startswith("# CarlEgid STAGING configuration\n# merged\n")
    assert _yaml.safe_load(text)["residency"]["external_wait_s"] == 0
    assert _json.loads((stage / staging.MARKER).read_text())["set"] == ["agent.x=true", "residency.external_wait_s=0"]
    assert staging.reapply_sets(stage, marker, []) == []
