"""
The history grows the context before it is compacted (performance.grow_before_compaction, the owner 2026-11-21): live,
qwen3.5:9b (262k native) loaded with 32k compacted its chat at 32k, the context growing only for system prompt + tools
+ turn note. Now the window budget is the model's recommended maximum (<=14B 64k, never above its own) and a step whose
prompt does not fit the loaded context grows it; the context ring shows that maximum.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.agents.loop import context_growth
from engine.core.settings.models import OllamaSettings
from engine.llm.catalogue.model_registry import ModelInfo
from engine.llm.context.context_builder import ContextBuilder
from engine.llm.residency.memory_planner import ContextPolicy, MemoryPlanner, parse_quality_caps

NINE_B = ModelInfo(name="qwen3.5:9b", capabilities=["tools"], context_length=262144, parameter_size="9.0B",
                   size_bytes=6_900_000_000)
SMALL_NATIVE = ModelInfo(name="tiny:1b", capabilities=["tools"], context_length=32768, parameter_size="1.0B",
                         size_bytes=800_000_000)
BIG = ModelInfo(name="big:32b", capabilities=["tools"], context_length=131072 * 2, parameter_size="32B",
                size_bytes=20_000_000_000)


def planner(grow: bool = True) -> MemoryPlanner:
    caps = parse_quality_caps(OllamaSettings().context_caps)
    return MemoryPlanner(SimpleNamespace(), 16384, policy=ContextPolicy(quality_caps=caps, grow_history=grow))


def test_the_recommended_maximum_per_size_never_above_the_models_own():
    assert OllamaSettings().context_caps == {"14": 65536, "any": 131072}     # 64k up to 14B (4B included)
    assert planner().history_ceiling(NINE_B) == 65536
    assert planner().history_ceiling(SMALL_NATIVE) == 32768                  # its own maximum is smaller
    assert planner().history_ceiling(BIG) == 131072
    assert planner(grow=False).history_ceiling(NINE_B) == 0


def test_every_history_budget_is_on_the_ceiling():
    builder = ContextBuilder(16384)
    before = builder.history_budget(NINE_B, "system", 32768)
    builder.history_ceiling = planner().history_ceiling
    after = builder.history_budget(NINE_B, "system", 32768)
    assert after > before and after == builder.history_budget(NINE_B, "system", 65536)
    assert builder.history_budget(NINE_B, "system", 98304) > after          # a larger request context is kept
    builder.history_ceiling = planner(grow=False).history_ceiling
    assert builder.history_budget(NINE_B, "system", 32768) == before         # off: as before


class FakePlanner:
    def __init__(self, top: int):
        self.top, self.asked = top, []

    def history_ceiling(self, model):
        return self.top

    async def options_for(self, model, requested_ctx, min_ctx=0):
        self.asked.append(min_ctx)
        return {"num_ctx": max(min_ctx, 32768)}


def loop_with(top: int, options=None):
    events = []
    services = SimpleNamespace(memory_planner=FakePlanner(top), context_builder=ContextBuilder(16384))
    trace = SimpleNamespace(event=lambda kind, text, problem=False: events.append((kind, text)))
    return SimpleNamespace(_services=services, _config=SimpleNamespace(options=options or {}), _trace=trace), events


def history(tokens: int) -> list[dict]:
    return [{"role": "system", "content": "s"}, {"role": "user", "content": "parola " * tokens}]


def test_a_prompt_larger_than_the_loaded_context_grows_it_up_to_the_ceiling():
    loop, events = loop_with(65536)
    options = {"num_ctx": 32768, "num_predict": 2000}
    grown = asyncio.run(context_growth.fit(loop, NINE_B, options, history(30000), 8000, 4096))
    assert 32768 < grown["num_ctx"] <= 65536 and loop._services.memory_planner.asked
    assert "num_predict" not in grown or grown["num_predict"] > 2000      # the cap of the smaller context is gone
    assert events and events[0][0] == "context_grown"
    assert context_growth.ring_window(loop, NINE_B, grown) == 65536


def test_nothing_changes_when_it_fits_is_off_or_fixed_by_the_caller():
    loop, events = loop_with(65536)
    small = {"num_ctx": 32768}
    assert asyncio.run(context_growth.fit(loop, NINE_B, small, history(2000), 8000, 4096)) is small and not events
    off, _ = loop_with(0)
    assert asyncio.run(context_growth.fit(off, NINE_B, small, history(30000), 8000, 4096)) is small
    assert context_growth.ring_window(off, NINE_B, small) == 32768
    fixed, _ = loop_with(65536, options={"num_ctx": 8192})
    assert asyncio.run(context_growth.fit(fixed, NINE_B, small, history(30000), 8000, 4096)) is small


# --------------------------------------------------------------------------- #
# performance.grow_when_needed (forensics 2026-12-21, night trial ca0-new3arm): a growth is a reload + a full re-read
# --------------------------------------------------------------------------- #

def test_the_trial_prompts_no_longer_grow_but_a_real_overflow_still_does():
    from engine.agents.loop.common import required_context
    reply = 4096 + 800                     # coding step with write_file and the 800-token thinking budget
    extra = 4896 - 2560                    # the turn's reply reserve beyond a chat answer (already in `reserved`)
    # v2/06 step 10: ~20,846 estimated tokens at 32k grew to 36k (18,945 real); prompt + whole reply fit
    assert required_context(20846 + extra, reply_tokens=reply) == 36864                 # the old trigger
    assert context_growth.needed(20846 + extra, 32768, reply, extra) == 32768           # no reload now
    assert context_growth.needed(20846 + extra, 32768, reply, extra, only_when_needed=False) == 36864
    # a prompt that does not fit with its reply: grows, and with the working room (no reload at the next step)
    grown = context_growth.needed(29000 + extra, 32768, reply, extra)
    assert grown > 32768 and grown >= 29000 + reply + 5000


def test_the_setting_off_keeps_the_old_trigger():
    loop, events = loop_with(65536)
    loop._services.settings = SimpleNamespace(performance=SimpleNamespace(grow_when_needed=False))
    options = {"num_ctx": 32768}
    grown = asyncio.run(context_growth.fit(loop, NINE_B, options, history(11000), 2000, 4896, reply_reserved=2336))
    assert grown["num_ctx"] > 32768 and events
    loop2, events2 = loop_with(65536)
    kept = asyncio.run(context_growth.fit(loop2, NINE_B, options, history(11000), 2000, 4896, reply_reserved=2336))
    assert kept is options and not events2
