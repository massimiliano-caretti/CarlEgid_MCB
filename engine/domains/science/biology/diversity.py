"""
Biodiversity of field data: alpha diversity of each sample and beta diversity between samples.

  alpha   richness S, Shannon H' (natural log) and exp(H') (Hill number of order 1), Simpson's D = sum p^2 and the
          Gini-Simpson 1 - D, inverse Simpson 1/D, Pielou's evenness J = H' / ln S, Berger-Parker dominance, Chao1
          (bias-corrected: S + F1 (F1 - 1) / (2 (F2 + 1))), Hurlbert's rarefied richness E[S_n] when asked
  beta    Bray-Curtis dissimilarity (abundances) and Jaccard distance (presence / absence) for every pair of samples

Input: counts per species (one sample), a table (samples x species), or occurrence records (Darwin Core:
scientificName + individualCount, one record = 1 when the count is missing) grouped by a column such as locality /
eventID. scikit-bio, when installed in the agent environment, gives the same indices (the playbook says how to check).
"""

from __future__ import annotations

import csv
import io
import math
import zipfile
from collections import Counter, OrderedDict
from pathlib import Path
from xml.etree import ElementTree

from engine.domains.science.biology.numeric import BiologyError, Report
from engine.formats.common.safety import UnsafeDocument, safe_xml

MAX_DWCA_BYTES = 512 * 1024 * 1024


def alpha(counts: dict[str, float], rarefy_to: int | None = None) -> dict[str, float]:
    values = [float(v) for v in counts.values() if float(v) > 0]
    if not values:
        raise BiologyError("no species with a positive count")
    total = sum(values)
    richness = len(values)
    props = [v / total for v in values]
    shannon = -sum(p * math.log(p) for p in props)
    simpson = sum(p * p for p in props)
    singletons = sum(1 for v in values if v == 1)
    doubletons = sum(1 for v in values if v == 2)
    integer = all(float(v).is_integer() for v in values)
    result = OrderedDict(
        individuals=total, richness=richness, shannon_H=shannon, hill_1=math.exp(shannon), simpson_D=simpson,
        gini_simpson=1 - simpson, inverse_simpson=1 / simpson,
        pielou_J=shannon / math.log(richness) if richness > 1 else float("nan"),
        berger_parker=max(values) / total)
    if integer:
        result["chao1"] = richness + singletons * (singletons - 1) / (2 * (doubletons + 1))
    if rarefy_to and integer:
        n = int(rarefy_to)
        if n > total:
            raise BiologyError(f"cannot rarefy to {n}: the sample has {int(total)} individuals")
        log_all = math.lgamma(total + 1) - math.lgamma(n + 1) - math.lgamma(total - n + 1)
        expected = 0.0
        for v in values:
            if total - v >= n:
                log_without = math.lgamma(total - v + 1) - math.lgamma(n + 1) - math.lgamma(total - v - n + 1)
                expected += 1 - math.exp(log_without - log_all)
            else:
                expected += 1
        result[f"rarefied_richness_{n}"] = expected
    return result


def bray_curtis(a: dict[str, float], b: dict[str, float]) -> float:
    species = set(a) | set(b)
    shared = sum(min(float(a.get(s, 0)), float(b.get(s, 0))) for s in species)
    total = sum(float(v) for v in a.values()) + sum(float(v) for v in b.values())
    return 1 - 2 * shared / total if total else float("nan")


def jaccard(a: dict[str, float], b: dict[str, float]) -> float:
    sa = {s for s, v in a.items() if float(v) > 0}
    sb = {s for s, v in b.items() if float(v) > 0}
    union = sa | sb
    return 1 - len(sa & sb) / len(union) if union else float("nan")


def report(samples: dict[str, dict[str, float]], rarefy_to: int | None = None) -> Report:
    if not samples:
        raise BiologyError("no samples")
    out = Report()
    for name, counts in samples.items():
        values = alpha(counts, rarefy_to)
        out.rows.append({"sample": name, **values})
        out.lines.append(f"{name}: " + ", ".join(f"{k} = {v:.4g}" for k, v in values.items()))
    names = list(samples)
    if len(names) > 1:
        out.lines.append("Beta diversity (Bray-Curtis on abundances / Jaccard on presence):")
        for i, a in enumerate(names):
            for b in names[i + 1:]:
                out.lines.append(f"  {a} vs {b}: Bray-Curtis {bray_curtis(samples[a], samples[b]):.4f}, "
                                 f"Jaccard {jaccard(samples[a], samples[b]):.4f}")
    return out


# --------------------------------------------------------------------------- #
# Reading the data
# --------------------------------------------------------------------------- #

def _sniff(text: str):
    try:
        return csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
    except csv.Error:
        return csv.excel_tab if "\t" in text[:4096] else csv.excel


def _number(value) -> float:
    text = str(value or "").strip().replace(",", ".")
    return float(text) if text else 0.0


def from_table(text: str, group_by: str = "", species_column: str = "", count_column: str = "") -> dict:
    """Occurrence records (one row per record) or a wide table (first column = sample, other columns = species)."""
    try:
        rows = list(csv.DictReader(io.StringIO(text), dialect=_sniff(text)))
    except csv.Error as exc:                     # a field over the csv limit, a NUL byte...
        raise BiologyError(f"unreadable table: {exc}") from None
    if not rows:
        raise BiologyError("the table is empty")
    columns = {c.lower(): c for c in rows[0] if c}
    species_col = columns.get((species_column or "").lower()) or columns.get("scientificname") or \
        columns.get("species") or columns.get("taxon")
    if species_col:
        count_col = columns.get((count_column or "").lower()) or columns.get("individualcount") or \
            columns.get("count") or columns.get("abundance")
        group_col = columns.get((group_by or "").lower()) if group_by else None
        if group_by and not group_col:
            raise BiologyError(f"no column {group_by!r} (columns: {', '.join(rows[0])})")
        samples: dict[str, Counter] = {}
        for row in rows:
            name = str(row.get(species_col) or "").strip()
            if not name:
                continue
            sample = str(row.get(group_col) or "").strip() if group_col else "all records"
            count = _number(row.get(count_col)) if count_col and str(row.get(count_col) or "").strip() else 1.0
            samples.setdefault(sample or "(no value)", Counter())[name] += count
        return {k: dict(v) for k, v in samples.items()}
    first = next(iter(rows[0]))
    return {str(row[first]): {k: _number(v) for k, v in row.items() if k != first and k} for row in rows}


def from_dwca(path: Path, group_by: str = "") -> dict:
    """A Darwin Core Archive (.zip with meta.xml): the occurrence core, grouped by `group_by` (e.g. locality)."""
    try:
        archive = zipfile.ZipFile(path)
    except zipfile.BadZipFile as exc:
        raise BiologyError(f"{path.name} is not a Darwin Core Archive (zip)") from exc
    with archive:
        if sum(i.file_size for i in archive.infolist()) > MAX_DWCA_BYTES:
            raise BiologyError("the archive is larger than 512 MB uncompressed: filter it first (GBIF download "
                               "filters) or read it with run_python")
        names = archive.namelist()
        core_name, delimiter, header_lines, fields = None, ",", 0, {}
        if "meta.xml" in names:
            try:
                root = safe_xml(archive.read("meta.xml"))
            except (ElementTree.ParseError, UnsafeDocument) as exc:
                raise BiologyError(f"meta.xml of {path.name} not read: {exc}") from exc
            core = next((e for e in root.iter() if e.tag.split("}")[-1] == "core"), None)
            if core is not None:
                location = next((e for e in core.iter() if e.tag.split("}")[-1] == "location"), None)
                core_name = (location.text or "").strip() if location is not None else None
                delimiter = (core.get("fieldsTerminatedBy") or ",").encode().decode("unicode_escape")
                header_lines = int(core.get("ignoreHeaderLines") or 0)
                for field_el in core.iter():
                    if field_el.tag.split("}")[-1] == "field" and field_el.get("index") is not None:
                        fields[int(field_el.get("index"))] = field_el.get("term", "").rsplit("/", 1)[-1]
        core_name = core_name or next((n for n in names if n.lower().startswith("occurrence")), None)
        if not core_name or core_name not in names:
            raise BiologyError("no occurrence core found in the archive")
        with archive.open(core_name) as member:                 # declared sizes can lie: the read is capped
            raw = member.read(MAX_DWCA_BYTES + 1)
        if len(raw) > MAX_DWCA_BYTES:
            raise BiologyError("the occurrence core is larger than 512 MB uncompressed: filter it first")
        text = raw.decode("utf-8-sig", errors="replace")
    if fields:
        lines = text.splitlines()[header_lines:]
        header = delimiter.join(fields.get(i, f"column{i}") for i in range(max(fields) + 1))
        text = header + "\n" + "\n".join(lines)
    return from_table(text, group_by)
