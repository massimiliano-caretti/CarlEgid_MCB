"""Qualitative coding projects: REFI-QDA (.qdpx), QualCoder and Taguette (SQLite opened read-only)."""

from __future__ import annotations

import sqlite3
from collections import Counter
from contextlib import contextmanager
from pathlib import Path

from engine.formats.common.safety import SafeZip, safe_xml

from engine.domains.humanities.social_science.formats.common import MAX_SEGMENTS, _children, _iter, _local


# --------------------------------------------------------------------------- #
# Qualitative coding projects
# --------------------------------------------------------------------------- #

def _code_tree(codes_el, parent: str = "") -> list[dict]:
    result = []
    for code in _children(codes_el, "Code"):
        name = code.get("name") or ""
        path = f"{parent}/{name}" if parent else name
        result.append({"guid": code.get("guid"), "path": path})
        result += _code_tree(code, path)
    return result


def read_qdpx(path: Path) -> dict:
    """A REFI-QDA project (.qdpx zip with project.qde, or a bare .qde / .qdc codebook)."""
    if path.suffix.lower() in (".qde", ".qdc"):
        root, archive = safe_xml(path.read_bytes()), None
    else:
        archive = SafeZip(path)
        name = next((n for n in archive.namelist() if n.lower().endswith(".qde")), None)
        if not name:
            archive.close()
            raise ValueError("no project.qde inside the .qdpx")
        root = archive.xml(name)
    try:
        codes_parent = next(iter(_iter(root, "Codes")), None)
        codes = _code_tree(codes_parent) if codes_parent is not None else []
        names = {code["guid"]: code["path"] for code in codes}
        usage, segments, sources = Counter(), [], []
        for source in [s for s in root.iter() if _local(s.tag).endswith("Source")]:
            sources.append({"name": source.get("name"), "type": _local(source.tag)})
            text = _source_text(archive, source)
            for selection in [s for s in source.iter() if _local(s.tag).endswith("Selection")]:
                for ref in _iter(selection, "CodeRef"):
                    code = names.get(ref.get("targetGUID"), ref.get("targetGUID"))
                    usage[code] += 1
                    if len(segments) < MAX_SEGMENTS and text is not None:
                        start, end = int(selection.get("startPosition") or 0), int(selection.get("endPosition") or 0)
                        segments.append({"code": code, "source": source.get("name"), "text": text[start:end][:300]})
        notes = [("".join(n.itertext())).strip()[:300] for n in _iter(root, "Note")][:MAX_SEGMENTS]
    finally:
        if archive is not None:
            archive.close()
    return {"format": "REFI-QDA", "codes": [c["path"] for c in codes], "sources": sources,
            "code_usage": dict(usage.most_common()), "segments_sample": segments, "memos": notes}


def _source_text(archive, source) -> str | None:
    raw = source.get("plainTextPath") or ""
    if archive is None or not raw.startswith("internal://"):
        return None
    member = "sources/" + raw[len("internal://"):]
    try:
        return archive.read(member).decode("utf-8", "replace")
    except (KeyError, ValueError):
        return None


@contextmanager
def _readonly(path: Path):
    """The database read-only and immutable, CLOSED at the end (sqlite3's own `with` only commits). The path is a
    percent-encoded file URI: a "#" or "?" in a folder name would otherwise cut the URI."""
    connection = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro&immutable=1", uri=True)
    try:
        yield connection
    except sqlite3.DatabaseError as exc:         # not a database, or a damaged one
        raise ValueError(f"{path.name}: not a readable database ({exc})") from None
    finally:
        connection.close()


def _tables(connection) -> set[str]:
    return {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def read_qualcoder(path: Path) -> dict:
    """A QualCoder project database (.qda, inside the project folder): codes, categories, codings, memos."""
    database = path / "data.qda" if path.is_dir() else path
    with _readonly(database) as connection:
        if not {"code_name", "code_text", "source"} <= _tables(connection):
            raise ValueError("not a QualCoder database (tables code_name / code_text / source missing)")
        categories = {cat: (name, sup) for cat, name, sup in
                      connection.execute("SELECT catid, name, supercatid FROM code_cat")}

        def category_path(cat):
            parts, guard = [], 0
            while cat in categories and guard < 50:
                parts.insert(0, categories[cat][0])
                cat, guard = categories[cat][1], guard + 1
            return "/".join(parts)

        codes = {cid: (f"{category_path(cat)}/{name}" if category_path(cat) else name)
                 for cid, name, cat in connection.execute("SELECT cid, name, catid FROM code_name")}
        usage = Counter(codes.get(cid, str(cid)) for (cid,) in connection.execute("SELECT cid FROM code_text"))
        segments = [{"code": codes.get(cid, str(cid)), "source": source, "text": (text or "")[:300]}
                    for cid, source, text in connection.execute(
                        "SELECT ct.cid, s.name, ct.seltext FROM code_text ct LEFT JOIN source s ON s.id = ct.fid "
                        f"LIMIT {MAX_SEGMENTS}")]
        sources = [{"name": name} for (name,) in connection.execute("SELECT name FROM source")]
        memos = [m[:300] for (m,) in connection.execute("SELECT memo FROM code_name WHERE memo != ''")][:MAX_SEGMENTS]
    return {"format": "QualCoder", "codes": sorted(codes.values()), "sources": sources,
            "code_usage": dict(usage.most_common()), "segments_sample": segments, "memos": memos}


def read_taguette(path: Path) -> dict:
    """A Taguette database (SQLite): documents, tags, highlights."""
    with _readonly(path) as connection:
        if not {"tags", "highlights", "highlight_tags", "documents"} <= _tables(connection):
            raise ValueError("not a Taguette database (tables tags / highlights / documents missing)")
        tags = {tid: name for tid, name in connection.execute("SELECT id, path FROM tags")}
        usage = Counter(tags.get(tid, str(tid)) for (tid,) in connection.execute("SELECT tag_id FROM highlight_tags"))
        segments = [{"code": tags.get(tid, str(tid)), "source": doc, "text": (snippet or "")[:300]}
                    for tid, doc, snippet in connection.execute(
                        "SELECT ht.tag_id, d.name, h.snippet FROM highlight_tags ht JOIN highlights h ON "
                        f"h.id = ht.highlight_id LEFT JOIN documents d ON d.id = h.document_id LIMIT {MAX_SEGMENTS}")]
        sources = [{"name": name} for (name,) in connection.execute("SELECT name FROM documents")]
    return {"format": "Taguette", "codes": sorted(tags.values()), "sources": sources,
            "code_usage": dict(usage.most_common()), "segments_sample": segments, "memos": []}


def read_coding_project(path: Path) -> dict:
    suffix = path.suffix.lower()
    if suffix in (".qdpx", ".qde", ".qdc"):
        return read_qdpx(path)
    if suffix == ".qda" or (path.is_dir() and (path / "data.qda").is_file()):
        return read_qualcoder(path)
    if suffix in (".sqlite", ".sqlite3", ".db"):
        return read_taguette(path)
    raise ValueError("coding project: .qdpx / .qde / .qdc (REFI-QDA), QualCoder .qda, Taguette .sqlite3")
