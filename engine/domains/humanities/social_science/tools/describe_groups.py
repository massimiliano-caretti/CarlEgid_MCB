"""The SocialDescribeGroupsTool tool."""

from __future__ import annotations


from engine.tools.framework.base import ToolContext, ToolResult

from engine.domains.humanities.social_science.tools.common import (
    OFFLINE_READ, TABLE_PATH, _SocialTool, _existing, _json, _names, name_list)


class SocialDescribeGroupsTool(_SocialTool):
    name = "social_describe_groups"
    read_only = True
    description = ("Describes the groups of a categorical variable (classes, clusters, any grouping) like SPAD / "
                   "FactoMineR catdes: categories over- and under-represented (Cla/Mod, Mod/Cla, Global, p, v-test), "
                   "numeric means compared (v-test), chi-square and Cramér's V of each variable with the groups. "
                   "Computed by CarlEgid's code (NumPy); reads the table, changes nothing. For factor analyses with "
                   "classes use social_factor_analysis classify=true.")
    input_schema = {"type": "object", "properties": {
        "path": TABLE_PATH,
        "group": {"type": "string", "description": "The grouping variable (rows where it is empty are left out)"},
        "categorical": name_list("Categorical variables to describe (unset: the first 30 other variables)"),
        "numeric": name_list("Numeric variables whose means are compared"),
        "labels": {"type": "boolean", "default": True, "description": "Value labels instead of codes"},
        "threshold": {"type": "number", "default": 2, "description": "Smallest |v-test| shown"}},
        "required": ["path", "group"]}
    annotations = OFFLINE_READ

    async def execute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.humanities.social_science import data, factorial

        dataset = await data.load(_existing(arguments, context), context, labels=arguments.get("labels", True))
        group = str(arguments.get("group") or "")
        if group not in dataset.columns:
            return ToolResult.failure(f"unknown group variable {group!r}")
        categorical = _names(arguments.get("categorical")) or [n for n in dataset.columns if n != group][:30]
        numeric = _names(arguments.get("numeric"))
        rows = [i for i, v in enumerate(dataset.columns[group]) if v is not None]
        columns = {n: [dataset.columns[n][i] for i in rows] for n in categorical + numeric if n in dataset.columns}
        unknown = [n for n in categorical + numeric if n not in dataset.columns]
        if unknown:
            return ToolResult.failure(f"unknown variables: {', '.join(unknown)}")
        result = factorial.describe_classes([dataset.columns[group][i] for i in rows], columns, categorical, numeric,
                                            threshold=_threshold(arguments.get("threshold")))
        return ToolResult(_json({"group": group, **result}))


def _threshold(value) -> float:
    """The v-test threshold: 2.0 when not given, a given 0 kept (it was replaced by 2.0) (review 2026-10-29)."""
    return 2.0 if value is None or value == "" else float(value)
