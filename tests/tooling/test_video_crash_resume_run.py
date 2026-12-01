"""scripts/bench/video_crash_resume_run.py (T20): the staging configuration, the refusals and the verdict, no GPU."""

import json
from types import SimpleNamespace

from scripts.bench import video_crash_resume_run as run

LIVE_PORTS = set(range(8770, 8783)) | {8786, 8789}


def _args(**changes):
    values = dict(comfy_root="~/ComfyUI", comfy_python="~/miniforge3/envs/comfyui/bin/python", segment_timeout_s=900,
                  width=512, height=288, extend_frames=49, steps=0, music_checkpoint="acestep_v1.5_turbo.safetensors")
    values.update(changes)
    return SimpleNamespace(**values)


def test_the_staging_settings_use_only_the_staging_ports_and_folder(tmp_path):
    settings = run.staging_settings(tmp_path, _args())
    server, comfy = settings["server"], settings["comfyui"]
    assert (server["engine_port"], server["interface_port"], server["artifacts_port"]) == (8783, 8784, 0)
    assert comfy["base_url"] == "http://127.0.0.1:8785" and comfy["autostart"] is True
    assert settings["paths"]["data_dir"] == str(tmp_path / "data")
    assert not {server["engine_port"], server["interface_port"]} & LIVE_PORTS
    # every folder ComfyUI writes is in the staging folder: the shared install stays read only
    folders = [comfy["extra_args"][i + 1] for i, arg in enumerate(comfy["extra_args"]) if arg.endswith("-directory")]
    assert len(folders) == 4 and all(folder.startswith(str(tmp_path)) for folder in folders)
    assert "sqlite:///:memory:" in comfy["extra_args"]
    assert (comfy["video_model"]["width"], comfy["video_model"]["height"], comfy["video_model"]["length"]) == (512, 288, 49)
    assert settings["llamacpp"]["models"] == [] and settings["integrations"]["avatar_photo"]["enabled"] is False


def test_a_stage_inside_data_or_a_real_run_without_the_gpu_lock_is_refused(tmp_path):
    inside = run.PROJECT_DIR / "data" / "staging_t20"
    out = tmp_path / "refused.json"
    assert run.main(["--stage", str(inside), "--staging-lock", str(tmp_path / "s.lock"), "--out", str(out)]) == 2
    assert "inside data/" in json.loads(out.read_text())["not_started"]
    assert not inside.exists()
    assert run.main(["--stage", str(tmp_path / "stage"), "--staging-lock", str(tmp_path / "s.lock"),
                     "--out", str(out)]) == 2
    assert "--gpu-lock" in json.loads(out.read_text())["not_started"]


def _report(**resume):
    steps = {"resume": {"files_as_expected": True, "step_1_generated_again": False, "step_1_unchanged": True,
                        **resume},
             "probes": {"clip_ext1.mp4": {"duration": 5.04, "duration_ok": True, "audio_codec": None},
                        "clip_ext2.mp4": {"duration": 7.04, "duration_ok": True, "audio_codec": None},
                        "clip_ext2_audio.mp4": {"duration": 7.05, "duration_ok": True, "audio_codec": "aac"}}}
    return {"steps": steps}


def test_the_verdict_needs_a_resume_after_step_one_and_the_soundtrack():
    assert run.verdict(_report()) is True
    assert run.verdict(_report(step_1_generated_again=True)) is False
    assert run.verdict(_report(step_1_unchanged=False)) is False
    assert run.verdict(_report(files_as_expected=False)) is False                 # an _ext3: step 1 made again
    silent = _report()
    silent["steps"]["probes"]["clip_ext2_audio.mp4"]["audio_codec"] = None
    assert run.verdict(silent) is False
    assert run.verdict({}) is False


def test_staging_is_stopped_before_the_locks_are_released(tmp_path, monkeypatch):
    """A failed start still stops staging, and does it while the staging lock is held (never after its release)."""
    import fcntl

    lock = tmp_path / "s.lock"
    seen: dict = {}

    class FakeStaging:
        def __init__(self, stage, settings):
            (stage / "data").mkdir(parents=True)

        def start(self):
            raise RuntimeError("the staging engine exited")

        def stop(self):
            with lock.open("a") as probe:
                try:
                    fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    seen["held"] = False
                except BlockingIOError:
                    seen["held"] = True
            return {"ports_free": True}

    monkeypatch.setattr(run, "Staging", FakeStaging)
    monkeypatch.setattr(run, "chats_active", lambda: [])
    monkeypatch.setattr(run, "port_open", lambda port: False)
    monkeypatch.setattr(run, "installed_models", lambda: {name: "x" for name in run.MODEL_FILES})
    monkeypatch.setattr(run, "staging_settings", lambda stage, args: {})
    out = tmp_path / "report.json"
    code = run.main(["--stage", str(tmp_path / "stage"), "--staging-lock", str(lock), "--dry-run", "--out", str(out)])
    report = json.loads(out.read_text())
    assert code == 1 and "staging engine exited" in report["failed"]
    assert seen == {"held": True} and report["stop"] == {"ports_free": True}
    assert not (tmp_path / "stage" / "data").exists()
