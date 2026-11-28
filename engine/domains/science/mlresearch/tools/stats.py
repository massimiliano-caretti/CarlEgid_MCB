"""The MlStatsTool tool."""

from __future__ import annotations



from engine.core.i18n import msg
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import operations_input_schema

from engine.domains.science.mlresearch.tools import specs
from engine.domains.science.mlresearch.tools.common import ERRORS, _args, _result, _settings


# --------------------------------------------------------------------------- #
# ml_stats
# --------------------------------------------------------------------------- #

class MlStatsTool(DomainTool):
    name = "ml_stats"
    group = "science"
    read_only = True
    description = (
        "Statistics of ML results over seeds, computed by CarlEgid's code (deterministic: numpy, seeded resampling) "
        "instead of by the model: seeds (mean +- Student-t CI), paired (same seeds: paired t, Wilcoxon signed-rank, "
        "sign-flip permutation, bootstrap CI of the difference, Cohen's dz), unpaired (Welch t, permutation, "
        "bootstrap, Cohen's d), compare (every method against a baseline, Holm-corrected), seeds_needed (seeds a "
        "paired t test needs for a wanted power). Runs already in the registry: ml_runs compare. Each operation's "
        "arguments: find_tools 'ml_stats <operation>'. Returns the numbers (tests with a plain verdict); nothing written.")
    operations = specs.STATS_SPECS
    input_schema = operations_input_schema(operations, tool_name="ml_stats")
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        return msg("ML statistics: {operation}", operation=str(arguments.get("operation") or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.science.mlresearch import stats

        settings = _settings(context)
        operation = str(arguments.get("operation") or "")
        args = dict(_args(arguments))
        try:
            if operation == "seeds":
                data = stats.seeds(args["values"], float(args.get("confidence", settings.confidence)))
                if data["n_seeds"] < settings.default_seeds:   # the owner's number of seeds per configuration
                    data["seeds_to_run"] = settings.default_seeds - data["n_seeds"]
            elif operation in ("paired", "unpaired"):
                names = tuple(args.get("names") or ("A", "B"))[:2]
                data = getattr(stats, operation)(args["a"], args["b"], float(args.get("alpha", settings.alpha)),
                                                 float(args.get("confidence", settings.confidence)),
                                                 int(args.get("resamples", settings.bootstrap_resamples)),
                                                 int(args.get("seed", stats.DEFAULT_SEED)), names)
            elif operation == "compare":
                data = stats.compare(args["methods"], str(args["baseline"]), bool(args.get("paired", True)),
                                     float(args.get("alpha", settings.alpha)),
                                     float(args.get("confidence", settings.confidence)),
                                     int(args.get("resamples", settings.bootstrap_resamples)))
            elif operation == "seeds_needed":
                data = stats.seeds_needed(float(args["sd_difference"]), float(args["delta"]),
                                          float(args.get("alpha", settings.alpha)), float(args.get("power", 0.8)))
            else:
                return ToolResult.failure("operation: seeds, paired, unpaired, compare or seeds_needed")
        except ERRORS as exc:
            return ToolResult.failure(f"not computed: {exc}")
        return _result(f"ml_stats {operation}", data)
