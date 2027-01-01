"""
Domain playbooks: short method guides for scientific turns (bioinformatics, data science, astrophysics, FTIR
spectra, H&E histology), given to the model only when the turn is about that domain.

Selection (deterministic, no model call):
  - keywords of the request in several languages (English, Italian, French, Spanish, German), chosen to avoid common
    words: technical terms, library names, acronyms matched case-sensitively when they are ordinary words in lower
    case (e.g. "FITS", "BAM", "TESS");
  - the files attached to the message: .fasta / .fastq / .bam / .vcf / .h5ad / .fits / .jdx / .spa / .spc / .svs /
    .ndpi ... (an attachment counts more than a keyword);
  - at most MAX_DOMAINS domains per turn, the best scores first.

The guide of a domain names only the libraries and programs that are really there: the Python modules are probed
once in the AGENT's environment (agent.python_executable, one subprocess with importlib.util.find_spec for all of
them, cached per interpreter for AVAILABILITY_TTL_S), the command-line programs through program_paths.which (PATH,
tools.extra_program_dirs, the carlegid_tools conda environment). A step whose library is missing is left out or
replaced by its fallback text.

One registry (D44, I173): a topic that a domain agent owns keeps its detection here (keywords, attachments: the
topic offers that agent, engine/domains/framework/on_demand.py, and drives the checks of checks.py) but its method
lives in ONE place, the agent's own `<name>.md`, as a "## Method guide: <title>" section of the playbook body:
astrophysics -> physics, H&E histology -> biology, FTIR / IR spectra -> chemistry (`in_agent`). A main-loop turn of
that topic gets that section verbatim (plus the "Installed for run_python / run_shell" line), a delegated run gets
it as part of the agent's role prompt. Bioinformatics keeps its short main-loop guide in the agent's folder
(engine/domains/science/bioinformatics/guide.py: the agent's own method is longer), data science has no owning
agent and stays an instruction pack here.

Where it goes: the playbooks join the specialised instructions of the turn (the same turn-note section as the
keyword-selected instruction packs, engine/agents/prompts/instruction_packs.py), computed once before the first request, so
the stable prompt and the turn note are byte-identical between the requests of a turn. They are not listed in the
stable prompt's pack index: a turn that matches no domain gets a prompt byte-identical to before.

Switch: agent.domain_playbooks (default true: only domain turns change). The checks on the results of the turn's
scripts are engine/domains/framework/checks.py (agent.domain_checks, default false).
"""

from __future__ import annotations

import logging
import re
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import PurePath

from engine.domains.science.bioinformatics import guide as bio_guide
from engine.core.service_views import ConversationStorage
from engine.storage.conversation_store.turn_snapshot import chat_messages

logger = logging.getLogger(__name__)

BIO, DATA, ASTRO, FTIR, HISTO = "bioinformatics", "data-science", "astrophysics", "ftir", "histology"
MAX_DOMAINS = 2
ATTACHMENT_WEIGHT = 3                       # one attached file of a domain's format = three keyword matches
AVAILABILITY_TTL_S = 900.0                  # a library installed meanwhile shows up within this time
PROBE_TIMEOUT_S = 20


@dataclass(frozen=True)
class Step:
    """One line of a guide: shown when every name in `needs` is available ("py:module" / "bin:program")."""
    text: str
    needs: tuple[str, ...] = ()
    fallback: str = ""                      # shown instead when something is missing ("" = the line is left out)


@dataclass(frozen=True)
class Playbook:
    key: str
    title: str
    triggers: re.Pattern                    # case-insensitive keywords
    exact: re.Pattern | None                # case-sensitive acronyms (ordinary words in lower case)
    extensions: tuple[str, ...]
    steps: tuple[Step, ...]
    tools: tuple[str, ...] = field(default=())   # names listed in the "available here" line
    owner: str = ""                         # the domain agent that owns the topic (offered by it: on_demand.py)
    in_agent: bool = False                  # the guide is the owner's "## Method guide: <title>" section (no steps)


def _words(*patterns: str) -> re.Pattern:
    return re.compile("|".join(patterns), re.IGNORECASE)


PLAYBOOKS: tuple[Playbook, ...] = (
    Playbook(BIO, "bioinformatics", _words(*bio_guide.TRIGGERS), re.compile(bio_guide.EXACT), bio_guide.EXTENSIONS,
             tuple(Step(*step) for step in bio_guide.STEPS), bio_guide.TOOLS,     # engine/domains/science/bioinformatics/guide.py
             owner="bioinformatics"),
    Playbook(
        DATA, "data science and statistics",
        _words(r"machine learning", r"apprendimento automatico", r"aprendizaje autom[aá]tico", r"apprentissage automatique",
               r"maschinelles lernen", r"cross[- ]?validation", r"validazione incrociata", r"validaci[oó]n cruzada",
               r"validation crois[eé]e", r"kreuzvalidierung", r"train[-/_]test", r"train(ing)? and test (set|split)",r"\bscikit-learn\b", r"\bsklearn\b",
               r"random forest", r"gradient boosting", r"\bxgboost\b", r"\blightgbm\b", r"logistic regression",
               r"regressione logistica", r"regresi[oó]n log[ií]stica", r"r[eé]gression logistique",
               r"\bclassifier\b", r"\bclassificatore\b", r"\boverfitting\b", r"data leakage",
               r"feature engineering", r"hyperparamet", r"iperparametr", r"statistical test", r"test statistic",
               r"\bt-test\b", r"\bANOVA\b", r"chi[- ]?(square|quadro|cuadrado|carr[eé])", r"mann[- ]whitney",
               r"\bwilcoxon\b", r"kruskal", r"p[- ]value", r"p[- ]valore", r"valore p\b", r"effect size",
               r"dimensione dell'effetto", r"tama[nñ]o del efecto", r"taille d'effet", r"effektst[aä]rke",
               r"multiple testing", r"test multipli", r"confidence interval", r"intervallo di confidenza",
               r"intervalo de confianza", r"intervalle de confiance", r"konfidenzintervall"),
        None,
        (),
        (
            Step("EDA first: shape, dtypes, missing values, duplicates, distributions and outliers, the target's "
                 "balance; state every cleaning step and how many rows it removes."),
            Step("Split train/test (stratified for classification, by time for time series, by group when rows of one "
                 "subject repeat) BEFORE any fit: scalers, imputers, encoders and feature selection go inside a "
                 "sklearn Pipeline fitted on the training part only (no leakage).", ("py:sklearn",),
                 "Split train/test BEFORE any fitting of scalers, imputers or feature selection (no leakage)."),
            Step("Cross-validation (cross_validate / GridSearchCV on the training part) and a baseline "
                 "(DummyClassifier / DummyRegressor or the simplest model) to beat; fix random_state everywhere.",
                 ("py:sklearn",), "Cross-validation and a trivial baseline to beat; fix every random seed."),
            Step("Metrics suited to the task (imbalanced classes: balanced accuracy, F1, PR-AUC; regression: MAE/RMSE) "
                 "with a confidence interval (bootstrap or across folds); look at the confusion matrix."),
            Step("Tests: check the assumptions first (normality: Shapiro or Q-Q plot; equal variances: Levene; "
                 "independence) and pick a non-parametric test when they fail; report statistic, p-value, effect size "
                 "(Cohen's d, r, odds ratio, eta squared) and CI; many tests -> multipletests (fdr_bh / holm).",
                 ("py:statsmodels",),
                 "Tests: check the assumptions, report statistic, p-value, effect size and CI; correct for multiple "
                 "tests (Benjamini-Hochberg or Holm)."),
            Step("Large tables: polars or duckdb (SQL on CSV/Parquet without loading everything).", ("py:polars",),
                 ""),
            Step("Charts: seaborn for statistics, plotly for interactive HTML.", ("py:seaborn", "py:plotly")),
            Step("Correlation is not causation; say what the data cannot show."),
        ),
        ("py:sklearn", "py:statsmodels", "py:scipy", "py:pandas", "py:polars", "py:duckdb", "py:seaborn", "py:plotly",
         "py:xarray"),
        owner="analyst",
    ),
    Playbook(
        ASTRO, "astrophysics",
        _words(r"\bastropy\b", r"\bastroquery\b", r"\bphotutils\b", r"\bspecutils\b", r"\blightkurve\b",
               r"\bskyfield\b", r"\bastrophys", r"\bastrofisic", r"\bastrof[ií]sic", r"\bastronom",
               r"photometr", r"fotometri", r"photom[eé]tri", r"light ?curves?", r"curv[ae] di luce",
               r"curvas? de luz", r"courbes? de lumi[eè]re", r"lichtkurve", r"\bredshift\b", r"\bexoplanet",
               r"\besopianet", r"\bcosmolog", r"\bgalax(y|ies)\b", r"\bgalassi[ae]\b", r"\bgalaxias?\b",
               r"\bsupernova", r"\bquasars?\b", r"\bpulsars?\b", r"\bnebul(a|ae|e|osa)\b", r"\bparsecs?\b",
               r"\bSIMBAD\b", r"\bVizieR\b", r"\bGaia (DR\d|catalog|catalogue|archive)", r"right ascension",
               r"ascensione retta", r"ascensi[oó]n recta", r"ascension droite", r"rektaszension",
               r"cross[- ]match", r"telescop", r"magnitud(e|ine)s? (apparent|assolut|absolut)",
               r"(apparent|absolute) magnitude", r"stellar spectr", r"spettr\w* stellar"),
        re.compile(r"\b(FITS|TESS|Kepler|JWST|Hubble|HST|SDSS|2MASS|WCS)\b"),
        (".fits", ".fit", ".fts", ".fz"),
        (),                                 # the method: engine/domains/science/physics/physics.md
        ("py:astropy", "py:astroquery", "py:photutils", "py:specutils", "py:lightkurve", "py:skyfield"),
        owner="physics", in_agent=True,
    ),
    Playbook(
        FTIR, "FTIR / IR spectra",
        _words(r"\bFT-?IR\b", r"\bATR-FTIR\b", r"infrared spectr", r"spettr\w* (infrarosso|IR\b)", r"spettroscopia IR",
               r"spectr\w* infrarouge", r"espectr\w* infrarroj", r"infrarotspektr", r"\bwavenumbers?\b",
               r"numer[oi] d'onda", r"nombres? d'onde", r"n[uú]meros? de onda", r"wellenzahl", r"cm-1\b", r"cm\^-1",
               r"cm⁻¹", r"\bJCAMP", r"\bbrukeropus\b", r"band assignment", r"assegnazione delle bande"),
        None,
        (".jdx", ".dx", ".jcamp", ".spa", ".spc"),
        (),                                 # the method: engine/domains/science/chemistry/chemistry.md
        ("py:jcamp", "py:brukeropus", "py:scipy"),
        owner="chemistry", in_agent=True,
    ),
    Playbook(
        HISTO, "H&E histology",
        _words(r"\bH ?& ?E\b", r"ha?ematoxylin", r"ematossilin", r"h[eé]matoxyl", r"hematoxilin", r"h[aä]matoxylin",
               r"\beosin", r"whole[- ]slide", r"vetrin\w* (istologic|digital|virtual)", r"istolog", r"histolog",
               r"histopatholog", r"istopatolog", r"histopatolog", r"digital pathology", r"patologia digitale",
               r"pathologie num[eé]rique", r"patolog[ií]a digital", r"stain normali", r"normalizzazione (della |delle )?"
               r"colorazion", r"\bMacenko\b", r"\bopenslide\b"),
        re.compile(r"\b(WSI|WSIs)\b"),
        (".svs", ".ndpi", ".mrxs", ".scn", ".vms", ".vmu", ".bif"),
        (),                                 # the method: engine/domains/science/biology/biology.md
        ("py:openslide", "py:skimage", "py:tifffile"),
        owner="biology", in_agent=True,
    ),
)

BY_KEY = {playbook.key: playbook for playbook in PLAYBOOKS}
# The topic -> the domain agent that owns it (on_demand.TOPIC_AGENTS)
OWNERS = {playbook.key: playbook.owner for playbook in PLAYBOOKS if playbook.owner}
GUIDE_HEADING = "## Method guide: "


def detect_domains(text: str, attachment_names: list[str] | tuple[str, ...] = ()) -> list[str]:
    """Domains of the turn, best first (at most MAX_DOMAINS); [] for an unrelated turn."""
    text = text or ""
    scores: list[tuple[int, int, str]] = []
    for order, playbook in enumerate(PLAYBOOKS):
        score = len(playbook.triggers.findall(text)) + (len(playbook.exact.findall(text)) if playbook.exact else 0)
        score += ATTACHMENT_WEIGHT * sum(1 for name in attachment_names if _has_extension(name, playbook.extensions))
        if score:
            scores.append((-score, order, playbook.key))
    return [key for _, _, key in sorted(scores)[:MAX_DOMAINS]]


def _has_extension(name: str, extensions: tuple[str, ...]) -> bool:
    lowered = PurePath(str(name or "")).name.lower()
    if lowered.endswith((".gz", ".bgz", ".bz2")):                    # reads.fastq.gz, calls.vcf.gz
        lowered = lowered.rsplit(".", 1)[0]
    return bool(extensions) and lowered.endswith(extensions)


# --- what is installed -------------------------------------------------------------------------------------------

def module_names() -> list[str]:
    """Every Python module any playbook may name (one probe for all of them)."""
    names = {need[3:] for playbook in PLAYBOOKS for need in (*playbook.tools, *(n for s in playbook.steps for n in s.needs))
             if need.startswith("py:")}
    return sorted(names)


def program_names() -> list[str]:
    names = {need[4:] for playbook in PLAYBOOKS for need in (*playbook.tools, *(n for s in playbook.steps for n in s.needs))
             if need.startswith("bin:")}
    return sorted(names)


_PROBE = ("import importlib.util, sys\n"
          "for name in sys.argv[1:]:\n"
          "    try:\n"
          "        found = importlib.util.find_spec(name) is not None\n"
          "    except Exception:\n"
          "        found = False\n"
          "    print(name, int(found))\n")

_cache: dict[str, tuple[float, frozenset[str]]] = {}
_cache_lock = threading.Lock()


def probe_modules(python: str, names: list[str]) -> frozenset[str]:
    """Modules importable by `python` (one subprocess, no import executed: find_spec only); empty when it cannot run."""
    try:
        run = subprocess.run([python, "-c", _PROBE, *names], capture_output=True, text=True, timeout=PROBE_TIMEOUT_S,
                             check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        logger.info("Agent environment not probed (%s): %s", python, exc)
        return frozenset()
    found = set()
    for line in run.stdout.splitlines():
        name, _, flag = line.strip().partition(" ")
        if flag == "1":
            found.add(name)
    return frozenset(found)


def available(python: str) -> frozenset[str]:
    """"py:<module>" and "bin:<program>" names available to the agent (cached per interpreter)."""
    now = time.monotonic()
    with _cache_lock:
        cached = _cache.get(python)
        if cached and now - cached[0] < AVAILABILITY_TTL_S:
            return cached[1]
    from engine.core.platform.program_paths import which
    found = {f"py:{name}" for name in probe_modules(python, module_names())}
    found |= {f"bin:{name}" for name in program_names() if which(name)}
    result = frozenset(found)
    with _cache_lock:
        _cache[python] = (now, result)
    return result


def clear_cache() -> None:
    with _cache_lock:
        _cache.clear()


# --- rendering ---------------------------------------------------------------------------------------------------

def agent_section(playbook: Playbook) -> str:
    """
    The "## Method guide: <title>" section of the owning agent's playbook, without its heading ("" when the agent or
    the section is missing: logged; tests/unit/domains/framework assert every in_agent topic has one).
    """
    from engine.domains.framework import registry

    agent = registry.get(playbook.owner)
    text = registry.playbook_text(agent) if agent is not None else ""
    heading = f"{GUIDE_HEADING}{playbook.title}\n"
    start = text.find(heading)
    if start < 0:
        logger.warning("The %s agent has no %r section: no method guide for the %s topic", playbook.owner,
                       heading.strip(), playbook.key)
        return ""
    body = text[start + len(heading):]
    following = body.find("\n## ")
    return (body if following < 0 else body[:following]).strip()


def render(key: str, have: frozenset[str] | set[str]) -> str:
    """The compact guide of one domain, with only what is installed (an agent's section: as written there)."""
    playbook = BY_KEY[key]
    lines = []
    for step in playbook.steps:
        if all(need in have for need in step.needs):
            lines.append(step.text)
        elif step.fallback:
            lines.append(step.fallback)
    installed = [need.split(":", 1)[1] for need in playbook.tools if need in have]
    body = agent_section(playbook) if playbook.in_agent else "\n".join(f"- {line}" for line in lines)
    tools_line = f"\nInstalled for run_python / run_shell: {', '.join(installed)}." if installed else ""
    return f"## Method guide: {playbook.title}\n{body}{tools_line}"


NOTEBOOK_NOTE = ("The user asked for a reproducible notebook: at the end of the turn CarlEgid writes the scripts you run "
                 "successfully in this turn into a new .ipynb in outputs/ (with the library versions); do not write it "
                 "yourself.")


def section(domains: list[str], have: frozenset[str] | set[str], notebook: bool = False) -> str:
    """The playbooks of the turn (one string, fixed for the whole turn); "" without domains."""
    if not domains:
        return ""
    parts = [render(key, have) for key in domains]
    if notebook:
        parts.append(NOTEBOOK_NOTE)
    return "\n\n".join(parts)


def enabled(settings) -> bool:
    return bool(getattr(getattr(settings, "agent", None), "domain_playbooks", False))


NOTEBOOK_REQUEST = re.compile(
    r"\.?ipynb\b|\bjupyter\b|\bnotebook\s+(riproducibil|reproducib|reproductib|reproduzierbar|jupyter|python)"
    r"|(reproducible|riproducibile|reproductible|reproduzierbares?|reproducibles?)\s+notebook", re.IGNORECASE)


def wants_notebook(text: str) -> bool:
    """The user asks for a (reproducible / Jupyter) notebook; a bare "notebook" (also "laptop" in Italian) is not enough."""
    return bool(NOTEBOOK_REQUEST.search(text or ""))


def attachment_names(services: ConversationStorage, conversation_id: str) -> list[str]:
    """Names of the files attached to the last user message of the chat (the message of this turn)."""
    try:
        messages = chat_messages(services, conversation_id)
    except Exception:
        return []
    last_user = next((m for m in reversed(messages) if m.get("role") == "user"), None)
    return [str(a.get("name") or "") for a in (last_user or {}).get("attachments") or [] if isinstance(a, dict)]


async def for_turn(services: ConversationStorage, conversation_id: str, user_text: str, active: bool):
    """
    (section for the turn note, DomainTurn or None) of one turn, computed once before its first request.
    `active` = the turn may get instructions at all (model with tools, not fast effort). Both switches off, or no
    domain: ("", None) and nothing else is looked at.
    """
    import asyncio

    from engine.domains.framework import checks as domain_checks

    settings = services.settings
    playbooks_on, checks_on = enabled(settings), domain_checks.enabled(settings)
    if not active or not (playbooks_on or checks_on):
        return "", None
    domains = detect_domains(user_text, attachment_names(services, conversation_id))
    if not domains:
        return "", None
    notebook = playbooks_on and wants_notebook(user_text)
    turn = domain_checks.DomainTurn(domains, checks=checks_on, notebook=notebook)
    text = ""
    if playbooks_on:
        python = str(getattr(settings.agent, "python_executable", "python3"))
        have = await asyncio.to_thread(available, python)
        text = section(domains, have, notebook=notebook)
    return text, turn
