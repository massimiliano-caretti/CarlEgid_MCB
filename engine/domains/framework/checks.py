"""
Checks on the results of a scientific turn, and the reproducible notebook on request.

In a turn about one of the domains of engine/domains/framework/playbooks.py the agent loop hands every successful
run_python / python_session / run_shell call to DomainTurn.observe (engine/agents/loop/tools.py). Two things happen:

  1. the code is recorded (always, for the notebook);
  2. with agent.domain_checks on (default false), cheap deterministic checks on the code (Python AST, no execution)
     and on its output may add ONE short step note per kind of problem per turn:
       - statistical tests run in a loop / comprehension / .apply with no multiple-testing correction anywhere in the
         turn's code (multipletests, false_discovery_control, fdr, bonferroni, holm, padj, qvalue...);
       - stochastic ML / sampling calls without random_state and no global seed (np.random.seed, random.seed,
         default_rng(<seed>), torch.manual_seed...);
       - a preprocessor (scaler, imputer, PCA, feature selection, vectoriser) fitted BEFORE train_test_split in the
         same script and outside a Pipeline (leakage);
       - astrophysics turns: output lines "distance: 123.4" / "flux = 5e-3" (an astrophysical quantity ending with a
         bare number) from code that never uses astropy.units;
       - a result file written (savefig, to_csv, write_h5ad, writeto, -o of a bioinformatics program...) and no
         library / program version recorded anywhere in the turn's code.
     The checks are conservative: when the AST cannot be parsed, or the pattern is not certain, nothing is said.

The notes are step notes (loop.add_note): they follow the last message, so the stable prompt and the turn note stay
byte-identical and earlier messages are never edited.

Notebook: when the user asks for a reproducible / Jupyter notebook in a domain turn and the turn produced no .ipynb
itself, the recorded scripts become a NEW .ipynb in the chat's outputs folder (a numbered name when it exists:
never overwritten), with a markdown header and a last cell printing the versions of the libraries the scripts import.
"""

from __future__ import annotations

import ast
import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

from engine.domains.framework.playbooks import ASTRO, BIO
from engine.domains.science.bioinformatics import guide as bio_guide
from engine.core.service_views import ConversationStorage

logger = logging.getLogger(__name__)

CODE_TOOLS = ("run_python", "python_session")
SHELL_TOOLS = ("run_shell",)
MAX_SCRIPTS = 40                                  # notebook cells at most
MAX_SCRIPT_CHARS = 60_000

# --- multiple testing ------------------------------------------------------------------------------------------
TEST_FUNCTIONS = {"ttest_ind", "ttest_rel", "ttest_1samp", "mannwhitneyu", "wilcoxon", "ranksums", "kruskal",
                  "f_oneway", "chi2_contingency", "fisher_exact", "pearsonr", "spearmanr", "kendalltau",
                  "shapiro", "ks_2samp", "binomtest", "barnard_exact", "boschloo_exact"}
CORRECTION_MARKERS = re.compile(r"multipletests|false_discovery_control|fdrcorrection|\bfdr|bonferroni|\bholm"
                                r"|\bpadj\b|p_adj|adjusted|q_?value|benjamini|\bBH\b", re.IGNORECASE)
# --- seeds -----------------------------------------------------------------------------------------------------
SEEDED_ESTIMATORS = {"train_test_split", "RandomForestClassifier", "RandomForestRegressor", "ExtraTreesClassifier",
                     "ExtraTreesRegressor", "GradientBoostingClassifier", "GradientBoostingRegressor", "KMeans",
                     "MiniBatchKMeans", "MLPClassifier", "MLPRegressor", "SGDClassifier", "SGDRegressor", "TSNE",
                     "UMAP", "RandomizedSearchCV", "ShuffleSplit", "StratifiedShuffleSplit", "IsolationForest",
                     "GaussianMixture", "BaggingClassifier", "BaggingRegressor", "AdaBoostClassifier",
                     "AdaBoostRegressor", "XGBClassifier", "XGBRegressor", "LGBMClassifier", "LGBMRegressor"}
SHUFFLED_SPLITTERS = {"KFold", "StratifiedKFold", "GroupKFold", "RepeatedKFold", "RepeatedStratifiedKFold"}
SEED_KEYWORDS = {"random_state", "seed", "random_seed"}
NUMPY_RANDOM_DRAWS = {"rand", "randn", "randint", "random", "choice", "shuffle", "permutation", "normal", "uniform",
                      "poisson", "binomial", "exponential", "sample"}
GLOBAL_SEED = re.compile(r"(np|numpy)\.random\.seed\(\s*\w|random\.seed\(\s*\w|default_rng\(\s*\w|RandomState\(\s*\w"
                         r"|manual_seed\(\s*\w|set_seed\(\s*\w|seed_everything\(\s*\w|tf\.random\.set_seed")
# --- leakage ---------------------------------------------------------------------------------------------------
PREPROCESSORS = {"StandardScaler", "MinMaxScaler", "RobustScaler", "MaxAbsScaler", "QuantileTransformer",
                 "PowerTransformer", "SimpleImputer", "KNNImputer", "IterativeImputer", "PCA", "TruncatedSVD",
                 "SelectKBest", "SelectPercentile", "RFE", "RFECV", "VarianceThreshold", "TfidfVectorizer",
                 "CountVectorizer"}
SPLITTERS = {"train_test_split"}
# --- units -----------------------------------------------------------------------------------------------------
UNITS_USED = re.compile(r"astropy\s+import\s+units|astropy\.units|import\s+astropy\.units|\bu\.(\w+)\b|Quantity\(|SkyCoord\(")
QUANTITY_LINE = re.compile(
    r"^\s*(?:the\s+)?(distance|flux|luminosity|mass|radius|wavelength|frequency|period|velocity|separation|parallax"
    r"|redshift distance|temperature|diameter|semi[- ]major axis|orbital period|apparent size)\b[\w ()]*?\s*[:=]\s*"
    r"[-+]?\d[\d.,]*(?:[eE][-+]?\d+)?\s*$", re.IGNORECASE)
# --- versions --------------------------------------------------------------------------------------------------
RESULT_WRITERS = re.compile(r"\.savefig\(|\.to_csv\(|\.to_excel\(|\.to_parquet\(|\.write_h5ad\(|\.writeto\(|"
                            r"\.to_netcdf\(|np\.save[z]?\(|\.write_image\(|\.write_html\(|SeqIO\.write\(")
VERSION_RECORDED = re.compile(r"__version__|importlib\.metadata|\bversion\(|print_versions|session_info|"
                              r"pip\s+freeze|conda\s+(list|env\s+export)|--version|\bversions?\.txt", re.IGNORECASE)
BIO_PROGRAMS = bio_guide.PROGRAMS                 # engine/domains/science/bioinformatics/guide.py
SHELL_OUTPUT = re.compile(r"(\s-o\s|\s--output[= ]|\s>\s*\S)")

NOTES = {
    "multiple_testing": ("Result check: statistical tests are run many times in a loop but no multiple-testing "
                         "correction appears (statsmodels multipletests with fdr_bh / holm, or scipy "
                         "false_discovery_control). Report adjusted p-values, or say why none is needed."),
    "seed": ("Result check: stochastic code without a fixed random seed ({names}). Set random_state / a seed so the "
             "result can be reproduced, and say which one."),
    "leakage": ("Result check: {names} is fitted BEFORE train_test_split, so the test data leak into the "
                "preprocessing. Split first, then fit it on the training part only (a sklearn Pipeline)."),
    "units": ("Result check: astrophysical quantities are printed without units ({lines}). Use astropy.units and "
              "give every value with its unit."),
    "versions": ("Result check: a result file was written but no library / program versions are recorded in this "
                 "turn. Record them (e.g. print module.__version__ or importlib.metadata.version, `samtools "
                 "--version`) next to the result."),
}


@dataclass
class DomainTurn:
    """What a domain turn records of its scripts and the checks already reported."""
    domains: list[str]
    checks: bool = False
    notebook: bool = False                                 # the user asked for a reproducible notebook
    scripts: list[dict] = field(default_factory=list)      # {"kind": "python" | "shell", "code": str}
    reported: set[str] = field(default_factory=set)

    def observe(self, name: str, arguments: dict, output: str, ok: bool) -> str:
        """Records a successful script and returns the note of the checks ("" = nothing to say)."""
        if not ok or name not in CODE_TOOLS + SHELL_TOOLS:
            return ""
        key = "command" if name in SHELL_TOOLS else "code"
        code = str((arguments or {}).get(key) or "")[:MAX_SCRIPT_CHARS]
        if not code.strip():
            return ""
        kind = "shell" if name in SHELL_TOOLS else "python"
        if len(self.scripts) < MAX_SCRIPTS:
            self.scripts.append({"kind": kind, "code": code})
        if not self.checks:
            return ""
        try:
            found = check_python(code, output or "", self) if kind == "python" else check_shell(code, self)
        except Exception as exc:                          # a check never breaks the turn
            logger.debug("Domain checks skipped: %s", exc)
            return ""
        notes = []
        for kind_, note in found:
            if kind_ not in self.reported:
                self.reported.add(kind_)
                notes.append(note)
        return "\n".join(notes)

    def all_code(self) -> str:
        return "\n".join(script["code"] for script in self.scripts)


def _call_name(node: ast.Call) -> str:
    func = node.func
    if isinstance(func, ast.Attribute):
        return func.attr
    if isinstance(func, ast.Name):
        return func.id
    return ""


def _dotted(node: ast.AST) -> str:
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
    return ".".join(reversed(parts))


def _tests_in_loops(tree: ast.AST) -> bool:
    """A statistical test called inside a for/while loop, a comprehension or a lambda (e.g. df.apply)."""
    loops = (ast.For, ast.AsyncFor, ast.While, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp, ast.Lambda)
    for loop in ast.walk(tree):
        if isinstance(loop, loops):
            for node in ast.walk(loop):
                if isinstance(node, ast.Call) and _call_name(node) in TEST_FUNCTIONS:
                    return True
    return False


def _unseeded(tree: ast.AST) -> list[str]:
    names = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = _call_name(node)
        keywords = {kw.arg for kw in node.keywords if kw.arg}
        if name in SEEDED_ESTIMATORS and not keywords & SEED_KEYWORDS:
            names.append(name)
        elif name in SHUFFLED_SPLITTERS and any(kw.arg == "shuffle" and isinstance(kw.value, ast.Constant)
                                                and kw.value.value is True for kw in node.keywords) \
                and not keywords & SEED_KEYWORDS:
            names.append(name)
        elif name in NUMPY_RANDOM_DRAWS and _dotted(node.func).rsplit(".", 1)[0] in ("np.random", "numpy.random"):
            names.append(f"np.random.{name}")
        elif name == "default_rng" and not node.args and not keywords:
            names.append("default_rng()")
    return sorted(set(names))


def _leaky_fits(tree: ast.AST) -> list[str]:
    """Preprocessors fitted before the first train_test_split (none inside a Pipeline / make_pipeline)."""
    split_lines = [node.lineno for node in ast.walk(tree)
                   if isinstance(node, ast.Call) and _call_name(node) in SPLITTERS]
    if not split_lines:
        return []
    first_split = min(split_lines)
    instances: dict[str, str] = {}                   # variable -> preprocessor class
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call) and _call_name(node.value) in PREPROCESSORS:
            for target in node.targets:
                if isinstance(target, ast.Name):
                    instances[target.id] = _call_name(node.value)
    leaky = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr in ("fit", "fit_transform") and node.lineno < first_split):
            continue
        owner = node.func.value
        if isinstance(owner, ast.Call) and _call_name(owner) in PREPROCESSORS:
            leaky.append(_call_name(owner))
        elif isinstance(owner, ast.Name) and owner.id in instances:
            leaky.append(instances[owner.id])
    return sorted(set(leaky))


def check_python(code: str, output: str, turn: DomainTurn) -> list[tuple[str, str]]:
    """(kind, note) of the problems found in one Python script; [] when the code does not parse."""
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return []
    found = []
    everything = turn.all_code()
    if _tests_in_loops(tree) and not CORRECTION_MARKERS.search(everything):
        found.append(("multiple_testing", NOTES["multiple_testing"]))
    unseeded = _unseeded(tree)
    if unseeded and not GLOBAL_SEED.search(everything):
        found.append(("seed", NOTES["seed"].format(names=", ".join(unseeded[:4]))))
    if "Pipeline" not in code and "make_pipeline" not in code:
        leaky = _leaky_fits(tree)
        if leaky:
            found.append(("leakage", NOTES["leakage"].format(names=", ".join(leaky[:3]))))
    if ASTRO in turn.domains and not UNITS_USED.search(everything):
        bare = [line.strip() for line in (output or "").splitlines()[:400] if QUANTITY_LINE.match(line)]
        if bare:
            found.append(("units", NOTES["units"].format(lines="; ".join(bare[:2])[:160])))
    if RESULT_WRITERS.search(code) and not VERSION_RECORDED.search(everything):
        found.append(("versions", NOTES["versions"]))
    return found


def check_shell(command: str, turn: DomainTurn) -> list[tuple[str, str]]:
    """Shell commands: a bioinformatics program writing a result with no version recorded in the turn."""
    if (BIO in turn.domains and BIO_PROGRAMS.search(command) and SHELL_OUTPUT.search(f" {command} ")
            and not VERSION_RECORDED.search(turn.all_code())):
        return [("versions", NOTES["versions"])]
    return []


def enabled(settings) -> bool:
    return bool(getattr(getattr(settings, "agent", None), "domain_checks", False))


# --- notebook ----------------------------------------------------------------------------------------------------

IMPORT_LINE = re.compile(r"^\s*(?:import|from)\s+([A-Za-z_][\w]*)", re.MULTILINE)
SKIP_VERSION = {"os", "sys", "re", "json", "math", "pathlib", "itertools", "functools", "collections", "random",
                "time", "datetime", "typing", "subprocess", "glob", "shutil", "csv", "io", "warnings", "statistics",
                "dataclasses", "importlib", "logging", "string", "textwrap", "gzip", "zipfile", "tempfile", "__future__"}
DISTRIBUTIONS = {"sklearn": "scikit-learn", "Bio": "biopython", "skimage": "scikit-image", "skbio": "scikit-bio",
                 "PIL": "pillow", "cv2": "opencv-python", "yaml": "pyyaml", "openslide": "openslide-python"}


def _cell(cell_type: str, source: str, index: int) -> dict:
    cell = {"cell_type": cell_type, "id": f"cell-{index}", "metadata": {}, "source": source}
    if cell_type == "code":
        cell.update(execution_count=None, outputs=[])
    return cell


def notebook_json(turn: DomainTurn, request: str) -> dict:
    """An nbformat 4.5 notebook: header, one cell per script (shell commands as %%bash), the versions cell."""
    title = " ".join((request or "").split())[:300]
    cells = [_cell("markdown", f"# Reproducible notebook\n\nRequest: {title}\n\nScripts run by CarlEgid in this turn, "
                               "in order. Run all cells from the top.", 0)]
    modules: list[str] = []
    for script in turn.scripts:
        code = script["code"].rstrip()
        if script["kind"] == "shell":
            code = f"%%bash\n{code}"
        else:
            for name in IMPORT_LINE.findall(code):
                if name not in SKIP_VERSION and name not in modules:
                    modules.append(name)
        cells.append(_cell("code", code, len(cells)))
    shell_programs = sorted({m.group(1) for s in turn.scripts if s["kind"] == "shell"
                             for m in BIO_PROGRAMS.finditer(s["code"])})
    lines = ["# Versions of the libraries used (recorded with the result)", "import importlib.metadata, platform",
             "print('python', platform.python_version())"]
    for name in modules:
        dist = DISTRIBUTIONS.get(name, name)
        lines += ["try:", f"    print({dist!r}, importlib.metadata.version({dist!r}))",
                  "except importlib.metadata.PackageNotFoundError:", f"    print({dist!r}, 'not installed')"]
    cells.append(_cell("code", "\n".join(lines), len(cells)))
    if shell_programs:
        cells.append(_cell("code", "%%bash\n" + "\n".join(f"{p} --version 2>&1 | head -n 1" for p in shell_programs),
                           len(cells)))
    return {"nbformat": 4, "nbformat_minor": 5, "cells": cells,
            "metadata": {"kernelspec": {"name": "python3", "display_name": "Python 3", "language": "python"},
                         "language_info": {"name": "python"}}}


def _validated(document: dict) -> str:
    """The notebook as text; checked with nbformat when the engine's environment has it (optional)."""
    try:
        import nbformat
    except ImportError:
        return json.dumps(document, indent=1, ensure_ascii=False) + "\n"
    node = nbformat.from_dict(document)
    nbformat.validate(node)
    return nbformat.writes(node)


def write_notebook(outputs: Path, turn: DomainTurn, request: str, stem: str = "reproducible_analysis") -> Path | None:
    """A NEW notebook in `outputs` (stem.ipynb, stem-2.ipynb...: an existing file is never overwritten)."""
    if not turn.scripts:
        return None
    text = _validated(notebook_json(turn, request))
    outputs.mkdir(parents=True, exist_ok=True)
    for number in range(1, 1000):
        path = outputs / (f"{stem}.ipynb" if number == 1 else f"{stem}-{number}.ipynb")
        try:
            with open(path, "x", encoding="utf-8") as handle:     # "x": fails if it exists, never truncates
                handle.write(text)
            return path
        except FileExistsError:
            continue
    return None


async def attach_notebook(services: ConversationStorage, loop, tool_context, user_text: str, emit) -> Path | None:
    """End of a domain turn where the user asked for a notebook: write it and attach it to the answer."""
    from engine.core import stream_events
    from engine.core.i18n import msg

    turn = getattr(loop, "domain_turn", None)
    if turn is None or not turn.notebook or not turn.scripts:
        return None
    if any(str(info.get("name", "")).lower().endswith(".ipynb") for info in loop.produced_files):
        return None                                          # the model already wrote one
    try:
        path = write_notebook(tool_context.workspace / "outputs", turn, user_text)
    except Exception as exc:
        logger.warning("Reproducible notebook not written: %s", exc)
        return None
    if path is None:
        return None
    conversation_id = tool_context.conversation_id
    info = services.files.register(conversation_id, path, origin="generated")
    messages = services.conversations.list_messages(conversation_id)
    last_assistant = next((m for m in reversed(messages) if m["role"] == "assistant"), None)
    if last_assistant:
        services.conversations.append_attachment(last_assistant["id"], info)
    await emit(stream_events.attachment(info))
    await emit(stream_events.status(msg("Reproducible notebook saved: {name}", name=path.name)))
    return path
