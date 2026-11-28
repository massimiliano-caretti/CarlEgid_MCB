"""
OWN-3 (owner 2026-11-28, "Cestino + conferma"): a model the Model Hub downloaded goes to the Trash from the Hub page
(engine/domains/science/mlresearch/model_hub/local_trash.py, GET / POST /api/model-hub/local/{name}/trash); a model
someone put in the models folder by hand, a link or anything outside is never offered nor accepted; the size the
confirmation showed must still be true; the Trash entry restores it.
"""

from __future__ import annotations

import json

from engine.domains.science.mlresearch.model_hub import local_trash
from engine.domains.science.mlresearch.model_hub.local_models import listing
from engine.storage.trash import Trash
from tests.unit.api.test_web_contracts_owner_devices import _client, _ok


def _models(tmp_path, settings):
    root = tmp_path / "models"
    downloaded = root / "tiny-model"
    downloaded.mkdir(parents=True)
    (downloaded / "model.safetensors").write_bytes(b"x" * 1000)
    (downloaded / ".carlegid_source.json").write_text(json.dumps({"repo": "org/tiny-model", "revision": "abc"}))
    mine = root / "my-own-model"
    mine.mkdir()
    (mine / "model.gguf").write_bytes(b"y" * 10)
    (root / "linked").symlink_to(downloaded)
    settings.paths.models_dir = str(root)
    return root


def test_only_a_downloaded_model_goes_to_the_trash_and_comes_back(isolated_settings, tmp_path):
    with _client() as client:
        services = client.app.state.services
        root = _models(tmp_path, services.settings)
        flags = {entry["name"]: entry.get("trashable") for entry in listing(services.settings)["entries"]}
        assert flags["tiny-model"] is True and flags["my-own-model"] is False

        preview = _ok(client.get("/api/model-hub/local/tiny-model/trash"))
        assert preview["file_count"] == 2 and preview["bytes"] == 1000 + len(
            (root / "tiny-model" / ".carlegid_source.json").read_bytes())
        for name in ("my-own-model", "linked", "..", "ghost"):
            assert client.get(f"/api/model-hub/local/{name}/trash").status_code == 404, name
            assert client.post(f"/api/model-hub/local/{name}/trash", json={"bytes": 0}).status_code == 404, name

        assert client.post("/api/model-hub/local/tiny-model/trash", json={"bytes": 1}).status_code == 409   # changed
        assert (root / "tiny-model").is_dir()
        done = _ok(client.post("/api/model-hub/local/tiny-model/trash", json={"bytes": preview["bytes"]}))
        assert not (root / "tiny-model").exists() and (root / "my-own-model").is_dir()
        Trash.for_services(services).restore(done["entry_id"])
        assert (root / "tiny-model" / "model.safetensors").read_bytes() == b"x" * 1000


def test_a_name_with_a_path_is_never_a_model(tmp_path):
    class Settings:
        class paths:
            models_dir = str(tmp_path)
    for name in ("a/b", "..\\x", ".hidden", ""):
        try:
            local_trash.preview(Settings, name)
        except local_trash.NotTrashable:
            continue
        raise AssertionError(name)
