"""
The DFlash 2 drafter and the drafter rule (engine/llm/backends/llamacpp/local_models.py draft_plan, gpu_fit.py
draft_gpu_bytes, speculation_kind.py, engine/llm/speeds/drafter_gain.py; owner's approval 2026-12-09).

  1. the args: a DFlash-family drafter whole on the GPU (--spec-draft-ngl 999), n_max = its trained block size - 1;
     a type the build does not list, a missing --model-draft, an unreadable file: no draft and the reason;
  2. its VRAM: Inkling 2 Mini's 538 MB DFlash2 drafter measured 1,466 MiB at 16k (file, KV, buffers): the estimate is
     at least that and at most 10% above; --fit's target gets it too (--fit does not measure a DFlash drafter);
  3. the rule on the owner's numbers (b13043, RTX 3070 Laptop): chat -34.7% off, code +11.7% on, code edit +21.7% on,
     long quote -0.6% off; unknown kind = the mean (-0.5%) off; under the threshold everywhere: not loaded;
  4. the start: the rule (or the calibration's force) picks with / without the drafter by the kind of the request that
     starts llama-server (fake server), the drafter's VRAM taken from the experts' plan; the status shows it all.
"""

from __future__ import annotations

import asyncio
import contextvars
import json
import os
from dataclasses import replace
from types import SimpleNamespace

import pytest

from engine.core.settings import LlamaCppSettings
from engine.llm.backends.llamacpp import LlamaCppBackend, gpu_fit
from engine.llm.backends.llamacpp.local_models import (NO_DRAFT_FLAG, NOT_LISTED, NOT_READABLE, draft_args,
                                                       draft_plan, parse_local_model, trained_block_size)
from engine.llm.backends.llamacpp.server_args import parse_help
from engine.llm.context import request_kind
from engine.llm.residency.gpu_coordinator import GpuCoordinator
from engine.llm.speeds import drafter_gain
from engine.llm.speeds.store import machine_key
from tests.unit.llm.backends.test_llamacpp_backend import (  # noqa: F401  (fixtures)
    collect, fake_binary, fake_ollama_url, gguf, no_conventional_binaries, run_with_fake_server,
)
from tests.unit.llm.backends.test_llamacpp_gpu_fit import dense

MB = 1024 * 1024
B13043_SPEC_TYPES = ("none,draft-simple,draft-eagle3,draft-mtp,draft-dflash,draft-dspark,draft-dflash2,draft-lilicorr,"
                     "ngram-simple,ngram-map-k,ngram-map-k4v,ngram-mod,ngram-cache")      # its --help, one line
B13043_HELP = f"""
-m, --model FNAME
-md, --model-draft FNAME                draft model for speculative decoding (default: unused)
--spec-type {B13043_SPEC_TYPES}
                                        type of speculative decoding to use
--spec-draft-ngl, -ngld, --gpu-layers-draft, --n-gpu-layers-draft N   number of layers of the draft in VRAM
--spec-draft-n-max N                    number of tokens to draft (default: 16)
--spec-draft-n-min N                    minimum number of draft tokens (default: 0)
"""
OLD_HELP = """
-md, --model-draft FNAME                draft model for speculative decoding
--spec-type none,draft-simple,draft-eagle3,draft-mtp,ngram-mod
--spec-draft-n-max N                    number of tokens to draft
"""
DRAFTER_BYTES = 537_695_136                 # Inkling-2-Mini-DFlash2-Draft-Q8_0.gguf
MEASURED_MIB = 1466                          # its VRAM at 16k on the RTX 3070 Laptop (513 file + 40 KV + 913 buffers)
# The owner's A/B (tokens/s): no draft on 12-17 GPU layers, DFlash2 n_max 7 on 13-17 (2026-12-09)
OWNER = {"chat": (11.3, 17.3), "code": (19.1, 17.1), "edit": (20.2, 16.6), "quote": (16.5, 16.6)}


def owner_entry(drafter: str = "k1", machine: str = "m1", model: str = "inkling") -> dict:
    kinds = {kind: {"on_tps": on, "off_tps": off, "on_ttft_s": 0.46, "off_ttft_s": 0.33, "tokens": 512}
             for kind, (on, off) in OWNER.items()}
    return {"model": model, "machine": machine, "drafter": drafter, "mode": "draft-dflash2", "build": "b13043",
            "measured_at": 1_765_000_000.0, "error": "", "kinds": kinds}


def in_kind(kind, function, *args):
    context = contextvars.copy_context()
    context.run(request_kind.set_kind, kind)
    return context.run(function, *args)


@pytest.fixture(autouse=True)
def fresh_stores():
    drafter_gain.forget()
    yield
    drafter_gain.forget()


@pytest.fixture()
def drafter(tmp_path):
    path = tmp_path / "Inkling-2-Mini-DFlash2-Draft-Q8_0.gguf"
    path.write_bytes(b"GGUF" + b"\0" * 64)
    return path


def local(tmp_path, drafter, **draft):
    model = tmp_path / "Inkling-2-Mini.gguf"
    model.write_bytes(b"GGUF")
    return parse_local_model("inkling", {"gguf": str(model), "draft": {"type": "dflash2", "path": str(drafter),
                                                                        **draft}})


# --------------------------------------------------------------------------- #
# 1. The args
# --------------------------------------------------------------------------- #

def test_b13043_lists_the_dflash_family_and_the_draft_gpu_layers():
    features = parse_help(B13043_HELP)
    assert {"draft-dflash", "draft-dflash2", "draft-dspark"} <= set(features.spec_types)
    assert features.has("--spec-draft-ngl") and features.has("--model-draft")


def test_a_dflash2_drafter_runs_whole_on_the_gpu_with_its_block_size(tmp_path, drafter):
    features, model = parse_help(B13043_HELP), local(tmp_path, drafter)
    assert model.draft_type == "draft-dflash2"
    assert trained_block_size({"dflash.block_size": 8, "general.architecture": "dflash"}) == 8
    plan = draft_plan(model, features, draft_info={"dflash.block_size": 8})
    assert plan.reason == "" and plan.args == ["--spec-type", "draft-dflash2", "--model-draft", str(drafter),
                                                "--spec-draft-ngl", "999", "--spec-draft-n-max", "7"]
    # n_max of the entry, then llamacpp.draft_max, win over the block size; a header not read: llama.cpp's default
    assert draft_args(local(tmp_path, drafter, n_max=5), features, draft_info={"dflash.block_size": 8})[-1] == "5"
    assert draft_args(model, features, draft_max=4, draft_info={"dflash.block_size": 8})[-1] == "4"
    assert "--spec-draft-n-max" not in draft_args(model, features)


def test_a_drafter_this_build_cannot_run_is_never_passed_and_says_why(tmp_path, drafter):
    model = local(tmp_path, drafter)
    assert draft_plan(model, parse_help(OLD_HELP)).reason == NOT_LISTED
    assert draft_plan(model, parse_help(OLD_HELP)).args == []
    no_flag = replace(parse_help(B13043_HELP), flags=parse_help(B13043_HELP).flags - {"--model-draft"})
    assert draft_plan(model, no_flag).reason == NO_DRAFT_FLAG
    missing = replace(model, draft_path=str(tmp_path / "gone.gguf"))
    assert draft_plan(missing, parse_help(B13043_HELP)).reason == NOT_READABLE


# --------------------------------------------------------------------------- #
# 2. Its VRAM
# --------------------------------------------------------------------------- #

def test_the_drafter_vram_estimate_covers_the_measure():
    estimate = gpu_fit.draft_gpu_bytes(None, 16384, DRAFTER_BYTES, "draft-dflash2") / MB
    assert MEASURED_MIB <= estimate <= MEASURED_MIB * 1.10
    assert gpu_fit.draft_gpu_bytes(None, 16384, DRAFTER_BYTES, "draft-simple") == DRAFTER_BYTES   # as before


def test_fit_targets_the_drafter_it_does_not_measure():
    def target(outside: int) -> int:
        needs = gpu_fit.GpuNeeds(draft_bytes=outside, outside_fit_bytes=outside)
        return gpu_fit.plan(dense(), 7000, 8192, 4096, "q8_0", 512, needs, fit_capable=True).fit_target_mb

    assert target(MEASURED_MIB * MB) - target(0) == MEASURED_MIB


# --------------------------------------------------------------------------- #
# 3. The rule on the owner's numbers
# --------------------------------------------------------------------------- #

def test_on_only_where_at_least_ten_percent_faster():
    entry = owner_entry()
    assert {kind: round(value * 100, 1) for kind, value in drafter_gain.gains(entry).items()} == \
        {"chat": -34.7, "code": 11.7, "edit": 21.7, "quote": -0.6}
    verdicts = {kind: drafter_gain.choose(entry, 0.10, kind)[0] for kind in drafter_gain.KINDS}
    assert verdicts == {"chat": False, "code": True, "edit": True, "quote": False}
    on, why = drafter_gain.choose(entry, 0.10, None)            # a request outside a turn: the mix (-0.5%)
    assert on is False and "mix" in why
    assert drafter_gain.choose(entry, 0.25, request_kind.EDIT) == \
        (False, "under +25% on every kind measured: not loaded")
    assert drafter_gain.choose(None, 0.10, "code") == (None, "")
    partial = {**entry, "kinds": {"code": entry["kinds"]["code"]}}
    assert drafter_gain.choose(partial, 0.10, "chat") == (None, "")    # not measured for chat: as configured


def test_the_view_tells_each_kind_and_a_stale_measure():
    shown = drafter_gain.view(owner_entry(), 0.10, current="k1")
    assert shown["kinds"]["code"]["gain"] == 0.117 and shown["kinds"]["code"]["on"] is True
    assert shown["kinds"]["chat"]["on"] is False and shown["loaded"] is True and shown["stale"] is False
    assert shown["measured_at"] == 1_765_000_000.0 and shown["mode"] == "draft-dflash2"
    assert drafter_gain.view(owner_entry(), 0.10, current="k2")["stale"] is True
    assert drafter_gain.view(owner_entry(), 0.30)["loaded"] is False
    assert drafter_gain.view(None, 0.10) == {"measured_at": None, "kinds": {}, "loaded": None, "stale": False,
                                             "error": ""}


def test_the_threshold_setting():
    assert drafter_gain.min_gain(LlamaCppSettings()) == 0.10 and LlamaCppSettings().draft_rule is True
    assert drafter_gain.min_gain(SimpleNamespace(draft_min_gain=0.2)) == 0.2
    assert drafter_gain.min_gain(SimpleNamespace(draft_min_gain=-1)) == 0.0
    assert drafter_gain.min_gain(SimpleNamespace(draft_min_gain="x")) == 0.10


def test_the_store_keeps_one_measure_per_model_and_machine(tmp_path):
    store = drafter_gain.store_at(tmp_path / "data")
    store.put(owner_entry())
    store.put(owner_entry(machine="m2"))
    data = json.loads((tmp_path / "data" / drafter_gain.FILE_NAME).read_text())
    assert data["version"] == drafter_gain.VERSION and sorted(data["entries"]) == ["inkling|m1", "inkling|m2"]
    drafter_gain.forget()
    assert drafter_gain.store_at(tmp_path / "data").get("inkling", "m1") == owner_entry()
    (tmp_path / "data" / drafter_gain.FILE_NAME).write_text("{broken")
    drafter_gain.forget()
    assert drafter_gain.store_at(tmp_path / "data").entries() == []


def test_another_file_or_n_max_is_another_drafter(tmp_path, drafter):
    args = ["--spec-type", "draft-dflash2", "--model-draft", str(drafter), "--spec-draft-n-max", "7"]
    first = drafter_gain.drafter_key(args)
    assert drafter_gain.drafter_key(list(args)) == first
    assert drafter_gain.drafter_key(args[:-1] + ["5"]) != first
    drafter.write_bytes(b"GGUF" + b"\0" * 128)
    assert drafter_gain.drafter_key(args) != first


# --------------------------------------------------------------------------- #
# 4. The start
# --------------------------------------------------------------------------- #

def backend(tmp_path, **overrides) -> LlamaCppBackend:
    return LlamaCppBackend(replace(LlamaCppSettings(), **overrides),
                           SimpleNamespace(gpu=GpuCoordinator(), dispatch=None), tmp_path / "data")


def test_the_kind_that_starts_the_server_picks_the_drafter(tmp_path, drafter):
    args = ["--spec-type", "draft-dflash2", "--model-draft", str(drafter), "--spec-draft-ngl", "999"]
    engine = backend(tmp_path)
    assert in_kind(request_kind.CHAT, engine._speculation_for_turn, args, "inkling", "m1") == (args, None)  # unmeasured
    drafter_gain.store_at(tmp_path / "data").put(owner_entry(drafter_gain.drafter_key(args)))
    assert in_kind(request_kind.CODE, engine._speculation_for_turn, args, "inkling", "m1") == (args, "code")
    assert in_kind(request_kind.EDIT, engine._speculation_for_turn, args, "inkling", "m1") == (args, "edit")
    assert in_kind(request_kind.CHAT, engine._speculation_for_turn, args, "inkling", "m1") == ([], "chat")
    assert in_kind(None, engine._speculation_for_turn, args, "inkling", "m1") == ([], None)
    assert engine._speculation_why == "kind not known: the mix of the kinds measured -0%"
    # another machine, another drafter: no measure of it (as configured); the rule off: as configured
    assert in_kind(request_kind.CHAT, engine._speculation_for_turn, args, "inkling", "m2") == (args, None)
    assert in_kind(request_kind.CHAT, engine._speculation_for_turn, args[:-1] + ["8"], "inkling", "m1")[0] != []
    off = backend(tmp_path, draft_rule=False)
    assert in_kind(request_kind.CHAT, off._speculation_for_turn, args, "inkling", "m1") == (args, None)


def test_the_calibration_forces_a_start_with_or_without_the_drafter(tmp_path, drafter):
    args = ["--spec-type", "draft-dflash2", "--model-draft", str(drafter)]
    engine = backend(tmp_path)
    drafter_gain.store_at(tmp_path / "data").put(owner_entry(drafter_gain.drafter_key(args)))
    engine.force_draft("inkling", True)
    assert in_kind(request_kind.CHAT, engine._speculation_for_turn, args, "inkling", "m1") == (args, "chat")
    assert engine._speculation_why == "drafter calibration"
    engine.force_draft("inkling", False)
    assert in_kind(request_kind.CODE, engine._speculation_for_turn, args, "inkling", "m1") == ([], "code")
    engine.force_draft("inkling", None)
    assert in_kind(request_kind.CODE, engine._speculation_for_turn, args, "inkling", "m1") == (args, "code")


def started(tmp_path, gguf, fake_binary, fake_ollama_url, kinds, measure: dict | None, draft_mb: int = 450):
    """The args of each start of the fake MoE model (4 x 1 GB experts, 3.5 GB free) whose speculation is a DFlash2
    drafter of `draft_mb` on disk, one turn of each kind with a stop between them; the rule's measure `measure`."""
    draft = tmp_path / "draft.gguf"
    with open(draft, "wb") as handle:
        handle.truncate(draft_mb * MB)                # sparse: its size is what the plan reads
    args = ["--spec-type", "draft-dflash2", "--model-draft", str(draft), "--spec-draft-ngl", "999"]
    if measure is not None:
        drafter_gain.store_at(tmp_path / "data").put({**owner_entry(drafter_gain.drafter_key(args), machine_key(4096),
                                                                    "moe"), "kinds": measure})

    async def scenario(client, backend):
        async def drafted(features):
            return list(args)

        backend.speculation = drafted
        status = []
        for kind in kinds:
            if backend._server is not None:
                async with backend._lock:
                    await backend._stop_server()

            async def one_turn(kind=kind):
                request_kind.set_kind(kind)
                await collect(client.chat_stream("moe", [{"role": "user", "content": "hi"}], options={"num_ctx": 4096}))

            await asyncio.create_task(one_turn())
            server = backend._server
            status.append((server.speculation, server.speculation_kind, server.speculation_why, server.cpu_moe_layers,
                           backend.drafter_status()))
        return status

    status = run_with_fake_server(tmp_path, gguf, fake_binary, fake_ollama_url, scenario)
    lines = (fake_binary[1].parent / (fake_binary[1].name + ".args")).read_text().splitlines()
    return [json.loads(line) for line in lines], status


def test_a_start_with_the_drafter_gives_its_vram_to_it_not_to_the_experts(tmp_path, gguf, fake_binary,
                                                                          fake_ollama_url):
    kinds = {kind: {"on_tps": on, "off_tps": off} for kind, (on, off) in OWNER.items()}
    starts, status = started(tmp_path, gguf, fake_binary, fake_ollama_url, [request_kind.CHAT, request_kind.CODE],
                             kinds)
    assert "--model-draft" not in starts[0] and "--model-draft" in starts[1]
    (chat_mode, chat_kind, _, chat_cpu, _), (code_mode, code_kind, code_why, code_cpu, shown) = status
    assert (chat_mode, chat_kind, code_mode, code_kind) == ("none", "chat", "draft-dflash2", "code")
    assert code_why == "code measured +12%"
    assert code_cpu > chat_cpu                       # ~1.27 GB of drafter: its expert layer in RAM
    assert shown["rule"] is True and shown["min_gain"] == 0.10
    assert shown["running"] == {"model": "moe", "mode": "draft-dflash2", "kind": "code", "why": "code measured +12%"}
    assert shown["models"]["moe"]["kinds"]["code"]["on"] is True and shown["models"]["moe"]["loaded"] is True


def test_a_drafter_that_does_not_fit_is_left_out_with_its_reason(tmp_path, gguf, fake_binary, fake_ollama_url):
    starts, status = started(tmp_path, gguf, fake_binary, fake_ollama_url, [request_kind.CODE], None, draft_mb=2000)
    assert "--model-draft" not in starts[0]
    assert status[0][0] == "none" and status[0][2] == "the drafter does not fit in the VRAM"


def test_the_status_shows_each_local_model_s_drafter(tmp_path, drafter):
    model = tmp_path / "Inkling-2-Mini.gguf"
    model.write_bytes(b"GGUF")
    engine = LlamaCppBackend(replace(LlamaCppSettings(), local_models={"inkling": {
        "gguf": str(model), "draft": {"type": "dflash2", "path": str(drafter)}}}),
        SimpleNamespace(gpu=GpuCoordinator(), dispatch=None), tmp_path / "data")
    shown = engine.drafter_status(parse_help(OLD_HELP))["models"]["inkling"]
    assert shown["draft"] == "draft-dflash2" and shown["file"] == str(drafter) and shown["reason"] == NOT_LISTED
    assert shown["mode"] == "ngram-mod" and shown["measured_at"] is None      # n-grams instead
    shown = engine.drafter_status(parse_help(B13043_HELP))["models"]["inkling"]
    assert shown["reason"] == "" and shown["mode"] == "draft-dflash2" and shown["kinds"] == {}
    assert os.path.basename(shown["file"]) == drafter.name


def test_only_a_declared_draft_is_measured_with_the_selector_off(tmp_path, drafter):
    model = tmp_path / "Inkling-2-Mini.gguf"
    model.write_bytes(b"GGUF")
    engine = backend(tmp_path, models=["qwen3.6:35b"], local_models={         # an opted-in Ollama model: n-grams
        "inkling": {"gguf": str(model), "draft": {"type": "dflash2", "path": str(drafter)}},
        "plain": {"gguf": str(model)}, "kept": {"gguf": str(model), "draft": {"type": "none", "path": str(drafter)}}})
    assert engine.explicit_drafts() == ["inkling"]
    assert engine.drafter_candidates(explicit_only=True) == ["inkling"]
    assert engine.drafter_candidates() == ["inkling", "plain", "kept", "qwen3.6:35b"]
    assert backend(tmp_path / "none", local_models={"plain": {"gguf": str(model)}}).explicit_drafts() == []
