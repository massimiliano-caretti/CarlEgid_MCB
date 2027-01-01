"""
Competitor tables of the "business" agent (tool business_competitors in competitor_tool.py): a subject and its
competitors compared feature by feature, each cell a value WITH its source (a link the agent read with
fetch_webpage, or a file the user gave). Nothing is rated, ranked or scored here and no value is written by the
code: a cell without a source never reaches the table (it is listed as a claim left out), a missing cell reads
"not found".

  build_table(subject, competitors, features, cells)   validated CompetitorTable (BusinessError on bad input)
  render_markdown(table)                                the report: scope and method, the feature comparison
                                                        table with numbered sources, coverage, claims left out
  carlegid_facts()                                      cells about CarlEgid itself, computed from its own code
                                                        (introspection), each with the module it was read from
  competitive_table(...)                                the table with CarlEgid's facts added when asked
  generate_competitive_report(...)                      the whole report; by default CarlEgid vs LangChain,
                                                        AutoGen and CrewAI with only CarlEgid's computed facts

Claims about other products come only from the cells the caller passes with a source: this module knows no
facts about them.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from engine.domains.professional.business import BusinessError

NOT_FOUND = "not found"
DEFAULT_FRAMEWORKS = ("LangChain", "AutoGen", "CrewAI")
MAX_COMPETITORS = 20
MAX_FEATURES = 60
MAX_TEXT = 300
_URL = re.compile(r"^https?://\S+$", re.IGNORECASE)


@dataclass(frozen=True)
class Cell:
    value: str
    source: str          # an http(s) link or a file name


@dataclass
class CompetitorTable:
    subject: str
    competitors: list[str]
    features: list[str]
    cells: dict[tuple[str, str], Cell] = field(default_factory=dict)
    left_out: list[dict] = field(default_factory=list)        # claims given without a source

    @property
    def entities(self) -> list[str]:
        return [self.subject, *self.competitors]

    def sources(self) -> list[str]:
        """The distinct sources in table order (their position + 1 is the footnote number)."""
        seen: list[str] = []
        for feature in self.features:
            for entity in self.entities:
                cell = self.cells.get((entity, feature))
                if cell and cell.source not in seen:
                    seen.append(cell.source)
        return seen

    def rows(self, numbered: bool = False) -> list[list[str]]:
        """One row per feature: the feature, then one value per entity ("not found" when missing)."""
        index = {source: n for n, source in enumerate(self.sources(), 1)}
        rows = []
        for feature in self.features:
            row = [feature]
            for entity in self.entities:
                cell = self.cells.get((entity, feature))
                if cell is None:
                    row.append(NOT_FOUND)
                else:
                    row.append(f"{cell.value} [{index[cell.source]}]" if numbered else cell.value)
            rows.append(row)
        return rows

    def coverage(self) -> dict[str, int]:
        """Sourced cells per entity (out of len(features))."""
        return {entity: sum((entity, f) in self.cells for f in self.features) for entity in self.entities}


def _text(value, what: str) -> str:
    text = " ".join(str(value if value is not None else "").split())
    if not text:
        raise BusinessError(f"{what}: missing")
    if len(text) > MAX_TEXT:
        raise BusinessError(f"{what}: longer than {MAX_TEXT} characters")
    return text.replace("|", "/")                   # a pipe would break the Markdown table


def _names(values, what: str, limit: int) -> list[str]:
    if not isinstance(values, (list, tuple)) or not values:
        raise BusinessError(f"{what}: a non-empty list")
    if len(values) > limit:
        raise BusinessError(f"{what}: at most {limit}")
    names = [_text(v, what) for v in values]
    if len({n.lower() for n in names}) != len(names):
        raise BusinessError(f"{what}: a name is repeated")
    return names


def _source(value) -> str:
    """A link (http / https) or a file name; "" when none was given."""
    text = " ".join(str(value or "").split())
    if not text:
        return ""
    if "://" in text and not _URL.match(text):
        raise BusinessError(f"source {text!r}: only http(s) links or file names")
    return _text(text, "source")


def build_table(subject, competitors, features, cells) -> CompetitorTable:
    subject = _text(subject, "subject")
    competitors = _names(competitors, "competitors", MAX_COMPETITORS)
    if subject.lower() in {c.lower() for c in competitors}:
        raise BusinessError("competitors: the subject is listed among its competitors")
    features = _names(features, "features", MAX_FEATURES)
    table = CompetitorTable(subject, competitors, features)
    by_lower = {name.lower(): name for name in table.entities}
    feature_by_lower = {name.lower(): name for name in features}
    if cells is not None and not isinstance(cells, (list, tuple)):
        raise BusinessError("cells: a list of {entity, feature, value, source}")
    for n, raw in enumerate(cells or (), 1):
        if not isinstance(raw, dict):
            raise BusinessError(f"cell {n}: an object {{entity, feature, value, source}}")
        entity = by_lower.get(_text(raw.get("entity"), f"cell {n} entity").lower())
        feature = feature_by_lower.get(_text(raw.get("feature"), f"cell {n} feature").lower())
        if entity is None:
            raise BusinessError(f"cell {n}: entity {raw.get('entity')!r} is neither the subject nor a competitor")
        if feature is None:
            raise BusinessError(f"cell {n}: feature {raw.get('feature')!r} is not in features")
        value = _text(raw.get("value"), f"cell {n} value")
        source = _source(raw.get("source"))
        if not source:
            table.left_out.append({"entity": entity, "feature": feature, "value": value})
            continue
        if (entity, feature) in table.cells:
            raise BusinessError(f"cell {n}: {entity} / {feature} given twice")
        table.cells[(entity, feature)] = Cell(value, source)
    return table


def _markdown_table(columns: list[str], rows: list[list[str]]) -> str:
    lines = ["| " + " | ".join(columns) + " |", "|" + "---|" * len(columns)]
    lines += ["| " + " | ".join(row) + " |" for row in rows]
    return "\n".join(lines)


def render_markdown(table: CompetitorTable, title: str = "") -> str:
    """The comparison report. Every value in it is a sourced cell; CarlEgid adds no rating or judgement."""
    title = title or f"Competitive analysis: {table.subject} compared with {', '.join(table.competitors)}"
    total = len(table.features)
    coverage = table.coverage()
    parts = [
        f"## {title}",
        "### Scope and method",
        "Each cell is a value with its source: a link that was read or a file that was given. Cells without a "
        f"source are left out of the table and listed below; a missing cell reads \"{NOT_FOUND}\". No rating, "
        "ranking or score is added: compare the values and read the sources.",
        "### Feature Comparison Table",
        _markdown_table(["Feature", *table.entities], table.rows(numbered=True)),
        "### Coverage",
        "\n".join(f"- {entity}: {coverage[entity]} of {total} features with a source" for entity in table.entities),
    ]
    missing = [entity for entity in table.entities if coverage[entity] == 0]
    if missing:
        parts.append(f"No sourced data for {', '.join(missing)}: read their documentation (fetch_webpage) or ask "
                     "the user for it, and pass each value with its link.")
    sources = table.sources()
    parts += ["### Sources", "\n".join(f"{n}. {s}" for n, s in enumerate(sources, 1)) if sources else "None."]
    if table.left_out:
        parts += ["### Claims left out (no source)",
                  "\n".join(f"- {c['entity']} / {c['feature']}: {c['value']}" for c in table.left_out)]
    return "\n\n".join(parts) + "\n"


# --------------------------------------------------------------------------- #
# CarlEgid's own facts (computed from its code)
# --------------------------------------------------------------------------- #

LOOP_FEATURE = "Agent loop composition"
DOMAIN_FEATURE = "Built-in domain agents"


def carlegid_facts(subject: str = "CarlEgid") -> list[dict]:
    """Cells about CarlEgid read from this installation's code at call time (never written by hand)."""
    from engine.agents.loop.agent_loop import AgentLoop
    from engine.domains.framework.registry import BUILTIN_MODULES

    mixins = [base.__name__ for base in AgentLoop.__bases__ if base is not object]
    return [
        {"entity": subject, "feature": LOOP_FEATURE,
         "value": f"class AgentLoop composed of {len(mixins)} mixins ({', '.join(mixins)})",
         "source": "engine/agents/loop/agent_loop.py (AgentLoop.__bases__, read at run time)"},
        {"entity": subject, "feature": DOMAIN_FEATURE,
         "value": f"{len(BUILTIN_MODULES)} built-in domain agent modules registered",
         "source": "engine/domains/framework/registry.py (BUILTIN_MODULES, read at run time)"},
    ]


def competitive_table(subject: str = "CarlEgid", competitors=DEFAULT_FRAMEWORKS, features=None, cells=None,
                      include_carlegid_facts: bool | None = None) -> CompetitorTable:
    """
    The table. include_carlegid_facts (default: when the subject is CarlEgid) adds the cells of carlegid_facts()
    and their features; a cell the caller gives for the same entity / feature wins. Competitors' cells come only
    from `cells`, each with its source.
    """
    if include_carlegid_facts is None:
        include_carlegid_facts = str(subject or "").strip().lower() == "carlegid"
    own = carlegid_facts(_text(subject, "subject")) if include_carlegid_facts else []
    if features is not None and not isinstance(features, (list, tuple)):
        raise BusinessError("features: a list of names")
    features = list(features or [])
    known = {str(f).lower() for f in features}
    features += [c["feature"] for c in own if c["feature"].lower() not in known]
    if cells is not None and not isinstance(cells, (list, tuple)):
        raise BusinessError("cells: a list of {entity, feature, value, source}")
    given = list(cells or [])
    taken = {(str(c.get("entity", "")).lower(), str(c.get("feature", "")).lower()) for c in given
             if isinstance(c, dict)}
    own = [c for c in own if (c["entity"].lower(), c["feature"].lower()) not in taken]
    return build_table(subject, competitors, features, given + own)


def generate_competitive_report(subject: str = "CarlEgid", competitors=DEFAULT_FRAMEWORKS, features=None,
                                cells=None, include_carlegid_facts: bool | None = None) -> str:
    """The report as Markdown (competitive_table + render_markdown)."""
    return render_markdown(competitive_table(subject, competitors, features, cells, include_carlegid_facts))
