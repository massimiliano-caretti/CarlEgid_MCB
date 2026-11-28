"""
Field and bench files of biology read without extra libraries:

  .cnv     Sea-Bird CTD profiles (SBE Data Processing output): the "*" instrument header and the "#" software
           header ("# name 0 = prDM: Pressure, Digiquartz [db]", "# bad_flag = -9.990e-29", "*END*"), then the
           columns; bad-flag values become missing. Summary: depth / pressure range, temperature, salinity and oxygen
           ranges, and the mixed-layer depth when temperature and pressure are present (first depth where T differs
           from the 10 dbar value by more than 0.2 °C, de Boyer Montégut et al. 2004).
  .rdml    qPCR data (RDML 1.x, zip with rdml_data.xml or plain XML): one row per reaction and target with sample,
           well, target, dye and Cq. The relative-quantity maths (ddCt) is a bench calculation done with run_python
           on these rows, shared with the Bioinformatics agent.
"""

from __future__ import annotations

import io
import math
import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree

from engine.domains.science.biology.numeric import BiologyError, Report, Series
from engine.formats.common.safety import UnsafeDocument, safe_xml

MAX_BYTES = 200 * 1024 * 1024


def local(tag: str) -> str:
    return tag.split("}")[-1]


# --------------------------------------------------------------------------- #
# Sea-Bird .cnv
# --------------------------------------------------------------------------- #

def read_cnv(path: Path) -> tuple[list[dict], list[list[float]], dict]:
    """(columns [{"short", "long", "unit"}], rows, header facts)."""
    if Path(path).stat().st_size > MAX_BYTES:
        raise BiologyError("the .cnv file is larger than 200 MB")
    columns, rows, facts = [], [], {"bad_flag": None, "instrument": "", "start_time": ""}
    in_header = True
    with Path(path).open(encoding="latin-1") as handle:
        for line in handle:
            text = line.rstrip("\n")
            if in_header:
                if text.startswith("*END*"):
                    in_header = False
                    continue
                match = re.match(r"#\s*name\s+(\d+)\s*=\s*([^:]+):\s*(.*)", text)
                if match:
                    long_name = match.group(3).strip()
                    unit = re.search(r"\[([^\]]+)\]", long_name)
                    columns.append({"short": match.group(2).strip(), "long": long_name,
                                    "unit": unit.group(1) if unit else ""})
                elif text.startswith("# bad_flag"):
                    facts["bad_flag"] = float(text.split("=")[1])
                elif text.startswith("# start_time"):
                    facts["start_time"] = text.split("=", 1)[1].strip()
                elif text.startswith("* Sea-Bird") and not facts["instrument"]:
                    facts["instrument"] = text[2:].strip()
                continue
            parts = text.split()
            if not parts:
                continue
            try:
                values = [float(v) for v in parts]
            except ValueError:
                continue
            bad = facts["bad_flag"]
            if bad is not None:
                values = [math.nan if v == bad or (bad != 0 and abs(v - bad) <= abs(bad) * 1e-6) else v
                          for v in values]
            rows.append(values)
    if not columns:
        raise BiologyError("no '# name N = ...' column lines: not a Sea-Bird .cnv file")
    if in_header:
        raise BiologyError("no *END* line: the header is not terminated")
    return columns, rows, facts


def _find(columns: list[dict], *prefixes: str) -> int | None:
    for index, column in enumerate(columns):
        short = column["short"].lower()
        if any(short.startswith(p) for p in prefixes):
            return index
    return None


def describe_cnv(path: Path) -> Report:
    columns, rows, facts = read_cnv(path)
    report = Report(title="CTD profile", y_label="pressure / depth (inverted)", x_label="value")
    report.lines.append(f"Sea-Bird CTD file: {len(rows)} scans x {len(columns)} columns"
                        + (f"; {facts['instrument']}" if facts["instrument"] else "")
                        + (f"; start {facts['start_time']}" if facts["start_time"] else ""))
    for index, column in enumerate(columns):
        values = [r[index] for r in rows if index < len(r) and math.isfinite(r[index])]
        if values:
            report.lines.append(f"- {column['short']} ({column['long']}): {min(values):.4g} to {max(values):.4g}")
            report.rows.append({"column": column["short"], "description": column["long"], "unit": column["unit"],
                                "min": min(values), "max": max(values), "count": len(values)})
    pressure = _find(columns, "prdm", "prsm", "pr", "depsm", "dep")
    temperature = _find(columns, "t090", "t068", "tv290", "t190", "t0")
    if pressure is not None and temperature is not None:
        pairs = sorted((r[pressure], r[temperature]) for r in rows
                       if max(pressure, temperature) < len(r) and math.isfinite(r[pressure])
                       and math.isfinite(r[temperature]))
        reference = next((t for p, t in pairs if p >= 10), None)
        if reference is not None:
            mld = next((p for p, t in pairs if p > 10 and abs(t - reference) > 0.2), None)
            report.lines.append("mixed-layer depth (ΔT = 0.2 °C from 10 dbar, de Boyer Montégut 2004): "
                                + (f"{mld:.1f} {columns[pressure]['unit'] or 'dbar'}" if mld is not None else
                                   "deeper than the profile"))
        report.series.append(Series(f"{columns[temperature]['short']} vs {columns[pressure]['short']}",
                                    [t for _, t in pairs], [-p for p, _ in pairs]))
        report.x_label, report.y_label = columns[temperature]["long"], f"-{columns[pressure]['long']}"
    return report


# --------------------------------------------------------------------------- #
# RDML
# --------------------------------------------------------------------------- #

def _rdml_root(path: Path):
    data = Path(path).read_bytes()
    if data[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            name = next((n for n in archive.namelist() if n.lower().endswith(".xml")), None)
            if not name:
                raise BiologyError("the RDML archive holds no XML file")
            with archive.open(name) as member:              # declared sizes can lie: the read is capped
                data = member.read(MAX_BYTES + 1)
            if len(data) > MAX_BYTES:
                raise BiologyError("the RDML XML is larger than 200 MB uncompressed")
    try:
        return safe_xml(data)                               # entity declarations refused in any encoding
    except UnsafeDocument as exc:
        raise BiologyError(f"the file declares XML entities: refused (unsafe XML): {exc}") from exc
    except ElementTree.ParseError as exc:
        raise BiologyError(f"not valid RDML XML: {exc}") from exc


def read_rdml(path: Path) -> Report:
    root = _rdml_root(path)
    if local(root.tag) != "rdml":
        raise BiologyError("not an RDML document (root element is not <rdml>)")
    samples = {s.get("id"): next((c.text for c in s if local(c.tag) == "type"), "") for s in root
               if local(s.tag) == "sample"}
    report = Report()
    for experiment in (e for e in root if local(e.tag) == "experiment"):
        for run in (r for r in experiment if local(r.tag) == "run"):
            for react in (r for r in run if local(r.tag) == "react"):
                sample = next((c.get("id") for c in react if local(c.tag) == "sample"), "")
                for data in (d for d in react if local(d.tag) == "data"):
                    target = next((c.get("id") for c in data if local(c.tag) == "tar"), "")
                    cq_text = next((c.text for c in data if local(c.tag) == "cq"), None)
                    try:
                        cq = float(cq_text) if cq_text not in (None, "") else math.nan
                    except ValueError:
                        cq = math.nan
                    report.rows.append({"experiment": experiment.get("id"), "run": run.get("id"),
                                        "well": react.get("id"), "sample": sample,
                                        "sample_type": samples.get(sample, ""), "target": target,
                                        "cq": cq if math.isfinite(cq) else ""})
    if not report.rows:
        raise BiologyError("no reactions with data in the RDML file")
    targets = sorted({r["target"] for r in report.rows})
    sample_names = sorted({r["sample"] for r in report.rows})
    undetermined = sum(1 for r in report.rows if r["cq"] == "")
    report.lines.append(f"RDML {root.get('version', '')}: {len(report.rows)} reactions, {len(sample_names)} samples, "
                        f"targets {', '.join(targets)}; {undetermined} without Cq (undetermined)")
    for target in targets:
        for sample in sample_names:
            values = [r["cq"] for r in report.rows if r["target"] == target and r["sample"] == sample and r["cq"] != ""]
            if values:
                mean = sum(values) / len(values)
                sd = math.sqrt(sum((v - mean) ** 2 for v in values) / (len(values) - 1)) if len(values) > 1 else 0.0
                report.lines.append(f"- {target} / {sample}: mean Cq {mean:.3f}, SD {sd:.3f} (n = {len(values)})"
                                    + (" — replicates differ by more than 0.5 cycles" if sd > 0.5 else ""))
    return report
