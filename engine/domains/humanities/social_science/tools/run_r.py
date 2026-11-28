"""The SocialRunRTool tool."""

from __future__ import annotations


from engine.tools.framework.base import ToolContext, ToolResult, truncate
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.humanities.social_science.tools.common import (
    MAX_RESULT_CHARS,
    name_list,
    _SocialTool,
    _existing,
    _names,
    _outputs,
    _require,
)


# --------------------------------------------------------------------------- #
# Statistics module (R, jamovi, JASP, LimeSurvey)
# --------------------------------------------------------------------------- #

class SocialRunRTool(_SocialTool):
    name = "social_run_r"
    module = "statistics"
    description = ("Runs R code (sandboxed, network off, fixed seed) for what the other tools do not cover: SEM / "
                   "CFA with lavaan, power and sample size with pwr (G*Power equivalents), jamovi analyses with jmv, "
                   "psych, Spearman correlations... The packages must be installed in the user's R (availability: "
                   "social_modules). The script is saved as a new file in the outputs folder; the console output is "
                   "returned (an R error ends the call with its message; socialscience.timeout_s limits the run). "
                   "Read data with haven::read_sav / read.csv using the paths given in `data`.")
    path_arguments = ("data",)
    input_schema = {"type": "object", "properties": {
        "code": {"type": "string", "description": "The R code (a set.seed line is added first unless it sets one)"},
        "data": name_list("Files the code reads (made readable in the sandbox)"),
        "name": {"type": "string", "default": "analysis", "description": "File name stem of the saved script"}},
        "required": ["code"]}
    annotations = ToolAnnotations(open_world_hint=False)

    async def execute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.humanities.social_science import rengine
        from engine.domains.humanities.social_science.runner import settings_of

        code = str(arguments.get("code") or "")
        if not code.strip():
            return ToolResult.failure("give the R code")
        problem = _require(context, ["rscript"])
        if problem:
            return ToolResult.failure(problem)
        files = [_existing({"p": p}, context, "p") for p in _names(arguments.get("data"))]
        script = _outputs(context, str(arguments.get("name") or "analysis"), ".R")
        script.write_text(rengine.seeded(code, int(settings_of(context).seed)), encoding="utf-8")
        output = await rengine.run_script(context, script, [], files, f"R {script.name}")
        return ToolResult(truncate(f"R script: {script}\n\n{output}", MAX_RESULT_CHARS), files=[script])
