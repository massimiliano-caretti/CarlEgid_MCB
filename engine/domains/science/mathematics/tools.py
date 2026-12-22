"""
Tools of the Mathematics domain agent (engine/domains/science/mathematics/agent.py). Every number, formula and figure
is COMPUTED by programs (engine/domains/science/mathematics -> carlegid_math in the agent's Python, sandboxed and offline, or an
external free CAS), never by the model; every important result carries an independent check.

  math_lab           (read-only) all the computing operations of the laboratory: analysis, algebra, linear
                     algebra, Euclidean and non-Euclidean geometry, differential equations, probability and
                     statistics, discrete mathematics, number theory, graphs, logic, numerical analysis,
                     optimisation, transforms, applied mathematics, finance, games, experimental mathematics,
                     step-by-step checks of a derivation, graded exercises; "catalogue" lists the arguments
  math_figure        (writes NEW files in the chat's outputs folder) graphs, curves, surfaces, phase portraits,
                     hyperbolic figures drawn in their model, animations, and the files of the field (LaTeX,
                     notebooks, GeoGebra, TikZ / Asymptote, LP / MPS, CAS sources)
  math_read_file     (read-only) the formats of the field: .tex, MathML, .ipynb, .m / .mat, .nb / .wl, .mw, .ggb,
                     .wxm / .mac, .sage, .jl, .lean, .smt2, .mps / .lp, OEIS b-files, CSV
  math_cas           runs code in a free CAS (PARI/GP, GAP, Singular, Macaulay2, Maxima, Octave, Julia, Lean),
                     the best one installed for an area on this OS: asks first (it executes model-written code)
  math_read_formula  (read-only) a photographed / scanned formula -> LaTeX with pix2tex, offline; the reading
                     must be confirmed by the user before anything is solved
The simple `math` tool (engine/tools/code/math.py) stays in the main loop for quick calculations.
"""

from __future__ import annotations

import json
from pathlib import Path

from engine.core.i18n import msg
from engine.tools.framework.base import PATH_SCOPE_READ, ToolContext, ToolResult, resolve_target, truncate
from engine.tools.framework.definition import ToolAnnotations
from engine.domains.science.mathematics import cas, tool_specs
from engine.domains.framework.domain_tool import DomainTool
from engine.core.service_views import SettingsView

# The operations of carlegid_math by area (tests/unit/domains/science/mathematics/test_mathematics_agent.py checks this against the package)
COMPUTE_AREAS = {
    "analysis": ("limit", "derivative", "implicit_derivative", "integral", "multiple_integral", "function_study",
                 "series_convergence", "taylor", "fourier_series", "residue", "contour_integral", "vector_calculus",
                 "line_integral", "surface_integral", "integral_theorem"),
    "algebra": ("solve", "polynomial", "rewrite", "groebner", "permutation", "group", "finite_field", "galois_group"),
    "linalg": ("matrix_properties", "gaussian_elimination", "subspaces", "eigen", "diagonalize", "factorize",
               "quadratic_form", "gram_schmidt", "change_of_basis", "sparse_solve"),
    "geometry": ("triangle", "analytic", "conic", "quadric", "curve", "surface", "computational", "transformation"),
    "noneuclid": ("hyperbolic_point", "hyperbolic_distance", "hyperbolic_triangle", "hyperbolic_geodesic",
                  "spherical_distance", "spherical_triangle", "riemannian", "geodesic_numeric"),
    "ode": ("ode_solve", "ode_numeric", "pde_solve", "heat_equation", "equilibria", "bifurcation", "lyapunov",
            "fem_1d"),
    "stats": ("distribution", "hypothesis_test", "regression", "confidence_interval", "monte_carlo", "markov_chain"),
    "discrete": ("count", "recurrence", "generating_function", "inclusion_exclusion"),
    "numtheory": ("integer_info", "gcd_lcm", "modular", "crt", "diophantine", "continued_fraction", "rsa",
                  "elliptic_curve"),
    "graphs": ("shortest_path", "spanning_tree", "max_flow", "coloring", "graph_properties"),
    "logic": ("truth_table", "propositional", "normal_form", "relation_properties", "finite_function", "smt"),
    "numerics": ("root_finding", "interpolation", "quadrature", "rounding", "ode_methods"),
    "optimize": ("linear_program", "integer_program", "minimize", "lagrange", "euler_lagrange"),
    "transforms": ("laplace", "fourier_transform", "z_transform", "convolution", "dft", "filter_design"),
    "applied": ("control", "vibration", "beam", "units"),
    "finance": ("interest", "annuity", "amortization", "npv_irr", "bond", "option"),
    "games": ("nash", "zero_sum", "dominance", "decision_tree"),
    "experimental": ("identify_constant", "integer_relation", "guess_sequence", "test_conjecture"),
    "steps": ("verify_steps",),
    "exercises": ("generate_exercises",),
}
FIGURE_OPERATIONS = ("plot_function", "plot_curve", "plot_surface", "plot_phase", "plot_hyperbolic", "animate",
                     "write_math_file")
READ_OPERATION = "read_math_file"
OCR_MARKER = "CARLEGID_MATHOCR_RESULT "                    # the line of engine/sandbox/helpers/math_ocr.py's answer
AREA_OF = {op: area for area, ops in COMPUTE_AREAS.items() for op in ops}
# Libraries each area needs in the agent's Python (keys of the agent's dependencies)
AREA_DEPENDENCIES = {"graphs": ["networkx"]}
BASE_DEPENDENCIES = ["sympy", "mpmath", "numpy", "scipy"]
OPERATION_DEPENDENCIES = {"smt": ["z3"], "units": ["pint"]}


def _agent():
    from engine.domains.science.mathematics.agent import AGENT

    return AGENT


def _require(context: ToolContext, keys: list[str]) -> str:
    from engine.domains.framework import dependencies

    services: SettingsView = context.services
    return dependencies.require(_agent(), keys, services.settings)


def _keys_for(operation: str) -> list[str]:
    keys = list(BASE_DEPENDENCIES)
    keys += [k for k in AREA_DEPENDENCIES.get(AREA_OF.get(operation, ""), []) if k not in keys]
    keys += [k for k in OPERATION_DEPENDENCIES.get(operation, []) if k not in keys]
    if operation in FIGURE_OPERATIONS and operation != "write_math_file":
        keys.append("matplotlib")
    return keys


async def _compute(context: ToolContext, operation: str, args: dict, readable: list[Path] | None = None) -> ToolResult:
    from engine.domains.science.mathematics import compute

    problem = _require(context, _keys_for(operation))
    if problem:
        return ToolResult.failure(problem)
    text, files, ok = await compute(context, operation, args, readable=readable)
    return ToolResult(text, ok=ok, files=files) if ok else ToolResult.failure(text)


def _args(arguments: dict) -> dict:
    args = arguments.get("args")
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            args = None
    return args if isinstance(args, dict) else {}


class MathLabTool(DomainTool):
    name = "math_lab"
    group = "science"
    read_only = True                    # computes only (sandboxed, offline): never writes a file
    description = (
        "The mathematical laboratory: programs compute (SymPy, mpmath, NumPy, SciPy, NetworkX in the agent's Python, "
        "sandboxed and offline) and each result comes with independent checks (symbolic vs numeric, two methods or "
        "libraries) and a status: verified (the checks agree), DISAGREEMENT or unverified. operation + args: the "
        "operations by area are listed in the operation argument; operation='catalogue' with args.area gives an "
        "area's operations and arguments (also find_tools 'math_lab <operation>'); an argument the operation does "
        "not read is refused. Areas: analysis, algebra, linear algebra, Euclidean and non-Euclidean geometry (state "
        "the model disk | halfplane | klein | hyperboloid, or the metric), ODE / PDE, statistics, discrete maths, "
        "number theory, graphs, logic / SMT, numerics, optimisation, transforms, applied, finance, games, "
        "experimental maths, step-by-step derivation checks, graded exercises. Formulas: x^2 or x**2, sqrt, exp, "
        "log, sin, pi, E, I, oo, |x|; matrices as lists of rows. Writes no file (figures and files: math_figure; "
        "reading files: math_read_file; a second CAS: math_cas). z3 (smt) and pint (units) are optional "
        "(availability: doctor / capability discovery)."
    )
    input_schema = {
        "type": "object",
        "properties": {"operation": {"type": "string", "description": (
                           "An operation, or 'catalogue'. By area: " + "; ".join(
                               f"{area}: {', '.join(ops)}" for area, ops in COMPUTE_AREAS.items()))},
                       "args": {"type": "object", "description": "The operation's arguments (see 'catalogue')"}},
        "required": ["operation"],
    }
    operations = tool_specs.catalogue(AREA_OF, tool_specs.lab_catalogue_spec(COMPUTE_AREAS))
    annotations = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Mathematics: compute {operation}", operation=str(arguments.get("operation") or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        operation = str(arguments.get("operation") or "").strip()
        args = _args(arguments)
        if operation == "catalogue":
            area = str(args.get("area") or "")
            if area and area not in COMPUTE_AREAS and area not in ("plots", "formats"):
                return ToolResult.failure(f"unknown area {area!r}: one of {', '.join(COMPUTE_AREAS)}, plots, formats")
            if not area:
                return ToolResult("Areas: " + "; ".join(f"{a}: {', '.join(o)}" for a, o in COMPUTE_AREAS.items())
                                  + f"; plots / formats (math_figure): {', '.join(FIGURE_OPERATIONS)}; "
                                  f"{READ_OPERATION} (math_read_file). Give args.area for the arguments. Every "
                                  "operation also takes args.digits (5-50): the significant digits of that call.")
            from engine.domains.science.mathematics import MathematicsError, run_helper

            try:
                answer = await run_helper(context, "catalogue", {"area": area})
            except MathematicsError as exc:
                return ToolResult.failure(str(exc))
            if not answer.get("ok"):
                return ToolResult.failure(str(answer.get("error") or "catalogue not available"))
            notes = "".join(f"Note: {note}.\n" for note in answer.get("notes") or [])
            return ToolResult(truncate(notes + json.dumps(answer.get("result"), ensure_ascii=False, indent=1), 12_000))
        if operation in FIGURE_OPERATIONS or operation == READ_OPERATION:
            other = "math_figure" if operation in FIGURE_OPERATIONS else "math_read_file"
            return ToolResult.failure(f"{operation} is done by {other}")
        if operation not in AREA_OF:
            return ToolResult.failure(f"unknown operation {operation!r}: see operation='catalogue'")
        if operation == "sparse_solve" and isinstance(args.get("file"), str) and args["file"].strip():
            # sparse_solve's .mtx file: read from the same path the permission checks saw (args.file is a default
            # nested path key, engine/tools/framework/call_paths.py), readable in the sandbox
            path = resolve_target(args["file"], self.path_base(context))
            if not path.is_file():
                return ToolResult.failure(f"{args['file']} is not a file")
            return await _compute(context, operation, {**args, "file": str(path)}, readable=[path])
        return await _compute(context, operation, args)


class MathFigureTool(DomainTool):
    name = "math_figure"
    group = "science"
    description = (
        "Draws mathematics and writes the files of the field, as NEW files in the chat's outputs folder (a taken "
        "name gets a number; nothing is overwritten); the values are computed by CarlEgid's code (carlegid_math with "
        "SymPy / NumPy / Matplotlib in the agent's Python, sandboxed and offline). plot_function, plot_curve "
        "(parametric or implicit), plot_surface (3D or contour lines), plot_phase (phase portrait with equilibria), "
        "plot_hyperbolic (points and geodesics drawn in the Poincare disk or the upper half-plane): PNG, SVG or PDF; "
        "animate: a GIF of y = f(x, a) as a varies; write_math_file: a LaTeX document, Jupyter notebook, GeoGebra "
        ".ggb, TikZ / Asymptote figure, LP / MPS model or CAS source (.m .mac .wxm .jl .sage .lean .smt2), read "
        "back as the check. Each operation's arguments: find_tools 'math_figure <operation>'; args.filename sets "
        "the file name. Computations without a file are math_lab."
    )
    input_schema = {
        "type": "object",
        "properties": {"operation": {"type": "string", "enum": list(FIGURE_OPERATIONS),
                                     "description": "What to draw or write"},
                       "args": {"type": "object", "description": "The operation's arguments (see the catalogue)"}},
        "required": ["operation"],
    }
    operations = tool_specs.catalogue(FIGURE_OPERATIONS)
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Mathematics: create {operation} in the chat's outputs folder",
                   operation=str(arguments.get("operation") or "").replace("_", " "))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        operation = str(arguments.get("operation") or "").strip()
        if operation not in FIGURE_OPERATIONS:
            return ToolResult.failure(f"unknown operation {operation!r}: one of {', '.join(FIGURE_OPERATIONS)}")
        return await _compute(context, operation, _args(arguments))


class MathReadFileTool(DomainTool):
    name = "math_read_file"
    group = "science"
    read_only = True
    path_scope = PATH_SCOPE_READ
    reads_external_files = True             # its result holds the file's text: fenced when the file came from outside
    path_arguments = ("path",)
    description = (
        "Reads a mathematics file and returns its content parsed by CarlEgid's code (sandboxed, offline; writes "
        "nothing): LaTeX .tex (formulas), MathML, Jupyter .ipynb, MATLAB / Octave .m and .mat data, Mathematica .nb "
        "/ .wl, Maple .mw, GeoGebra .ggb (objects, commands), wxMaxima .wxm / Maxima .mac, SageMath .sage, Julia "
        ".jl, Lean .lean, SMT-LIB .smt2, optimisation models .mps (parsed: c / A / b / bounds) and .lp, OEIS b-files "
        "(b000045.txt), CSV data. To compute with what it reads use math_lab; a photographed formula is "
        "math_read_formula."
    )
    input_schema = {"type": "object", "properties": {"path": {"type": "string", "description": "The file to read"}},
                    "required": ["path"]}
    annotations = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Mathematics: read {path}", path=str(arguments.get("path") or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        targets = self.target_paths(arguments, context)
        if not targets or not targets[0].is_file():
            return ToolResult.failure(f"{arguments.get('path')} is not a file")
        path = targets[0]
        return await _compute(context, READ_OPERATION, {"path": str(path)}, readable=[path])


class MathCasTool(DomainTool):
    name = "math_cas"
    group = "science"
    description = (
        "Runs code written in a free computer-algebra program's own language, sandboxed with the network off, and "
        "returns the program's output and exit code. program: pari | gap | singular | macaulay2 | maxima | octave | "
        "julia | lean, or an AREA (number_theory, groups, commutative_algebra, symbolic, matlab, numeric, proofs) to "
        "use the first program of that area installed on this operating system. Use it as the SECOND, independent "
        "CAS to cross-check math_lab, or for what only that program does (GAP groups, PARI elliptic curves, Singular "
        "/ Macaulay2 ideals, Octave .m scripts, Lean proofs). Print the results in the code. The programs are "
        "optional and never installed by this tool (availability: doctor / capability discovery); stopped after "
        "mathematics.cas_timeout_s. The script is kept in a scratch folder of CarlEgid's workspace."
    )
    input_schema = {
        "type": "object",
        "properties": {"program": {"type": "string", "enum": [*cas.PROGRAMS, *cas.AREA_PROGRAMS],
                                   "description": "A program, or an area (its first installed program)"},
                       "code": {"type": "string", "maxLength": cas.MAX_CODE_CHARS,
                                "description": "The code, in the program's own language"}},
        "required": ["program", "code"],
    }
    annotations = ToolAnnotations(destructive_hint=False, open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Mathematics: run code with {program} (sandboxed, offline)",
                   program=str(arguments.get("program") or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.science.mathematics import cas

        choice = str(arguments.get("program") or "").strip().lower()
        code = str(arguments.get("code") or "")
        if not code.strip():
            return ToolResult.failure("give the code to run")
        services: SettingsView = context.services
        try:
            program, executable, problem = cas.choose(choice, _agent(), services.settings)
        except KeyError:
            return ToolResult.failure(f"unknown program or area {choice!r}: programs {', '.join(cas.PROGRAMS)}; "
                                      f"areas {', '.join(cas.AREA_PROGRAMS)}")
        if program is None:
            return ToolResult.failure(problem)
        try:
            code_exit, output, timed_out = await cas.run_code(context, program, executable, code)
        except ValueError as exc:
            return ToolResult.failure(str(exc))
        if timed_out:
            return ToolResult.failure(f"{program.label} was stopped after mathematics.cas_timeout_s: simplify the "
                                      "computation or split it")
        text = (f"{program.label} ({executable}) — computed by the program, exit code {code_exit}:\n{output.strip()}\n"
                "Report the program's output as it is; compare it with math_lab when it is a cross-check.")
        return ToolResult(truncate(text, services.settings.agent.max_tool_output_chars), ok=code_exit == 0)


class MathReadFormulaTool(DomainTool):
    name = "math_read_formula"
    group = "science"
    read_only = True
    path_scope = PATH_SCOPE_READ
    path_arguments = ("image",)
    description = (
        "Reads a formula from a photo, scan, webcam frame or screenshot with pix2tex (LaTeX-OCR), sandboxed and "
        "offline, and returns the LaTeX (and its SymPy form when it parses). The reading can be wrong: show it to "
        "the user ('I read: ... correct?') and solve ONLY after the user confirms; cross-check with analyze_image "
        "when a vision model is available. pix2tex is optional (availability: doctor / capability discovery). "
        "Writes nothing. For a file with formulas in text (.tex, MathML...) use math_read_file."
    )
    input_schema = {"type": "object", "properties": {"image": {"type": "string",
                                                               "description": "The image file (PNG, JPEG...)"}},
                    "required": ["image"]}
    annotations = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Mathematics: read the formula in {image}", image=str(arguments.get("image") or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.tools.code.python_session import python_prefix
        from engine.sandbox.core import PURPOSE_SCRIPT, plan_for, run_sandboxed

        problem = _require(context, ["pix2tex"])
        if problem:
            return ToolResult.failure(problem)
        targets = self.target_paths(arguments, context)
        if not targets or not targets[0].is_file():
            return ToolResult.failure(f"{arguments.get('image')} is not a file")
        image = targets[0]
        helper = Path(__file__).resolve().parents[3] / "sandbox" / "helpers" / "math_ocr.py"
        services: SettingsView = context.services
        python = Path(str(services.settings.agent.python_executable))
        from engine.domains.science.mathematics import mathematics_settings

        limit = float(mathematics_settings(services.settings).timeout_s)
        plan = plan_for(context, purpose=PURPOSE_SCRIPT, readable=[helper, python_prefix(python), image],
                        cwd=context.workspace, network=False, include_project=False, timeout_s=limit)
        await context.status(msg("Mathematics: reading the formula"))
        run = await run_sandboxed(plan, [str(python), "-I", str(helper), json.dumps({"image": str(image)})],
                                  context.workspace, limit, workspace=context.workspace, label="pix2tex",
                                  extra_env={"CUDA_VISIBLE_DEVICES": ""})     # CPU: pix2tex takes CUDA when it sees it
        answer = None
        for line in reversed(run.output.splitlines()):
            if line.startswith(OCR_MARKER):
                try:
                    answer = json.loads(line[len(OCR_MARKER):])
                except ValueError:
                    answer = None
                break
        if not isinstance(answer, dict):
            return ToolResult.failure(f"the formula reader could not run (exit {run.code}): {run.output[-400:]}")
        if not answer.get("ok"):
            return ToolResult.failure(str(answer.get("error") or "not read"))
        text = (f"pix2tex read: $$ {answer['latex']} $$\n"
                + (f"As SymPy: {answer['sympy']}\n" if answer.get("sympy") else "")
                + "This is a machine reading: ask the user 'I read: ... — is it correct?' (ask_user) and solve only "
                  "after the confirmation; correct it with the user's text otherwise.")
        return ToolResult(text)


AGENT_TOOLS = (MathLabTool, MathFigureTool, MathReadFileTool, MathCasTool, MathReadFormulaTool)
