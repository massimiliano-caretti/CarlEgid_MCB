"""
RG-1 readable charts, the pure core (engine/assistant/artifacts/charts): colour arithmetic against known values,
the theme's palettes validated in both modes, the verdicts (contrast, colour-blind pairs, categories, red / green),
the decision a render path takes, the speed (a chart checked in < 2 ms), and the chart_check tool.
"""

from __future__ import annotations

import asyncio
import json
import time

import pytest

from engine.assistant.artifacts.charts import check, colour, palette

GREENS = ["#2e7d32", "#388e3c", "#43a047", "#4caf50", "#66bb6a"]       # five near-identical greens


# --------------------------------------------------------------------------- #
# Colour arithmetic
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("text,expected", [
    ("#fff", (255, 255, 255, 1.0)), ("#2A78D6", (42, 120, 214, 1.0)), ("#00000080", (0, 0, 0, 128 / 255)),
    ("rgb(10, 20, 30)", (10, 20, 30, 1.0)), ("rgba(10 20 30 / 50%)", (10, 20, 30, 0.5)),
    ("rgb(100%, 0%, 0%)", (255, 0, 0, 1.0)), ("hsl(120, 100%, 25%)", (0, 128, 0, 1.0)), ("red", (255, 0, 0, 1.0)),
])
def test_parse(text, expected):
    assert colour.parse(text) == pytest.approx(expected)


@pytest.mark.parametrize("bad", ["", "#12", "blue-ish", "rgb(1,2)", "url(x)", "var(--s1)"])
def test_parse_refuses_what_is_not_a_colour(bad):
    with pytest.raises(colour.ColourError, match="not a colour"):
        colour.parse(bad)


def test_wcag_contrast_known_values():
    assert colour.contrast((0, 0, 0), (255, 255, 255)) == pytest.approx(21.0)
    assert colour.contrast((255, 255, 255), (255, 255, 255)) == pytest.approx(1.0)
    assert colour.contrast(colour.rgb("#767676"), (255, 255, 255)) == pytest.approx(4.54, abs=0.01)   # AA grey


def test_oklab_round_trip_and_known_white():
    assert colour.oklab((255, 255, 255)) == pytest.approx((1.0, 0.0, 0.0), abs=1e-4)
    for hex_value in ("#2a78d6", "#bf8100", "#6250d6"):
        lightness, chroma, hue = colour.oklch(colour.rgb(hex_value))
        back = colour.from_oklch(lightness, chroma, hue)
        assert max(abs(a - b) for a, b in zip(back, colour.rgb(hex_value))) <= 1


def test_simulation_collapses_red_and_green_for_deuteranopia_only():
    red, green = colour.rgb("#ff0000"), colour.rgb("#00aa00")
    assert colour.delta_e(colour.simulate(red, "deuteranopia"), colour.simulate(green, "deuteranopia")) < 3
    assert colour.delta_e(colour.simulate(red, "tritanopia"), colour.simulate(green, "tritanopia")) > 20
    grey = colour.rgb("#808080")                     # a neutral stays neutral under every simulation
    for name in colour.DEFICIENCIES:
        assert colour.delta_e(colour.simulate(grey, name), colour.oklab(grey)) < 1.5


def test_alpha_is_composited_on_the_background():
    assert colour.over("#00000080", "#ffffff") == (127, 127, 127)


# --------------------------------------------------------------------------- #
# The theme's palettes (derived from kinds/theme.py) pass every check in both modes
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("mode", palette.MODES)
@pytest.mark.parametrize("surface", ["bg", "surface"])
def test_theme_categorical_palette_passes(mode, surface):
    verdict = check.check(palette.categorical(mode), palette.surfaces(mode)[surface], mode=mode)
    assert verdict.ok and not verdict.warnings, (verdict.problems, verdict.warnings)
    assert all(worst["delta_e"] >= check.TARGET_DELTA_E for worst in verdict.worst)


@pytest.mark.parametrize("mode", palette.MODES)
def test_theme_text_inks_read_on_both_backgrounds(mode):
    tokens = palette.surfaces(mode)
    for back in ("bg", "surface"):
        verdict = check.check([], tokens[back], mode=mode, text=[(tokens[ink], None, False)
                                                                  for ink in ("ink", "ink-2", "muted")])
        assert verdict.ok, verdict.problems


@pytest.mark.parametrize("mode", palette.MODES)
def test_sequential_and_diverging_ramps(mode):
    ramp = palette.sequential(mode, 7)
    lightness = [colour.oklch(colour.rgb(value))[0] for value in ramp]
    assert len(ramp) == 7 and len(set(ramp)) == 7
    assert lightness == sorted(lightness, reverse=(mode == "light"))     # the smallest value nearest the background
    diverging = palette.diverging(mode, 7)
    assert len(diverging) == 7 and diverging[3] == palette.surfaces(mode)["border"]
    assert colour.oklch(colour.rgb(diverging[3]))[1] < 0.02                # a neutral middle, never a hue
    assert diverging[0] == palette.categorical(mode)[0] and diverging[-1] == palette.categorical(mode)[7]


def test_scatter_capacity_is_measured_not_assumed():
    assert len(check.suggest(8, "light", "all")) == 3
    assert check.check(check.suggest(8, "dark", "all"), mode="dark", pairs="all").ok


# --------------------------------------------------------------------------- #
# Verdicts
# --------------------------------------------------------------------------- #

def test_five_near_identical_greens_fail():
    verdict = check.check(GREENS)
    assert not verdict.ok
    text = " | ".join(verdict.problems)
    assert "marks need 3:1" in text and "too alike" in text and "deuteranopia" in text
    normal = next(worst for worst in verdict.worst if worst["vision"] == "normal")
    assert normal["level"] == "fail" and normal["delta_e"] < 15


def test_more_than_eight_categories_fold_into_other():
    verdict = check.check(palette.categorical("light") + ["#444444"])
    assert any("at most 8" in problem and "Other" in problem for problem in verdict.problems)


def test_red_against_green_alone_is_refused():
    assert any("red against green" in problem for problem in check.check(["#d62728", "#2ca02c"]).problems)
    # the theme's own red and green are not neighbours, and its pink is not a red
    assert check.check(palette.categorical("light")).ok


def test_pie_ring_checks_the_last_slice_against_the_first():
    ring = ["#2a78d6", "#eb6834", "#2b7bd8"]
    assert check.check(ring).ok
    assert not check.check(ring, wrap=True).ok


def test_text_contrast_large_and_normal():
    verdict = check.check([], "#ffffff", text=[("#949494", None, True), ("#949494", None, False)])
    assert [item["ok"] for item in verdict.text] == [True, False]


def test_verdict_is_json_ready():
    assert json.loads(json.dumps(check.check(GREENS).as_dict()))["ok"] is False


# --------------------------------------------------------------------------- #
# The render paths' decision and its speed
# --------------------------------------------------------------------------- #

def test_readable_palette_keeps_good_colours_and_replaces_bad_ones():
    good = check.readable_palette(["#1f6fd1", "#c2410c"], 2)
    assert good.colours == ["#1f6fd1", "#c2410c"] and not good.replaced
    bad = check.readable_palette(GREENS, 5)
    assert bad.colours is None and bad.replaced
    assert any(reason.startswith("light theme:") for reason in bad.reasons)
    assert check.readable_palette([], 3).colours is None and not check.readable_palette([], 3).replaced
    assert check.readable_palette(["#1f6fd1"], 2).reasons == ["1 colours for 2 series"]
    # a colour must read on BOTH themes: a dark navy disappears on the dark card
    assert any(reason.startswith("dark theme:") for reason in check.readable_palette(["#123456"], 1).reasons)


def test_note_names_the_reasons_in_its_tooltip():
    html = check.note_html(["light theme: #4caf50 on #fcfcfb: contrast 2.71:1"])
    assert 'class="chart-note"' in html and "2.71:1" in html and 'data-t="' in html
    assert check.note_html([]) == ""


def test_a_chart_is_checked_in_under_2_ms():
    eight = palette.categorical("light")
    check.check(eight, pairs="all")                       # parsing cache warm, as on a real render
    runs, batches = 40, []
    for _ in range(5):                                    # its own CPU time, best batch: not the other programs' load
        started = time.thread_time()
        for _ in range(runs):
            check.check(eight, pairs="all")
            check.readable_palette(GREENS, 5)
        batches.append((time.thread_time() - started) / runs)
    each = min(batches)
    assert each < 0.002, f"{each * 1000:.2f} ms per chart"


# --------------------------------------------------------------------------- #
# The chart_check tool (read-only, keyword-only, on MCP by default)
# --------------------------------------------------------------------------- #

def _run(arguments: dict):
    from engine.tools.artifacts.chart_check import ChartCheckTool

    return asyncio.run(ChartCheckTool().run(arguments, None))


def test_tool_reports_failures_and_a_checked_palette():
    result = _run({"colors": GREENS})
    assert result.ok and result.output.startswith("Verdict: FAIL (light mode, background #fcfcfb")
    assert "Checked palette instead" in result.output and "#2a78d6" in result.output
    assert "not a test with readers" in result.output


def test_tool_dark_background_infers_the_mode_and_reads_a_comma_list():
    result = _run({"colors": "#3987e5, #d95926", "background": "#1a1a19"})
    assert result.output.startswith("Verdict: PASS (dark mode")


@pytest.mark.parametrize("arguments,message", [({"colors": []}, "colors is required"),
                                               ({"colors": ["#fff"], "mode": "sepia"}, "light or dark"),
                                               ({"colors": ["#fff"], "background": "nope"}, "background")])
def test_tool_failures_say_what_to_do(arguments, message):
    result = _run(arguments)
    assert not result.ok and message in result.output


def test_tool_declaration():
    from engine.core.settings import get_settings
    from engine.integrations.mcp_server import DEFAULT_TOOLS
    from engine.tools.artifacts.chart_check import ChartCheckTool
    from engine.tools.framework.catalogue import feature_of

    tool = ChartCheckTool()
    assert tool.read_only and tool.keyword_only and tool.definition().annotations.read_only_hint
    assert get_settings().agent.permissions["chart_check"] == "auto"
    assert "chart_check" in DEFAULT_TOOLS and feature_of(tool) == "core"


class _SameVector:
    async def embed(self, model, texts):
        return [[1.0, 0.0, 0.0] for _ in texts]


def _selected(text: str) -> list[str]:
    from engine.agents.tool_choice.tool_selector import ToolSelector
    from engine.tools.framework.registry import ToolRegistry

    selector = ToolSelector(ToolRegistry(), _SameVector(), "embed-model")
    return [tool.name for tool in asyncio.run(selector.select(text, computer_access=True, conversation_id="c1"))]


@pytest.mark.parametrize("text", ["is this palette colour-blind safe?", "la palette del grafico è leggibile?",
                                  "check the contrast of my chart colours", "colori per daltonici"])
def test_offered_by_keyword(text):
    assert "chart_check" in _selected(text)


@pytest.mark.parametrize("text", ["what's the weather tomorrow?", "paint the fence green"])
def test_not_offered_to_unrelated_turns(text):
    assert "chart_check" not in _selected(text)
