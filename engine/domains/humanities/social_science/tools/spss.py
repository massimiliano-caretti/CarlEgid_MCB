"""The SocialSpssTool tool."""

from __future__ import annotations

from pathlib import Path

from engine.tools.framework.base import ToolContext, ToolResult, truncate
from engine.tools.framework.operations import OperationSpec

from engine.domains.humanities.social_science.tools.common import (
    MAX_RESULT_CHARS,
    OFFLINE_WRITE,
    flat_schema,
    name_list,
    _SocialTool,
    _existing,
    _names,
    _outputs,
    _path,
    _read_text,
    _require,
)


# --------------------------------------------------------------------------- #
# SPSS module
# --------------------------------------------------------------------------- #

_EXTRA_FORMATS = ["html", "pdf", "odt", "csv", "spv"]
_STEP = {"type": "object", "properties": {      # what spss.step_lines reads
    "procedure": {"type": "string", "description": "frequencies, descriptives, crosstabs, t-test, oneway (anova), "
                                                   "correlations, regression, logistic, factor, reliability (alpha), "
                                                   "npar, recode, compute"},
    "variables": name_list("Variables of the procedure"),
    "rows": name_list("crosstabs: row variables"), "columns": name_list("crosstabs: column variables"),
    "group": name_list("t-test / oneway / npar: the grouping variable"),
    "levels": {"type": "array", "items": {"type": ["number", "string"]},
               "description": "t-test independent / npar mann-whitney, kruskal-wallis: the two group values "
                              "(t-test, mann-whitney unset: [1, 2])"},
    "kind": {"type": "string", "enum": ["independent", "paired", "one-sample"], "default": "independent",
             "description": "t-test kind"},
    "with": name_list("t-test paired / npar wilcoxon: the second variables"),
    "test_value": {"type": "number", "default": 0, "description": "t-test one-sample: the test value"},
    "method": {"type": "string", "enum": ["pearson", "spearman"], "default": "pearson",
               "description": "correlations"},
    "dependent": name_list("regression / logistic: the dependent variable"),
    "predictors": name_list("regression / logistic: the predictors"),
    "test": {"type": "string", "enum": ["mann-whitney", "m-w", "kruskal-wallis", "k-w", "wilcoxon", "friedman",
                                        "chisquare", "chi-square"], "description": "npar: the test"},
    "rotation": {"type": "string", "enum": ["varimax", "quartimax", "equamax", "promax", "norotate"],
                 "default": "varimax", "description": "factor"},
    "extraction": {"type": "string", "enum": ["pc", "paf", "principal axis"], "default": "pc",
                   "description": "factor: principal components or principal axis factoring"},
    "factors": {"type": "integer", "description": "factor: number of factors (unset: eigenvalue over 1)"},
    "rules": {"type": "array", "items": {"type": "string"},
              "description": "recode: rules like \"(1 thru 3=1)\", \"(ELSE=SYSMIS)\""},
    "into": name_list("recode: new target variables (unset: recode in place)"),
    "target": name_list("compute: the variable computed"),
    "expression": {"type": "string", "description": "compute: one expression"}},
    "required": ["procedure"]}
_SYNTAX_SOURCE = {
    "data": {"type": "string", "description": ".sav / .zsav / .por / .csv / .tsv / .txt opened by the syntax "
                                              "(required with steps; CSV column names must be valid SPSS names)"},
    "steps": {"type": "array", "items": _STEP, "description": "The procedures, in order (instead of syntax)"},
    "syntax": {"type": "string", "description": "SPSS syntax text (instead of steps; a GET line for data is added "
                                                "when it has none)"},
    "syntax_path": {"type": "string", "description": "An existing .sps (instead of steps or syntax)"},
    "title": {"type": "string", "description": "steps: the TITLE of the syntax"},
}

def _csv_variables(path: Path) -> list[tuple[str, str]]:
    """Names and SPSS formats of a CSV's columns (F for numbers, A<width> for text)."""
    from engine.domains.humanities.social_science.data import from_csv_text
    from engine.domains.humanities.social_science.factorial import _number
    from engine.domains.humanities.social_science.spss import NAME

    dataset = from_csv_text(_read_text(path), str(path), 5000)
    result = []
    for name, values in dataset.columns.items():
        if not NAME.match(name):
            raise ValueError(f"column {name!r} is not a valid SPSS variable name: rename it first")
        valid = [v for v in values if v is not None]
        if valid and all(_number(v) is not None for v in valid):
            decimals = max((len(str(v).replace(",", ".").split(".")[1]) for v in valid
                            if "." in str(v).replace(",", ".")), default=0)
            result.append((name, f"F{min(max(8, decimals + 6), 40)}.{min(decimals, 16)}"))
        else:
            width = max((len(str(v).encode("utf-8")) for v in valid), default=8)
            result.append((name, f"A{min(max(width, 1), 32767)}"))
    return result


class SocialSpssTool(_SocialTool):
    name = "social_spss"
    module = "spss"
    description = ("SPSS syntax and GNU PSPP (headless): action=syntax writes a .sps from steps or from your syntax "
                   "text; action=run writes it (or takes syntax_path) and runs it with PSPP when installed "
                   "(availability: social_modules), returning the text output and the errors with their lines "
                   "(syntax with HOST / ERASE is refused); action=read_output reads .spv (needs pspp-output), "
                   ".html / .htm or .txt / .lst output. Files written are new ones in the outputs folder; the data "
                   "is not changed. Procedures PSPP lacks: compute them with social_run_r. Arguments per action: "
                   "find_tools 'social_spss <action>'.")
    path_arguments = ("data", "syntax_path", "path")
    operations = {
        "syntax": OperationSpec("Write a .sps (nothing runs)", {"type": "object", "properties": _SYNTAX_SOURCE}),
        "run": OperationSpec("Write the .sps and run it with PSPP", {"type": "object", "properties": {
            **_SYNTAX_SOURCE,
            "formats": {"type": ["array", "string"], "items": {"type": "string", "enum": _EXTRA_FORMATS},
                        "description": "Extra output files next to the text output, which is made in any case (a "
                                       "list, or one comma-separated string)"}}}),
        "read_output": OperationSpec("Read an output file", {"type": "object", "properties": {
            "path": {"type": "string", "description": "The output: .spv, .html / .htm, .txt / .lst"}},
            "required": ["path"]}),
    }
    operation_key = "action"
    input_schema = flat_schema(operations)
    annotations = OFFLINE_WRITE

    async def execute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.humanities.social_science import spss

        action = str(arguments.get("action") or "")
        if action == "read_output":
            return await self._read_output(arguments, context)
        if action not in ("syntax", "run"):
            return ToolResult.failure("action: syntax | run | read_output")
        data_path = _path(arguments, context, "data")
        readable = []
        if arguments.get("syntax_path"):
            script = _existing(arguments, context, "syntax_path")
            text = _read_text(script)
            readable.append(script.parent)
        elif str(arguments.get("syntax") or "").strip():
            text = str(arguments["syntax"])
            if data_path is not None and "GET " not in text.upper() and "IMPORT " not in text.upper():
                text = "\n".join(spss.data_lines(str(data_path), _csv_variables(data_path)
                                                 if data_path.suffix.lower() in (".csv", ".tsv", ".txt") else None)) \
                    + "\n" + text
        else:
            if data_path is None or not data_path.is_file():
                return ToolResult.failure("give data (the .sav / .csv file) and steps, or syntax")
            csv_vars = _csv_variables(data_path) if data_path.suffix.lower() in (".csv", ".tsv", ".txt") else None
            text = spss.build_syntax(str(data_path), list(arguments.get("steps") or []),
                                     title=str(arguments.get("title") or ""), csv_variables=csv_vars)
        if data_path is not None:
            readable.append(data_path)
        stem = (data_path.stem if data_path else "analysis") + "_syntax"
        out = _outputs(context, stem, ".sps")
        out.write_text(text, encoding="utf-8")
        if action == "syntax":
            return ToolResult(f"Syntax written to {out} (runs in PSPP and SPSS):\n\n{truncate(text, 12_000)}",
                              files=[out])
        unsafe = spss.unsafe_commands(text)
        if unsafe:
            return ToolResult.failure(f"Refused: the syntax contains {', '.join(unsafe)} (runs a shell command / "
                                      "deletes a file). Remove it; the syntax was saved to " + str(out))
        problem = _require(context, ["pspp"])
        if problem:
            return ToolResult.failure(problem + f"\nThe syntax is saved in {out}: it runs in SPSS as it is.")
        text_out = out.with_name(out.stem + "_output.txt")
        extra = [out.with_name(out.stem + f"_output.{fmt}") for fmt in _names(arguments.get("formats"))
                 if fmt in spss.OUTPUT_FORMATS and fmt != "txt"]
        run = await spss.run_pspp(context, out, [text_out, *extra], readable)
        files = [out] + [Path(f) for f in run["files"]]
        errors = [m for m in run["messages"] if m["level"] == "error"]
        head = (f"PSPP ran {out.name} (exit {run['code']}); {len(errors)} error(s)."
                + (" Timed out." if run["timed_out"] else ""))
        if errors:
            lines = text.splitlines()
            head += "\nErrors (line: command -> message):\n" + "\n".join(
                f"- {m['line']}: {lines[m['line'] - 1].strip()[:120] if 0 < m['line'] <= len(lines) else ''} -> "
                f"{m['text']}" for m in errors[:20])
            head += ("\nWhere PSPP says a procedure is not implemented, say so and compute it in R "
                     "(social_run_r).")
        output = run["text"] or run["console"]
        return ToolResult(truncate(f"{head}\n\nOutput ({text_out.name}):\n{output}", MAX_RESULT_CHARS), files=files)

    async def _read_output(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.humanities.social_science import spss
        from engine.domains.humanities.social_science.formats import _html_text

        source = _existing(arguments, context)
        suffix = source.suffix.lower()
        if suffix == ".spv":
            problem = _require(context, ["pspp_output"])
            if problem:
                return ToolResult.failure(problem)
            target = _outputs(context, source.stem, ".txt")
            text = await spss.convert_spv(context, source, target)
            return ToolResult(truncate(f"{source.name} as text ({target}):\n{text}", MAX_RESULT_CHARS), files=[target])
        if suffix in (".html", ".htm"):
            return ToolResult(truncate(_html_text(_read_text(source), MAX_RESULT_CHARS), MAX_RESULT_CHARS))
        if suffix in (".txt", ".lst"):
            return ToolResult(truncate(_read_text(source), MAX_RESULT_CHARS))
        return ToolResult.failure("read_output: .spv, .html or .txt (Excel exports: social_read_data)")
