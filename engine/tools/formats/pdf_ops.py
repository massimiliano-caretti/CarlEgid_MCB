"""
The PDF toolkit as tools (to-do RG-2); engine/formats/pdf_ops does the work on pypdf (pure, no I/O but Tesseract's).

  pdf_ops   merge (bookmarks kept, optionally one per file), split (page ranges or every n pages, bookmarks kept),
            rotate, watermark (a text or a PDF page, over or under), encrypt (AES-256, permissions) / decrypt, fill_form
            (optionally flattened), flatten, ocr (a searchable text layer on scanned pages: pdftoppm + Tesseract, in the
            sandbox of the external programs). Every result is a NEW file next to the input (name_merged.pdf...)
            unless `output` names one; replacing an existing file asks and is undoable: every write goes through
            the project's write path (protected folders refused, the turn's restore point, atomic write). Each result
            is read back before it is reported (pages, bookmarks, the form's values, the OCR text).
  pdf_info  read-only: pages, size, encryption, bookmarks, form fields (names, kinds, values, options), XFA, the pages
            without a text layer (scans). Offered on `carlegid mcp-serve` by default.

Both are keyword-only (engine/agents/tool_choice/tool_selector/keywords.py): offered when the request names a PDF
operation, so every other prompt stays as it was. Passwords never reach the permission dialog, the logs or the chat
history (redact_arguments).
"""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path

from engine.core.i18n import msg
from engine.tools.files.files import is_sensitive_path
from engine.tools.formats.pdf_ops_schemas import INFO_SCHEMA, INPUT_SCHEMA, OPERATIONS
from engine.tools.framework.base import (PATH_SCOPE_READ, PATH_SCOPE_WRITE, PROJECT_FILES, Tool, ToolContext,
                                         ToolResult, path_list, resolve_target)
from engine.tools.framework.definition import ToolAnnotations

SECRET_ARGUMENTS = ("password", "owner_password")
SUFFIX = {"merge": "merged", "rotate": "rotated", "watermark": "watermarked", "encrypt": "encrypted",
          "decrypt": "decrypted", "fill_form": "filled", "flatten": "flattened", "ocr": "searchable"}
OCR_NOTE = ("The added text is machine-read (Tesseract): it can hold misread characters; the page image is unchanged "
            "and stays the reference.")
SIGNED_NOTE = ("Note: the input was digitally signed. The new file carries no valid signature (any rewrite breaks it); "
               "the original keeps its signature and is unchanged.")
MAX_FIELDS_SHOWN = 200


class Refused(Exception):
    """A call that cannot run as given: the message says what is missing and what to do."""


def _masked(arguments: dict) -> dict | None:
    if not any(arguments.get(key) for key in SECRET_ARGUMENTS):
        return None
    return {key: ("••••" if key in SECRET_ARGUMENTS and value else value) for key, value in arguments.items()}


def _read(path: Path) -> bytes:
    from engine.formats.pdf_ops import MAX_INPUT_BYTES

    if not path.is_file():
        raise Refused(f"file not found: {path}")
    if path.stat().st_size > MAX_INPUT_BYTES:
        raise Refused(f"{path.name} is larger than {MAX_INPUT_BYTES // (1024 * 1024)} MB")
    data = path.read_bytes()
    if not data.lstrip()[:5].startswith(b"%PDF"):
        raise Refused(f"{path.name} is not a PDF (it does not start with %PDF)")
    return data


class PdfOpsTool(Tool):
    name = "pdf_ops"
    group = "documents"
    path_scope = PATH_SCOPE_WRITE
    path_arguments = ("path", "paths", "stamp", "output")
    write_path_arguments = ("output",)
    project_writes = PROJECT_FILES
    keyword_only = True
    description = (
        "PDF: merge, split, rotate, watermark, encrypt, decrypt, fill_form, flatten, ocr (scans made searchable). A new "
        "file beside the input unless output is given; undoable. Arguments: find_tools 'pdf_ops <action>'.")
    input_schema = INPUT_SCHEMA
    operations = OPERATIONS
    operation_key = "action"
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)

    # ----------------------------------------------------------------- permissions
    def redact_arguments(self, arguments: dict, context: ToolContext) -> dict | None:
        return _masked(arguments)

    def permission_summary(self, arguments: dict) -> str:
        action = str(arguments.get("action") or "?")
        source = ", ".join(path_list(arguments.get("paths"))) or arguments.get("path") or "?"
        target = arguments.get("output") or msg("a new file next to it")
        return msg("PDF {action} of {source} into {target}", action=action, source=source, target=target)

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        """Free: a new file in the working folder or the open project. Asks: elsewhere, sensitive, or replacing."""
        from engine.coding.workspace.paths import is_freely_writable

        sources = self._sources(arguments)
        if any(is_sensitive_path(raw, context) for raw in sources):
            return True
        action = str(arguments.get("action") or "")
        if not sources or action not in OPERATIONS:
            return False                                    # run() refuses it with the reason
        try:
            if action == "split":                           # new names in a folder, never over a file
                output = str(arguments.get("output") or "").strip()
                folder = self._path(output, context) if output else self._path(sources[0], context).parent
                target, replacing = folder / "part.pdf", False
            else:
                target = self._output(arguments, context, self._path(sources[0], context), action)
                replacing = target.exists()
        except Refused:
            return False
        return replacing or is_sensitive_path(str(target)) or not is_freely_writable(target, context)

    # ----------------------------------------------------------------- paths
    @staticmethod
    def _sources(arguments: dict) -> list[str]:
        return path_list(arguments.get("paths")) or path_list(arguments.get("path"))

    def _path(self, raw, context: ToolContext) -> Path:
        return resolve_target(str(raw), self.path_base(context))

    def _output(self, arguments: dict, context: ToolContext, source: Path, action: str) -> Path:
        from engine.storage.output_names import free_file

        output = str(arguments.get("output") or "").strip()
        if not output:
            return free_file(source.parent, f"{source.stem}_{SUFFIX[action]}", ".pdf", mkdir=False)
        target = self._path(output, context)
        if target.is_dir():
            return free_file(target, f"{source.stem}_{SUFFIX[action]}", ".pdf", mkdir=False)
        if target.suffix.lower() != ".pdf":
            raise Refused(f"output must be a .pdf file (or a folder), not {target.name}")
        return target

    def _save(self, context: ToolContext, target: Path, data: bytes) -> Path:
        """The project's write path: protected folders refused, the original kept for undo, an atomic write."""
        from engine.coding.workspace.checkpoints import record_before_change
        from engine.coding.workspace.paths import is_freely_writable
        from engine.coding.workspace.protected_paths import write_problem
        from engine.core.atomic_write import atomic_write

        if not context.computer_access and not is_freely_writable(target, context):
            raise Refused("with computer access disabled I can write only in the working folder of the chat")
        problem = write_problem(target, context)
        if problem:
            raise Refused(problem)
        if target.is_dir():
            raise Refused(f"{target} is a folder")
        original = target.read_bytes() if target.is_file() else None
        record_before_change(context, target, original)
        target.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(target, data)
        return target

    # ----------------------------------------------------------------- run
    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.pdf_ops import PdfOpsError

        action = str(arguments.get("action") or "")
        handler = getattr(self, f"_do_{action}", None)
        if action not in OPERATIONS or handler is None:
            return ToolResult.failure(f"action must be one of: {', '.join(OPERATIONS)}")
        try:
            result = await handler(arguments, context)
            if result.ok and result.files and await asyncio.to_thread(self._any_signed, arguments, context):
                result.output += "\n" + SIGNED_NOTE
            return result
        except (Refused, PdfOpsError) as exc:
            return ToolResult.failure(str(exc))
        except OSError as exc:
            return ToolResult.failure(f"{action}: {exc}")

    def _any_signed(self, arguments: dict, context: ToolContext) -> bool:
        from engine.formats.pdf_ops import is_signed

        paths = [self._path(raw, context) for raw in self._sources(arguments)]
        return any(path.is_file() and is_signed(path.read_bytes()) for path in paths)

    def _source(self, arguments: dict, context: ToolContext) -> tuple[Path, bytes]:
        raw = str(arguments.get("path") or "").strip()
        if not raw:
            raise Refused("path is required: the PDF to work on")
        path = self._path(raw, context)
        return path, _read(path)

    async def _do_merge(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.pdf_ops import page_count
        from engine.formats.pdf_ops.pages import merge, outline_size

        raws = path_list(arguments.get("paths"))
        if len(raws) < 2:
            raise Refused("merge needs paths: two or more PDFs, in order")
        paths = [self._path(raw, context) for raw in raws]
        inputs = [(path.name, _read(path)) for path in paths]
        data, pages, bookmarks = await asyncio.to_thread(merge, inputs, bool(arguments.get("bookmark_files")))
        target = self._save(context, self._output(arguments, context, paths[0], "merge"), data)
        read_back = await asyncio.to_thread(lambda: (page_count(data), outline_size(data)))
        return ToolResult(f"Merged {len(paths)} PDFs into {target}: {pages} pages, {bookmarks} bookmarks.\n"
                          f"Read back: {read_back[0]} pages, {read_back[1]} bookmarks.", files=[target])

    async def _do_split(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.pdf_ops.pages import split
        from engine.storage.output_names import free_file

        path, data = self._source(arguments, context)
        every = arguments.get("every")
        parts = await asyncio.to_thread(split, data, arguments.get("ranges"), int(every) if every else None)
        output = str(arguments.get("output") or "").strip()
        folder = self._path(output, context) if output else path.parent
        if folder.suffix.lower() == ".pdf":
            raise Refused("split writes several files: output must be a folder")
        written = [self._save(context, free_file(folder, f"{path.stem}_p{part.label}", ".pdf", mkdir=False),
                              part.data) for part in parts]
        lines = [f"Split {path.name} into {len(parts)} files in {folder}:"]
        lines += [f"- {target.name}: pages {part.label} of the original ({part.pages} pages, {part.bookmarks} "
                  "bookmarks)" for target, part in zip(written, parts)]
        return ToolResult("\n".join(lines), files=written)

    async def _do_rotate(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.pdf_ops.pages import rotate

        path, data = self._source(arguments, context)
        try:
            degrees = int(arguments.get("degrees"))
        except (TypeError, ValueError):
            raise Refused("degrees is required: 90, 180, 270 (clockwise) or -90") from None
        result, count = await asyncio.to_thread(rotate, data, degrees, arguments.get("pages"))
        target = self._save(context, self._output(arguments, context, path, "rotate"), result)
        return ToolResult(f"Rotated {count} page(s) of {path.name} by {degrees} degrees: {target}", files=[target])

    async def _do_watermark(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.pdf_ops.stamp import watermark

        path, data = self._source(arguments, context)
        text = str(arguments.get("text") or "").strip()
        stamp_raw = str(arguments.get("stamp") or "").strip()
        if bool(text) == bool(stamp_raw):
            raise Refused("watermark needs either text or stamp (a PDF whose first page is the stamp), not both")
        stamp = _read(self._path(stamp_raw, context)) if stamp_raw else None
        opacity = float(arguments.get("opacity") if arguments.get("opacity") is not None else 0.25)
        result, count = await asyncio.to_thread(watermark, data, text, stamp, arguments.get("pages"), opacity,
                                                bool(arguments.get("under")))
        target = self._save(context, self._output(arguments, context, path, "watermark"), result)
        what = f"'{text}'" if text else f"the first page of {Path(stamp_raw).name}"
        return ToolResult(f"Watermarked {count} page(s) of {path.name} with {what}: {target}", files=[target])

    async def _do_encrypt(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.pdf_ops import open_pdf
        from engine.formats.pdf_ops.stamp import encrypt

        path, data = self._source(arguments, context)
        password = str(arguments.get("password") or "")
        if not password:
            raise Refused("password is required: the one that will open the file")
        allow = arguments.get("allow")
        result = await asyncio.to_thread(encrypt, data, password, arguments.get("owner_password") or None, allow)
        await asyncio.to_thread(open_pdf, result, path.name, password)            # it opens with that password
        target = self._save(context, self._output(arguments, context, path, "encrypt"), result)
        rights = ", ".join(allow) if isinstance(allow, list) and allow else ("none" if allow == [] else "all")
        return ToolResult(f"Encrypted (AES-256) {path.name}: {target}. Checked: it opens with the password. "
                          f"Readers may: {rights}. Keep the password: without it the file cannot be opened.",
                          files=[target])

    async def _do_decrypt(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.pdf_ops.stamp import decrypt

        path, data = self._source(arguments, context)
        result = await asyncio.to_thread(decrypt, data, str(arguments.get("password") or ""))
        target = self._save(context, self._output(arguments, context, path, "decrypt"), result)
        return ToolResult(f"Decrypted {path.name}: {target} opens without a password.", files=[target])

    async def _do_fill_form(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.pdf_ops.forms import fill

        path, data = self._source(arguments, context)
        values = arguments.get("values")
        if not isinstance(values, dict) or not values:
            raise Refused("values is required: {field name: value} (the names: pdf_info)")
        flatten = bool(arguments.get("flatten"))
        report = await asyncio.to_thread(fill, data, values, flatten)
        return self._form_result(context, arguments, path, report, "fill_form",
                                 f"Filled {len(report.filled)} field(s) of {path.name}"
                                 + (" and flattened it" if flatten else ""))

    async def _do_flatten(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.pdf_ops.forms import flatten

        path, data = self._source(arguments, context)
        report = await asyncio.to_thread(flatten, data)
        return self._form_result(context, arguments, path, report, "flatten", f"Flattened the form of {path.name}")

    def _form_result(self, context: ToolContext, arguments: dict, path: Path, report, action: str,
                     headline: str) -> ToolResult:
        if report.data is None:
            return ToolResult.failure("nothing written: " + ("; ".join(report.problems) or "no field to fill"))
        target = self._save(context, self._output(arguments, context, path, action), report.data)
        lines = [f"{headline}: {target}"]
        if report.filled:
            lines.append("Filled: " + ", ".join(report.filled))
        lines += [f"Not applied: {problem}" for problem in report.problems]
        lines.append(("Verified" if report.verified else "VERIFICATION FAILED") + ": " + "; ".join(report.checks))
        result = ToolResult("\n".join(lines), files=[target])
        return result.partial({"verify": "; ".join(report.checks)}) if not report.verified else result

    async def _do_ocr(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.pdf_ops.ocr_layer import searchable

        path, data = self._source(arguments, context)
        await context.status(msg("Reading the scanned pages of {name}", name=path.name))
        with tempfile.TemporaryDirectory(prefix="carlegid-pdfocr-") as folder:
            report = await asyncio.to_thread(searchable, data, Path(folder), arguments.get("pages"),
                                             str(arguments.get("lang") or "eng"), bool(arguments.get("force")))
        lines = []
        if report.had_text:
            lines.append(f"Already with text (left as they are; force: read them too): {_pages(report.had_text)}")
        if report.no_words:
            lines.append(f"No words found (blank, a picture, or another language than {report.language}): "
                         f"{_pages(report.no_words)}")
        if report.data is None:
            return ToolResult("\n".join(["Nothing written: no page got a text layer.", *lines]))
        target = self._save(context, self._output(arguments, context, path, "ocr"), report.data)
        sample = await asyncio.to_thread(_text_sample, report.data, report.done[0] - 1)
        lines = [f"Searchable text added to {len(report.done)} page(s) of {path.name} ({report.language}): {target}",
                 f"Pages: {_pages(report.done)}", *lines, f"Read back, page {report.done[0]}: {sample}", OCR_NOTE]
        return ToolResult("\n".join(lines), files=[target])


def _pages(numbers: list[int]) -> str:
    return ", ".join(str(number) for number in numbers[:40]) + (f" (+{len(numbers) - 40})" if len(numbers) > 40 else "")


def _text_sample(data: bytes, index: int, limit: int = 240) -> str:
    from engine.formats.pdf_ops import open_pdf

    text = " ".join((open_pdf(data).pages[index].extract_text() or "").split())
    return (text[:limit] + "...") if len(text) > limit else (text or "(empty)")


# --------------------------------------------------------------------------- #
# pdf_info (read-only)
# --------------------------------------------------------------------------- #

class PdfInfoTool(Tool):
    name = "pdf_info"
    group = "documents"
    read_only = True
    keyword_only = True
    path_scope = PATH_SCOPE_READ
    description = "A PDF's pages, encryption, bookmarks, form fields (names, kinds, values, options) and scanned pages."
    input_schema = INFO_SCHEMA
    annotations = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)

    def redact_arguments(self, arguments: dict, context: ToolContext) -> dict | None:
        return _masked(arguments)

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return is_sensitive_path(arguments.get("path"), context)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Read the structure of the PDF {path}", path=arguments.get("path") or "?")

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.pdf_ops import PdfOpsError

        raw = str(arguments.get("path") or "").strip()
        if not raw:
            return ToolResult.failure("path is required")
        try:
            path = resolve_target(raw, self.path_base(context))
            data = _read(path)
            text = await asyncio.to_thread(describe, path.name, data, arguments.get("password") or None)
        except (Refused, PdfOpsError, OSError) as exc:
            return ToolResult.failure(str(exc))
        return ToolResult(text)


def describe(name: str, data: bytes, password: str | None = None) -> str:
    """The report of pdf_info (pure: bytes in, text out)."""
    from engine.formats.pdf_ops import is_encrypted, open_pdf
    from engine.formats.pdf_ops.forms import fields
    from engine.formats.pdf_ops.ocr_layer import pages_without_text
    from engine.formats.pdf_ops.pages import outline_size

    encrypted = is_encrypted(data)
    if encrypted and not password:
        return (f"{name}: {len(data) / 1024:.0f} KB, ENCRYPTED: give its password to read the rest (pdf_info "
                "password), or decrypt it with pdf_ops decrypt.")
    if encrypted:
        from engine.formats.pdf_ops.stamp import decrypt
        data = decrypt(data, password)
    reader = open_pdf(data, name)
    size = reader.pages[0].mediabox if reader.pages else None
    lines = [f"{name}: {len(reader.pages)} pages, {len(data) / 1024:.0f} KB"
             + (f", first page {float(size.width):.0f} x {float(size.height):.0f} pt" if size is not None else "")
             + (", encrypted (opened with the password)" if encrypted else ", not encrypted"),
             f"Bookmarks: {outline_size(data)}"]
    rotated = [index + 1 for index, page in enumerate(reader.pages) if (page.rotation or 0) % 360]
    if rotated:
        lines.append(f"Rotated pages: {_pages(rotated)}")
    scans = [index + 1 for index in pages_without_text(data)]
    lines.append(f"Pages without a text layer (scans: pdf_ops ocr makes them searchable): {_pages(scans)}" if scans
                 else "Every page has a text layer.")
    found, xfa = fields(data)
    if xfa:
        lines.append("The form is also an XFA form: viewers that use XFA may show other values than the fields below.")
    if not found:
        lines.append("Form fields: none.")
        return "\n".join(lines)
    lines.append(f"Form fields ({len(found)}; fill them with pdf_ops fill_form):")
    for entry in found[:MAX_FIELDS_SHOWN]:
        extras = [entry["type"]]
        if entry.get("page"):
            extras.append(f"page {entry['page']}")
        if entry.get("options"):
            extras.append("options: " + " | ".join(entry["options"][:20]))
        if entry.get("read_only"):
            extras.append("read-only")
        if entry.get("required"):
            extras.append("required")
        value = entry.get("value")
        lines.append(f"- {entry['name']} ({', '.join(extras)}): {value!r}" if value not in (None, "")
                     else f"- {entry['name']} ({', '.join(extras)}): empty")
    if len(found) > MAX_FIELDS_SHOWN:
        lines.append(f"... and {len(found) - MAX_FIELDS_SHOWN} more")
    return "\n".join(lines)


__all__ = ["PdfInfoTool", "PdfOpsTool", "describe"]
