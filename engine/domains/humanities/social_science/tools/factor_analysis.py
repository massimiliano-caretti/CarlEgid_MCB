"""The SocialFactorAnalysisTool tool."""

from __future__ import annotations

from collections import Counter
from pathlib import Path

from engine.tools.framework.base import ToolContext, ToolResult

from engine.domains.humanities.social_science.tools.common import (
    OFFLINE_WRITE,
    TABLE_PATH,
    name_list,
    _SocialTool,
    _existing,
    _json,
    _names,
    _outputs,
    _require,
)


# --------------------------------------------------------------------------- #
# SPAD module
# --------------------------------------------------------------------------- #

def _top_points(points: list[dict], count: int = 25) -> list[dict]:
    """The categories / variables that contribute most to the first two axes (all when few)."""
    if len(points) <= count:
        return points
    def weight(point):
        contrib = point.get("contrib") or [0, 0]
        return sum(contrib[:2])
    return sorted(points, key=weight, reverse=True)[:count]


class SocialFactorAnalysisTool(_SocialTool):
    name = "social_factor_analysis"
    module = "spad"
    description = ("SPAD-like exploratory analysis of a table, computed: method=mca (categorical: eigenvalues, "
                   "Benzécri rates, categories with coordinates / contributions / cos2 / v-tests, supplementary "
                   "categories), pca (numeric), ca (crosstab of two variables); classify=true adds Ward classes and "
                   "their description (v-tests). engine=numpy (CarlEgid's code), r (FactoMineR + HCPC, needs R with "
                   "FactoMineR: availability see social_modules) or both (cross-check of the eigenvalues; mca / pca "
                   "only). Writes new files in the outputs folder: an SVG factor map, the individuals' classes CSV, "
                   "the R script and its data. Group description without a factor analysis: social_describe_groups.")
    input_schema = {"type": "object", "properties": {
        "path": TABLE_PATH,
        "method": {"type": "string", "enum": ["mca", "pca", "ca"], "default": "mca",
                   "description": "mca: categorical variables; pca: numeric; ca: crosstab of rows x columns"},
        "active": name_list("mca / pca: the active variables (required for them)"),
        "supplementary": name_list("mca / pca: supplementary variables (projected, not used to build the axes)"),
        "rows": {"type": "string", "description": "ca: row variable"},
        "columns": {"type": "string", "description": "ca: column variable"},
        "dims": {"type": "integer", "default": 5, "description": "Axes kept"},
        "classify": {"type": "boolean", "default": False, "description": "Add Ward classes of the individuals"},
        "k": {"type": "integer", "description": "Number of classes (unset or 0: suggested by the tree)"},
        "missing": {"type": "string", "enum": ["category", "drop"], "default": "category",
                    "description": "mca, NumPy engine: a missing answer as its own category, or the row dropped"},
        "engine": {"type": "string", "enum": ["numpy", "r", "both"], "default": "numpy",
                   "description": "Which implementation computes it (ca: numpy only)"}},
        "required": ["path"]}
    annotations = OFFLINE_WRITE

    async def execute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.humanities.social_science import data, factorial

        source = _existing(arguments, context)
        method = str(arguments.get("method") or "mca").lower()
        engine = str(arguments.get("engine") or "numpy")
        dims = int(arguments.get("dims") or 5)
        dataset = await data.load(source, context, labels=method != "pca")
        files: list[Path] = []
        if method == "ca":
            return self._ca(dataset, arguments, context, source, dims)
        active = _names(arguments.get("active"))
        supplementary = _names(arguments.get("supplementary"))
        if not active:
            return ToolResult.failure(f"give active variables; available: {', '.join(list(dataset.columns)[:80])}")
        result: dict = {"source": str(source)}
        analysis = None
        if engine in ("numpy", "both"):
            if method == "mca":
                analysis = factorial.mca(dataset.columns, active, supplementary, dims=dims,
                                         missing=str(arguments.get("missing") or "category"))
                key = "categories"
            elif method == "pca":
                analysis = factorial.pca(dataset.columns, active, supplementary, dims=dims)
                key = "variables"
            else:
                return ToolResult.failure("method: mca | pca | ca")
            public = factorial.public(analysis)
            public[key] = _top_points(public[key], 40)
            result["numpy"] = public
            files.append(self._map(context, source, method, analysis, key))
            if arguments.get("classify"):
                classes = factorial.classify(analysis, arguments.get("k"))
                kept = analysis["_rows"]
                description = factorial.describe_classes(
                    classes["labels"], {n: [dataset.columns[n][i] for i in kept] for n in active + supplementary},
                    active + supplementary if method == "mca" else [],
                    active + supplementary if method == "pca" else [])
                result["classes"] = {**{k: v for k, v in classes.items() if k != "labels"},
                                     "description": description}
                files.append(self._classes_file(context, source, kept, classes["labels"]))
        if engine in ("r", "both"):
            # engine=both: FactoMineR gets EXACTLY the individuals and categories NumPy analysed (it would impute the
            # missing values of a PCA and treat an empty MCA answer as missing), so the eigenvalues are comparable
            same = analysis["_rows"] if analysis is not None else None
            result["factominer"] = await self._factominer(context, dataset, source, method, active, supplementary,
                                                          dims, arguments, rows=same)
            files += result["factominer"].pop("_files", [])
            if analysis is not None and isinstance(result["factominer"].get("eig"), list):
                ours = [row["eigenvalue"] for row in result["numpy"]["eigenvalues"]]
                theirs = [float(row.get("eigenvalue", 0)) for row in result["factominer"]["eig"]]
                pairs = list(zip(ours, theirs))
                result["cross_check"] = {"eigenvalues_compared": len(pairs),
                                         "max_abs_difference": round(max((abs(a - b) for a, b in pairs),
                                                                         default=0.0), 6)}
        return ToolResult(_json(result), files=files)

    def _ca(self, dataset, arguments, context, source, dims) -> ToolResult:
        from engine.domains.humanities.social_science import factorial, svgplot

        rows_var, cols_var = str(arguments.get("rows") or ""), str(arguments.get("columns") or "")
        if rows_var not in dataset.columns or cols_var not in dataset.columns:
            return ToolResult.failure("ca: give rows and columns = two categorical variables of the table")
        pairs = [(str(a), str(b)) for a, b in zip(dataset.columns[rows_var], dataset.columns[cols_var])
                 if a is not None and b is not None]
        row_levels = sorted({a for a, _b in pairs})
        col_levels = sorted({b for _a, b in pairs})
        counts = Counter(pairs)
        table = [[counts[(a, b)] for b in col_levels] for a in row_levels]
        result = factorial.ca(table, row_levels, col_levels, dims=dims)
        points = [{"label": p["label"], "x": p["coord"][0], "y": p["coord"][1] if len(p["coord"]) > 1 else 0.0,
                   "group": rows_var} for p in result["rows"]] + \
                 [{"label": p["label"], "x": p["coord"][0], "y": p["coord"][1] if len(p["coord"]) > 1 else 0.0,
                   "group": cols_var} for p in result["columns"]]
        eig = result["eigenvalues"]
        chart = _outputs(context, f"{source.stem}_ca_map", ".svg")
        chart.write_text(svgplot.factor_map(points, title=f"CA {rows_var} x {cols_var}",
                                            x_label=f"Dim 1 ({eig[0]['percent']}%)",
                                            y_label=f"Dim 2 ({eig[1]['percent']}%)" if len(eig) > 1 else "Dim 2"),
                         encoding="utf-8")
        return ToolResult(_json({"source": str(source), "table": {"rows": row_levels, "columns": col_levels,
                                                                  "counts": table}, **result}), files=[chart])

    def _map(self, context, source, method, analysis, key) -> Path:
        from engine.domains.humanities.social_science import svgplot

        eig = analysis["eigenvalues"]
        points = [{"label": p["label"], "x": p["coord"][0], "y": p["coord"][1] if len(p["coord"]) > 1 else 0.0,
                   "group": p["label"].split("=")[0] if method == "mca" else ""}
                  for p in _top_points(analysis[key], 60)]
        points += [{"label": p["label"], "x": p["coord"][0], "y": p["coord"][1] if len(p["coord"]) > 1 else 0.0,
                    "supplementary": True} for p in analysis.get("supplementary_categories", [])
                   + analysis.get("supplementary_variables", [])]
        chart = _outputs(context, f"{source.stem}_{method}_map", ".svg")
        chart.write_text(svgplot.factor_map(points, title=f"{method.upper()} - {source.name}",
                                            x_label=f"Dim 1 ({eig[0]['percent']}%)",
                                            y_label=f"Dim 2 ({eig[1]['percent']}%)" if len(eig) > 1 else "Dim 2"),
                         encoding="utf-8")
        return chart

    def _classes_file(self, context, source, rows, labels) -> Path:
        out = _outputs(context, f"{source.stem}_classes", ".csv")
        out.write_text("row;class\n" + "".join(f"{row + 1};{label}\n" for row, label in zip(rows, labels)),
                       encoding="utf-8")
        return out

    async def _factominer(self, context, dataset, source, method, active, supplementary, dims, arguments,
                          rows: list[int] | None = None) -> dict:
        """FactoMineR's MCA / PCA. rows: the individuals NumPy kept (engine=both); their MCA missing answers are
        written as the NumPy "NA" category (read.csv takes only "" as missing), so both engines see the same table."""
        from engine.domains.humanities.social_science import data, factorial, rengine
        from engine.domains.humanities.social_science.runner import settings_of

        if method not in ("mca", "pca"):
            raise ValueError("engine=r runs MCA / PCA (CA is computed with engine=numpy)")
        problem = _require(context, ["rscript", "r_factominer", "r_jsonlite"])
        if problem:
            raise ValueError(problem)
        columns = {n: dataset.columns[n] for n in active + supplementary}
        if rows is not None:
            columns = {n: [values[i] for i in rows] for n, values in columns.items()}
            if method == "mca":
                columns = {n: [factorial.MISSING if factorial._category(v, "category") == factorial.MISSING else v
                               for v in values] for n, values in columns.items()}
        if method == "pca":           # numbers written "3.5": read.csv (dec=".") read "3,5" as a factor and PCA
            columns = {n: [v if factorial._number(v) is None else factorial._number(v) for v in values]
                       for n, values in columns.items()}               # aborted (review 2026-10-29)
        subset = data.Dataset(columns, [], str(source))
        table = data.write_csv(subset, _outputs(context, f"{source.stem}_{method}_data", ".csv"))
        parameters = {"data": str(table), "seed": int(settings_of(context).seed), "method": method.upper(),
                      "active": active, "supplementary": supplementary, "dims": dims, "scale": True,
                      "classify": bool(arguments.get("classify")), "k": int(arguments.get("k") or 0)}
        answer, script = await rengine.run_fixed(context, rengine.FACTOMINER_SCRIPT, parameters,
                                                 context.workspace / "outputs", f"{source.stem}_{method}_factominer",
                                                 [table], f"FactoMineR {method.upper()}")
        eig = [{"dim": i + 1, "eigenvalue": row.get("eigenvalue"),
                "percent": row.get("percentage of variance"),
                "cumulative": row.get("cumulative percentage of variance")}
               for i, row in enumerate(answer.get("eig") or [])]
        out = {"software": f"R FactoMineR {answer.get('factominer_version')}", "eig": eig,
               "variables": answer.get("variables"), "script": str(script), "_files": [script]}
        if "classes" in answer:
            out["k"] = answer.get("k")
            out["class_sizes"] = dict(sorted(Counter(answer["classes"]).items()))
            out["category_description"] = answer.get("category_description")
            out["quanti_description"] = answer.get("quanti_description")
            out["note"] = "HCPC: Ward + k-means consolidation"
        return out
