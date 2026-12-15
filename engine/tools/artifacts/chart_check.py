"""
chart_check: the readability verdict of a chart's colours (engine/assistant/artifacts/charts), read-only and local.

Input: the colours in the order their series are assigned, the background (default: the artifact theme's card), the
mode (light / dark, default from the background), which pairs must stay distinct (neighbours, or all for a scatter).
Output: each colour's contrast, the worst pair for normal vision and under protanopia / deuteranopia / tritanopia,
the problems and warnings, and a checked palette of the theme to use instead (plus its sequential and diverging
ramps). Measured with stated formulas (WCAG 2.x contrast, Machado 2009 simulation, OKLab Delta E): a simulation is a
model of colour-blind vision, not a test with people, and the result says so.
"""

from __future__ import annotations

from engine.tools.framework.base import Tool, ToolContext, ToolResult, path_list
from engine.tools.framework.definition import ToolAnnotations

MAX_COLOURS = 32
DISCLAIMER = ("Computed checks (WCAG 2.x contrast, Machado 2009 colour-blindness simulation, OKLab distance): a model "
              "of human vision, not a test with readers.")


class ChartCheckTool(Tool):
    name = "chart_check"
    group = "artifacts"
    read_only = True
    keyword_only = True
    description = ("Checks a chart's colours: contrast on the background, colour-blind distinguishability, at most "
                   "8 categories, no red/green alone. Gives a checked palette.")
    input_schema = {
        "type": "object",
        "properties": {
            "colors": {"type": "array", "items": {"type": "string"}, "description": "Series colours, in order"},
            "background": {"type": "string", "description": "Background; omitted: the theme's card"},
            "mode": {"type": "string", "enum": ["light", "dark"], "description": "Theme; omitted: from the background"},
            "pairs": {"type": "string", "enum": ["adjacent", "all"], "default": "adjacent",
                      "description": "all: scatter"},
        },
        "required": ["colors"],
    }
    annotations = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.assistant.artifacts.charts import check, colour, palette

        colours = path_list(arguments.get("colors") or arguments.get("colours"))
        if len(colours) == 1 and "," in colours[0] and not colours[0].lstrip().startswith(("rgb", "hsl")):
            colours = [part.strip() for part in colours[0].split(",") if part.strip()]
        if not colours:
            return ToolResult.failure("colors is required: the series colours in order, e.g. [\"#2a78d6\", \"#eb6834\"]")
        if len(colours) > MAX_COLOURS:
            return ToolResult.failure(f"{len(colours)} colours: at most {MAX_COLOURS} are checked")
        background = str(arguments.get("background") or "").strip() or None
        mode = str(arguments.get("mode") or "").strip().lower() or None
        if mode not in (None, *palette.MODES):
            return ToolResult.failure("mode: light or dark")
        try:
            if background:
                colour.parse(background)
        except colour.ColourError as error:
            return ToolResult.failure(f"background: {error}")
        verdict = check.check(colours, background, mode=mode, pairs=str(arguments.get("pairs") or "adjacent"))
        return ToolResult(report(verdict))


def report(verdict) -> str:
    """The verdict as the model and an MCP client read it."""
    from engine.assistant.artifacts.charts import check, palette

    lines = [f"Verdict: {'PASS' if verdict.ok else 'FAIL'} ({verdict.mode} mode, background {verdict.background}, "
             f"{verdict.pairs} pairs)"]
    if verdict.marks:
        lines.append("Contrast (marks need 3:1): " + ", ".join(
            f"{mark['colour']} {mark['contrast']:.2f}:1{'' if mark['ok'] else ' FAIL'}" for mark in verdict.marks))
    for worst in verdict.worst:
        lines.append(f"Worst pair, {worst['vision']}: {' / '.join(worst['colours'])} Delta E {worst['delta_e']} "
                     f"(at least {worst['needed']:g}) {worst['level'].upper()}")
    lines += [f"Problem: {problem}" for problem in verdict.problems]
    lines += [f"Warning: {warning}" for warning in verdict.warnings]
    count = min(max(len(verdict.colours), 1), check.MAX_CATEGORIES)
    suggested = check.suggest(count, verdict.mode, verdict.pairs)
    if not verdict.ok or verdict.warnings:
        surface = palette.surfaces(verdict.mode)["surface"]
        lines.append(f"Checked palette instead ({verdict.mode} theme, on its card {surface}): {', '.join(suggested)}")
        if len(suggested) < count:
            lines.append(f"Only {len(suggested)} colours stay distinct as {verdict.pairs} pairs: fold the other "
                         "series into \"Other\" or draw small multiples.")
        on_given = check.check(suggested, verdict.background, mode=verdict.mode, pairs=verdict.pairs)
        if not on_given.ok:
            lines.append(f"On {verdict.background} that palette fails too ({on_given.problems[0]}): use the theme's "
                         f"background, or a lighter / darker one.")
    lines.append(f"Sequential ({verdict.mode}): {', '.join(palette.sequential(verdict.mode))}")
    lines.append(f"Diverging ({verdict.mode}): {', '.join(palette.diverging(verdict.mode))}")
    lines.append(DISCLAIMER)
    return "\n".join(lines)
