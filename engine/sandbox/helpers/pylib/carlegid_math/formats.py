"""
File formats of mathematics, read and written.

Read: LaTeX .tex (math environments extracted), MathML (.mml / .mathml / <math> in XML), Jupyter .ipynb, MATLAB /
Octave .m scripts and .mat data (scipy.io; v7.3 through h5py), Mathematica .nb / .wl (text: input cells), Maple .mw
(XML: input regions), GeoGebra .ggb (zip with geogebra.xml: objects and commands), wxMaxima .wxm / Maxima .mac,
SageMath .sage, Julia .jl, Lean .lean, SMT-LIB .smt2 (statements listed), optimisation models .mps (parsed into
c / A / b / bounds) and .lp (sections listed), OEIS b-files (the sequence), CSV data (numeric columns).

Write (into the outputs folder, never overwriting): LaTeX documents, Jupyter notebooks (reproducible: the code
cells recompute every result), GeoGebra constructions (.ggb), TikZ / pgfplots and Asymptote figures of a function,
LP models (.lp and .mps), and plain source files of the CAS formats (.m, .mac, .wxm, .jl, .sage, .lean, .smt2).
Every written file is read back as the check.
"""

from __future__ import annotations

import csv
import io
import json
import os
import re
import zipfile
from xml.etree import ElementTree

from carlegid_math import operation
from carlegid_math.core import MathLabError, Result, expr, numbers, sympy
from carlegid_math.plots import free_path

MAX_TEXT = 400_000
MATH_ENVIRONMENTS = re.compile(r"\\begin\{(equation\*?|align\*?|gather\*?|multline\*?|eqnarray\*?)\}(.*?)"
                               r"\\end\{\1\}|\\\[(.*?)\\\]|\$\$(.*?)\$\$|(?<![\\$])\$([^$]+?)\$", re.S)
SOURCE_SUFFIXES = {".m": "MATLAB / Octave", ".mac": "Maxima", ".wxm": "wxMaxima", ".jl": "Julia", ".sage": "SageMath",
                   ".lean": "Lean 4", ".smt2": "SMT-LIB 2", ".wl": "Wolfram Language", ".py": "Python"}
DEFINITIONS = {
    ".m": r"^\s*function\b.*", ".jl": r"^\s*function\b.*|^\s*\w+\(.*\)\s*=.*", ".sage": r"^\s*def\b.*",
    ".lean": r"^\s*(theorem|lemma|def|example|instance|structure|inductive)\b.*",
    ".smt2": r"^\s*\((declare-fun|declare-const|define-fun|assert|check-sat|get-model)\b.*",
    ".mac": r".*:=.*", ".wxm": r".*:=.*", ".wl": r".*:=.*"}


def _text(path: str) -> str:
    with open(path, "rb") as handle:
        data = handle.read(MAX_TEXT + 1)
    return data[:MAX_TEXT].decode("utf-8", errors="replace")


def _latex_formulas(text: str) -> list[str]:
    found = []
    for match in MATH_ENVIRONMENTS.finditer(text):
        body = next(g for g in match.groups()[1:] if g)
        found.append(" ".join(body.split()))
    return found


def _try_latex(formula: str):
    try:
        from sympy.parsing.latex import parse_latex

        return sympy().sstr(parse_latex(formula))
    except Exception:                           # antlr4 missing or a formula outside the parser's grammar
        return None


def read_mps(text: str) -> dict:
    """Free-format MPS -> {"objective", "c", "A_ub", "b_ub", "A_eq", "b_eq", "bounds", "variables", "rows"}."""
    section, rows, columns, rhs, bounds, objective = "", {}, {}, {}, {}, None
    order = []
    for raw in text.splitlines():
        if not raw.strip() or raw.startswith("*"):
            continue
        if not raw[0].isspace():
            section = raw.split()[0].upper()
            continue
        parts = raw.split()
        if section == "ROWS":
            kind, name = parts[0].upper(), parts[1]
            if kind == "N" and objective is None:
                objective = name
            elif kind != "N":
                rows[name] = kind
        elif section == "COLUMNS":
            if "MARKER" in raw.upper():
                continue
            variable = parts[0]
            if variable not in columns:
                columns[variable] = {}
                order.append(variable)
            for row, value in zip(parts[1::2], parts[2::2]):
                columns[variable][row] = float(value)
        elif section == "RHS":
            for row, value in zip(parts[1::2], parts[2::2]):
                rhs[row] = float(value)
        elif section == "BOUNDS":
            kind, variable = parts[0].upper(), parts[2]
            value = float(parts[3]) if len(parts) > 3 else None
            low, high = bounds.get(variable, (0.0, None))
            if kind == "UP":
                high = value
            elif kind == "LO":
                low = value
            elif kind == "FX":
                low = high = value
            elif kind == "FR":
                low, high = None, None
            elif kind == "MI":
                low = None
            bounds[variable] = (low, high)
    c = [columns[v].get(objective, 0.0) for v in order]
    A_ub, b_ub, A_eq, b_eq = [], [], [], []
    for row, kind in rows.items():
        coefficients = [columns[v].get(row, 0.0) for v in order]
        value = rhs.get(row, 0.0)
        if kind == "L":
            A_ub.append(coefficients)
            b_ub.append(value)
        elif kind == "G":
            A_ub.append([-a for a in coefficients])
            b_ub.append(-value)
        else:
            A_eq.append(coefficients)
            b_eq.append(value)
    return {"objective": objective, "variables": order, "c": c, "A_ub": A_ub, "b_ub": b_ub, "A_eq": A_eq,
            "b_eq": b_eq, "bounds": [list(bounds.get(v, (0.0, None))) for v in order], "rows": rows}


@operation("formats", "read a mathematics file (.tex, MathML, .ipynb, .m, .mat, .nb, .wl, .mw, .ggb, .wxm, .mac, "
                      ".sage, .jl, .lean, .smt2, .mps, .lp, OEIS b-file, .csv): formulas, cells, objects, data")
def read_math_file(args: dict, ctx) -> Result:
    """path"""
    path = str(args.get("path") or "")
    if not os.path.isfile(path):
        raise MathLabError(f"{path} is not a file")
    suffix = os.path.splitext(path)[1].lower()
    name = os.path.basename(path).lower()
    data: dict = {"file": path, "format": suffix or name}
    result = Result(value=data, method="format reader")
    if suffix == ".tex":
        text = _text(path)
        formulas = _latex_formulas(text)
        data["formulas"] = formulas[:200]
        data["count"] = len(formulas)
        parsed = [p for p in (_try_latex(f) for f in formulas[:20]) if p]
        if parsed:
            data["sympy_forms"] = parsed
        result.check("formulas counted by a second scan (balanced delimiters)", len(formulas) >= text.count("\\begin{equation")
                     , f"{len(formulas)} formulas")
    elif suffix in (".mml", ".mathml") or (suffix == ".xml" and "<math" in _text(path)):
        root = ElementTree.fromstring(_text(path))
        blocks = [el for el in root.iter() if el.tag.split("}")[-1] == "math"] or [root]
        data["formulas"] = [" ".join("".join(b.itertext()).split()) for b in blocks][:200]
        data["count"] = len(blocks)
        result.check("well-formed XML", True, f"{len(blocks)} <math> blocks")
    elif suffix == ".ipynb":
        notebook = json.loads(_text(path))
        cells = notebook.get("cells", [])
        data["cells"] = [{"type": c.get("cell_type"), "source": "".join(c.get("source", ""))[:2000]} for c in cells[:200]]
        data["kernel"] = notebook.get("metadata", {}).get("kernelspec", {}).get("name")
        data["formulas"] = [f for c in cells if c.get("cell_type") == "markdown"
                            for f in _latex_formulas("".join(c.get("source", "")))][:100]
        result.check("nbformat structure (cells list)", isinstance(cells, list), f"{len(cells)} cells")
    elif suffix == ".mat":
        try:
            from scipy.io import loadmat

            content = loadmat(path, squeeze_me=True)
            variables = {k: v for k, v in content.items() if not k.startswith("__")}
            source = "scipy.io.loadmat (MAT v4-v7.2)"
        except NotImplementedError:              # MAT v7.3 = HDF5
            import h5py

            with h5py.File(path, "r") as handle:
                variables = {k: handle[k][()] for k in handle.keys() if hasattr(handle[k], "shape")}
            source = "h5py (MAT v7.3)"
        import numpy as np

        summary = {}
        for key, value in variables.items():
            array = np.asarray(value)
            entry = {"shape": list(array.shape), "dtype": str(array.dtype)}
            if array.size <= 50 and array.dtype.kind in "iufb":
                entry["values"] = array.tolist()
            summary[key] = entry
        data["variables"] = summary
        result.method = source
        result.check("every variable has a shape and a type", all("shape" in v for v in summary.values()),
                     f"{len(summary)} variables")
    elif suffix == ".ggb":
        with zipfile.ZipFile(path) as archive:
            xml = archive.read("geogebra.xml").decode("utf-8", errors="replace")
        root = ElementTree.fromstring(xml)
        objects = []
        for element in root.iter("element"):
            entry = {"type": element.get("type"), "label": element.get("label")}
            coords = element.find("coords")
            if coords is not None:
                entry["coords"] = {k: float(v) for k, v in coords.attrib.items()}
            objects.append(entry)
        commands = [{"name": c.get("name"), "input": [dict(i.attrib) for i in c.findall("input")],
                     "output": [dict(o.attrib) for o in c.findall("output")]} for c in root.iter("command")]
        expressions = [dict(e.attrib) for e in root.iter("expression")]
        data.update({"objects": objects, "commands": commands, "expressions": expressions})
        result.check("geogebra.xml parsed", True, f"{len(objects)} objects, {len(commands)} commands, "
                                                  f"{len(expressions)} expressions")
    elif suffix == ".mw":
        root = ElementTree.fromstring(_text(path))
        inputs = [" ".join("".join(el.itertext()).split()) for el in root.iter()
                  if el.tag.split("}")[-1] in ("Input", "Text-field") and "".join(el.itertext()).strip()]
        data["regions"] = inputs[:200]
        result.check("Maple worksheet XML parsed", True, f"{len(inputs)} regions")
    elif suffix == ".nb":
        text = _text(path)
        inputs = re.findall(r'Cell\[\s*(?:BoxData\[)?(.*?)\]?,\s*"Input"', text, re.S)
        data["input_cells"] = [" ".join(i.split())[:500] for i in inputs[:100]]
        result.check("input cells found", bool(inputs) if "Input" in text else None, f"{len(inputs)} cells")
    elif suffix == ".mps":
        model = read_mps(_text(path))
        data["model"] = model
        result.check("every row has a sense and every column a name", all(k in "LGE" for k in model["rows"].values()),
                     f"{len(model['variables'])} variables, {len(model['rows'])} constraints")
        result.notes.append("MPS always MINIMISES (a maximisation is stored with the objective negated): pass c / "
                            "A_ub / b_ub / A_eq / b_eq / bounds to linear_program or integer_program")
    elif suffix == ".lp":
        text = _text(path)
        sections = re.findall(r"^\s*(maximi[sz]e|minimi[sz]e|max|min|subject to|such that|st|s\.t\.|bounds|"
                              r"general|generals|binary|binaries|end)\b", text, re.I | re.M)
        data["sections"] = sections
        data["text"] = text[:4000]
        result.check("LP sections found", bool(sections), ", ".join(sections))
        result.notes.append("CPLEX LP text: solve with HiGHS (highspy) through run_python, or rewrite as c / A / b")
    elif re.match(r"b\d{6}\.txt$", name):            # OEIS b-file, e.g. b000045.txt
        terms = []
        for line in _text(path).splitlines():
            line = line.split("#")[0].strip()
            if line:
                parts = line.split()
                if len(parts) >= 2:
                    terms.append((int(parts[0]), int(parts[1])))
        data["offset"] = terms[0][0] if terms else None
        data["terms"] = [t[1] for t in terms[:1000]]
        data["count"] = len(terms)
        consecutive = all(b[0] == a[0] + 1 for a, b in zip(terms, terms[1:]))
        result.check("indices consecutive (OEIS b-file)", consecutive, f"{len(terms)} terms")
    elif suffix == ".csv":
        text = _text(path)
        rows = list(csv.reader(io.StringIO(text)))
        header = rows[0] if rows else []
        columns = {}
        for k, title in enumerate(header):
            values = []
            for row in rows[1:]:
                try:
                    values.append(float(row[k]))
                except (ValueError, IndexError):
                    pass
            if values:
                columns[title] = {"count": len(values), "min": min(values), "max": max(values),
                                  "mean": sum(values) / len(values)}
        data.update({"columns": header, "numeric": columns, "rows": len(rows) - 1})
        result.check("numeric summary", bool(columns) or None, f"{len(columns)} numeric columns")
    elif suffix in SOURCE_SUFFIXES:
        text = _text(path)
        pattern = DEFINITIONS.get(suffix)
        data["language"] = SOURCE_SUFFIXES[suffix]
        data["lines"] = text.count("\n") + 1
        if pattern:
            data["definitions"] = [line.strip()[:200] for line in re.findall(pattern, text, re.M)][:200]
        data["text"] = text[:6000]
        if suffix == ".wxm":
            data["input_cells"] = re.findall(r"/\* \[wxMaxima: input\s+start \] \*/\n(.*?)\n/\* \[wxMaxima: input\s+end",
                                             text, re.S)[:100]
        result.check("source read", True, f"{data['lines']} lines")
        result.notes.append(f"run it with the {SOURCE_SUFFIXES[suffix]} program through math_cas (when installed)")
    else:
        raise MathLabError(f"unsupported format {suffix or name}")
    return result


def _latex_document(title: str, blocks: list) -> str:
    lines = [r"\documentclass{article}", r"\usepackage{amsmath,amssymb}", r"\begin{document}"]
    if title:
        lines.append(rf"\section*{{{title}}}")
    for block in blocks:
        if isinstance(block, dict) and block.get("equation"):
            lines += [r"\begin{equation}", str(block["equation"]), r"\end{equation}"]
        else:
            lines.append(str(block.get("text") if isinstance(block, dict) else block))
            lines.append("")
    lines.append(r"\end{document}")
    return "\n".join(lines) + "\n"


def _notebook(cells: list) -> dict:
    out = []
    for cell in cells:
        kind = cell.get("type", "code")
        source = str(cell.get("source", ""))
        entry = {"cell_type": "markdown" if kind == "markdown" else "code", "metadata": {}, "source": source}
        if entry["cell_type"] == "code":
            entry.update({"execution_count": None, "outputs": []})
        out.append(entry)
    return {"cells": out, "metadata": {"kernelspec": {"name": "python3", "display_name": "Python 3",
                                                      "language": "python"},
                                       "language_info": {"name": "python"}}, "nbformat": 4, "nbformat_minor": 5}


def _ggb(commands: list[str]) -> bytes:
    """A GeoGebra file whose construction is a list of input-bar commands (GeoGebra evaluates them on load)."""
    root = ElementTree.Element("geogebra", {"format": "5.0", "app": "classic"})
    construction = ElementTree.SubElement(root, "construction", {"title": "", "author": "CarlEgid"})
    for text in commands:
        text = str(text).strip()
        label, _sep, definition = text.partition("=")
        label = label.strip()
        bare = re.sub(r"\(.*\)$", "", label)
        if not definition or not re.match(r"^[A-Za-z][\w']*$", bare):
            raise MathLabError(f"write each GeoGebra command as 'label = definition': {text}")
        ElementTree.SubElement(construction, "expression", {"label": bare, "exp": text if "(" in label else
                                                             definition.strip()})
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("geogebra.xml", ElementTree.tostring(root, encoding="unicode"))
    return buffer.getvalue()


def _samples(args: dict) -> list[tuple[float, float]]:
    import numpy as np

    sp = sympy()
    x = sp.Symbol("x")
    f = expr(args.get("expression"), ["x"])
    a, b = numbers(args.get("x_range") or [-3, 3], "x_range")
    g = sp.lambdify(x, f, "numpy")
    xs = np.linspace(a, b, int(args.get("points") or 101))
    ys = np.broadcast_to(np.asarray(g(xs), dtype=float), xs.shape)
    return [(float(u), float(v)) for u, v in zip(xs, ys) if np.isfinite(v)]


def _exact(value) -> str:
    """A model coefficient written with every digit (the shortest text that reads back as the same float)."""
    return repr(float(value))


def write_lp(data: dict) -> str:
    """CPLEX LP text of a linear program (c, A_ub, b_ub, A_eq, b_eq, bounds, maximize, integer)."""
    c = numbers(data["c"], "c")
    names = [f"x{i + 1}" for i in range(len(c))]

    def linear(coefficients):
        return " ".join(f"{'+' if float(v) >= 0 else '-'} {_exact(abs(float(v)))} {n}"
                        for v, n in zip(coefficients, names) if float(v)) or "0"

    lines = ["Maximize" if data.get("maximize") else "Minimize", f" obj: {linear(c)}", "Subject To"]
    for k, (row, b) in enumerate(zip(data.get("A_ub") or [], data.get("b_ub") or [])):
        lines.append(f" c{k + 1}: {linear(row)} <= {_exact(b)}")
    for k, (row, b) in enumerate(zip(data.get("A_eq") or [], data.get("b_eq") or [])):
        lines.append(f" e{k + 1}: {linear(row)} = {_exact(b)}")
    lines.append("Bounds")
    for name, bound in zip(names, data.get("bounds") or [[0, None]] * len(c)):
        low, high = bound
        lines.append(f" {'-inf' if low is None else _exact(low)} <= {name} <= {'+inf' if high is None else _exact(high)}")
    if data.get("integer"):
        lines += ["General", " " + " ".join(names)]
    lines.append("End")
    return "\n".join(lines) + "\n"


def write_mps(data: dict) -> str:
    c = numbers(data["c"], "c")
    names = [f"x{i + 1}" for i in range(len(c))]
    sign = -1 if data.get("maximize") else 1
    rows = [("L", f"c{k + 1}", row, b) for k, (row, b) in enumerate(zip(data.get("A_ub") or [], data.get("b_ub") or []))]
    rows += [("E", f"e{k + 1}", row, b) for k, (row, b) in enumerate(zip(data.get("A_eq") or [], data.get("b_eq") or []))]
    lines = ["NAME          CarlEgid", "ROWS", " N  obj"] + [f" {kind}  {name}" for kind, name, _r, _b in rows]
    lines.append("COLUMNS")
    for j, name in enumerate(names):
        lines.append(f"    {name}  obj  {_exact(sign * c[j])}")
        for _kind, row_name, row, _b in rows:
            if float(row[j]):
                lines.append(f"    {name}  {row_name}  {_exact(row[j])}")
    lines.append("RHS")
    for _kind, row_name, _row, b in rows:
        lines.append(f"    rhs  {row_name}  {_exact(b)}")
    lines.append("BOUNDS")
    for name, (low, high) in zip(names, data.get("bounds") or [[0, None]] * len(c)):
        if low is None and high is None:
            lines.append(f" FR bnd  {name}")
            continue
        if low is None:
            lines.append(f" MI bnd  {name}")
        elif low != 0:
            lines.append(f" LO bnd  {name}  {_exact(low)}")
        if high is not None:
            lines.append(f" UP bnd  {name}  {_exact(high)}")
    lines.append("ENDATA")
    return "\n".join(lines) + "\n"


@operation("formats", "write a mathematics file into the outputs folder: LaTeX document, Jupyter notebook, GeoGebra "
                      "construction (.ggb), TikZ / Asymptote figure of a function, LP / MPS model, or a CAS source "
                      "file (.m, .mac, .wxm, .jl, .sage, .lean, .smt2); read back as the check")
def write_math_file(args: dict, ctx) -> Result:
    """kind ('tex' | 'ipynb' | 'ggb' | 'tikz' | 'asy' | 'lp' | 'mps' | 'm' | 'mac' | 'wxm' | 'jl' | 'sage' | 'lean' |
    'smt2'), filename, and: blocks + title (tex: texts and {"equation": "..."}), cells (ipynb: [{type, source}]),
    commands (ggb: ['A = (1, 2)', 'c = Circle(A, 2)', 'f(x) = x^2']), expression + x_range (tikz / asy),
    c / A_ub / b_ub / A_eq / b_eq / bounds / maximize / integer (lp / mps), content (source files)"""
    kind = str(args.get("kind") or "").lower().lstrip(".")
    stem = str(args.get("filename") or "mathematics")
    result = Result(method=f"{kind} writer")
    if kind == "tex":
        text = _latex_document(str(args.get("title") or ""), list(args.get("blocks") or []))
        path = free_path(ctx.outputs, stem, "tex")
        with open(path, "x", encoding="utf-8") as handle:
            handle.write(text)
        equations = sum(1 for b in args.get("blocks") or [] if isinstance(b, dict) and b.get("equation"))
        back = _latex_formulas(_text(path))
        result.check("equations read back from the file", len(back) == equations, f"{len(back)} equations")
    elif kind == "ipynb":
        notebook = _notebook(list(args.get("cells") or []))
        path = free_path(ctx.outputs, stem, "ipynb")
        with open(path, "x", encoding="utf-8") as handle:
            json.dump(notebook, handle, indent=1, ensure_ascii=False)
        back = json.loads(_text(path))
        result.check("notebook read back (nbformat 4 structure)", len(back["cells"]) == len(notebook["cells"]),
                     f"{len(back['cells'])} cells")
        result.notes.append("reproducible: run all the cells (Jupyter or the edit_notebook / python tools) to "
                            "recompute every result; export to PDF with jupyter nbconvert or create_document")
    elif kind == "ggb":
        commands = [str(c) for c in args.get("commands") or []]
        if not commands:
            raise MathLabError("give the construction as GeoGebra commands")
        path = free_path(ctx.outputs, stem, "ggb")
        with open(path, "xb") as handle:
            handle.write(_ggb(commands))
        with zipfile.ZipFile(path) as archive:
            back = ElementTree.fromstring(archive.read("geogebra.xml")).findall(".//expression")
        result.check("construction read back from geogebra.xml", len(back) == len(commands), f"{len(back)} objects")
        result.notes.append("open the file in GeoGebra (Classic 5 / 6): the commands are evaluated when it loads")
    elif kind in ("tikz", "asy"):
        points = _samples(args)
        if kind == "tikz":
            coordinates = " ".join(f"({u:.6g},{v:.6g})" for u, v in points)
            text = ("% needs \\usepackage{pgfplots}\n\\begin{tikzpicture}\n\\begin{axis}[axis lines=middle, "
                    f"xlabel=$x$, ylabel=$y$]\n\\addplot[blue, thick] coordinates {{{coordinates}}};\n"
                    "\\end{axis}\n\\end{tikzpicture}\n")
            path = free_path(ctx.outputs, stem, "tex")
        else:
            path_text = "--".join(f"({u:.6g},{v:.6g})" for u, v in points)
            text = f"size(8cm);\nimport graph;\ndraw({path_text}, blue);\nxaxis(\"$x$\");\nyaxis(\"$y$\");\n"
            path = free_path(ctx.outputs, stem, "asy")
        with open(path, "x", encoding="utf-8") as handle:
            handle.write(text)
        found = re.findall(r"\(([-\d.e+]+),([-\d.e+]+)\)", _text(path))
        result.check("sampled points written and read back", len(found) == len(points), f"{len(found)} points")
        result.notes.append("coordinates computed from the expression (not typed by the model)")
    elif kind in ("lp", "mps"):
        text = write_lp(args) if kind == "lp" else write_mps(args)
        path = free_path(ctx.outputs, stem, kind)
        with open(path, "x", encoding="utf-8") as handle:
            handle.write(text)
        if kind == "mps":
            back = read_mps(_text(path))
            sign = -1 if args.get("maximize") else 1
            same = [sign * v for v in back["c"]] == [float(v) for v in numbers(args["c"], "c")]
            result.check("MPS read back: same objective and constraint count", same and len(back["rows"]) ==
                         len(args.get("A_ub") or []) + len(args.get("A_eq") or []), "own MPS reader")
        else:
            back = _text(path)
            result.check("LP text has every constraint", back.count(":") - 1 == len(args.get("A_ub") or []) +
                         len(args.get("A_eq") or []), "read back")
    elif kind in ("m", "mac", "wxm", "jl", "sage", "lean", "smt2"):
        content = str(args.get("content") or "")
        if not content.strip():
            raise MathLabError("give the content of the source file")
        if kind == "wxm" and "wxMaxima" not in content:
            content = "/* [wxMaxima batch file version 1] [ DO NOT EDIT BY HAND! ]*/\n" + "".join(
                f"/* [wxMaxima: input   start ] */\n{line}\n/* [wxMaxima: input   end   ] */\n"
                for line in content.strip().splitlines())
        path = free_path(ctx.outputs, stem, kind)
        with open(path, "x", encoding="utf-8") as handle:
            handle.write(content)
        result.check("file read back unchanged", _text(path) == content, f"{len(content)} characters")
    else:
        raise MathLabError("kind: tex, ipynb, ggb, tikz, asy, lp, mps, m, mac, wxm, jl, sage, lean, smt2")
    result.files.append(path)
    result.value = {"file": path, "kind": kind}
    return result
