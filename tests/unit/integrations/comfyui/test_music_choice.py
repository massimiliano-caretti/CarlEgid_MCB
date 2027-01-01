"""
The song generator chosen in Settings (I76, owner 2026-10-20: both generators kept, ACE-Step v1 the default, the
choice in a form): installed detection in ComfyUI's model folders (its own and extra_model_paths.yaml), validation,
the saved choice laid over the configuration, the owner-only route. No ComfyUI, no model, no network.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from engine.integrations.comfyui import music_choice
from engine.integrations.comfyui.music import ACE_STEP_15, ACE_STEP_V1, music_family

CONFIG = {"checkpoint": "ace_step_v1_3.5b.safetensors", "steps": 50, "cfg": 5.0,
          "ace_step_15": {"text_encoder": "qwen_0.6b_ace15.safetensors", "lm": "", "vae": "ace_1.5_vae.safetensors"}}
V15_FILES = (("diffusion_models", "acestep_v1.5_turbo.safetensors"), ("text_encoders", "qwen_0.6b_ace15.safetensors"),
             ("vae", "ace_1.5_vae.safetensors"))


def _touch(folder: Path, name: str) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_bytes(b"")


def _comfy(root: Path, config: dict | None = None) -> SimpleNamespace:
    return SimpleNamespace(root_dir=root, music_model=copy.deepcopy(CONFIG if config is None else config))


def _install_v15(root: Path) -> None:
    for folder, name in V15_FILES:
        _touch(root / "models" / folder, name)


def test_detection_in_comfyui_folders_and_extra_model_paths(tmp_path):
    root, store = tmp_path / "ComfyUI", tmp_path / "models_elsewhere"
    comfy = _comfy(root)
    assert music_choice.missing_files(comfy.music_model, root, ACE_STEP_V1) == ["checkpoints/ace_step_v1_3.5b.safetensors"]
    assert len(music_choice.missing_files(comfy.music_model, root, ACE_STEP_15)) == 3
    # v1 in another folder named by ComfyUI's extra_model_paths.yaml (relative sub-folder, several lines, old alias)
    _touch(store / "all_in_one", "ace_step_v1_3.5b.safetensors")
    _touch(store / "enc", "qwen_0.6b_ace15.safetensors")
    root.mkdir(parents=True, exist_ok=True)
    (root / "extra_model_paths.yaml").write_text(
        f"ace_step:\n    base_path: {store}\n    checkpoints: |\n        nowhere\n        all_in_one\n"
        "    clip: enc\nbroken: just a string\n", encoding="utf-8")
    assert music_choice.missing_files(comfy.music_model, root, ACE_STEP_V1) == []
    assert music_choice.missing_files(comfy.music_model, root, ACE_STEP_15) == [
        "diffusion_models/acestep_v1.5_turbo.safetensors", "vae/ace_1.5_vae.safetensors"]
    _install_v15(root)
    assert music_choice.missing_files(comfy.music_model, root, ACE_STEP_15) == []
    # the optional 5 Hz LM, when configured, is one more file the 1.5 generator needs
    comfy.music_model["ace_step_15"]["lm"] = "qwen_1.7b_ace15.safetensors"
    assert music_choice.missing_files(comfy.music_model, root, ACE_STEP_15) == ["text_encoders/qwen_1.7b_ace15.safetensors"]


def test_a_broken_extra_paths_file_is_ignored(tmp_path):
    root = tmp_path / "ComfyUI"
    root.mkdir()
    (root / "extra_model_paths.yaml").write_text("a: [unclosed\n", encoding="utf-8")
    assert music_choice.model_folders(root, "vae") == [root / "models" / "vae"]


def test_view_marks_installed_generators_and_keeps_v1_the_default(tmp_path):
    comfy = _comfy(tmp_path)
    _install_v15(tmp_path)
    view = music_choice.view(comfy)
    assert view["configured"] is True and view["current"] == ACE_STEP_V1
    by_id = {g["id"]: g for g in view["generators"]}
    assert list(by_id) == [ACE_STEP_V1, ACE_STEP_15]
    assert by_id[ACE_STEP_V1]["installed"] is False and by_id[ACE_STEP_V1]["default"] is True
    assert by_id[ACE_STEP_V1]["missing"] == ["checkpoints/ace_step_v1_3.5b.safetensors"]
    assert "OPTIONAL_COMPONENTS" in by_id[ACE_STEP_V1]["install_docs"]
    assert by_id[ACE_STEP_15]["installed"] is True and by_id[ACE_STEP_15]["missing"] == []
    assert by_id[ACE_STEP_15]["checkpoint"] == "acestep_v1.5_turbo.safetensors"
    assert music_choice.view(_comfy(tmp_path, {}))["configured"] is False


def test_validation_refuses_unknown_missing_and_unconfigured(tmp_path):
    comfy = _comfy(tmp_path)
    for bad in ("yue", "", None):
        with pytest.raises(music_choice.MusicChoiceError):
            music_choice.validate(comfy, bad)
    with pytest.raises(music_choice.MusicChoiceError, match="not installed"):
        music_choice.validate(comfy, ACE_STEP_15)
    _install_v15(tmp_path)
    assert music_choice.validate(comfy, " ACE_STEP_15 ") == ACE_STEP_15
    with pytest.raises(music_choice.MusicChoiceError):
        music_choice.validate(_comfy(tmp_path, {}), ACE_STEP_15)


def test_save_applies_at_once_and_load_saved_restores_it(tmp_path):
    data, comfy = tmp_path / "data", _comfy(tmp_path)
    _install_v15(tmp_path)
    _touch(tmp_path / "models" / "checkpoints", "ace_step_v1_3.5b.safetensors")
    assert music_choice.save(data, comfy, ACE_STEP_15) == ACE_STEP_15
    assert comfy.music_model["checkpoint"] == "acestep_v1.5_turbo.safetensors" and music_family(comfy.music_model) == ACE_STEP_15
    assert comfy.music_model["steps"] == 50 and comfy.music_model["ace_step_15"]["vae"] == "ace_1.5_vae.safetensors"
    assert json.loads(music_choice.settings_file(data).read_text(encoding="utf-8")) == {"generator": ACE_STEP_15}
    assert [p.name for p in data.iterdir()] == [music_choice.FILE_NAME]         # no temporary file left

    # at the next start the configuration says v1, the saved choice wins
    fresh = SimpleNamespace(paths=SimpleNamespace(data_dir=data), comfyui=_comfy(tmp_path))
    assert music_choice.load_saved(fresh) is True and music_family(fresh.comfyui.music_model) == ACE_STEP_15
    # and back to v1: the default file name again
    music_choice.save(data, comfy, ACE_STEP_V1)
    assert comfy.music_model["checkpoint"] == "ace_step_v1_3.5b.safetensors" and music_family(comfy.music_model) == ACE_STEP_V1


def test_without_a_saved_choice_or_with_a_bad_one_the_configuration_wins(tmp_path):
    data = tmp_path / "data"
    settings = SimpleNamespace(paths=SimpleNamespace(data_dir=data), comfyui=_comfy(tmp_path))
    assert music_choice.load_saved(settings) is False
    assert settings.comfyui.music_model == CONFIG
    data.mkdir()
    for text in ("not json", json.dumps({"generator": "yue"}), json.dumps({"generator": ACE_STEP_15}), "[1]"):
        music_choice.settings_file(data).write_text(text, encoding="utf-8")      # ACE_STEP_15: files not installed
        assert music_choice.load_saved(settings) is False, text
        assert settings.comfyui.music_model == CONFIG


def test_route_is_owner_only_validates_and_persists(isolated_settings, tmp_path):
    from engine.main import create_app

    root = tmp_path / "ComfyUI"
    isolated_settings.comfyui.root_dir = root
    isolated_settings.comfyui.music_model = copy.deepcopy(CONFIG)
    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as local:
        local.post("/api/auth/register", json={"username": "owner", "password": "secret1234-test-passphrase"})
        token = local.post("/api/auth/register", json={"username": "mario", "password": "secret1234-test-passphrase"}).json()["token"]
        network, mario = TestClient(app, client=("192.168.1.50", 50000)), {"Authorization": f"Bearer {token}"}
        comfy = app.state.services.settings.comfyui
        saved_file = music_choice.settings_file(app.state.services.settings.paths.data_dir)

        view = local.get("/api/music-model").json()
        assert view["current"] == ACE_STEP_V1 and [g["installed"] for g in view["generators"]] == [False, False]
        assert network.get("/api/music-model", headers=mario).status_code == 403
        assert network.put("/api/music-model", headers=mario, json={"generator": ACE_STEP_15}).status_code == 403

        refused = local.put("/api/music-model", json={"generator": ACE_STEP_15})
        assert refused.status_code == 400 and "not installed" in refused.json()["detail"]
        assert local.put("/api/music-model", json={"generator": "yue"}).status_code == 400
        assert comfy.music_model["checkpoint"] == "ace_step_v1_3.5b.safetensors" and not saved_file.exists()

        _install_v15(root)
        saved = local.put("/api/music-model", json={"generator": ACE_STEP_15})
        assert saved.status_code == 200 and saved.json()["current"] == ACE_STEP_15
        assert comfy.music_model["checkpoint"] == "acestep_v1.5_turbo.safetensors" and saved_file.exists()
