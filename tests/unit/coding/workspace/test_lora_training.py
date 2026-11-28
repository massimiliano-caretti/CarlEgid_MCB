"""
Optional LoRA fine-tuning on CarlEgid's own trajectories: exporter (scripts/training/export_trajectories.py) on a fixture
database, trainer planning with fake hardware facts and the dry-run / Ollama paths (scripts/training/train_lora.py), and the
revert record of the restore points (engine/coding/workspace/checkpoints.py). No model, no GPU, no download.
"""

from __future__ import annotations

import hashlib
import importlib
import json
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

pytestmark = pytest.mark.single_file_db     # the exporter is given the single file of before, on purpose

PROJECT_ROOT = Path(__file__).resolve().parents[4]
from tests.support.script_folders import add_script_folders  # noqa: E402
add_script_folders("training")
exporter = importlib.import_module("export_trajectories")
trainer = importlib.import_module("train_lora")

from tests.support.trajectory_fixture import SECRET, Fixture     # noqa: E402


@pytest.fixture()
def fixture(tmp_path):
    built = Fixture(tmp_path)
    yield built
    built.db.close()


def distinct_text(index: int) -> str:
    """A tool output no other turn shares (the near-duplicate check would merge look-alike turns)."""
    return " ".join(hashlib.sha256(f"{index}-{part}".encode()).hexdigest() for part in range(8))


def collect(fixture, **options):
    return exporter.collect(fixture.data_dir / "chat_history.sqlite3", fixture.data_dir,
                            exporter.ExportOptions(**options))


# --------------------------------------------------------------------------- exporter


def test_successful_turn_exported_in_chat_format_with_scrubbing(fixture):
    fixture.turn()
    result = collect(fixture)
    assert len(result.examples) == 1 and result.secrets_masked >= 1
    example = result.examples[0]
    messages = example["messages"]
    assert [m["role"] for m in messages] == ["system", "user", "assistant", "tool", "assistant", "tool", "assistant"]
    assert messages[0]["content"].startswith("## Coding mode")
    call = messages[2]["tool_calls"][0]
    assert call["type"] == "function" and call["function"]["name"] == "read_file"
    assert isinstance(call["function"]["arguments"], dict)
    assert messages[3]["name"] == "read_file" and messages[3]["tool_call_id"] == "c1"
    text = json.dumps(example)
    assert SECRET not in text and "secret masked" in text
    assert "/home/someone" in text or str(Path.home()) not in text      # the real home folder never leaks
    assert {tool["function"]["name"] for tool in example["tools"]} == {"read_file", "run_tests"}
    assert example["meta"]["model"] == "qwen3:8b" and len(example["meta"]["conversation"]) == 12


def test_home_folder_replaced_unless_kept(fixture, monkeypatch):
    home = str(Path.home())
    fixture.turn(request=f"look at {home}/proj/a.py")
    plain = json.dumps(collect(fixture).examples[0]["messages"])
    assert home + "/proj" not in plain and "~/proj/a.py" in plain
    kept = json.dumps(collect(fixture, keep_paths=True).examples[0]["messages"])
    assert home + "/proj/a.py" in kept


@pytest.mark.parametrize("kwargs, reason", [
    ({"status": "step_limit"}, "not_finished"),
    ({"temporary": True}, "temporary_chat"),
    ({"tests_ok": False}, "not_verified"),
    ({"verification": {"summary": {"tests_status": "failed"}}}, "not_verified"),
    ({"verification": {"summary": {"tests_status": "passed"}, "findings": [{"kind": "regression", "blocking": True}]}},
     "blocking_findings"),
    ({"claims": {"contradicted": 1}}, "contradicted_claims"),
    ({"denied": True}, "permission_denied"),
    ({"feedback": "down"}, "negative_feedback"),
    ({"with_tools": False}, "no_tool_calls"),
])
def test_unsuccessful_turns_are_excluded_with_the_reason(fixture, kwargs, reason):
    fixture.turn(**kwargs)
    result = collect(fixture)
    assert result.examples == [] and result.excluded == {reason: 1}


def test_non_coding_and_network_user_turns_are_never_exported(fixture):
    with fixture.db.transaction() as conn:
        conn.execute("INSERT INTO users (id, username, display_name, password_hash, role, created_at) VALUES "
                     "('u-net', 'guest2', 'Guest', 'x', 'user', '2026-01-01'), "
                     "('u-adm', 'admin', 'Admin', 'x', 'admin', '2026-01-01')")
    fixture.turn(user_id="u-net")
    fixture.turn(user_id="u-adm", request="other request")
    fixture.turn(coding=False, request="not coding")
    result = collect(fixture)
    assert result.excluded == {"not_owner": 1, "not_coding": 1}     # personal / self turns counted, never exported
    assert len(result.examples) == 1                                # the admin account counts as the owner


def test_reverted_turn_is_excluded(fixture, tmp_path):
    project = tmp_path / "proj"
    project.mkdir()
    target = project / "a.py"
    target.write_text("old\n")
    chat = fixture.chats.create_conversation()
    number = fixture.checkpoints.begin(chat["id"], "fix")
    fixture.checkpoints.save_original(chat["id"], target, b"old\n")
    target.write_text("new\n")
    fixture.turn(conversation_id=chat["id"], checkpoint=number)
    assert len(collect(fixture).examples) == 1
    assert fixture.checkpoints.restore(chat["id"], number) == [str(target.resolve())]
    assert target.read_text() == "old\n"
    reverts = fixture.checkpoints.reverts(chat["id"])
    assert reverts and reverts[0]["number"] == number and reverts[0]["created_at"]
    result = collect(fixture)
    assert result.examples == [] and result.excluded == {"reverted": 1}


def test_reverted_match_uses_the_turn_window():
    started = datetime.now(timezone.utc)
    run = {"started_at": started.isoformat(timespec="seconds"),
           "ended_at": (started + timedelta(minutes=5)).isoformat(timespec="seconds")}
    local = started.astimezone().replace(tzinfo=None)
    inside = {"number": 3, "created_at": (local + timedelta(seconds=1)).isoformat(timespec="seconds")}
    later_turn = {"number": 3, "created_at": (local + timedelta(hours=2)).isoformat(timespec="seconds")}
    assert exporter.was_reverted(run, {"checkpoint": {"id": 3}}, [inside])
    assert not exporter.was_reverted(run, {"checkpoint": {"id": 3}}, [later_turn])   # number reused by a later turn
    assert not exporter.was_reverted(run, {"checkpoint": {"id": 4}}, [inside])
    assert not exporter.was_reverted(run, {}, [inside])


def test_dedup_split_and_written_files(fixture, tmp_path):
    for index in range(12):
        fixture.turn(request=f"task {index}", tool_output=distinct_text(index))
    fixture.turn(request="task 0", tool_output=distinct_text(0))     # same trajectory again
    result = collect(fixture, validation_share=0.5, seed=1)
    assert result.duplicates == 1 and len(result.examples) == 12
    by_chat: dict[str, set] = {}
    for example in result.examples:
        by_chat.setdefault(example["meta"]["conversation"], set()).add(example["meta"]["validation"])
    assert all(len(sides) == 1 for sides in by_chat.values())      # no chat on both sides
    out = tmp_path / "export"
    manifest = exporter.write_export(result, out, exporter.ExportOptions(validation_share=0.5, seed=1),
                                     fixture.data_dir / "chat_history.sqlite3")
    assert manifest["train"] + manifest["validation"] == 12 and manifest["duplicates"] == 1
    lines = (out / "train.jsonl").read_text().splitlines() + (out / "validation.jsonl").read_text().splitlines()
    assert len(lines) == 12 and all(json.loads(line)["messages"] for line in lines)
    assert (out / "train.jsonl").stat().st_mode & 0o077 == 0        # owner-only file


def test_long_tool_outputs_are_cut(fixture):
    fixture.turn(tool_output="x" * 10000)
    tool = [m for m in collect(fixture, max_tool_chars=1000).examples[0]["messages"] if m["role"] == "tool"][-1]
    assert len(tool["content"]) < 1100 and "characters omitted" in tool["content"]


def test_cli_requires_opt_in_and_dry_run_writes_nothing(fixture, tmp_path, capsys):
    fixture.turn()
    database = str(fixture.data_dir / "chat_history.sqlite3")
    out = tmp_path / "out"
    assert exporter.main(["--database", database, "--data-dir", str(fixture.data_dir), "--out", str(out)]) == 2
    assert not out.exists()
    assert exporter.main(["--opt-in", "--dry-run", "--database", database, "--data-dir", str(fixture.data_dir),
                          "--out", str(out)]) == 0
    assert not out.exists() and "Successful trajectories: 1" in capsys.readouterr().out
    assert exporter.main(["--opt-in", "--database", database, "--data-dir", str(fixture.data_dir),
                          "--out", str(out), "--system", "none"]) == 0
    example = json.loads(((out / "train.jsonl").read_text() or (out / "validation.jsonl").read_text()).splitlines()[0])
    assert example["messages"][0]["role"] == "user"


def test_the_database_is_opened_read_only(fixture):
    fixture.turn()
    conn = exporter.open_readonly(fixture.data_dir / "chat_history.sqlite3")
    try:
        with pytest.raises(Exception):
            conn.execute("DELETE FROM messages")
    finally:
        conn.close()


# --------------------------------------------------------------------------- trainer planning


def model(params_b: float, layers: int = 28, hidden: int = 3584, vocab: int = 152064, tools: bool = True):
    return trainer.ModelFacts(path="/m", params_b=params_b, n_layers=layers, hidden=hidden, vocab=vocab,
                              context_length=32768, model_type="qwen2", has_tools=tools)


def gpu(free_mb: int, capability: float = 8.6):
    return trainer.HardwareFacts(vendor="nvidia", gpus=[trainer.GpuFacts("GPU", free_mb + 500, free_mb, capability)],
                                 ram_mb=32000)


FULL_ENV = trainer.EnvFacts("/env/bin/python", {"torch": "2.4", "transformers": "4.46", "peft": "0.13",
                                                "accelerate": "1.0", "bitsandbytes": "0.44"})
DATA = trainer.DatasetFacts(train=200, validation=20, p95_tokens=3000, max_tokens=9000)


def test_small_model_on_a_big_gpu_gets_full_precision_lora():
    plan = trainer.plan_training(gpu(24000), FULL_ENV, model(1.5, hidden=1536), DATA)
    assert plan.ok and plan.method == "lora" and plan.dtype == "bf16"
    assert plan.seq_len >= 3000 and plan.estimated_mb <= plan.budget_mb
    assert plan.batch_size * plan.grad_accum >= trainer.EFFECTIVE_BATCH


def test_bigger_model_on_a_smaller_gpu_gets_qlora_and_old_gpus_fp16():
    plan = trainer.plan_training(gpu(15000, capability=7.5), FULL_ENV, model(14, layers=48, hidden=5120), DATA)
    assert plan.ok and plan.method == "qlora" and plan.dtype == "fp16" and plan.estimated_mb <= plan.budget_mb


def test_impossible_or_unsupported_setups_are_refused_with_a_reason():
    too_big = trainer.plan_training(gpu(7000), FULL_ENV, model(70, layers=80, hidden=8192), DATA)
    assert not too_big.ok and "not enough VRAM" in too_big.reason
    no_gpu = trainer.plan_training(trainer.HardwareFacts(ram_mb=16000), FULL_ENV, model(7), DATA)
    assert not no_gpu.ok and "no GPU detected" in no_gpu.reason
    cpu_big = trainer.plan_training(trainer.HardwareFacts(ram_mb=16000), FULL_ENV, model(7), DATA, allow_cpu=True)
    assert not cpu_big.ok and "too big for CPU" in cpu_big.reason
    cpu_tiny = trainer.plan_training(trainer.HardwareFacts(ram_mb=16000), FULL_ENV, model(0.5, hidden=896), DATA,
                                     allow_cpu=True)
    assert cpu_tiny.ok and cpu_tiny.device == "cpu" and cpu_tiny.dtype == "fp32"
    empty = trainer.plan_training(gpu(24000), FULL_ENV, model(1.5), trainer.DatasetFacts())
    assert not empty.ok and "export_trajectories" in empty.reason


def test_missing_packages_give_the_exact_install_command():
    env = trainer.EnvFacts("/env/bin/python", {"torch": "2.4", "transformers": "4.46", "peft": None,
                                               "accelerate": None, "bitsandbytes": None})
    plan = trainer.plan_training(gpu(15000), env, model(14, layers=48, hidden=5120), DATA)
    assert not plan.ok and "peft" in plan.reason and "bitsandbytes" in plan.reason
    assert plan.install == ["/env/bin/python -m pip install peft accelerate bitsandbytes"]
    nothing = trainer.EnvFacts(None, {name: None for name in (*trainer.REQUIRED, "bitsandbytes")})
    plan = trainer.plan_training(gpu(24000), nothing, model(1.5, hidden=1536), DATA)
    assert not plan.ok and plan.install and plan.install[0].startswith("conda create")


def test_short_context_and_small_data_notes():
    plan = trainer.plan_training(gpu(24000), FULL_ENV, model(1.5, hidden=1536, tools=False),
                                 trainer.DatasetFacts(train=10, validation=0, p95_tokens=3000), max_seq=1024)
    assert plan.ok and plan.seq_len == 1024
    notes = " ".join(plan.notes)
    assert "are cut" in notes and "memorize" in notes and "no validation" in notes and "tool support" in notes


def test_package_versions_read_from_the_filesystem(tmp_path):
    site = tmp_path / "env" / "lib" / "python3.11" / "site-packages"
    (site / "torch").mkdir(parents=True)
    (site / "peft-0.13.2.dist-info").mkdir()
    python = tmp_path / "env" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text("")
    versions = trainer.package_versions(str(python))
    assert versions["peft"] == "0.13.2" and versions["torch"] == "unknown" and versions["transformers"] is None


def test_assistant_mask_covers_only_assistant_tokens():
    def render(messages, generation):
        tokens = []
        for message in messages:
            tokens += [f"<{message['role']}>"] + message.get("content", "").split() + ["</>"]
        return tokens + (["<assistant>"] if generation else [])

    messages = [{"role": "user", "content": "fix it"}, {"role": "assistant", "content": "calling tool"},
                {"role": "tool", "content": "ok"}, {"role": "assistant", "content": "done"}]
    ids, mask, exact = trainer.assistant_mask(messages, render)
    assert exact
    trained = [token for token, flag in zip(ids, mask) if flag]
    assert trained == ["calling", "tool", "</>", "done", "</>"]

    def unstable(messages, generation):                     # rewrites earlier turns: no prefix property
        return render(messages, generation)[::-1]
    _, mask, exact = trainer.assistant_mask(messages, unstable)
    assert not exact and all(mask)


def make_model_folder(folder: Path, size: int = 3_000_000_000) -> Path:
    folder.mkdir(parents=True)
    (folder / "config.json").write_text(json.dumps({"model_type": "qwen2", "num_hidden_layers": 28, "hidden_size": 1536,
                                                    "vocab_size": 151936, "max_position_embeddings": 32768,
                                                    "torch_dtype": "bfloat16"}))
    (folder / "tokenizer_config.json").write_text(json.dumps({"chat_template": "{% if tools %}x{% endif %}"}))
    with (folder / "model.safetensors").open("wb") as handle:     # sparse: no real disk use
        handle.truncate(size)
    return folder


def test_dry_run_plans_and_never_trains(tmp_path, monkeypatch, capsys):
    base = make_model_folder(tmp_path / "base")
    data = tmp_path / "data"
    data.mkdir()
    (data / "train.jsonl").write_text(json.dumps({"messages": [{"role": "user", "content": "x" * 400}]}) + "\n")
    launched = []
    monkeypatch.setattr("subprocess.run", lambda *a, **k: launched.append(a))
    code = trainer.main(["--base-model", str(base), "--data", str(data)], hardware=gpu(20000), env=FULL_ENV)
    out = capsys.readouterr().out
    assert code == 0 and launched == [] and "PLAN: LORA" in out and "Dry run: nothing trained" in out
    assert "1.5B parameters" in out
    code = trainer.main(["--base-model", str(base), "--data", str(data)],
                        hardware=trainer.HardwareFacts(ram_mb=8000), env=FULL_ENV)
    assert code == 2 and "CANNOT TRAIN" in capsys.readouterr().out and launched == []


def test_base_models_are_never_downloaded(capsys):
    assert trainer.main(["--base-model", "Qwen/Qwen2.5-Coder-7B-Instruct"]) == 2
    err = capsys.readouterr().err
    assert "huggingface-cli download Qwen/Qwen2.5-Coder-7B-Instruct" in err and "never downloaded" in err


# --------------------------------------------------------------------------- Ollama import


def adapter_folder(tmp_path: Path, base: str | None = None) -> Path:
    folder = tmp_path / "run" / "adapter"
    folder.mkdir(parents=True)
    (folder / "adapter_config.json").write_text(json.dumps({"base_model_name_or_path": base or "/nonexistent"}))
    return folder


def test_ollama_export_with_llama_cpp_converter(tmp_path, monkeypatch, capsys):
    llama = tmp_path / "llama.cpp"
    llama.mkdir()
    (llama / "convert_lora_to_gguf.py").write_text("")
    monkeypatch.setenv("LLAMA_CPP_DIR", str(llama))
    base = make_model_folder(tmp_path / "base", size=1000)
    adapter = adapter_folder(tmp_path, str(base))
    assert trainer.export_ollama(adapter, "qwen2.5-coder:1.5b", None, False, "/env/bin/python") == 0
    out = capsys.readouterr().out
    assert (adapter / "Modelfile").read_text() == "FROM qwen2.5-coder:1.5b\nADAPTER ./adapter.gguf\n"
    assert "convert_lora_to_gguf.py --base" in out and "ollama create qwen2.5-coder-1.5b-carlegid-lora" in out
    ran = []
    assert trainer.export_ollama(adapter, "qwen2.5-coder:1.5b", "mine", True, "/env/bin/python",
                                 runner=lambda command: ran.append(command) or 0) == 0
    assert ran[0][1].endswith("convert_lora_to_gguf.py") and ran[-1][:3] == ["ollama", "create", "mine"]


def test_ollama_export_without_converter_documents_the_steps(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("LLAMA_CPP_DIR", raising=False)
    nothing = importlib.import_module("lora_ollama").LlamaCpp()             # no llama.cpp on this computer
    monkeypatch.setattr(importlib.import_module("lora_export"), "find_llamacpp", lambda binary="": nothing)
    adapter = adapter_folder(tmp_path)
    assert trainer.export_ollama(adapter, "llama3.2:3b", "x", False, "/py") == 0
    out = capsys.readouterr().out
    assert (adapter / "Modelfile").read_text() == f"FROM llama3.2:3b\nADAPTER {adapter.resolve()}\n"
    assert "git clone https://github.com/ggml-org/llama.cpp" in out and "ollama create x" in out
    assert trainer.export_ollama(tmp_path, "llama3.2:3b", "x", False, "/py") == 2       # not an adapter folder


def test_ollama_export_stops_at_the_first_failing_command(tmp_path, monkeypatch):
    llama = tmp_path / "llama.cpp"
    llama.mkdir()
    (llama / "convert_lora_to_gguf.py").write_text("")
    monkeypatch.setenv("LLAMA_CPP_DIR", str(llama))
    adapter = adapter_folder(tmp_path, str(make_model_folder(tmp_path / "base", size=1000)))
    ran = []
    assert trainer.export_ollama(adapter, "q:1b", "n", True, "/py", runner=lambda c: ran.append(c) or 1) == 1
    assert len(ran) == 1
