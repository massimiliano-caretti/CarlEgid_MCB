"""The description of an instance and the comparison of instances."""

from __future__ import annotations

import re
from pathlib import Path

from engine.formats.finance.common import NOTICE, FinanceError, fmt_amount, mask_id

from engine.formats.finance.xbrl.concepts import (
    COMPANY_FACTS,
    LINES,
    LINE_BY_KEY,
    _plain,
    checks,
    key_values,
    period_ends,
    ratios,
    split_name,
)
from engine.formats.finance.xbrl.model import MAX_COLUMNS
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.formats.finance.xbrl.model import Fact, Instance


# --------------------------------------------------------------------------- #
# Description and comparison
# --------------------------------------------------------------------------- #

def _company_fact(fact: Fact) -> str:
    """The label of a company data fact ('' for the other facts)."""
    if fact.numeric or not fact.text:
        return ""
    return next((label for pattern, label in COMPANY_FACTS if re.search(pattern, fact.local_name)), "")


def company_lines(instance: Instance, mask: bool = True) -> list[str]:
    """Company data on top; tax / registration ids masked unless mask is False (the user asked for them)."""
    lines = []
    for pattern, label in COMPANY_FACTS:
        fact = next((f for f in instance.facts if not f.numeric and f.text and re.search(pattern, f.local_name)), None)
        if fact is not None:
            value = mask_id(fact.text) if mask and label == "Tax / registration id" else fact.text[:120]
            lines.append(f"{label}: {value}")
    entity = next((c for c in instance.contexts.values() if c.entity), None)
    if entity is not None:
        lines.append(f"Entity identifier: {mask_id(entity.entity) if mask else entity.entity}"
                     + (f" (scheme {entity.scheme})" if entity.scheme else ""))
    return lines


def describe(instance: Instance, max_facts: int = 60, mask: bool = True) -> str:
    """Readable view of a statement: company, periods, main lines per year, ratios, checks, other facts."""
    currency = instance.currency
    numeric = [f for f in instance.facts if f.numeric]
    dimensional = sum(1 for f in instance.facts if (c := instance.contexts.get(f.context_ref)) is not None and c.dims)
    out = [f"{instance.format} financial statement {instance.name}: {len(instance.facts)} facts ({len(numeric)} "
           f"numeric, {dimensional} with dimensions), {len(instance.contexts)} contexts, {len(instance.units)} units"]
    if instance.taxonomies:
        out.append("Taxonomies: " + ", ".join(instance.taxonomies))
    if instance.schema_refs:
        out.append("Schema: " + ", ".join(Path(ref).name or ref for ref in instance.schema_refs[:3])
                   + " (not downloaded: labels from the concept names)")
    out += company_lines(instance, mask)
    units = sorted({u.measure for u in instance.units.values() if u.measure})
    if units:
        out.append("Units: " + ", ".join(units[:8]))
    scaled = sorted({f.scale for f in numeric if f.scale})
    if scaled:
        out.append("Inline scale used: " + ", ".join(f"10^{s}" for s in scaled) + " (values below are in units)")
    rounding = sorted({f.decimals for f in numeric if f.decimals and f.decimals != "INF"},
                      key=lambda d: int(d) if d.lstrip("-").isdigit() else 0)
    if rounding:
        out.append("Decimals declared: " + ", ".join(rounding) + " (-3 = rounded to thousands, 0 = units, 2 = cents)")
    ends = period_ends(instance)
    out.append("Periods (end dates): " + (", ".join(ends[:6]) if ends else "none without dimensions"))
    columns = ends[:MAX_COLUMNS]
    per_end = {end: key_values(instance, end) for end in columns}
    if columns and any(per_end.values()):
        out.append("")
        out.append("Main lines" + (f" ({currency})" if currency else "") + ": " + " | ".join(columns))
        for statement, title in (("BS", "Balance sheet"), ("IS", "Income statement")):
            rows = [line for line in LINES if line.statement == statement and any(line.key in per_end[e] for e in columns)]
            if not rows:
                continue
            out.append(f"{title}:")
            for line in rows:
                cells = [fmt_amount(per_end[e][line.key][0]) if line.key in per_end[e] else "-" for e in columns]
                concept = next((per_end[e][line.key][1].concept for e in columns if line.key in per_end[e]), "")
                derived = line.key == "total_liabilities" and not re.search(r"Liabilities$", concept)
                source = "derived: total equity and liabilities - equity" if derived else concept
                out.append(f"  {line.label} [{line.italian}]: {' | '.join(cells)}  ({source})")
        latest = per_end[columns[0]]
        found_ratios = ratios(latest, currency)
        if found_ratios:
            out.append("")
            out.append(f"Ratios {columns[0]}:")
            out += [f"  {name}: {text}" for name, text in found_ratios]
        for end in columns[:2]:
            found_checks = checks(per_end[end], currency)
            if found_checks:
                out.append(f"Checks {end}:")
                out += [f"  {text}" for text in found_checks]
        if len(columns) > 1:
            out.append("")
            out += compare_columns([(columns[0], per_end[columns[0]]), (columns[1], per_end[columns[1]])], currency)
    mapped = {id(v[1]) for values in per_end.values() for v in values.values()}
    others = [f for f in instance.facts if id(f) not in mapped and (f.numeric or f.text) and not _company_fact(f)
              and (context := _plain(instance, f)) is not None
              and (not f.numeric or not columns or context.period_end == columns[0])]
    if others:
        out.append("")
        out.append(f"Other facts ({len(others)}, by concept name):")
        for fact in others[:max_facts]:
            shown = fmt_amount(fact.value) if fact.numeric else (fact.text[:100] or "(empty)")
            if fact.nil:
                shown = "nil"
            out.append(f"  {split_name(fact.local_name)} [{fact.concept}] {_plain(instance, fact).period}: {shown}")
        if len(others) > max_facts:
            out.append(f"  ... {len(others) - max_facts} more")
    if instance.issues:
        out.append("")
        out.append("Issues:")
        out += [f"  - {issue}" for issue in instance.issues]
    out.append("")
    out.append(NOTICE)
    return "\n".join(out)


def compare_columns(columns: list[tuple[str, dict]], currency: str = "") -> list[str]:
    """Lines of a comparison: each main line across the columns, with the change between the first two."""
    names = [name for name, _ in columns]
    out = [f"Comparison {' vs '.join(names)} (change = {names[0]} - {names[1]}):"]
    for line in LINES:
        if not any(line.key in values for _, values in columns):
            continue
        cells = [values[line.key][0] if line.key in values else None for _, values in columns]
        shown = " | ".join(fmt_amount(c) if c is not None else "-" for c in cells)
        change = ""
        if len(cells) > 1 and cells[0] is not None and cells[1] is not None:
            delta = cells[0] - cells[1]
            change = f"; change {fmt_amount(delta, currency)}"
            if cells[1]:
                change += f" ({delta / abs(cells[1]) * 100:+.1f}%)"
        out.append(f"  {line.label}: {shown}{change}")
    ratio_rows: dict[str, list[str]] = {}
    for _, values in columns:
        for name, text in ratios(values):
            ratio_rows.setdefault(name, []).append(text.rsplit("= ", 1)[-1])
    if ratio_rows:
        out.append("  Ratios: " + "; ".join(f"{name} {' | '.join(v)}" for name, v in ratio_rows.items()
                                             if len(v) == len(columns)))
    return out


def compare_instances(instances: list[Instance]) -> str:
    """Comparison between files: the latest period of each file (and its prior year when only one file)."""
    if not instances:
        raise FinanceError("no statements to compare")
    columns: list[tuple[str, dict]] = []
    for instance in instances:
        ends = period_ends(instance)
        wanted = ends[:2] if len(instances) == 1 else ends[:1]
        for end in wanted:
            columns.append((f"{instance.name} {end}" if len(instances) > 1 else end, key_values(instance, end)))
    if len(columns) < 2:
        raise FinanceError("only one period found: give two statements (or one with the prior year)")
    currency = next((i.currency for i in instances if i.currency), "")
    out = compare_columns(columns[:MAX_COLUMNS], currency)
    out.append("")
    out.append(NOTICE)
    return "\n".join(out)


def short_description(instance: Instance) -> str:
    ends = period_ends(instance)
    values = key_values(instance, ends[0]) if ends else {}
    company = next((line.split(": ", 1)[1] for line in company_lines(instance) if line.startswith("Company")), "")
    parts = [f"{instance.format} statement" + (f" of {company}" if company else ""),
             f"{len(instance.facts)} facts", f"periods {', '.join(ends[:3])}" if ends else "no periods"]
    for key in ("total_assets", "revenue", "net_income"):
        if key in values:
            parts.append(f"{LINE_BY_KEY[key].label.lower()} {fmt_amount(values[key][0], instance.currency)}")
    return "; ".join(parts) + ". " + NOTICE
