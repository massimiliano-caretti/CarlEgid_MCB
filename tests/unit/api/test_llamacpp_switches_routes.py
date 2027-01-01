"""
UNS-17: GET / PUT /api/llamacpp/switches and /api/system/restart-when-idle (owner only). A fake llama-server prints the
help text of the installed b12359 build; the settings and the local file are the test's temporary copies (never the
live ones); the guarded restart's helper is never spawned.
"""

from __future__ import annotations

import stat
import sys
from pathlib import Path
from types import SimpleNamespace

import yaml

HELP = Path(__file__).resolve().parents[2] / "fixtures" / "llamacpp_help" / "b12359.txt"
FAKE = """import sys
if "--version" in sys.argv:
    print("version: 1.0.0-dev (build 12359, commit b1b770d90)")
else:
    print(open(%r).read())
"""


def local_file(tmp_path) -> tuple[Path, str]:
    script, binary = tmp_path / "fake_llama.py", tmp_path / "llama-server"
    script.write_text(FAKE % str(HELP), encoding="utf-8")
    binary.write_text(f"#!/bin/sh\nexec {sys.executable} {script} \"$@\"\n", encoding="utf-8")
    binary.chmod(binary.stat().st_mode | stat.S_IEXEC)
    for name in ("big.gguf", "a.gguf", "mtp.gguf", "mmproj-big-f16.gguf"):
        (tmp_path / name).write_bytes(b"GGUF")
    text = (f"llamacpp:                 # the owner's own\n  binary: {binary}\n  local_models:\n    \"big:27b\":\n"
            f"      gguf: {tmp_path / 'big.gguf'}\n      adapters: {{a: {tmp_path / 'a.gguf'}}}\n"
            f"      draft: {{type: draft-mtp, path: {tmp_path / 'mtp.gguf'}}}\n      n_gpu_layers: auto   # planned\n")
    path = tmp_path / "settings.local.yaml"
    path.write_text(text, encoding="utf-8")
    return path, text


def test_the_switches_page_reads_saves_and_offers_the_guarded_restart(isolated_settings, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from engine.app import idle_restart
    from engine.core import settings as settings_module
    from engine.main import create_app

    monkeypatch.delenv("CARLEGID_LOCAL_CONFIG", raising=False)
    path, original = local_file(tmp_path)
    settings_module.get_settings.cache_clear()
    spawned = []
    monkeypatch.setattr(idle_restart, "_spawn", lambda data_dir: spawned.append(data_dir) or 0)

    def never(*args, **kwargs):                                # no helper may ever start from a test
        raise AssertionError("a restart helper was spawned")
    monkeypatch.setattr(idle_restart, "subprocess", SimpleNamespace(Popen=never, DEVNULL=-3, STDOUT=-2))
    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        state = client.get("/api/llamacpp/switches").json()
        assert state["version"] == "b12359" and state["added"] == [] and state["pending"] == []
        assert {s["key"]: s["supported"] for s in state["switches"]} == {key: True for key in (
            "mmap", "mlock", "cache_ram_mb", "ctx_checkpoints", "save_slot_on_restart", "vision", "mmproj_offload")}
        model = state["local_models"][0]
        assert model["name"] == "big:27b" and model["values"]["draft_type"] == "draft-mtp"
        assert model["projectors"] == [str(tmp_path / "mmproj-big-f16.gguf")] and model["adapters"] == ["a"]

        assert client.put("/api/llamacpp/switches", json={"switches": {"mmap": "sideways"}}).status_code == 400
        assert client.put("/api/llamacpp/switches", json={"models": {"nope": {"context": 1}}}).status_code == 404
        bad = client.put("/api/llamacpp/switches", json={"models": {"big:27b": {"default_adapter": "zz"}}})
        assert bad.status_code == 400 and path.read_text(encoding="utf-8") == original

        saved = client.put("/api/llamacpp/switches", json={
            "switches": {"mlock": True, "cache_ram_mb": 4096, "vision": True},
            "models": {"big:27b": {"n_gpu_layers": 40, "draft_type": "none", "mmproj": str(tmp_path / "mmproj-big-f16.gguf")}}})
        body = saved.json()
        assert saved.status_code == 200 and body["added"] == ["--load-mode", "mmap+mlock", "--cache-ram", "4096"]
        assert sorted(body["written"]) == ["cache_ram_mb", "local_models.big:27b.draft.type",
                                           "local_models.big:27b.mmproj", "local_models.big:27b.n_gpu_layers", "mlock"]
        assert body["pending"] == ["cache_ram_mb", "mlock"]                     # the running engine: until a restart
        assert sorted(body["local_models"][0]["pending"]) == ["draft_type", "mmproj", "n_gpu_layers"]
        backup = Path(body["backup"])
        assert backup.read_text(encoding="utf-8") == original and backup.parent.name == "settings_backups"
        text = path.read_text(encoding="utf-8")
        assert "# the owner's own" in text and "n_gpu_layers: 40   # planned" in text
        parsed = yaml.safe_load(text)["llamacpp"]
        assert parsed["mlock"] is True and parsed["local_models"]["big:27b"]["draft"]["type"] == "none"

        assert client.post("/api/system/restart-when-idle").json()["state"] == "waiting" and len(spawned) == 1
    with TestClient(create_app()) as remote:                                   # not the owner
        assert remote.get("/api/llamacpp/switches").status_code in (401, 403)
        assert remote.post("/api/system/restart-when-idle").status_code in (401, 403)
    settings_module.get_settings.cache_clear()
