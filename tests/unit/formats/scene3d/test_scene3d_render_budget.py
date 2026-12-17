"""
The render time budget of a 3D scene (engine/formats/scene3d/render_budget.py), pure Python:
  - the cost model gives the measured numbers of docs/SCENE3D.md (and the live 16 s a frame at quality high);
  - a render that fits is left as it is; one that does not is degraded step by step, in this order, each with a
    note: fewer samples (never below the preview's), a smaller render scaled up on encode (never under 640 pixels
    wide), the faster denoiser, EEVEE instead of Cycles (on the GPU only), on twos, fewer seconds (the last resort);
    when even the shortest video does not fit, fits False;
  - the early abort: judged on the real frame times after the first, never on one slow frame;
  - the machine's measured speed folded into the model.
"""

from __future__ import annotations

import ast
import dataclasses
import re
from pathlib import Path

import pytest

from engine.formats.scene3d import render_budget as rb
from engine.formats.scene3d.render_budget import Setup, estimate, fit, frame_seconds, too_slow

# the live call of 2026-12-17: the goldfish bowl at quality high, Cycles on the GPU, 8 s
LIVE_HIGH = Setup(engine="cycles", device="GPU", quality="high", resolution="high", samples=64, seconds=8, fps=24,
                  transmissive=True)
STANDARD = dataclasses.replace(LIVE_HIGH, quality="standard", resolution="standard", samples=16)
CALL = 570.0                    # the 600 s ceiling less the reserve


def test_the_model_gives_the_measured_seconds_a_frame():
    eevee = dataclasses.replace(STANDARD, engine="eevee")
    assert frame_seconds(eevee) == pytest.approx(0.48, abs=0.01)
    for samples, measured in ((16, 1.65), (32, 3.1), (64, 5.8), (128, 11.0)):
        assert frame_seconds(dataclasses.replace(STANDARD, samples=samples)) == pytest.approx(measured, rel=0.08)
    assert frame_seconds(LIVE_HIGH) == pytest.approx(16.0, rel=0.05)              # the live render
    cpu = dataclasses.replace(STANDARD, device="CPU", transmissive=False)
    assert frame_seconds(dataclasses.replace(cpu, samples=64)) == pytest.approx(41, rel=0.05)
    assert frame_seconds(dataclasses.replace(cpu, samples=8, resolution="preview")) == pytest.approx(3.0, rel=0.08)


def test_the_default_samples_are_the_look_kits():
    look = (Path(rb.__file__).parent / "blender_side" / "kits" / "look.py").read_text(encoding="utf-8")
    for name, table in (("EEVEE_SAMPLES", rb.EEVEE_SAMPLES), ("CYCLES_SAMPLES", rb.CYCLES_CPU_SAMPLES)):
        assert ast.literal_eval(re.search(rf"^{name} = (\{{.*?\}})$", look, re.MULTILINE).group(1)) == table
    for quality, samples in rb.CYCLES_GPU_SAMPLES.items():
        assert re.search(rf'"{quality}": {{"samples": {samples},', look), quality


def test_a_render_that_fits_is_left_as_it_is():
    chosen = fit(STANDARD, CALL)                         # the gated live spec: 192 frames, about 6 minutes
    assert chosen.fits and chosen.setup == STANDARD and not chosen.notes
    assert 300 < chosen.estimate.total_s < CALL / rb.SAFETY


def test_the_live_high_render_is_degraded_samples_first_then_resolution():
    chosen = fit(LIVE_HIGH, CALL)
    assert chosen.fits and chosen.setup.engine == "cycles" and chosen.setup.seconds == 8
    assert (chosen.setup.samples, chosen.setup.rendered, chosen.setup.size) == (12, (1440, 810), (1920, 1080))
    assert chosen.notes == ("fewer samples to finish in time: Cycles on the GPU 64 -> 12",
                            "rendered at 1440x810 and scaled up to 1920x1080 to finish in time")
    assert chosen.estimate.total_s * rb.SAFETY <= CALL


def test_more_samples_are_kept_when_the_time_allows():
    chosen = fit(LIVE_HIGH, 2000)
    assert chosen.fits and chosen.setup.samples == 32 and chosen.setup.resolution == "high"


def test_then_eevee_then_twos_then_fewer_seconds():
    lowest = fit(LIVE_HIGH, 250)                             # Cycles down to 960x540 before EEVEE
    assert lowest.fits and lowest.setup.engine == "cycles" and lowest.setup.rendered == (960, 540)
    chosen = fit(STANDARD, 80)
    assert chosen.fits and chosen.setup.engine == "eevee" and chosen.setup.seconds == 8 and chosen.setup.step == 1
    assert chosen.notes[0].startswith("rendered with EEVEE instead of Cycles to finish in time")
    twos = fit(STANDARD, 50)
    assert twos.fits and twos.setup.step == 2 and twos.setup.seconds == 8
    assert twos.notes[-1] == "rendered on twos to finish in time: 12 pictures a second, each shown twice, so the " \
        "video keeps its 8 s"
    shorter = fit(STANDARD, 40)
    assert shorter.fits and shorter.setup.engine == "eevee" and rb.MIN_SECONDS <= shorter.setup.seconds < 8
    assert shorter.notes[-1].startswith("the video is shorter to finish in the time one call has: 8 s -> ")
    assert not any("keeps its" in note for note in shorter.notes)
    assert shorter.estimate.total_s * rb.SAFETY <= 40
    assert not fit(LIVE_HIGH, 10).fits                       # not even 2 s: nothing is started


def test_the_ladder_keeps_every_step_and_ends_on_the_cheapest():
    rungs = rb.ladder(STANDARD)
    costs = [frame_seconds(rung) / rung.step for rung in rungs]
    assert costs[-1] == min(costs) and rungs[-1].step == 2 and rungs[-1].engine == "eevee"
    assert [rung.engine for rung in rungs].index("eevee") > [rung.denoise for rung in rungs].index("fast")
    assert all(rung.rendered[0] >= rb.MIN_RENDER_WIDTH for rung in rungs)
    assert rb.ladder(dataclasses.replace(STANDARD, device="CPU"))[-1].engine == "cycles"      # never EEVEE for time
    assert all(rung.engine == "cycles" for rung in rb.ladder(STANDARD, can_eevee=False))


@pytest.mark.parametrize("available", [20, 40, 60, 90, 150, 250, 400, 570, 900, 1500, 3000])
@pytest.mark.parametrize("setup", [LIVE_HIGH, STANDARD, dataclasses.replace(STANDARD, engine="eevee"),
                                   dataclasses.replace(STANDARD, device="CPU"),
                                   dataclasses.replace(STANDARD, quality="preview", resolution="preview", samples=12)])
def test_never_below_the_floors_and_always_within_the_time(setup, available):
    chosen = fit(setup, available)
    assert chosen.setup.samples >= min(setup.samples, rb.SAMPLE_FLOOR[chosen.setup.key])
    assert chosen.setup.rendered[0] >= rb.MIN_RENDER_WIDTH or chosen.setup.scale == 100
    assert chosen.setup.size == setup.size                   # the video's own size never changes
    assert chosen.setup.seconds <= setup.seconds
    if chosen.fits:
        assert chosen.estimate.total_s * rb.SAFETY <= available
        assert chosen.setup.seconds >= rb.MIN_SECONDS
    if chosen.setup.seconds < setup.seconds:
        assert any("shorter" in note for note in chosen.notes)


def test_the_cpu_never_turns_into_eevee_and_a_preview_keeps_its_fewer_samples():
    cpu = fit(dataclasses.replace(STANDARD, device="CPU"), 300)
    assert cpu.setup.engine == "cycles" and cpu.setup.device == "CPU"
    preview = fit(dataclasses.replace(STANDARD, resolution="preview", quality="preview", samples=12), 40)
    assert preview.setup.samples <= 12 and not any("samples" in note for note in preview.notes)
    assert fit(LIVE_HIGH, 250, can_eevee=False).setup.engine == "cycles"


def test_frames_already_rendered_are_not_counted_again():
    resumed = dataclasses.replace(STANDARD, done=150)
    assert estimate(resumed).frames == 42 and estimate(resumed).total_s < estimate(STANDARD).total_s / 2


def test_the_early_abort_reads_the_real_pace():
    live = [20.0, 16.0, 16.2, 15.9]                           # the live render: 16 s a frame, 400 s left
    assert too_slow(live[:3], 189, 400) == ""                 # not judged before three frames after the first
    reason = too_slow(live, 188, 400, expected_s=5.0)
    assert "16.0 s a frame (estimated 5.0 s)" in reason and "188 frames left" in reason
    assert too_slow([3.0, 1.7, 1.6, 1.7, 1.6], 180, 400) == ""            # on pace: keep going
    assert too_slow([3.0, 1.7, 9.0, 1.6, 1.7, 1.6], 180, 400) == ""       # one slow frame never stops it
    assert too_slow([500.0], 191, 400).startswith("the first frame took 500 s")
    assert too_slow([20.0, 16.0, 16.0, 16.0], 0, 1) == ""                  # nothing left to render


def test_the_measured_speed_is_learned():
    factors = rb.calibrated({}, STANDARD, [3.0, 3.3, 3.3, 3.3])         # twice the model's 1.64 s
    assert factors["cycles/GPU"] == pytest.approx(2.0, rel=0.02)
    again = rb.calibrated(factors, STANDARD, [3.0, 1.64, 1.64, 1.64])
    assert again["cycles/GPU"] == pytest.approx(1.5, rel=0.02)           # half way back
    assert rb.calibrated({}, STANDARD, [3.0, 1.0]) == {}                  # too few frames to say
    assert rb.calibrated({}, STANDARD, [1, 1000, 1000, 1000])["cycles/GPU"] == rb.FACTOR_RANGE[1]
    slow = estimate(STANDARD, {"cycles/GPU": 2.0})
    assert slow.frame_s == pytest.approx(2 * estimate(STANDARD).frame_s)
    assert not fit(STANDARD, CALL, {"cycles/GPU": 2.0}).setup == STANDARD    # learned: it no longer fits as is
