"""
The YaRN screen without a download (scripts/trials/hf_to_gguf.py, run_all.make_yarn_gguf, the engine screens' "yarn"
prime), with fakes: no engine, no staging copy, no model loaded, no GPU. The writer itself runs on a tiny synthetic
qwen3 folder only where a Python with gguf, safetensors and torch runs the tests (skipped elsewhere).
"""

from __future__ import annotations

import json
import types
from pathlib import Path

import pytest

from tests.support.script_folders import add_script_folders

SCRIPTS = add_script_folders("trials")
import hf_to_gguf  # noqa: E402
import run_all  # noqa: E402
import screen_runner as sr  # noqa: E402
import screen_triggers as triggers  # noqa: E402
import screens as sc  # noqa: E402
import screens_code  # noqa: E402
import screens_engine  # noqa: E402
import trial_plan as plan  # noqa: E402


def test_the_converter_python_is_the_first_one_with_gguf_and_none_is_installed(tmp_path):
    pythons = [tmp_path / name for name in ("a", "b", "c")]
    for python in pythons:
        python.write_text("", encoding="utf-8")
    asked = []

    def run(command, **kwargs):
        asked.append(command[0])
        return types.SimpleNamespace(returncode=0 if command[0].endswith("b") else 1)

    assert hf_to_gguf.find_python([str(p) for p in pythons], run=run) == str(pythons[1])
    assert asked == [str(pythons[0]), str(pythons[1])] and asked and all("pip" not in c for c in asked)
    assert hf_to_gguf.find_python([str(tmp_path / "absent")], run=run) == ""


def test_the_tokenizer_marks_special_and_added_tokens_and_pads_the_vocabulary(tmp_path):
    pytest.importorskip("gguf")
    (tmp_path / "tokenizer.json").write_text(json.dumps({
        "model": {"vocab": {"a": 0, "b": 1}},
        "added_tokens": [{"id": 2, "content": "<|im_end|>", "special": True},
                         {"id": 3, "content": "<think>", "special": False}]}), encoding="utf-8")
    tokens, types_ = hf_to_gguf.tokenizer_parts(tmp_path, 6)
    assert tokens[:4] == ["a", "b", "<|im_end|>", "<think>"] and tokens[4] == "[PAD4]" and len(tokens) == 6
    assert types_[0] != types_[2] != types_[3] and types_[4] == types_[5]


def test_a_tiny_qwen3_folder_becomes_a_qwen3_gguf_with_its_native_context(tmp_path):
    gguf = pytest.importorskip("gguf")
    torch = pytest.importorskip("torch")
    safetensors = pytest.importorskip("safetensors.torch")
    folder = tmp_path / "hf"
    folder.mkdir()
    config = {"model_type": "qwen3", "rope_scaling": None, "num_hidden_layers": 1, "max_position_embeddings": 40960,
              "hidden_size": 32, "intermediate_size": 64, "num_attention_heads": 2, "num_key_value_heads": 1,
              "head_dim": 16, "rope_theta": 1000000, "rms_norm_eps": 1e-6, "vocab_size": 40,
              "tie_word_embeddings": True, "bos_token_id": 30, "eos_token_id": 31}
    (folder / "config.json").write_text(json.dumps(config), encoding="utf-8")
    vocab = {f"t{i}": i for i in range(28)} | {"ab": 28, "abc": 29}
    (folder / "tokenizer.json").write_text(json.dumps({
        "model": {"type": "BPE", "vocab": vocab, "merges": ["a b", "ab c"]},
        "added_tokens": [{"id": 30, "content": "<|endoftext|>", "special": True},
                         {"id": 31, "content": "<|im_end|>", "special": True}]}), encoding="utf-8")
    (folder / "tokenizer_config.json").write_text(json.dumps({"chat_template": "{{ messages }}",
                                                              "eos_token": "<|im_end|>"}), encoding="utf-8")
    layer = "model.layers.0."
    shapes = {"model.embed_tokens.weight": (40, 32), "model.norm.weight": (32,), layer + "input_layernorm.weight": (32,),
              layer + "post_attention_layernorm.weight": (32,), layer + "self_attn.q_proj.weight": (32, 32),
              layer + "self_attn.k_proj.weight": (16, 32), layer + "self_attn.v_proj.weight": (16, 32),
              layer + "self_attn.o_proj.weight": (32, 32), layer + "self_attn.q_norm.weight": (16,),
              layer + "self_attn.k_norm.weight": (16,), layer + "mlp.gate_proj.weight": (64, 32),
              layer + "mlp.up_proj.weight": (64, 32), layer + "mlp.down_proj.weight": (32, 64)}
    safetensors.save_file({name: torch.randn(*shape).to(torch.bfloat16) for name, shape in shapes.items()},
                          str(folder / "model.safetensors"))
    out = hf_to_gguf.convert(folder, tmp_path / "out" / "tiny.gguf", log=lambda text: None)
    reader = gguf.GGUFReader(str(out))
    assert bytes(reader.fields["general.architecture"].parts[-1]).decode() == "qwen3"
    assert int(reader.fields["qwen3.context_length"].parts[-1][0]) == 40960          # never changed
    assert "tokenizer.ggml.merges" in reader.fields and "tokenizer.chat_template" in reader.fields
    assert len(reader.tensors) == len(shapes) and not list((tmp_path / "out").glob("*.partial"))
    rope_scaled = folder.parent / "scaled"
    rope_scaled.mkdir()
    (rope_scaled / "config.json").write_text(json.dumps({**config, "rope_scaling": {"type": "yarn"}}), "utf-8")
    with pytest.raises(ValueError):
        hf_to_gguf.convert(rope_scaled, tmp_path / "x.gguf", log=lambda text: None)


def test_the_preparation_writes_the_gguf_once_from_the_base_model(tmp_path):
    base = tmp_path / "Qwen3-1.7B"
    base.mkdir()
    (base / "config.json").write_text("{}", encoding="utf-8")
    ctx = plan.Ctx(out=tmp_path / "o", work=tmp_path / "w", base_model=str(base))
    seen = []

    def run(command, **kwargs):
        seen.append(command)
        Path(command[command.index("--out") + 1]).parent.mkdir(parents=True, exist_ok=True)
        Path(command[command.index("--out") + 1]).write_bytes(b"GGUF")
        return types.SimpleNamespace(returncode=0, stdout="", stderr="")

    assert run_all.make_yarn_gguf(ctx, log=lambda text: None, run=run, find=lambda: "/py") == ""
    assert seen[0][:2] == ["/py", str(run_all.HERE / "hf_to_gguf.py")] and seen[0][3] == str(base)
    assert ctx.yarn_gguf().is_file() and run_all.make_yarn_gguf(ctx, run=run, find=lambda: "/py") == "" and len(seen) == 1
    nothing = plan.Ctx(out=tmp_path / "o", work=tmp_path / "w2", base_model=str(base))
    assert "nothing is installed" in run_all.make_yarn_gguf(nothing, log=lambda text: None, run=run, find=lambda: "")
    assert "--base-model" in run_all.make_yarn_gguf(plan.Ctx(out=tmp_path, work=tmp_path / "w3"), run=run)
    assert "--prepare" in plan.SKIP_TEXT["yarn_gguf"]


def test_the_engine_screens_get_the_gguf_and_the_coding_group_no_longer_marks_yarn(tmp_path):
    ctx = plan.Ctx(out=tmp_path / "o", work=tmp_path / "w", date="2026-12-11")
    engine = next(t for t in plan.PLAN if t.id == "screens-engine").command(ctx)
    chat = next(t for t in plan.PLAN if t.id == "screens-chat").command(ctx)
    assert engine[engine.index("--yarn-gguf") + 1] == str(ctx.yarn_gguf()) and "--yarn-gguf" not in chat
    assert "agent.yarn" in [s.switch for s in screens_engine.SCREENS]
    assert "agent.yarn" not in [n.switch for n in screens_code.NOT_TRIALLED]
    assert any("{yarn_gguf}" in item for item in screens_engine.LLAMA)
    assert triggers.tokens(text for _, text in screens_engine.LONG_CHAT) > 40960      # Qwen3-1.7B's native context
    assert "4721" in screens_engine.LONG_CHAT[0][1]


def test_the_yarn_prime_frees_the_other_server_and_reads_the_engines_decision(tmp_path):
    screen = next(s for s in screens_engine.SCREENS if s.switch == "agent.yarn")
    gguf = tmp_path / "q.gguf"
    gguf.write_bytes(b"GGUF")
    calls = []
    decided = {"decisions": {screens_engine.YARN_MODEL: {"limit": "yarn", "num_ctx": 81920}}}
    client = types.SimpleNamespace(
        request=lambda method, path, body=None, timeout=None: calls.append((method, path, body)) or {},
        get=lambda path: calls.append(("GET", path)) or decided,
        post=lambda path, body=None: calls.append(("POST", path, body)) or {},
        stream_chat=lambda body: iter([{"type": "token", "text": "4721, stanza 12"}, {"type": "done"}]),
        get_conversation=lambda conversation: {"messages": [{"role": "assistant", "content": "4721, stanza 12"}]},
        create_conversation=lambda model: {"id": "c1"})
    runner = sr.ChatRunner(client, "qwen3.5:4b", tmp_path, tmp_path, sleep=lambda s: None, yarn_gguf=gguf)
    found = runner(screen.probe, dict(screen.probe.fields), sr.checks_of(screen.probe.check))
    assert ("PUT", "/api/llamacpp/models", {"model": "qwen3.5:4b", "enabled": False}) in calls
    assert ("GET", "/api/models/context") in calls and found["yarn"] == 1.0
    absent = sr.ChatRunner(client, "qwen3.5:4b", tmp_path, tmp_path, yarn_gguf=tmp_path / "none.gguf")
    assert "was not made" in absent(screen.probe, {}, [])["missing"]
    decided["decisions"] = {screens_engine.YARN_MODEL: {"limit": "memory"}}
    assert triggers.yarn_decided(runner, screens_engine.YARN_MODEL) == 0.0
    assert sc.Check("metric", "yarn") == screen.trigger
