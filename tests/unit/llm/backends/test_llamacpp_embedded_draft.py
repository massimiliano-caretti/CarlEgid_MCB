"""
Local GGUF models with the multi-token-prediction (MTP) head inside their own GGUF (llamacpp.local_models.<name>.draft:
{type: mtp}, no path): --spec-type draft-mtp without --model-draft, only when the header has the head, never with
more than one slot, never with a projector; plus the thinking switch and the Qwen3-Coder XML tool calls of the
Qwen3.5 / 3.6 templates (engine/llm/backends/llamacpp/local_models.py, docs/manual/configuration.md).
"""

from __future__ import annotations

import asyncio
import json
import logging
import struct
from dataclasses import replace

import pytest

from engine.core.settings import LlamaCppSettings
from engine.core.settings.integration_sections import config_problems
from engine.llm.backends import llamacpp as lb
from engine.llm.backends.llamacpp.gguf_header import as_show
from engine.llm.backends.llamacpp.local_models import (MTP, draft_args, has_mtp_head, local_args,
                                                       parse_local_model)
from engine.llm.backends.llamacpp.openai_bridge import StreamMapper, openai_payload
from engine.llm.backends.llamacpp.switch_settings import _model_value, checked_model_value
from engine.llm.residency.memory_planner import GpuMemory
from tests.unit.llm.backends.test_llamacpp_local_models import StubOllama, files, write_gguf  # noqa: F401

# The speculative options of llama-server b13043 --help (~/.local/opt/llama.cpp-b13043, 2026-12-08)
HELP = """
--spec-draft-n-max N                    number of tokens to draft for speculative decoding (default: 3)
--spec-draft-n-min N                    minimum number of draft tokens to use for speculative decoding
--spec-draft-model, -md, --model-draft FNAME
                                        draft model for speculative decoding (default: unused)
--spec-type none,draft-simple,draft-eagle3,draft-mtp,draft-dflash,draft-dspark,draft-dflash2,draft-lilicorr,ngram-simple,ngram-map-k,ngram-map-k4v,ngram-mod,ngram-cache
                                        comma-separated list of types of speculative decoding to use (default:
                                        none)
--chat-template-kwargs STRING           sets additional params for the json template parser
--mmproj FILE                           path to a multimodal projector file
"""
WITH_HEAD = {"general.architecture": "qwen35", "qwen35.block_count": 33, "qwen35.nextn_predict_layers": 1}
NO_HEAD = {"general.architecture": "qwen35moe", "qwen35moe.block_count": 40}
NEXTN_KV = (("qwen35.nextn_predict_layers", 4, struct.pack("<I", 1)),)


def features(text: str = HELP):
    return lb.parse_help(text)


def mtp_model(**draft):
    return parse_local_model("q", {"gguf": "/m/q.gguf", "draft": {"type": "mtp", **draft}})


# --------------------------------------------------------------------------- #
# Settings
# --------------------------------------------------------------------------- #

def test_an_mtp_draft_without_a_path_is_the_head_inside_the_gguf():
    model = mtp_model(n_max=2, n_min=1)
    assert model.draft_type == MTP and model.draft_path == "" and model.draft_embedded
    assert (model.draft_n_max, model.draft_n_min) == (2, 1)
    assert parse_local_model("q", {"gguf": "x", "draft": {"type": "DRAFT-MTP"}}).draft_embedded
    with_file = parse_local_model("q", {"gguf": "x", "draft": {"type": "mtp", "path": "/d.gguf"}})
    assert with_file.draft_type == MTP and not with_file.draft_embedded


def test_other_draft_types_still_need_a_file(caplog):
    with caplog.at_level(logging.WARNING):
        model = parse_local_model("q", {"gguf": "x", "draft": {"type": "dflash", "n_max": 4}})
    assert model.draft_type == "" and model.draft_n_max == 0
    assert "needs a path" in caplog.text
    assert parse_local_model("q", {"gguf": "x", "draft": {"type": "none"}}).draft_type == ""
    assert parse_local_model("q", {"gguf": "x", "draft": {"type": "medusa"}}).draft_type == ""


def test_an_mtp_model_is_text_only(caplog):
    with caplog.at_level(logging.WARNING):
        model = parse_local_model("q", {"gguf": "x", "mmproj": "/p/mmproj.gguf", "draft": {"type": "mtp"}})
    assert model.mmproj == "" and "text only" in caplog.text
    plain = parse_local_model("q", {"gguf": "x", "mmproj": "/p/mmproj.gguf"})
    assert plain.mmproj == "/p/mmproj.gguf"


def test_draft_typos_are_reported():
    settings = replace(LlamaCppSettings(), local_models={"q": {"gguf": "x", "draft": {"type": "mtp", "nmax": 2}}})
    problems = config_problems(type("S", (), {"llamacpp": settings})())
    assert any("llamacpp.local_models.q.draft.nmax" in p and "n_max" in p for p in problems)
    good = replace(LlamaCppSettings(), local_models={"q": {"gguf": "x", "draft": {"type": "mtp", "n_max": 2}}})
    assert config_problems(type("S", (), {"llamacpp": good})()) == []


def test_the_settings_page_accepts_an_mtp_draft_without_a_file():
    entry = {"gguf": "x", "draft": {"type": "mtp"}}
    assert checked_model_value(entry, "draft_type", MTP) == MTP
    with pytest.raises(ValueError):
        checked_model_value(entry, "draft_type", "draft-dflash")
    assert _model_value(entry, "draft_type") == MTP
    assert _model_value({"draft": {"type": "dflash"}}, "draft_type") == "none"


# --------------------------------------------------------------------------- #
# Arguments
# --------------------------------------------------------------------------- #

def test_the_embedded_head_runs_with_spec_type_alone():
    built = features()
    assert MTP in built.spec_types and "draft-dspark" in built.spec_types
    assert draft_args(mtp_model(), built) == ["--spec-type", MTP]
    assert draft_args(mtp_model(), built, model_info=WITH_HEAD) == ["--spec-type", MTP]
    no_draft_model_flag = features(HELP.replace("--spec-draft-model, -md, --model-draft FNAME", ""))
    assert draft_args(mtp_model(), no_draft_model_flag) == ["--spec-type", MTP]


def test_draft_counts_per_model_then_the_global_setting():
    built = features()
    assert draft_args(mtp_model(n_max=2, n_min=1), built, draft_max=6) == [
        "--spec-type", MTP, "--spec-draft-n-max", "2", "--spec-draft-n-min", "1"]
    assert draft_args(mtp_model(), built, draft_max=6) == ["--spec-type", MTP, "--spec-draft-n-max", "6"]
    old = features(HELP.replace("--spec-draft-n-min N", ""))
    assert draft_args(mtp_model(n_min=1), old) == ["--spec-type", MTP]


def test_mtp_is_refused_without_a_head_with_several_slots_or_on_an_older_build(caplog):
    built = features()
    with caplog.at_level(logging.INFO):
        assert draft_args(mtp_model(), built, model_info=NO_HEAD) == []
        assert draft_args(mtp_model(), built, parallel=2, model_info=WITH_HEAD) == []
        assert draft_args(mtp_model(), features(HELP.replace("draft-mtp,", ""))) == []
    assert "no MTP head" in caplog.text and "parallel is 2" in caplog.text and "does not list it" in caplog.text
    assert has_mtp_head(WITH_HEAD) and not has_mtp_head(NO_HEAD) and not has_mtp_head(None)
    assert not has_mtp_head({"qwen35.nextn_predict_layers": 0})


def test_a_draft_file_keeps_model_draft(tmp_path):
    path = tmp_path / "d.gguf"
    path.write_bytes(b"GGUF")
    model = parse_local_model("q", {"gguf": "x", "draft": {"type": "dflash", "path": str(path), "n_max": 8}})
    assert draft_args(model, features()) == ["--spec-type", "draft-dflash", "--model-draft", str(path),
                                             "--spec-draft-n-max", "8"]
    no_flag = features(HELP.replace("--spec-draft-model, -md, --model-draft FNAME", ""))
    assert draft_args(model, no_flag) == []


# --------------------------------------------------------------------------- #
# A start of the backend (fake llama-server of test_llamacpp_local_models)
# --------------------------------------------------------------------------- #

def _start(tmp_path, binary, log, entry: dict, parallel: int = 1) -> list[str]:
    async def probe():
        return GpuMemory(8192, 1192, 7000, True)
    settings = replace(LlamaCppSettings(), binary=str(binary), local_models={"q": entry}, parallel=parallel)
    backend = lb.LlamaCppBackend(settings, StubOllama(), tmp_path / "data", default_context=4096, gpu_probe=probe,
                                 which=lambda name: None)

    async def scenario():
        answer = await backend.chat("q", [{"role": "user", "content": "hi"}])
        await backend.shutdown()
        return answer
    assert asyncio.run(scenario())["content"] == "ok"
    args_file = log.parent / "requests.jsonl.args"
    starts = [json.loads(line) for line in args_file.read_text().splitlines()]
    args_file.unlink()
    return starts[-1]


def test_the_backend_starts_an_mtp_model_without_a_draft_file(tmp_path, files):  # noqa: F811
    binary, log, gguf, _ = files
    write_gguf(gguf, extra_kv=NEXTN_KV)
    projector = tmp_path / "mmproj.gguf"
    projector.write_bytes(b"GGUF")
    args = _start(tmp_path, binary, log, {"gguf": str(gguf), "mmproj": str(projector),
                                          "draft": {"type": "mtp", "n_max": 2}})
    assert args[args.index("--spec-type") + 1] == MTP and args[args.index("--spec-draft-n-max") + 1] == "2"
    assert "--model-draft" not in args and "--mmproj" not in args


def test_a_gguf_without_the_head_or_two_slots_fall_back_to_ngrams(tmp_path, files):  # noqa: F811
    binary, log, gguf, _ = files
    args = _start(tmp_path, binary, log, {"gguf": str(gguf), "draft": {"type": "mtp"}})   # no nextn key
    assert args[args.index("--spec-type") + 1] == "ngram-mod"
    write_gguf(gguf, extra_kv=NEXTN_KV)
    args = _start(tmp_path, binary, log, {"gguf": str(gguf), "draft": {"type": "mtp"}}, parallel=2)
    assert args[args.index("--spec-type") + 1] == "ngram-mod"


# --------------------------------------------------------------------------- #
# Thinking and tool calls of Qwen3.5 / Qwen3.6
# --------------------------------------------------------------------------- #

def test_thinking_off_by_default_and_per_request(tmp_path):
    model = parse_local_model("q", {"gguf": "x", "thinking": False})
    assert local_args(model, features()) == ["--chat-template-kwargs", '{"enable_thinking": false}']
    assert local_args(replace(model, thinking=True), features()) == []
    write_gguf(tmp_path / "m.gguf")
    assert "thinking" not in as_show(str(tmp_path / "m.gguf"), thinking=False)["capabilities"]
    assert "chat_template_kwargs" not in openai_payload("q", [], None, None, None, False)   # the server's default
    on = openai_payload("q", [], None, True, None, False)
    assert on["chat_template_kwargs"] == {"enable_thinking": True}


def test_llama_servers_parsed_qwen3_coder_calls_reach_carlegid_as_objects():
    mapper = StreamMapper("qwen3.6-35b-a3b")
    for chunk in (
            {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "c1", "type": "function", "function": {
                "name": "read_file", "arguments": '{"path": "src/a.py", '}}]}}]},
            {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": '"limit": 40}'}}]}}]},
            {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]}):
        mapper.feed(chunk)
    calls = mapper.final()["message"]["tool_calls"]
    assert calls == [{"function": {"name": "read_file", "arguments": {"path": "src/a.py", "limit": 40}}}]


def test_a_qwen3_coder_call_left_in_the_text_is_repaired():
    from engine.agents.loop.tool_call_repair import parse_text_tool_calls

    text = ("I will look at the file first.\n\n<tool_call>\n<function=read_file>\n<parameter=path>\nsrc/a.py\n"
            "</parameter>\n<parameter=limit>\n40\n</parameter>\n</function>\n</tool_call>")
    schemas = {"read_file": {"type": "object", "properties": {"path": {"type": "string"},
                                                              "limit": {"type": "integer"}}}}
    calls, rest = parse_text_tool_calls(text, {"read_file"}, schemas)
    assert calls == [{"name": "read_file", "arguments": {"path": "src/a.py", "limit": 40}}]
    assert rest == "I will look at the file first."
