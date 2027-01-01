"""
UNS-17: the llama.cpp switches (engine/llm/backends/llamacpp/switches.py) map to the options the INSTALLED llama-server
lists (the help texts of b11537 and b12359 in tests/fixtures/llamacpp_help, and an older build with one option each);
the defaults add nothing; a local model's projector is passed with vision on, and its images then reach the server.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.core.settings import LlamaCppSettings
from engine.core.settings.integration_sections import config_problems
from engine.llm.backends.llamacpp.local_models import parse_local_model
from engine.llm.backends.llamacpp.openai_bridge import openai_payload
from engine.llm.backends.llamacpp.server_args import parse_help
from engine.llm.backends.llamacpp.switches import extra_overlap, support, switch_args
from tests.unit.llm.backends.test_llamacpp_command_golden import GOLDEN, local_entry, server, started_args  # noqa: F401

HELP_DIR = Path(__file__).resolve().parents[3] / "fixtures" / "llamacpp_help"
OLD_BUILD = """
--mlock                                 force system to keep model in RAM rather than swapping or compressing
--no-mmap                               do not memory-map model (slower load but may reduce pageouts)
-dio, --direct-io                       use DirectIO if available
--swa-checkpoints N                     max number of SWA checkpoints per slot (default: 3)
-mm, --mmproj FILE                      path to a multimodal projector file
"""


def features(build: str):
    return parse_help((HELP_DIR / f"{build}.txt").read_text(encoding="utf-8"))


def settings(**values):
    return replace(LlamaCppSettings(), **values)


@pytest.mark.parametrize("build", ["b11537", "b12359"])
def test_the_defaults_add_nothing_on_both_installed_builds(build):
    local = SimpleNamespace(name="m", mmproj="")
    assert switch_args(LlamaCppSettings(), features(build)) == []
    assert switch_args(LlamaCppSettings(), features(build), local) == []


@pytest.mark.parametrize("build", ["b11537", "b12359"])
def test_each_switch_uses_the_load_mode_option_of_current_builds(build):
    found = features(build)
    assert found.load_modes == ("auto", "none", "mmap", "mlock", "mmap+mlock", "dio")
    cases = {("on", False): "mmap", ("off", False): "none", ("auto", True): "mmap+mlock", ("off", True): "mlock",
             ("direct", False): "dio", ("direct", True): "dio"}
    for (mmap, mlock), mode in cases.items():
        assert switch_args(settings(mmap=mmap, mlock=mlock), found) == ["--load-mode", mode]
    assert switch_args(settings(cache_ram_mb=4096, ctx_checkpoints=8), found) == [
        "--cache-ram", "4096", "--ctx-checkpoints", "8"]
    assert switch_args(settings(cache_ram_mb=-1, ctx_checkpoints=0), found) == [
        "--cache-ram", "-1", "--ctx-checkpoints", "0"]
    shown = support(found)
    assert all(shown[key]["supported"] for key in ("mmap", "mlock", "cache_ram_mb", "ctx_checkpoints", "vision",
                                                    "mmproj_offload", "save_slot_on_restart", "adapters"))
    assert shown["mmap"]["values"] == ["auto", "on", "off", "direct"]
    assert {"draft-mtp", "draft-dflash"} <= set(shown["draft"]["values"])


def test_an_older_build_gets_one_option_each_and_the_missing_ones_are_shown_disabled():
    old = parse_help(OLD_BUILD)
    assert switch_args(settings(mmap="off", mlock=True), old) == ["--no-mmap", "--mlock"]
    assert switch_args(settings(mmap="direct", mlock=True), old) == ["--direct-io"]      # DirectIO: no mlock
    assert switch_args(settings(mmap="on"), old) == []                                    # mapped is its default
    assert switch_args(settings(cache_ram_mb=2048, ctx_checkpoints=4), old) == ["--swa-checkpoints", "4"]
    shown = support(old)
    assert shown["cache_ram_mb"] == {"supported": False, "flag": "--cache-ram"}
    assert shown["mlock"]["supported"] and shown["ctx_checkpoints"]["flag"] == "--swa-checkpoints"
    assert not shown["mmproj_offload"]["supported"] and not shown["draft"]["supported"]
    assert support(parse_help(""))["mmap"]["values"] == ["auto", "on"]        # nothing listed: mapped is the default


def test_hand_written_extra_args_that_set_the_same_option_are_reported():
    assert extra_overlap(["--cache-ram", "512", "--mlock"], ["--cache-ram", "4096"]) == ["--cache-ram"]
    assert extra_overlap([], ["--load-mode", "mlock"]) == []


def test_a_local_model_reads_its_projector_and_draft_type_none(tmp_path):
    projector = tmp_path / "mmproj-model-f16.gguf"
    projector.write_bytes(b"GGUF")
    model = parse_local_model("m", {"gguf": "x.gguf", "mmproj": str(projector),
                                    "draft": {"type": "none", "path": str(tmp_path / "d.gguf")}})
    assert model.mmproj == str(projector) and model.draft_type == "" and model.draft_path == ""
    found = features("b12359")
    assert switch_args(LlamaCppSettings(), found, model) == ["--mmproj", str(projector)]
    assert switch_args(settings(mmproj_offload=False), found, model) == ["--mmproj", str(projector),
                                                                         "--no-mmproj-offload"]
    assert switch_args(settings(vision=False), found, model) == []                     # vision off: no projector
    missing = replace(model, mmproj=str(tmp_path / "absent.gguf"))
    assert switch_args(LlamaCppSettings(), found, missing) == []
    entry = {"m": {"gguf": "x", "mmproj": str(projector)}}
    assert not config_problems(SimpleNamespace(llamacpp=settings(local_models=entry)))


def test_switches_go_after_the_local_arguments_and_before_extra_args(tmp_path, server):  # noqa: F811
    binary, log = server
    args = started_args(tmp_path, binary, log, mlock=True, cache_ram_mb=4096, ctx_checkpoints=8,
                        extra_args=["--cache-ram", "1024"])
    assert args == GOLDEN + ["--load-mode", "mmap+mlock", "--cache-ram", "4096", "--ctx-checkpoints", "8",
                             "--cache-ram", "1024"]


def test_images_reach_a_server_with_a_projector_only():
    messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "what is it?", "images": ["iVBORw0K"]}]
    plain = openai_payload("m", messages, None, None, None, stream=False, single_system=True)
    assert plain["messages"][1] == {"role": "user", "content": "what is it?"}              # as before: text only
    seeing = openai_payload("m", messages, None, None, None, stream=False, single_system=True, images=True)
    assert seeing["messages"][1]["content"] == [
        {"type": "text", "text": "what is it?"},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,iVBORw0K"}}]
    jpeg = openai_payload("m", [{"role": "user", "content": "", "images": ["/9j/4AAQ"]}], None, None, None,
                          stream=False, images=True)
    assert jpeg["messages"][0]["content"] == [{"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,/9j/4AAQ"}}]


def test_a_local_model_with_a_projector_sees_images_end_to_end(tmp_path, server):  # noqa: F811
    from engine.llm.backends import llamacpp as lb
    from engine.llm.residency.memory_planner import GpuMemory
    from tests.unit.llm.backends.test_llamacpp_local_models import StubOllama

    binary, log = server
    projector = tmp_path / "mmproj.gguf"
    projector.write_bytes(b"GGUF")

    async def probe():
        return GpuMemory(8192, 1192, 7000, True)
    # no MTP draft: with one the model is text only (test_llamacpp_embedded_draft.py)
    entry = {**local_entry(tmp_path), "mmproj": str(projector), "draft": {"type": "none"}}
    backend = lb.LlamaCppBackend(replace(LlamaCppSettings(), binary=str(binary), local_models={"m:27b": entry}),
                                 StubOllama(), tmp_path / "data", default_context=4096, gpu_probe=probe,
                                 which=lambda name: None)

    async def scenario():
        await backend.load_local_headers()
        capabilities = next(info.capabilities for info in backend.local_model_infos() if info.name == "m:27b")
        await backend.chat("m:27b", [{"role": "user", "content": "look", "images": ["iVBORw0K"]}])
        await backend.shutdown()
        return capabilities
    assert "vision" in asyncio.run(scenario())
    start = json.loads((log.parent / "requests.jsonl.args").read_text().splitlines()[0])
    assert start[start.index("--mmproj") + 1] == str(projector)
    sent = [json.loads(line)["body"] for line in log.read_text().splitlines()][0]
    assert sent["messages"][-1]["content"][1]["image_url"]["url"] == "data:image/png;base64,iVBORw0K"
