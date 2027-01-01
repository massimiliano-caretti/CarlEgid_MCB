"""The SocialExportTool tool."""

from __future__ import annotations


from engine.tools.framework.base import ToolContext, ToolResult

from engine.domains.humanities.social_science.tools.common import (
    OFFLINE_WRITE, TABLE_PATH, _SocialTool, _existing, _names, _outputs, _require, name_list)


class SocialExportTool(_SocialTool):
    name = "social_export"
    description = ("Exports a data table to a NEW file in the outputs folder (the source is not changed, nothing is "
                   "overwritten): to=spad (semicolon CSV + a variable dictionary .txt, what SPAD imports), csv, or "
                   "sav / zsav / por (SPSS) and dta (Stata) with their labels, which need pyreadstat (availability: "
                   "see doctor). Optional variables subset.")
    input_schema = {"type": "object", "properties": {
        "path": TABLE_PATH,
        "to": {"type": "string", "enum": ["spad", "csv", "sav", "zsav", "por", "dta"], "description": "Target format"},
        "variables": name_list("Only these variables, in this order (unset: all)"),
        "labels": {"type": "boolean", "default": False,
                   "description": "Value labels instead of codes (spad / csv only)"}},
        "required": ["path", "to"]}
    annotations = OFFLINE_WRITE

    async def execute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.humanities.social_science import data

        source = _existing(arguments, context)
        target = str(arguments.get("to") or "")
        labelled = bool(arguments.get("labels")) and target in ("spad", "csv")
        dataset = await data.load(source, context, labels=labelled)
        wanted = _names(arguments.get("variables"))
        if wanted:
            unknown = [n for n in wanted if n not in dataset.columns]
            if unknown:
                return ToolResult.failure(f"unknown variables: {', '.join(unknown)}")
            dataset.columns = {n: dataset.columns[n] for n in wanted}
            dataset.variables = [v for v in dataset.variables if v.get("name") in wanted]
        if target in ("spad", "csv"):
            out = data.write_csv(dataset, _outputs(context, f"{source.stem}_{target}", ".csv"),
                                 ";" if target == "spad" else ",")
            files = [out]
            if target == "spad":
                dictionary = out.with_name(out.stem + "_dictionary.txt")
                dictionary.write_text(data.dictionary_text(dataset), encoding="utf-8")
                files.append(dictionary)
            return ToolResult(f"Written: {', '.join(str(f) for f in files)} ({dataset.rows} rows, "
                              f"{len(dataset.columns)} variables).", files=files)
        problem = _require(context, ["pyreadstat"])
        if problem:
            return ToolResult.failure(problem)
        out = _outputs(context, source.stem, f".{target}")
        await data.write_stat_file(dataset, out, target, context)
        return ToolResult(f"Written: {out} ({dataset.rows} rows, {len(dataset.columns)} variables, labels kept).",
                          files=[out])
