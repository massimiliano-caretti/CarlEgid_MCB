"""
OWN-2: GET / POST /api/llamacpp/update (engine/api/routes/system/llamacpp.py). The offer names the latest release's build
for this computer's accelerator; the install happens only for the size confirmed (409 otherwise); the new build is
found by the detection afterwards. A fake release with a local archive: no network.
"""

from __future__ import annotations

import hashlib
import io
import tarfile
from types import SimpleNamespace

from engine.llm.backends.llamacpp import updates
from tests.unit.api.test_web_contracts_owner_devices import _client, _ok


def _archive(tmp_path):
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as tarred:
        info = tarfile.TarInfo("build/bin/llama-server")
        info.size = 3
        tarred.addfile(info, io.BytesIO(b"x\n\n"))
    path = tmp_path / "llama-b7200-bin-ubuntu-vulkan-x64.tar.gz"
    path.write_bytes(out.getvalue())
    return {"name": path.name, "size": path.stat().st_size, "url": path.as_uri(),
            "digest": "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()}


def test_the_offer_and_the_confirmed_install(isolated_settings, tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "share"))
    monkeypatch.setattr(updates.sys, "platform", "linux")
    asset = _archive(tmp_path)
    monkeypatch.setattr(updates, "latest_release", lambda: {"tag": "b7200", "number": 7200, "url": "", "assets": [asset]})
    refreshed = []

    def hardware(refresh=False):
        refreshed.append(refresh)
        return SimpleNamespace(choice=SimpleNamespace(wanted="vulkan", build=None), system="Linux")
    with _client() as client:
        client.app.state.services.llamacpp = SimpleNamespace(hardware=hardware)
        offer = _ok(client.get("/api/llamacpp/update"))
        assert offer["tag"] == "b7200" and offer["backend"] == "vulkan" and offer["newer"] is True
        assert offer["bytes"] == asset["size"] and offer["licence"] == "MIT"
        assert client.post("/api/llamacpp/update", json={"bytes": offer["bytes"] + 1}).status_code == 409
        done = _ok(client.post("/api/llamacpp/update", json={"bytes": offer["bytes"]}))
        assert done["installed"] == "b7200"
        assert (tmp_path / "share" / "carlegid" / "llama.cpp" / "b7200" / "build" / "bin" / "llama-server").is_file()
        assert refreshed[-1] is True
