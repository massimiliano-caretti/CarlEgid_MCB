"""Document checks: scripts, actions, attachments, XMP metadata and earlier revisions (check_pdf)."""

from __future__ import annotations

import io
import re
from pathlib import Path

from engine.formats.legal_documents.pdf_content import (
    scan_document,
)

from engine.formats.legal_documents.pdf_redaction.report import (
    MAX_REVISIONS_COMPARED,
    PdfReport,
    _resolve,
    _snip,
    open_reader,
)
from engine.formats.legal_documents.pdf_redaction.pages import _annotations, check_pages


def _name_tree(node, limit: int = 500) -> list[tuple[str, object]]:
    """(name, value) pairs of a PDF name tree."""
    out: list[tuple[str, object]] = []
    stack = [_resolve(node)] if node is not None else []
    visited = 0
    while stack and len(out) < limit and visited < limit * 4:      # visited: a /Kids cycle cannot loop forever
        visited += 1
        current = _resolve(stack.pop())
        if current is None:
            continue
        names = _resolve(current.get("/Names"))
        if names:
            for i in range(0, len(names) - 1, 2):
                out.append((str(_resolve(names[i])), names[i + 1]))
        for kid in _resolve(current.get("/Kids")) or []:
            stack.append(kid)
    return out


def _action_kinds(action, seen: set | None = None, depth: int = 0) -> list[str]:
    """The action types of an action and its /Next chain."""
    action = _resolve(action)
    if action is None or depth > 10 or not hasattr(action, "get"):
        return []
    kinds = [str(action.get("/S", ""))]
    following = _resolve(action.get("/Next"))
    if isinstance(following, list):
        for item in following:
            kinds += _action_kinds(item, seen, depth + 1)
    elif following is not None:
        kinds += _action_kinds(following, seen, depth + 1)
    return kinds


def _script_snippet(action) -> str:
    action = _resolve(action)
    script = _resolve(action.get("/JS")) if hasattr(action, "get") else None
    if script is None:
        return ""
    if hasattr(script, "get_data"):
        script = script.get_data().decode("latin-1", errors="replace")
    return _snip(str(script), 80)


def check_document(report: PdfReport, reader) -> None:
    root = reader.trailer["/Root"].get_object()
    info = reader.metadata or {}
    for key, value in info.items():
        text = str(_resolve(value)).strip()
        if text:
            report.metadata[str(key).lstrip("/")] = _snip(text, 200)
    xmp = _resolve(root.get("/Metadata"))
    if xmp is not None and hasattr(xmp, "get_data"):
        read_xmp(report, xmp.get_data())
    # pages: XMP, PieceInfo, signatures
    for page in reader.pages:
        if page.get("/Metadata") is not None:
            report.page_metadata += 1
        if page.get("/PieceInfo") is not None:
            report.piece_info += 1
    if root.get("/PieceInfo") is not None:
        report.piece_info += 1
    # embedded files
    names = _resolve(root.get("/Names")) or {}
    for name, spec in _name_tree(names.get("/EmbeddedFiles")):
        report.attachments.append(_file_spec_line(name, spec))
    for number, page in enumerate(reader.pages, 1):
        for annotation in _annotations(page):
            subtype = str(annotation.get("/Subtype", ""))
            if subtype == "/FileAttachment":
                report.attachments.append(f"page {number}: " + _file_spec_line("", annotation.get("/FS")))
            action = annotation.get("/A")
            for kind in _action_kinds(action):
                _note_action(report, kind, f"page {number} {subtype[1:]} annotation", action)
            for trigger in (_resolve(annotation.get("/AA")) or {}).values():
                for kind in _action_kinds(trigger):
                    _note_action(report, kind, f"page {number} {subtype[1:]} annotation (additional action)", trigger)
        for trigger in (_resolve(page.get("/AA")) or {}).values():
            for kind in _action_kinds(trigger):
                _note_action(report, kind, f"page {number} open / close", trigger)
    for name, action in _name_tree(names.get("/JavaScript")):
        report.javascript.append(f"document script {name!r}: {_script_snippet(action)}")
    open_action = root.get("/OpenAction")
    if open_action is not None and hasattr(_resolve(open_action), "get"):
        for kind in _action_kinds(open_action):
            _note_action(report, kind, "document open action", open_action)
    for trigger in (_resolve(root.get("/AA")) or {}).values():
        for kind in _action_kinds(trigger):
            _note_action(report, kind, "document additional action", trigger)
    # form fields with values, signatures
    form = _resolve(root.get("/AcroForm"))
    if form is not None:
        stack = list(_resolve(form.get("/Fields")) or [])
        visited = 0
        while stack and visited < 2000:
            visited += 1
            item = _resolve(stack.pop())
            if not hasattr(item, "get"):
                continue
            stack += list(_resolve(item.get("/Kids")) or [])
            if str(item.get("/FT", "")) == "/Sig" and item.get("/V") is not None:
                report.signed = True
            value = item.get("/V")
            if value is not None and str(item.get("/FT", "")) != "/Sig" and str(_resolve(value)).strip():
                report.form_fields.append(f"{item.get('/T', '?')!s}: {_snip(str(_resolve(value)), 80)!r}")
            for trigger in (_resolve(item.get("/AA")) or {}).values():
                for kind in _action_kinds(trigger):
                    _note_action(report, kind, f"form field {item.get('/T', '?')!s}", trigger)
    report.encrypted = reader.is_encrypted
    properties = _resolve(root.get("/OCProperties"))
    if properties is not None:
        from engine.formats.legal_documents.pdf_content import hidden_layers

        hidden = hidden_layers(root)
        for group in _resolve(properties.get("/OCGs")) or []:
            if getattr(group, "idnum", None) in hidden:
                report.hidden_layers.append(f"layer {str(_resolve(group).get('/Name', '?'))!r} is OFF by default")


def _note_action(report: PdfReport, kind: str, where: str, action) -> None:
    if kind == "/JavaScript":
        report.javascript.append(f"{where}: {_script_snippet(action)}")
    elif kind in ("/Launch", "/SubmitForm", "/ImportData", "/GoToR", "/GoToE"):
        report.actions.append(f"{where}: {kind[1:]} action")


def _file_spec_line(name: str, spec) -> str:
    spec = _resolve(spec)
    if not hasattr(spec, "get"):
        return name or "attachment"
    filename = str(_resolve(spec.get("/UF") or spec.get("/F") or name or "attachment"))
    size = ""
    embedded = _resolve(spec.get("/EF"))
    if embedded is not None:
        stream = _resolve(embedded.get("/F"))
        if stream is not None:
            params = _resolve(stream.get("/Params")) or {}
            length = params.get("/Size") if hasattr(params, "get") else None
            size = f", {int(length):,} bytes" if length is not None else ""
    description = spec.get("/Desc")
    return f"{filename}{size}" + (f" ({_snip(str(description), 60)})" if description else "")


XMP_FIELDS = {"CreatorTool": "creator tool", "Producer": "producer", "creator": "author", "title": "title",
              "CreateDate": "created", "ModifyDate": "modified", "MetadataDate": "metadata date",
              "DocumentID": "document ID", "InstanceID": "instance ID", "OriginalDocumentID": "original document ID",
              "Keywords": "keywords", "description": "description", "rights": "rights", "Company": "company"}


def read_xmp(report: PdfReport, data: bytes) -> None:
    from engine.formats.common.safety import safe_xml

    try:
        root = safe_xml(data[:4_000_000])
    except Exception:                                # noqa: BLE001 - an unreadable XMP packet is reported raw
        report.xmp["packet"] = f"{len(data):,} bytes (not readable XML)"
        return
    for element in root.iter():
        if not isinstance(element.tag, str):
            continue
        local = element.tag.split("}", 1)[-1]
        if local in XMP_FIELDS:
            text = " ".join(t.strip() for t in element.itertext() if t.strip())
            if text:
                report.xmp[XMP_FIELDS[local]] = _snip(text, 200)
        for key, value in element.attrib.items():
            attribute = key.split("}", 1)[-1]
            if attribute in XMP_FIELDS and value.strip():
                report.xmp[XMP_FIELDS[attribute]] = _snip(value, 200)
        if local == "History":
            for event in element.iter():
                if not isinstance(event.tag, str) or event.tag.split("}", 1)[-1] != "li":
                    continue
                values = {k.split("}", 1)[-1]: v for k, v in event.attrib.items()}
                for child in event.iter():
                    if isinstance(child.tag, str) and child is not event and (child.text or "").strip():
                        values[child.tag.split("}", 1)[-1]] = child.text.strip()
                parts = [values.get(k, "") for k in ("action", "when", "softwareAgent", "changed")]
                if any(parts):
                    report.xmp_history.append(" ".join(p for p in parts if p))


def _words(text: str) -> set[str]:
    return set(re.findall(r"\w{3,}", text))


def check_history(report: PdfReport, data: bytes, final_text: str) -> None:
    """Incremental updates: the earlier revisions are the file cut after each earlier %%EOF."""
    ends = [m.end() for m in re.finditer(rb"%%EOF[\r\n]*", data)]
    linearized = b"/Linearized" in data[:2048]
    revisions = len(ends) - (1 if linearized and len(ends) > 1 else 0)
    report.revisions = max(1, revisions)
    if report.revisions <= 1:
        return
    earlier = ends[1 if linearized else 0:-1]
    final_words = _words(final_text)
    for number, end in enumerate(earlier[:MAX_REVISIONS_COMPARED], 1):
        try:
            reader = open_reader(io.BytesIO(data[:end]))
            text = " ".join((page.extract_text() or "") for page in reader.pages[:200])
            info = reader.metadata or {}
        except Exception as exc:                     # noqa: BLE001 - an earlier revision may not stand alone
            report.revision_notes.append(f"revision {number} ({end:,} bytes): not readable alone ({exc})")
            continue
        gone = sorted(_words(text) - final_words)
        line = f"revision {number} ({end:,} bytes, {len(reader.pages)} pages)"
        if gone:
            line += f": {len(gone)} words no longer shown in the final version, still in the file: " + ", ".join(
                gone[:30]) + (" ..." if len(gone) > 30 else "")
        author = info.get("/Author") if info else None
        if author and str(author) != report.metadata.get("Author"):
            line += f"; author then: {str(author)!r}"
        report.revision_notes.append(line)


def check_pdf(path: Path, max_pages: int = 500) -> PdfReport:
    data = Path(path).read_bytes()
    reader = open_reader(io.BytesIO(data))
    report = PdfReport(Path(path).name, len(reader.pages))
    pages = list(reader.pages[:max_pages])
    if len(reader.pages) > max_pages:
        report.truncated = True
    scans, _interpreter = scan_document(reader, pages)
    check_pages(report, scans, pages)
    check_document(report, reader)
    final_text = " ".join((page.extract_text() or "") for page in pages)
    check_history(report, data, final_text)
    return report
