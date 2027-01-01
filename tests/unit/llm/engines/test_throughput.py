"""
RT-9's throughput options without a process (engine/llm/engines/throughput.py and the modules it attaches): the router
preset (router_preset.py), the slots from measured headroom (adaptive_slots.py), the drafter by net gain per kind with
its VRAM (speeds/drafter_net.py, the drafter calibration's record), the bounded option search (param_space.py,
param_tuner.py, calibration_params.py) and the router comparison (router_compare.py). Unknown = today's behaviour.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.llm.backends.llamacpp import router_preset
from engine.llm.backends.llamacpp.kv_pool import KvPool
from engine.llm.backends.llamacpp.server_args import parse_help
from engine.llm.engines import param_space, router_compare
from engine.llm.engines.adaptive_slots import MAX_SLOTS, SlotPlanner, kv_mb, planned_slots
from engine.llm.engines.calibration_drafters import Job
from engine.llm.engines.param_space import Params
from engine.llm.engines.param_tuner import ParamTuner, identity_of, key_of
from engine.llm.speeds import drafter_gain, drafter_net
from tests.unit.llm.engines.test_engine_calibration_drafters import world  # noqa: F401  (fixture)

HELP_DIR = Path(__file__).resolve().parents[3] / "fixtures" / "llamacpp_help"
B13043 = parse_help((HELP_DIR / "b13043.txt").read_text())
B12359 = parse_help((HELP_DIR / "b12359.txt").read_text())


# --------------------------------------------------------------------------- #
# Router preset
# --------------------------------------------------------------------------- #

def test_the_recorded_b13043_lists_router_mode_and_b12359_does_not():
    assert router_preset.supported(B13043) and not router_preset.supported(B12359)
    args = router_preset.router_args("/bin/llama-server", "/p.ini", host="127.0.0.1", port=9, margin=1024,
                                     features=B13043)
    assert args == ["/bin/llama-server", "--models-preset", "/p.ini", "--host", "127.0.0.1", "--port", "9",
                    "--models-max", "2", "--models-memory-margin", "1024", "--no-models-autoload", "--no-webui",
                    "--metrics"]
    assert router_preset.margin_mb(0, 1024) is None and router_preset.margin_mb(8192, 0) is None   # never 0
    assert router_preset.margin_mb(8192, 1100) == 1100


def test_a_section_keeps_the_model_s_options_and_drops_the_vram_plan():
    start = ["-m", "/w/a b.gguf", "--host", "127.0.0.1", "--port", "0", "-c", "8192", "-ngl", "999", "-a", "m",
             "--n-cpu-moe", "12", "--flash-attn", "on", "--cache-type-k", "q8_0", "--jinja", "--parallel", "1",
             "--lora", "/x.gguf", "--lora", "/y.gguf", "--spec-type", "draft-mtp", "--rope-scale", "-1"]
    assert router_preset.section(start) == {"model": "/w/a b.gguf", "ctx-size": "8192", "flash-attn": "on",
                                            "cache-type-k": "q8_0", "jinja": "true", "parallel": "1",
                                            "lora": "/x.gguf,/y.gguf", "spec-type": "draft-mtp", "rope-scale": "-1"}
    for bad in (["-m", "/a", "--jinja", "--jinja"], ["-m", "/a;b"], ["-m", "/a", "stray"], ["--jinja"]):
        with pytest.raises(ValueError):
            router_preset.section(bad)
    text = router_preset.preset_text({"b": {"model": "/b"}, "a": {"model": "/a", "ctx-size": "4"}, "x]": {}})
    assert text.splitlines()[2:] == ["[a]", "ctx-size = 4", "model = /a", "", "[b]", "model = /b"]


# --------------------------------------------------------------------------- #
# Adaptive slots
# --------------------------------------------------------------------------- #

def test_slots_come_only_from_measured_headroom_never_below_today():
    base = KvPool(1)
    assert planned_slots(None, base, 4096, 1000) == (1, "not measured yet")
    assert planned_slots({"kv_mb_per_token": 0, "free_after_mb": 5000}, base, 4096, 1000)[0] == 1
    record = {"kv_mb_per_token": 0.125, "free_after_mb": 2600, "slots": 1, "context": 4096}   # 512 MB a slot
    assert planned_slots(record, base, 4096, 1000)[0] == 4                 # 1600 MB spare: three more
    assert planned_slots(record, base, 8192, 1000)[0] == 2                 # its own KV grows by 512 MB first
    assert planned_slots({**record, "free_after_mb": 2000}, base, 8192, 1000)[0] == 1   # ... and eats the rest
    assert planned_slots({**record, "free_after_mb": 1100}, base, 4096, 1000)[0] == 1   # about the reserve: none
    assert planned_slots({**record, "free_after_mb": 99999}, base, 4096, 1000)[0] == MAX_SLOTS
    assert planned_slots({**record, "failed": [3]}, base, 4096, 1000)[0] == 2
    assert planned_slots({**record, "failed": [2]}, KvPool(2), 4096, 1000)[0] == 2   # today's stays
    unified = KvPool(2, True, 1024)
    assert planned_slots({**record, "slots": 2}, unified, 4096, 1000)[0] == 4   # a unified slot costs its reserve
    assert kv_mb("llama_kv_cache: CUDA0 KV buffer size = 448.00 MiB\nCUDA1 KV buffer size = 64.5 MiB\n"
                 "CPU KV buffer size = 9 MiB") == 512.5


def test_the_planner_records_measures_and_failures(tmp_path):
    planner = SlotPlanner(tmp_path)
    backend = SimpleNamespace(_cache_type=lambda model: "q8_0", binary=lambda: "/b", _reserve_mb=lambda total: 1000)
    features = SimpleNamespace(has=lambda flag: True)
    assert planner.pool(backend, "m", KvPool(1), features, 4096, "box", 8192) == KvPool(1)
    server = SimpleNamespace(model="m", context=4096, kv_pool=KvPool(1), vram_mb=4000,
                             run_output=lambda: "CUDA0 KV buffer size = 512.00 MiB")
    planner.started(server)
    planner.measured(server, 7000)
    assert planner.pool(backend, "m", KvPool(1), features, 4096, "box", 8192) == KvPool(4)
    server.kv_pool = KvPool(4)
    planner.started(server)
    planner.failed(server, "out of memory")
    assert planner.pool(backend, "m", KvPool(1), features, 4096, "box", 8192) == KvPool(3)
    assert SlotPlanner(tmp_path).get(server.slot_key)["failed"] == [4]
    (tmp_path / "engines" / "adaptive_slots.json").write_text('{"version": 99, "entries": {}}')
    assert SlotPlanner(tmp_path)._entries == {}                             # a newer CarlEgid's file: as before


# --------------------------------------------------------------------------- #
# The drafter by net gain per kind, its VRAM
# --------------------------------------------------------------------------- #

def entry_of(cells: dict, vram: dict | None) -> dict:
    found = {"model": "m", "machine": "box", "drafter": drafter_gain.drafter_key(["--spec-type", "ngram-mod"]),
             "kinds": cells}
    return {**found, "vram": vram} if vram else found


def test_net_gain_counts_the_drafter_s_prompt_time_and_needs_its_vram():
    # code: 12% faster decoding but 3 s more before the first token on a 100-token answer: a net loss
    cells = {"code": {"on_tps": 22.4, "off_tps": 20.0, "on_ttft_s": 3.5, "off_ttft_s": 0.5, "tokens": 200},
             "edit": {"on_tps": 30.0, "off_tps": 20.0, "on_ttft_s": 0.6, "off_ttft_s": 0.5, "tokens": 200}}
    assert drafter_gain.choose(entry_of(cells, None), 0.10, "code")[0] is True       # the rule of before: on
    assert drafter_net.choose(entry_of(cells, None), "code") == (None, "")           # no VRAM measured: as before
    vram = drafter_net.vram(5200, 4800, 2)
    assert vram == {"on_mb": 5200, "off_mb": 4800, "extra_mb": 400, "answers": 2} and drafter_net.vram(0, 1) is None
    on, why = drafter_net.choose(entry_of(cells, vram), "code")
    assert on is False and "code net" in why and "400 MB" in why
    assert drafter_net.choose(entry_of(cells, vram), "edit")[0] is True
    assert drafter_net.net_gain(cells["edit"], 2) == pytest.approx((0.5 + 5.0) / (0.6 + 100 / 30) - 1)
    assert drafter_net.choose(entry_of(cells, vram), None)[0] is True                # the mix of the kinds
    assert drafter_net.choose(entry_of(cells, vram), "chat") == (None, "")           # not measured: as before
    lose = {"code": {**cells["code"]}, "edit": {**cells["edit"], "on_ttft_s": 9.0}}
    assert drafter_net.choose(entry_of(lose, vram), "edit") == (False, "no net gain on any kind measured, 400 MB "
                                                                       "of VRAM: not loaded")


def test_the_backend_rule_reads_the_net_gain_only_with_the_switch(tmp_path):
    from engine.llm.backends.llamacpp.speculation_kind import SpeculationKindMixin

    drafter_gain.forget()
    cells = {"code": {"on_tps": 22.4, "off_tps": 20.0, "on_ttft_s": 3.5, "off_ttft_s": 0.5, "tokens": 200}}
    drafter_gain.store_at(tmp_path).put(entry_of(cells, drafter_net.vram(5200, 4800, 2)))
    backend = SpeculationKindMixin()
    backend._settings, backend._data_dir = SimpleNamespace(draft_min_gain=0.10), tmp_path
    args = ["--spec-type", "ngram-mod"]
    assert backend._rule_choice(args, "m", "box", "code")[0] is True               # off: the rule of before
    backend.drafter_net = drafter_net
    assert backend._rule_choice(args, "m", "box", "code")[0] is False
    drafter_gain.forget()


def test_the_drafter_calibration_stores_both_starts_vram_only_with_the_switch(world):  # noqa: F811
    backend = world.backend
    stream = type(backend).chat_stream

    async def chat_stream(self, model, messages, think=None, options=None):
        async for chunk in stream(self, model, messages, think, options):
            self._server.vram_mb = 5200 if self._server.on else 4800
            yield chunk
    backend.chat_stream = chat_stream.__get__(backend)
    job = Job("inkling", drafter_gain.drafter_key(backend.args), "draft-dflash2")
    asyncio.run(world.calibrator.drafters.measure(job, world.machine))
    assert "vram" not in world.store.get("inkling", world.machine)               # off: the file as before
    backend.drafter_net = drafter_net
    asyncio.run(world.calibrator.drafters.measure(job, world.machine))
    entry = world.store.get("inkling", world.machine)
    assert entry["vram"] == {"on_mb": 5200, "off_mb": 4800, "extra_mb": 400, "answers": 2}
    assert drafter_net.choose(entry, "chat")[0] is False and drafter_net.choose(entry, "edit")[0] is True


# --------------------------------------------------------------------------- #
# The bounded option search
# --------------------------------------------------------------------------- #

def test_the_space_is_small_fixed_and_from_this_build():
    found = dict(map(tuple, param_space.space(8, 16, B13043, gpus=1, moe_in_ram=True)))
    assert found == {"threads": [8, 6, 4], "threads_batch": [8, 16], "ubatch": [1024, 2048], "batch": [1024, 4096],
                     "flash_attn": ["off"], "cache_type": ["f16", "q4_0"], "split": [-1, 1]}
    two = dict(map(tuple, param_space.space(8, 16, B13043, gpus=2, fixed=("threads", "batch"))))
    assert two["split_mode"] == ["row"] and "threads" not in two and "batch" not in two and "split" not in two
    assert "batch" not in dict(map(tuple, param_space.space(8, 8, B12359)))      # not listed: never tried
    assert sum(len(values) for _, values in param_space.space(64, 128, B13043, gpus=4, moe_in_ram=True)) \
        <= param_space.MAX_TRIALS


def test_one_change_at_a_time_kept_only_when_faster_with_the_same_answers():
    state = param_space.new_state([["threads", [8, 4]], ["ubatch", [1024]], ["cache_type", ["q4_0"]]])
    base = {"ok": True, "decode_tps": 20.0, "prefill_tps": 400.0, "quality": 4}
    first = param_space.next_trial(state)
    assert first == Params(threads=8)
    assert param_space.judge(state, first, {**base, "decode_tps": 20.5}, base) == "rejected"   # +2.5%: noise
    second = param_space.next_trial(state)
    assert second == Params(threads=4)
    faster = {**base, "decode_tps": 22.0}
    assert param_space.judge(state, second, faster, base) == "adopted" and param_space.good(state) == second
    third = param_space.next_trial(state)
    assert third == Params(threads=4, ubatch=1024)                            # from the last good set, one change
    assert param_space.judge(state, third, {**faster, "prefill_tps": 600.0, "decode_tps": 20.0}, faster) == \
        "rejected"                                                            # prompt faster, decode 9% slower
    fourth = param_space.next_trial(state)
    assert fourth == Params(threads=4, cache_type="q4_0")
    assert param_space.judge(state, fourth, {**faster, "decode_tps": 30.0, "quality": 3}, faster) == "rejected"
    assert "answers changed" in state["tried"][fourth.label]
    assert param_space.next_trial(state) is None and state["settled"]
    assert param_space.judge(param_space.new_state([]), Params(batch=4096), {"ok": False, "error": "oom"}, base) \
        == "rejected"
    param_space.rollback(state, "a start failed")
    assert param_space.good(state) == Params() and "rolled back" in state["tried"][second.label]


def test_the_tuner_uses_a_set_only_on_its_build_weights_and_gpu_and_rolls_it_back(tmp_path):
    binary, gguf = tmp_path / "llama-server", tmp_path / "w.gguf"
    binary.write_text("b")
    gguf.write_bytes(b"GGUF" + b"\1" * 64)
    tuner = ParamTuner(tmp_path)
    found = identity_of(str(binary), str(gguf), 8192)
    assert key_of("m", found) and key_of("m", identity_of(str(binary), str(gguf), 0)) is None
    good = Params(threads=6, batch=4096, flash_attn="off", cache_type="f16", split=-1, split_mode="row")
    tuner.put(key_of("m", found), {"good": good.to_dict(), "history": []}, found)

    async def gpu(total):
        return SimpleNamespace(total_mb=total)
    backend = SimpleNamespace(_gpu=lambda: gpu(8192))
    assert asyncio.run(tuner.prepare(backend, "m", str(binary), str(gguf))) == good
    from dataclasses import dataclass

    @dataclass(frozen=True)
    class Config:
        threads: int = 0
        threads_batch: int = 0
        ubatch: int = 0

    @dataclass(frozen=True)
    class Choice:
        config: Config
    choice = tuner.choice("m", Choice(Config(threads=2, ubatch=512)))
    assert choice.config == Config(threads=6, ubatch=512)
    assert tuner.extra_args("m", B13043) == ["--batch-size", "4096", "--split-mode", "row", "--flash-attn", "off"]
    assert tuner.extra_args("m", B12359) == ["--flash-attn", "off"]
    assert tuner.flash("m", True) is False and tuner.cache_type("m") == "f16" and tuner.cpu_layers("m", 10, 40) == 9
    backend = SimpleNamespace(_gpu=lambda: gpu(12288))                       # another GPU: today's options
    assert asyncio.run(tuner.prepare(backend, "m", str(binary), str(gguf))) == Params()
    assert tuner.flash("m", True) is True and tuner.cache_type("m") is None and tuner.extra_args("m", B13043) == []
    backend = SimpleNamespace(_gpu=lambda: gpu(8192))
    asyncio.run(tuner.prepare(backend, "m", str(binary), str(gguf)))
    tuner.failed("m", "the server crashed")
    assert ParamTuner(tmp_path).state(key_of("m", found))["good"] == {}       # rolled back, stored
    assert asyncio.run(tuner.prepare(backend, "m", str(binary), str(gguf))) == Params()
    tuner.force("m", Params(ubatch=2048))
    assert asyncio.run(tuner.prepare(backend, "m", str(binary), str(gguf))) == Params(ubatch=2048)


class TunedLlama:
    """A llama.cpp backend whose speed follows the forced option set (no process)."""
    _active = 0

    def __init__(self, tmp_path):
        self.binary_path, self.gguf = tmp_path / "llama-server", tmp_path / "w.gguf"
        self.binary_path.write_text("b13043")
        self.gguf.write_bytes(b"GGUF" + b"\2" * 64)
        self.param_tuner, self._server, self.stops = ParamTuner(tmp_path / "data"), None, 0
        self._settings = SimpleNamespace(flash_attn=True, extra_args=[])

    def binary(self):
        return str(self.binary_path)

    async def features(self, binary):
        return B13043

    async def profile(self, model):
        return SimpleNamespace(gguf_path=str(self.gguf), is_moe=False)

    async def _gpu(self):
        return SimpleNamespace(total_mb=8192)

    def _nvidia_count(self):
        return 1

    def _cache_type(self, model):
        return "q8_0"

    async def yield_to_chat(self, name, wait_s):
        self.stops += 1
        self._server = None

    async def chat_stream(self, model, messages, think=None, options=None):
        if self._server is None:
            self._server = await self.param_tuner.prepare(self, model, self.binary(), str(self.gguf))
        params, text = self._server, messages[0]["content"]
        if params.batch == 4096:
            raise RuntimeError("CUDA error: out of memory")
        decode = 20.0 * (1.2 if params.threads == 6 else 1.0)
        prefill = 400.0 * (1.3 if params.ubatch == 2048 else 1.0)
        answer = "391 noitarbilac ZX-81 kappa 4471 delta Mercury"
        if params.cache_type == "q4_0":
            decode, answer = decode * 1.5, "I am not sure."                  # faster, but the answers changed
        yield {"message": {"content": answer if len(text) < 200 else "x"}, "done": False}
        yield {"message": {"content": ""}, "done": True, "eval_count": 100, "eval_duration": int(100 / decode * 1e9),
               "prompt_new_tokens": 2000, "prompt_eval_duration": int(2000 / prefill * 1e9)}


def test_the_search_measures_one_change_at_a_time_and_keeps_only_real_gains(tmp_path, monkeypatch):
    from engine.llm.backends.llamacpp.calibration import probe
    from engine.llm.engines.calibration_params import ParamCalibration

    monkeypatch.setattr(probe, "core_counts", lambda: (8, 8))
    backend = TunedLlama(tmp_path)
    services = SimpleNamespace(llamacpp=backend, ollama=None)
    search = ParamCalibration(services)

    async def no_gpu_work():
        return None
    search._prepare = no_gpu_work
    summary = asyncio.run(search.run("m"))
    assert summary["ok"] and summary["settled"]
    verdicts = {item["params"]: item["verdict"] for item in summary["trials"]}
    assert verdicts["threads=6"] == "adopted" and verdicts["threads=8"] == "rejected"
    assert verdicts["threads=6,ubatch=2048"] == "adopted"
    assert verdicts["threads=6,ubatch=2048,batch=4096"] == "rejected"          # out of memory: unstable
    assert verdicts["threads=6,ubatch=2048,cache_type=q4_0"] == "rejected"     # faster but other answers
    assert summary["good"] == "threads=6,ubatch=2048" and len(summary["trials"]) <= param_space.MAX_TRIALS
    assert backend.param_tuner._forced == {} and backend._server is None       # the forced set dropped, stopped
    key = key_of("m", identity_of(backend.binary(), str(backend.gguf), 8192))
    assert ParamTuner(tmp_path / "data").state(key)["good"] == {"threads": 6, "ubatch": 2048}
    off = SimpleNamespace(llamacpp=SimpleNamespace(param_tuner=None))
    assert asyncio.run(ParamCalibration(off).run("m"))["why"] == "engines.param_autocalibration is off"


# --------------------------------------------------------------------------- #
# The router compared with CarlEgid's own manager
# --------------------------------------------------------------------------- #

class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class SwapLlama:
    """Loads cost 10 s for CarlEgid's own manager at every swap; the router keeps two models."""

    def __init__(self, clock, decode):
        self.clock, self.decode, self.router, self.held = clock, decode, None, []

    async def yield_to_chat(self, name, wait_s):
        self.held = []

    async def chat_stream(self, model, messages, think=None, options=None):
        if model not in self.held:
            self.clock.now += 10.0
            self.held = (self.held + [model])[-2:] if self.router is not None else [model]
        self.clock.now += 0.2
        yield {"message": {"content": "x"}, "done": False}
        decode = self.decode * (0.99 if self.router is not None else 1.0)
        yield {"message": {"content": ""}, "done": True, "eval_count": 96, "eval_duration": int(96 / decode * 1e9),
               "prompt_new_tokens": 50, "prompt_eval_duration": int(0.1e9)}


def test_the_comparison_measures_both_managers_through_the_same_path():
    clock = Clock()
    backend = SwapLlama(clock, 20.0)
    router = SimpleNamespace(loads=[], stop=lambda: asyncio.sleep(0))
    found = asyncio.run(router_compare.compare(backend, router, ("a", "b"), clock))
    own, routed = found["own"], found["router"]
    assert own["ok"] and routed["ok"] and own["swap_s"] == routed["swap_s"] == pytest.approx(10.2)
    assert own["back_s"] == pytest.approx(10.2) and routed["back_s"] == pytest.approx(0.2)
    assert found["verdict"] == "own" and "swap +0% shorter" in found["why"]   # the swap itself is no shorter
    assert backend.router is None                                             # put back
    better = dict(routed, swap_s=5.0)
    assert router_compare.verdict(own, better)[0] == "router"
    assert router_compare.verdict(own, dict(better, decode_tps=own["decode_tps"] * 0.9))[0] == "own"
    assert router_compare.verdict(own, {"ok": False, "error": "x"})[0] == "own"


def test_attach_sets_only_the_switches_on(tmp_path):
    from engine.core.settings.models import EnginesSettings
    from engine.llm.engines import throughput

    engines = EnginesSettings()
    assert not engines.throughput
    backend = SimpleNamespace(router=None, slot_planner=None, drafter_net=None, param_tuner=None)
    services = SimpleNamespace(settings=SimpleNamespace(engines=EnginesSettings(drafter_per_task=True),
                                                        paths=SimpleNamespace(data_dir=tmp_path)), llamacpp=backend)
    throughput.attach(services)
    assert backend.drafter_net is drafter_net and backend.router is backend.slot_planner is backend.param_tuner is None
    services.settings.engines = EnginesSettings(llamacpp_router=True, adaptive_parallel=True,
                                                param_autocalibration=True)
    assert services.settings.engines.throughput
    throughput.attach(services)
    assert {type(backend.router).__name__, type(backend.slot_planner).__name__,
            type(backend.param_tuner).__name__} == {"RouterHost", "SlotPlanner", "ParamTuner"}
