"""
UNS-28: finetune_read plan / finetune_run start, resume and export with args.kind (embedding, voice) through the chat's
own tools, with the fakes of test_ml_train_lora.py (an 8 GB GPU, the shells' start recorded, the lease kept by a
fake): every check of a LoRA start holds, the run goes to train_kinds.py --supervise in the same runs folder, a voice
is trained only with a declaration of consent and goes to the voices store only by an asked export, an embedding model
is never adopted by an export, vision is planned on the LoRA path (FEAT-10). Nothing trains, nothing touches a GPU.
"""

from __future__ import annotations

import json
import wave

import pytest

from engine.domains.science.mlresearch.training import run_config, run_record
from engine.domains.science.mlresearch.training import run_files as files
from engine.domains.science.mlresearch.training.kinds import adoption, voice_plan
from tests.unit.domains.science.mlresearch.test_ml_train_lora import folders, lora, run, shells  # noqa: F401
from tests.unit.domains.science.mlresearch.test_mlresearch_agent import _context


@pytest.fixture
def kinds_env(lora, monkeypatch):  # noqa: F811
    """Every package of every kind installed in the fake training Python, the Piper extension built."""
    monkeypatch.setattr(lora, "package_versions", lambda python, names=(): {name: "1.0" for name in names})
    monkeypatch.setattr(voice_plan, "monotonic_built", lambda site: True)
    return lora


@pytest.fixture
def encoder_data(tmp_path):
    model = tmp_path / "minilm"
    model.mkdir()
    (model / "config.json").write_text(json.dumps({"model_type": "bert", "hidden_size": 384, "num_hidden_layers": 6,
                                                   "torch_dtype": "float32"}))
    (model / "modules.json").write_text("[]")
    with (model / "model.safetensors").open("wb") as handle:
        handle.truncate(90_000_000)
    data = tmp_path / "pairs"
    data.mkdir()
    (data / "train.jsonl").write_text("".join(json.dumps({"query": f"q{i}", "positive": f"p{i}"}) + "\n"
                                              for i in range(300)))
    (data / "validation.jsonl").write_text(json.dumps({"query": "v", "positive": "w"}) + "\n")
    return model, data


@pytest.fixture
def voice_data_dir(tmp_path):
    base = tmp_path / "ckpt" / "epoch=2164.ckpt"
    base.parent.mkdir()
    base.write_bytes(b"lightning")
    data = tmp_path / "recordings"
    (data / "wavs").mkdir(parents=True)
    lines = []
    for index in range(30):
        with wave.open(str(data / "wavs" / f"c{index}.wav"), "wb") as audio:
            audio.setnchannels(1)
            audio.setsampwidth(2)
            audio.setframerate(22050)
            audio.writeframes(b"\0\0" * 22050 * 3)
        lines.append(f"c{index}|frase numero {index}")
    (data / "metadata.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return base, data


def _start(base, data, **extra) -> dict:
    return {"operation": "start", "args": {"base_model": str(base), "data": str(data), **extra}}


def test_an_embedding_plan_and_start_go_to_their_own_supervisor(services, kinds_env, encoder_data, shells, tmp_path):
    started, kept = shells
    context, _ = _context(services, project_root=tmp_path)
    model, data = encoder_data
    planned = run({"operation": "plan", "args": {"kind": "embedding", "base_model": str(model), "data": str(data)}},
                  context)
    assert planned.ok, planned.output
    plan = planned.structured["plan"]
    assert planned.structured["kind"] == "embedding" and plan["ok"] and plan["method"] == "full"
    assert planned.structured["dataset"]["held_out_source"] == "validation.jsonl"
    result = run(_start(model, data, kind="embedding", name="retrieval", seed=3), context)
    assert result.ok, result.output
    run_dir = run_record.runs_root(services.settings) / result.structured["handle"]
    assert "train_kinds.py" in started[0]["command"] and started[0]["command"].endswith(f"--supervise {run_dir}")
    assert started[0]["plan"].gpu and not started[0]["plan"].network and kept == [(run_dir, True)]
    job = files.read_json(run_dir / files.PLAN)
    assert job["kind"] == "embedding" and job["seed"] == 3 and job["limits"]["max_wall_s"] == 3 * 3600
    assert run_config.load_file(run_dir / run_config.RECORD)["kind"] == "embedding"
    assert "never put to use by itself" in result.output
    status = run({"operation": "status", "args": {"handle": run_dir.name}}, context).structured
    assert status["kind"] == "embedding" and status["status"] == files.WAITING


def test_lora_settings_are_refused_by_name_for_another_kind(services, kinds_env, encoder_data, shells, tmp_path):
    context, _ = _context(services, project_root=tmp_path)
    result = run(_start(*encoder_data, kind="embedding", use_dora=True), context)
    assert not result.ok and "use_dora: LoRA settings, not used by a embedding run" in result.output
    assert shells[0] == []


def test_vision_is_planned_on_the_lora_path(services, kinds_env, encoder_data, shells, tmp_path):
    context, _ = _context(services, project_root=tmp_path)
    result = run({"operation": "plan", "args": {"kind": "vision", "base_model": str(encoder_data[0]),
                                                "data": str(encoder_data[1])}}, context)
    assert "on hold" not in result.output and "kind: one of" not in result.output       # FEAT-10
    assert shells[0] == []


def test_a_missing_library_is_named_and_nothing_is_installed(services, lora, encoder_data, shells, tmp_path,  # noqa: F811
                                                            monkeypatch):
    monkeypatch.setattr(lora, "package_versions", lambda python, names=(): {"torch": "2", "transformers": "4"})
    context, _ = _context(services, project_root=tmp_path)
    result = run(_start(*encoder_data, kind="embedding"), context)
    assert not result.ok and "missing in /env/bin/python: sentence-transformers" in result.output
    assert "/env/bin/python -m pip install sentence-transformers" in result.output and shells[0] == []


def test_a_voice_needs_a_declaration_of_consent(services, kinds_env, voice_data_dir, shells, tmp_path):
    context, _ = _context(services, project_root=tmp_path)
    base, data = voice_data_dir
    refused = run(_start(base, data, kind="voice", voice_language="it"), context)
    assert not refused.ok and "declaration of consent" in refused.output and shells[0] == []
    result = run(_start(base, data, kind="voice", voice_language="it", consent="own", voice_name="My Voice"), context)
    assert result.ok, result.output
    run_dir = run_record.runs_root(services.settings) / result.structured["handle"]
    job = files.read_json(run_dir / files.PLAN)
    assert job["kind"] == "voice" and job["voice"]["consent"] == "own" and job["voice"]["name"] == "my_voice"
    assert job["plan"]["base_checkpoint"] == str(base) and job["plan"]["espeak_voice"] == "it"
    assert job["dataset"]["clips"] == 30


def test_a_kind_run_resumes_with_its_own_script(services, kinds_env, shells, tmp_path):
    started, _ = shells
    run_dir = run_record.runs_root(services.settings) / "retrieval-20261124_100000"
    (run_dir / files.CHECKPOINTS / "checkpoint-50").mkdir(parents=True)
    files.write_json(run_dir / files.PLAN, {"kind": "embedding", "python": "/env/bin/python", "base_model": str(tmp_path),
                                            "data_dir": str(tmp_path), "limits": {"poll_s": 2}})
    files.write_json(run_dir / files.RUN, {"status": files.STOPPED, "reason": "wall-time cap"})
    context, _ = _context(services, project_root=tmp_path)
    result = run({"operation": "resume", "args": {"handle": run_dir.name}}, context)
    assert result.ok and "train_kinds.py" in started[0]["command"]
    assert started[0]["command"].endswith(f"--resume {run_dir}")


def _finished(services, name: str, job: dict):
    run_dir = run_record.runs_root(services.settings) / name
    files.write_json(run_dir / files.PLAN, job)
    files.write_json(run_dir / files.RUN, {"status": files.FINISHED})
    return run_dir


def test_an_embedding_export_shows_the_measure_and_never_adopts(services, kinds_env, tmp_path):
    from engine.domains.science.mlresearch.tools.finetune import FinetuneRunTool
    import asyncio

    run_dir = _finished(services, "retrieval-1", {"kind": "embedding"})
    context, _ = _context(services, project_root=tmp_path)
    export = lambda **args: asyncio.run(FinetuneRunTool().run({"operation": "export",  # noqa: E731
                                                               "args": {"handle": "retrieval-1", **args}}, context))
    assert "no trained model yet" in export().output
    (run_dir / "model").mkdir()
    (run_dir / "model" / "config.json").write_text("{}")
    files.write_json(run_dir / files.METRICS / adoption.RETRIEVAL, {
        "before": {"queries": 50, "ndcg@10": 0.5}, "after": {"queries": 50, "ndcg@10": 0.6},
        "delta": {"ndcg@10": 0.1}, "better": True})
    shown = export()
    assert shown.ok and shown.structured["route"] == "embedding" and shown.structured["commands"] == []
    assert shown.structured["adoption"] == {"allowed": False, "setting": "mlresearch.training_embedding_adopt"}
    assert "0.5 -> 0.6" in shown.output and "never swapped by itself" in shown.output
    services.settings.mlresearch.training_embedding_adopt = True
    steps = export(name="my-embed").structured
    assert steps["adoption"]["allowed"] and steps["adoption"]["settings"] == ["memory.embedding_model: my-embed"]
    assert "re-embed every memory" in steps["adoption"]["then"] and len(steps["commands"]) == 2
    refused = export(run=True)
    assert not refused.ok and "adopted by hand" in refused.output
    assert services.settings.memory.embedding_model != "my-embed"


def test_a_voice_goes_to_the_store_only_by_an_asked_export_and_replaces_nothing(services, kinds_env, tmp_path):
    from engine.domains.science.mlresearch.tools.finetune import FinetuneRunTool
    import asyncio

    run_dir = _finished(services, "voice-1", {"kind": "voice", "base_model": "/b.ckpt",
                                              "voice": {"name": "mine", "consent": "own", "declared_at": 1.0}})
    (run_dir / "voice").mkdir()
    (run_dir / "voice" / "mine.onnx").write_bytes(b"onnx")
    (run_dir / "voice" / "mine.onnx.json").write_text("{}")
    context, _ = _context(services, project_root=tmp_path)
    tool = FinetuneRunTool()
    planned = {"operation": "export", "args": {"handle": "voice-1"}}
    stored = {"operation": "export", "args": {"handle": "voice-1", "run": True}}
    assert not tool.requires_confirmation(planned, context) and tool.requires_confirmation(stored, context)
    plan = asyncio.run(tool.run(planned, context))
    target = adoption.voices_store(services.settings, None) / "mine.onnx"
    assert plan.ok and plan.structured["ran"] is False and not target.exists()
    assert "speech.tts_voices" in plan.structured["choose"]
    done = asyncio.run(tool.run(stored, context))
    assert done.ok and done.structured["stored"] and target.read_bytes() == b"onnx"
    record = json.loads(target.with_suffix(".json").read_text())
    assert record["consent"] == "own" and record["run"] == "voice-1" and record["engine"] == "piper"
    again = asyncio.run(tool.run(stored, context))
    assert not again.ok and "nothing is replaced" in again.output
    assert services.settings.speech.tts_voices.get("mine") is None          # chosen only by the owner


def test_the_yaml_configuration_carries_the_kind():
    assert run_config.validate({"kind": "voice", "consent": "given", "voice_language": "it"})["consent"] == "given"
    assert run_config.validate({"kind": "vision"})["kind"] == "vision"                  # FEAT-10: a LoRA
    with pytest.raises(ValueError, match="kind: one of lora, embedding, voice, vision"):
        run_config.validate({"kind": "dpo"})
    with pytest.raises(ValueError, match="consent: one of own, given"):
        run_config.validate({"consent": "yes"})
