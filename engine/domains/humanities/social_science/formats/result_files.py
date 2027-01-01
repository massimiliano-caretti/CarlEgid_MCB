"""IRaMuTeQ result folders, statistics-app archives and LimeSurvey structures summarised."""

from __future__ import annotations

import configparser
import re
from pathlib import Path

from engine.formats.common.safety import SafeZip, safe_xml

from engine.domains.humanities.social_science.formats.common import _iter, _local


# --------------------------------------------------------------------------- #
# IRaMuTeQ result folders
# --------------------------------------------------------------------------- #

def read_result_folder(folder: Path, max_chars: int = 6000) -> dict:
    """The analysis folder IRaMuTeQ writes: its settings (.ira / .cfg), text reports and CSV tables, summarised."""
    if not folder.is_dir():
        raise ValueError(f"{folder} is not a folder")
    files = sorted(p for p in folder.rglob("*") if p.is_file())[:500]
    result = {"folder": str(folder), "files": [str(p.relative_to(folder)) for p in files], "settings": {},
              "reports": {}, "tables": {}}
    budget = max_chars
    for path in files:
        suffix = path.suffix.lower()
        if suffix in (".ira", ".cfg", ".ini"):
            parser = configparser.ConfigParser(interpolation=None, strict=False)
            try:
                parser.read_string(path.read_text(encoding="utf-8", errors="replace"))
                result["settings"][path.name] = {s: dict(parser[s]) for s in parser.sections()}
            except configparser.Error:
                continue
        elif suffix == ".txt" and budget > 0:
            text = path.read_text(encoding="utf-8", errors="replace")[:min(budget, 3000)]
            result["reports"][path.name] = text
            budget -= len(text)
        elif suffix == ".csv" and len(result["tables"]) < 12:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
            result["tables"][path.name] = {"rows": len(lines), "first_lines": lines[:8]}
    return result


# --------------------------------------------------------------------------- #
# Statistics apps and survey tools
# --------------------------------------------------------------------------- #

TAG = re.compile(r"<[^>]+>")


def _html_text(html: str, limit: int) -> str:
    html = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", html)
    text = TAG.sub(" ", html).replace("&nbsp;", " ").replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
    return re.sub(r"\s+", " ", text).strip()[:limit]


def read_stats_archive(path: Path, max_chars: int = 8000) -> dict:
    """A jamovi .omv or JASP .jasp file (zips): members, the JSON metadata (variables) and the results as text."""
    import json

    with SafeZip(path) as archive:
        names = archive.namelist()
        metadata, results = {}, ""
        for name in names:
            low = name.lower()
            if low.endswith(".json") and len(metadata) < 6:
                try:
                    data = json.loads(archive.read(name, 4 * 1024 * 1024).decode("utf-8", "replace"))
                except (ValueError, KeyError):
                    continue
                fields = data.get("fields") if isinstance(data, dict) else None
                if isinstance(data, dict) and isinstance(data.get("dataSet"), dict):
                    fields = data["dataSet"].get("fields") or fields
                if isinstance(fields, list):
                    metadata[name] = [{"name": f.get("name"), "type": f.get("measureType") or f.get("dataType")}
                                      for f in fields if isinstance(f, dict)][:200]
                else:
                    metadata[name] = sorted(data)[:40] if isinstance(data, dict) else type(data).__name__
            elif low.endswith((".html", ".htm")) and len(results) < max_chars:
                results += _html_text(archive.read(name).decode("utf-8", "replace"), max_chars - len(results)) + "\n"
    return {"format": "jamovi" if path.suffix.lower() == ".omv" else "JASP", "members": names[:200],
            "metadata": metadata, "results_text": results.strip()}


def read_limesurvey_structure(path: Path) -> dict:
    """A LimeSurvey survey structure (.lss XML): groups and questions with their codes and types."""
    root = safe_xml(path.read_bytes())

    def rows(section: str) -> list[dict]:
        block = next(iter(_iter(root, section)), None)
        if block is None:
            return []
        return [{_local(cell.tag): (cell.text or "").strip() for cell in row} for row in _iter(block, "row")]

    questions = rows("questions")
    l10n = {q.get("qid"): q.get("question") for q in rows("question_l10ns")}
    groups = {g.get("gid"): g.get("group_name") for g in rows("groups") + rows("group_l10ns") if g.get("group_name")}
    listed = [{"code": q.get("title"), "type": q.get("type"), "group": groups.get(q.get("gid"), q.get("gid")),
               "text": _html_text(q.get("question") or l10n.get(q.get("qid")) or "", 300),
               "subquestion_of": q.get("parent_qid") if q.get("parent_qid") not in (None, "", "0") else None}
              for q in questions]
    return {"format": "LimeSurvey .lss", "groups": sorted({str(g) for g in groups.values()}),
            "questions": [q for q in listed if not q["subquestion_of"]][:500],
            "subquestions": sum(1 for q in listed if q["subquestion_of"])}
