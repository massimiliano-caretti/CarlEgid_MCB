"""The BioStatsTool tool."""

from __future__ import annotations

import asyncio

from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.science.bioinformatics import tool_specs as specs

from engine.domains.science.bioinformatics.tools.common import OFFLINE, _BioTool, _answer, _args


class BioStatsTool(_BioTool):
    name = "bio_stats"
    read_only = True
    path_scope = None
    OPERATIONS = specs.STATS_OPERATIONS
    description = (
        "Statistics computed by CarlEgid's code (offline, writes nothing): p_adjust {p_values, method "
        "bonferroni|holm|hochberg|BH|BY} (as R p.adjust); kaplan_meier {times, events (1 event / 0 censored), "
        "groups} with medians and the log-rank test; sample_size {design two_means|one_mean|paired|two_proportions, "
        "alpha, power, effect_size | delta + sd | p1 + p2, two_sided, ratio} (normal approximation with the "
        "Guenther correction; Fleiss for proportions). args = the operation's keyword arguments, no others. The "
        "survival curves drawn: bio_analysis survival_plot."
    )
    input_schema = specs.args_schema(OPERATIONS, "bio_stats")
    operations = specs.STATS_SPECS
    annotations = OFFLINE

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        operation = str(arguments.get("operation") or "").strip().lower()
        if operation not in self.OPERATIONS:
            return ToolResult.failure(f"unknown operation {operation!r}: one of {', '.join(self.OPERATIONS)}")

        async def work():
            from engine.domains.science.bioinformatics import stats
            result = await asyncio.to_thread(getattr(stats, operation), **_args(arguments))
            return _answer(f"bio_stats {operation}", result, context)

        return await self.guarded(context, work)
