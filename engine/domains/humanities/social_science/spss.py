"""
SPSS syntax, run headless with GNU PSPP (the same .sps runs in the user's SPSS).

  build_syntax(data, steps)   a .sps file from a structured request: GET FILE / IMPORT / GET DATA (CSV), then the
                              procedures asked (frequencies, descriptives, crosstabs with chi-square, t-tests, one-way
                              ANOVA, correlations, regression, factor analysis, reliability / Cronbach's alpha,
                              nonparametric tests, recode, compute) with names checked
  unsafe_commands(syntax)     the commands refused before a run: HOST (runs a shell), ERASE (deletes a file)
  parse_messages(output)      PSPP's errors / warnings with their line ("file.sps:12.1-12.9: error: ...")
  run_pspp(...)               `pspp file.sps -o out.txt [-o out.html|pdf]` in the sandbox (network off), the text
                              output read back
  convert_spv(...)            an SPSS viewer file (.spv) as text with `pspp-output convert`

What PSPP lacks (e.g. GLM repeated measures details, some post-hoc tests, mixed models) is said by PSPP itself as an
error: the agent then says so and runs the equivalent in R.
"""

from __future__ import annotations

import csv
import io
import re
import shutil
from pathlib import Path

NAME = re.compile(r"^[A-Za-z@#$][\w.@#$]{0,63}$")
MESSAGE = re.compile(r"^(?P<file>[^:\n]*\.sps):(?P<line>\d+)(?:\.\d+)?(?:-[\d.]+)?:\s*(?P<level>error|warning|note):"
                     r"\s*(?P<text>.*)$", re.MULTILINE)
# commands can be abbreviated to their first three letters (HOS, ERA): those forms are refused too
UNSAFE = re.compile(r"^\s*(HOS(?:T)?|ERA(?:SE?)?)\b", re.IGNORECASE | re.MULTILINE)
OUTPUT_FORMATS = ("txt", "html", "pdf", "odt", "csv", "spv")


class SyntaxRequestError(ValueError):
    pass


def _names(values, what: str) -> list[str]:
    names = [values] if isinstance(values, str) else list(values or [])
    names = [str(n).strip() for n in names if str(n).strip()]
    bad = [n for n in names if not NAME.match(n)]
    if bad:
        raise SyntaxRequestError(f"{what}: not valid SPSS variable names: {', '.join(bad)}")
    return names


def _need(step: dict, key: str, what: str) -> list[str]:
    names = _names(step.get(key), what)
    if not names:
        raise SyntaxRequestError(f"{step.get('procedure')}: give {key}")
    return names


def _quote(path: str) -> str:
    return "'" + str(path).replace("'", "''") + "'"


def _number(value) -> str:
    text = str(value).strip()
    if re.fullmatch(r"-?\d+(\.\d+)?", text):
        return text
    return _quote(text)


def csv_dialect(path: str) -> tuple[str, bool]:
    """(delimiter, decimal comma) of a delimited file: one delimiter sniffed from its start, and whether its numbers
    are written "3,5". "," is the default when the file cannot be read."""
    try:
        with open(path, encoding="utf-8-sig", errors="replace") as handle:
            sample = handle.read(20_000)
    except OSError:
        return ",", False
    try:
        delimiter = csv.Sniffer().sniff(sample, delimiters=";,\t|").delimiter
    except csv.Error:
        delimiter = ","
    comma = delimiter != "," and any(re.fullmatch(r"\s*-?\d+,\d+\s*", cell)
                                     for row in csv.reader(io.StringIO(sample), delimiter=delimiter) for cell in row)
    return delimiter, comma


def data_lines(data: str, csv_variables: list[tuple[str, str]] | None = None) -> list[str]:
    """The commands that open the data: .sav/.zsav GET FILE, .por IMPORT FILE, .csv GET DATA (names + formats)."""
    suffix = Path(data).suffix.lower()
    if suffix in (".sav", ".zsav"):
        return [f"GET FILE={_quote(data)}."]
    if suffix == ".por":
        return [f"IMPORT FILE={_quote(data)}."]
    if suffix in (".csv", ".txt", ".tsv"):
        if not csv_variables:
            raise SyntaxRequestError("a CSV needs its variables (name and format)")
        # one sniffed delimiter, not ";," (which split the decimal "3,5" of a ";" file into two cells), and
        # SET DECIMAL=COMMA for numbers written "3,5" (review 2026-10-29)
        delimiter, comma = ("\t", False) if suffix == ".tsv" else csv_dialect(data)
        delimiter = "\\t" if delimiter == "\t" else delimiter
        variables = "\n    ".join(f"{name} {fmt}" for name, fmt in csv_variables)
        return [*(["SET DECIMAL=COMMA."] if comma else []),
                f"GET DATA /TYPE=TXT /FILE={_quote(data)} /ARRANGEMENT=DELIMITED /DELCASE=LINE",
                f"  /FIRSTCASE=2 /DELIMITERS=\"{delimiter}\" /QUALIFIER='\"'",
                f"  /VARIABLES=\n    {variables}.", "EXECUTE."]
    raise SyntaxRequestError(f"data format not opened by PSPP syntax: {suffix} (use .sav, .zsav, .por or .csv)")


def step_lines(step: dict) -> list[str]:
    procedure = str(step.get("procedure") or "").strip().lower().replace("_", "-")
    if procedure == "frequencies":
        return [f"FREQUENCIES /VARIABLES={' '.join(_need(step, 'variables', 'frequencies'))}",
                "  /STATISTICS=MEAN MEDIAN MODE STDDEV MINIMUM MAXIMUM."]
    if procedure == "descriptives":
        return [f"DESCRIPTIVES /VARIABLES={' '.join(_need(step, 'variables', 'descriptives'))}",
                "  /STATISTICS=MEAN STDDEV MIN MAX SKEWNESS KURTOSIS."]
    if procedure == "crosstabs":
        rows, columns = _need(step, "rows", "crosstabs"), _need(step, "columns", "crosstabs")
        return [f"CROSSTABS /TABLES={' '.join(rows)} BY {' '.join(columns)}",
                "  /STATISTICS=CHISQ PHI CC", "  /CELLS=COUNT ROW COLUMN EXPECTED."]
    if procedure in ("t-test", "ttest"):
        kind = str(step.get("kind") or "independent").lower()
        if kind == "independent":
            group = _need(step, "group", "t-test")[0]
            levels = list(step.get("levels") or [1, 2])
            if len(levels) != 2:
                raise SyntaxRequestError("t-test: levels must be the two values of the group variable")
            return [f"T-TEST /GROUPS={group}({_number(levels[0])},{_number(levels[1])})",
                    f"  /VARIABLES={' '.join(_need(step, 'variables', 't-test'))}."]
        if kind == "paired":
            first, second = _need(step, "variables", "t-test"), _need(step, "with", "t-test")
            return [f"T-TEST PAIRS={' '.join(first)} WITH {' '.join(second)} (PAIRED)."]
        if kind == "one-sample":
            return [f"T-TEST /TESTVAL={float(step.get('test_value') or 0):g}",
                    f"  /VARIABLES={' '.join(_need(step, 'variables', 't-test'))}."]
        raise SyntaxRequestError("t-test kind: independent | paired | one-sample")
    if procedure in ("oneway", "anova"):
        group = _need(step, "group", "oneway")[0]
        return [f"ONEWAY /VARIABLES={' '.join(_need(step, 'variables', 'oneway'))} BY {group}",
                "  /STATISTICS=DESCRIPTIVES HOMOGENEITY", "  /POSTHOC=TUKEY BONFERRONI."]
    if procedure == "correlations":
        method = str(step.get("method") or "pearson").lower()
        variables = " ".join(_need(step, "variables", "correlations"))
        if method == "spearman":
            # SPSS syntax; PSPP 2.0 answers "not yet implemented": the agent then computes it in R
            return [f"NONPAR CORR /VARIABLES={variables} /PRINT=SPEARMAN TWOTAIL SIG."]
        return [f"CORRELATIONS /VARIABLES={variables} /PRINT=TWOTAIL SIG."]
    if procedure == "regression":
        dependent = _need(step, "dependent", "regression")[0]
        predictors = _need(step, "predictors", "regression")
        return [f"REGRESSION /VARIABLES={' '.join([dependent] + predictors)}",
                f"  /DEPENDENT={dependent}", "  /METHOD=ENTER",
                "  /STATISTICS=COEFF R ANOVA CI(95)."]
    if procedure == "logistic":
        dependent = _need(step, "dependent", "logistic")[0]
        return [f"LOGISTIC REGRESSION {dependent} WITH {' '.join(_need(step, 'predictors', 'logistic'))}",
                "  /PRINT=CI(95)."]
    if procedure == "factor":
        rotation = str(step.get("rotation") or "varimax").upper()
        if rotation not in ("VARIMAX", "QUARTIMAX", "EQUAMAX", "PROMAX", "NOROTATE"):
            raise SyntaxRequestError("factor rotation: varimax | quartimax | equamax | promax | norotate")
        extraction = "PAF" if str(step.get("extraction") or "pc").lower() in ("paf", "principal axis") else "PC"
        criteria = f"FACTORS({int(step['factors'])})" if step.get("factors") else "MINEIGEN(1)"
        return [f"FACTOR /VARIABLES={' '.join(_need(step, 'variables', 'factor'))}",
                f"  /EXTRACTION={extraction} /ROTATION={rotation}", f"  /CRITERIA={criteria}",
                "  /PRINT=INITIAL EXTRACTION ROTATION KMO UNIVARIATE", "  /PLOT=EIGEN."]
    if procedure in ("reliability", "alpha"):
        return [f"RELIABILITY /VARIABLES={' '.join(_need(step, 'variables', 'reliability'))}",
                "  /MODEL=ALPHA /SUMMARY=TOTAL."]
    if procedure in ("npar", "nonparametric"):
        test = str(step.get("test") or "").lower()
        variables = " ".join(_need(step, "variables", "npar tests"))
        if test in ("mann-whitney", "m-w", "kruskal-wallis", "k-w"):
            group = _need(step, "group", "npar tests")[0]
            levels = list(step.get("levels") or ([1, 2] if test in ("mann-whitney", "m-w") else []))
            if len(levels) != 2:
                raise SyntaxRequestError("npar tests: levels = the lowest and highest group value")
            keyword = "M-W" if test in ("mann-whitney", "m-w") else "K-W"
            return [f"NPAR TESTS /{keyword}={variables} BY {group} ({_number(levels[0])},{_number(levels[1])})."]
        if test == "wilcoxon":
            return [f"NPAR TESTS /WILCOXON={variables} WITH {' '.join(_need(step, 'with', 'wilcoxon'))} (PAIRED)."]
        if test == "friedman":
            return [f"NPAR TESTS /FRIEDMAN={variables}."]
        if test in ("chisquare", "chi-square"):
            return [f"NPAR TESTS /CHISQUARE={variables}."]
        raise SyntaxRequestError("npar test: mann-whitney | kruskal-wallis | wilcoxon | friedman | chisquare")
    if procedure == "recode":
        source = _need(step, "variables", "recode")
        rules = [str(rule).strip() for rule in step.get("rules") or []]
        if not rules or any(not re.fullmatch(r"\([^()]*=[^()]*\)", rule) for rule in rules):
            raise SyntaxRequestError("recode rules: like \"(1 thru 3=1)\", \"(ELSE=SYSMIS)\"")
        into = _names(step.get("into"), "recode into")
        line = f"RECODE {' '.join(source)} {' '.join(rules)}" + (f" INTO {' '.join(into)}" if into else "") + "."
        return [line, "EXECUTE."]
    if procedure == "compute":
        target = _need(step, "target", "compute")[0]
        expression = str(step.get("expression") or "").strip().rstrip(".")
        if not expression or "\n" in expression:
            raise SyntaxRequestError("compute: give one expression")
        return [f"COMPUTE {target} = {expression}.", "EXECUTE."]
    raise SyntaxRequestError(
        f"unknown procedure {procedure!r}: frequencies, descriptives, crosstabs, t-test, oneway, correlations, "
        "regression, logistic, factor, reliability, npar, recode, compute")


def build_syntax(data: str, steps: list[dict], *, title: str = "", csv_variables=None) -> str:
    if not steps:
        raise SyntaxRequestError("no procedure asked")
    lines = ["* Written by CarlEgid (social-science agent): runs in PSPP and in SPSS.",
             *([f"TITLE {_quote(title[:60])}."] if title else []), *data_lines(data, csv_variables), ""]
    for step in steps:
        lines += step_lines(step) + [""]
    return "\n".join(lines).rstrip() + "\n"


def unsafe_commands(syntax: str) -> list[str]:
    return sorted({"HOST" if match.group(1).upper().startswith("HOS") else "ERASE" for match in UNSAFE.finditer(syntax)})


def parse_messages(output: str) -> list[dict]:
    """
    The messages of the console and of the .txt output, each once. The same message can be wrapped at a different
    width in the two (the width left after the file path): one text is then the start of the other, and the longer
    one is kept.
    """
    messages: list[dict] = []
    for m in MESSAGE.finditer(output):
        line, level, text = int(m.group("line")), m.group("level"), " ".join(m.group("text").split())
        same = next((message for message in messages if message["line"] == line and message["level"] == level
                     and (message["text"].startswith(text) or text.startswith(message["text"]))), None)
        if same is None:
            messages.append({"line": line, "level": level, "text": text})
        elif len(text) > len(same["text"]):
            same["text"] = text
    return messages


def pspp_path() -> str:
    from engine.core.platform.program_paths import which

    return str(which("pspp") or shutil.which("pspp") or "")


def pspp_output_path() -> str:
    from engine.core.platform.program_paths import which

    return str(which("pspp-output") or shutil.which("pspp-output") or "")


async def run_pspp(context, syntax_path: Path, outputs: list[Path], readable: list[Path]) -> dict:
    """Runs a .sps; {"code", "text" (the .txt output), "messages", "files", "console"}."""
    from engine.domains.humanities.social_science.runner import run_program

    program = pspp_path()
    argv = [program, str(syntax_path)]
    for path in outputs:
        argv += ["-o", str(path)]
    run = await run_program(context, argv, readable=[syntax_path, *readable], label=f"PSPP {syntax_path.name}",
                            cwd=syntax_path.parent)
    text_file = next((p for p in outputs if p.suffix == ".txt"), None)
    text = text_file.read_text(encoding="utf-8", errors="replace") if text_file and text_file.is_file() else ""
    messages = parse_messages(run.output + "\n" + text)
    return {"code": run.code, "timed_out": run.timed_out, "text": text, "messages": messages,
            "files": [str(p) for p in outputs if p.is_file()], "console": run.output.strip()[-4000:]}


async def convert_spv(context, source: Path, target: Path) -> str:
    from engine.domains.humanities.social_science.runner import run_program

    run = await run_program(context, [pspp_output_path(), "convert", str(source), str(target)], readable=[source],
                            label=f"pspp-output {source.name}")
    if run.code != 0 or not target.is_file():
        raise ValueError(f"pspp-output could not read {source.name}: {run.output.strip()[-800:]}")
    return target.read_text(encoding="utf-8", errors="replace")
