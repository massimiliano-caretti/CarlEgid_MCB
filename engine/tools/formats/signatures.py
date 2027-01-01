"""
Digital signatures, PEC and PCT (engine/formats/signatures) as tools.

  digital_signature  verify a signed or time-stamped file: .p7m (also nested), .p7s (detached: content = the signed
                     file, else the file next to it), signed PDF (PAdES), signed XML (XAdES), .tsd, .m7m, .tsr;
                     extract writes the signed content into the chat's outputs folder (never over an existing file).
                     check_revocation contacts the CAs' OCSP / CRL servers: only when the user asks, and always
                     confirmed in the permission dialog (it is the only network use)
  pec_mail           PEC messages: read one (kind, certified data, original message, provider signature), chain
                     several (files, a folder, an mbox: sent -> accepted -> delivered), extract the original
                     attachments into the outputs folder
  pct_check          the technical checklist of a PCT deposit envelope (folder / .zip / MIME) or of its receipts

inspect_signed(): what inspect_file says of these files. Every call marks the chat as having read legal data
(engine/security/privacy/sensitive.mark_sensitive). Fiscal codes are masked unless show_identifiers is set (the user asked).
None of the tools is a core tool: engine/agents/tool_choice/tool_selector/ offers them only when the request names the formats
or the words (p7m, firma digitale, PEC, processo civile telematico...), so unrelated prompts stay byte-identical.
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

from engine.coding.workspace.paths import resolve_code_path
from engine.core.i18n import msg
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.base import Tool, ToolContext, ToolResult, truncate
from engine.tools.files.files import is_sensitive_path
from engine.tools.media.subtitles import unique_output
from engine.core.service_views import SettingsView


def signatures_settings(settings):
    from engine.core.settings import SignaturesSettings

    return getattr(settings, "signatures", None) or SignaturesSettings()


def _mark_legal(context: ToolContext, source: str) -> None:
    from engine.security.privacy.sensitive import mark_sensitive

    mark_sensitive(context, "legal", source)


def _size_checked(path: Path, settings) -> None:
    if path.is_file() and path.stat().st_size > int(settings.max_file_mb) * 1024 * 1024:
        raise ValueError(f"{path.name} is larger than {settings.max_file_mb} MB (signatures.max_file_mb)")


def _output(context: ToolContext, name: str, data: bytes) -> Path:
    name = Path(name).name or "content"
    suffix = re.sub(r"[^\w.]", "", Path(name).suffix)[:16]
    stem = name[:len(name) - len(Path(name).suffix)] if Path(name).suffix else name
    target = unique_output(context.workspace / "outputs", stem or "content", suffix)
    target.write_bytes(data)
    return target


def _failure(exc: Exception) -> ToolResult:
    return ToolResult.failure(f"file not read: {exc}")


ERRORS = (ValueError, OSError)


def upload_description(path: Path, settings) -> str:
    """The one line of an uploaded signed file or PEC message."""
    from engine.formats.signatures import is_signature_file, short_description
    from engine.formats.signatures.pec import read_pec

    _size_checked(path, signatures_settings(settings))
    if is_signature_file(path):
        return short_description(path, settings)
    pec = read_pec(path)
    state = {True: "provider signature intact", False: "provider signature ALTERED", None: "signature not verified"}
    return (f"PEC {pec.kind_text}: '{pec.subject}' from {pec.sender}"
            + (f", {len(pec.original_attachments)} original attachment(s)" if pec.original_attachments else "")
            + f"; {state[pec.signature.intact] if pec.signature else 'no provider signature'}")


async def inspect_signed(path: Path, context: ToolContext) -> ToolResult:
    """inspect_file on a .p7m / .p7s / .tsd / .m7m / .tsr or a PEC .eml."""
    from engine.formats.signatures import describe_signed_file
    from engine.formats.signatures.pec import describe_message, is_pec_file, read_pec

    services: SettingsView = context.services
    settings = signatures_settings(services.settings)
    try:
        _size_checked(path, settings)
        if is_pec_file(path):
            from engine.formats.signatures import trust_list

            text = await asyncio.to_thread(lambda: describe_message(read_pec(path, trust_list(services.settings))))
        else:
            text = await asyncio.to_thread(describe_signed_file, path, services.settings)
    except ERRORS as exc:
        return _failure(exc)
    _mark_legal(context, path.name)
    return ToolResult(truncate(text, services.settings.agent.max_tool_output_chars))


class DigitalSignatureTool(Tool):
    name = "digital_signature"
    group = "documents"
    path_scope = "file_read"
    path_arguments = ("path", "content")
    description = (
        "Verifies signed and time-stamped files: CAdES .p7m (also nested) and detached .p7s, signed PDF (PAdES), "
        "signed XML (XAdES), time-stamps .tsd / .m7m / .tsr. Says who signed (name, fiscal code, "
        "organisation), when, the certificate (issuer, validity at signing time, qualified, chain against "
        "signatures.trust_list_file when set) and whether the content is intact. action: verify, or extract (the "
        "signed content as a new file in the outputs folder). Offline except check_revocation (contacts the CAs' "
        "OCSP / CRL servers). PEC: pec_mail; PCT: pct_check."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "The signed / time-stamped file"},
            "action": {"type": "string", "default": "verify",
                       "description": "verify or extract (other = verify)"},
            "content": {"type": "string", "description": "Detached .p7s / .tsr: the signed file (omitted: same name "
                                                        "without the suffix)"},
            "check_revocation": {"type": "boolean", "default": False,
                                 "description": "Online OCSP / CRL check, only if the user asks"},
            "show_identifiers": {"type": "boolean", "default": False,
                                 "description": "Full fiscal codes, only if the user asks"},
        },
        "required": ["path"],
    }
    # extract writes a new file (never over an existing one); check_revocation reaches the CAs' servers
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=True)

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return bool(arguments.get("check_revocation")) or is_sensitive_path(arguments.get("path")) or \
            is_sensitive_path(arguments.get("content"))

    def permission_summary(self, arguments: dict) -> str:
        action, path = arguments.get("action") or "verify", arguments.get("path", "")
        if arguments.get("check_revocation"):
            return msg("digital_signature {action}: {path} - contacts the certificate authorities on the internet "
                       "(OCSP / CRL) to check revocation", action=action, path=path)
        return f"digital_signature {action}: {path}"

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.signatures import read_signed_file, trust_list
        from engine.formats.signatures.model import describe_report

        services: SettingsView = context.services
        settings = signatures_settings(services.settings)
        path = resolve_code_path(str(arguments.get("path", "")), context)
        if not path.is_file():
            return ToolResult.failure(f"file not found: {path}")
        content = None
        if arguments.get("content"):
            content = resolve_code_path(str(arguments["content"]), context)
            if not content.is_file():
                return ToolResult.failure(f"file not found: {content}")
        await context.status(msg("Verifying the signatures of {name}", name=path.name))
        try:
            _size_checked(path, settings)
            if content is not None:
                _size_checked(content, settings)
            report = await asyncio.to_thread(read_signed_file, path, content, trust_list(services.settings))
            if arguments.get("check_revocation"):
                from engine.formats.signatures.revocation import check_report, http_fetch

                await context.status(msg("Checking certificate revocation online"))
                await asyncio.to_thread(check_report, report, http_fetch(float(settings.revocation_timeout_s)))
        except ERRORS as exc:
            return _failure(exc)
        _mark_legal(context, path.name)
        text = describe_report(report, bool(arguments.get("show_identifiers")))
        files = []
        if str(arguments.get("action") or "verify").lower() == "extract":
            content_name = report.content_name or ""
            if report.content is None or not content_name or content_name.startswith("the "):
                text = ("Nothing to extract: " + ("the signed data is the file itself (a signed PDF / XML)"
                                                  if content_name.startswith("the ") or report.signatures else
                                                  "no content inside") + "\n\n" + text)
            else:
                target = await asyncio.to_thread(_output, context, report.content_name, report.content)
                files.append(target)
                text = f"Signed content extracted: {target}\n\n" + text
        return ToolResult(truncate(text, services.settings.agent.max_tool_output_chars), files=files)


def _paths(arguments: dict, context: ToolContext) -> list[Path]:
    raw = arguments.get("paths") or ([arguments["path"]] if arguments.get("path") else [])
    if isinstance(raw, str):
        raw = [raw]
    paths = [resolve_code_path(str(item), context) for item in raw if str(item).strip()]
    missing = [str(p) for p in paths if not p.exists()]
    if missing:
        raise ValueError(f"not found: {', '.join(missing)}")
    if not paths:
        raise ValueError("give path (one message, a folder or an mbox) or paths")
    return paths


class PecMailTool(Tool):
    name = "pec_mail"
    group = "documents"
    path_scope = "file_read"
    reads_external_files = True             # its result holds the file's text: fenced when the file came from outside
    path_arguments = ("path", "paths")
    description = (
        "Reads PEC (Italian certified e-mail) .eml messages, offline. action: read (one message: receipt kind, "
        "parties, certified date, original message, provider signature checked), chain (several files, a folder or "
        "an mbox: each sending with its receipts, what is missing), extract (original attachments -> outputs "
        "folder). Fiscal codes masked."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "action": {"type": "string", "description": "read|chain|extract (omitted: read; several files: chain)"},
            "path": {"type": "string", "description": "PEC .eml, folder or mbox"},
            "paths": {"type": "array", "items": {"type": "string"}, "description": "More files"},
            "show_identifiers": {"type": "boolean", "default": False, "description": "Full fiscal codes (user asks)"},
        },
        "required": [],
    }
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        values = arguments.get("paths") or [arguments.get("path")]
        return any(is_sensitive_path(value) for value in (values if isinstance(values, list) else [values]))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        await context.status(msg("Reading the PEC messages"))
        try:
            paths = _paths(arguments, context)
            text, files = await asyncio.to_thread(self._answer, paths, arguments, context)
        except ERRORS as exc:
            return _failure(exc)
        _mark_legal(context, ", ".join(p.name for p in paths)[:200])
        services: SettingsView = context.services
        return ToolResult(truncate(text, services.settings.agent.max_tool_output_chars), files=files)

    @staticmethod
    def _answer(paths: list[Path], arguments: dict, context: ToolContext) -> tuple[str, list[Path]]:
        from engine.formats.signatures import trust_list
        from engine.formats.signatures.pec import describe_chains, describe_message, read_pec, read_sources

        services: SettingsView = context.services
        settings = signatures_settings(services.settings)
        trust = trust_list(services.settings)
        for path in paths:
            _size_checked(path, settings)
        action = str(arguments.get("action") or ("chain" if len(paths) > 1 or paths[0].is_dir() else "read")).lower()
        show = bool(arguments.get("show_identifiers"))
        if action == "chain" or paths[0].is_dir() or len(paths) > 1:
            messages, notes = read_sources(paths, trust)
            return describe_chains(messages, notes, int(settings.max_listed)), []
        pec = read_pec(paths[0], trust)
        if action == "extract":
            if not pec.original_attachments:
                return "No original attachments in this message (receipts carry none)\n\n" + \
                    describe_message(pec, False, show), []
            files = [_output(context, a.name, a.data) for a in pec.original_attachments]
            return ("Original attachments extracted: " + ", ".join(str(f) for f in files) + "\n\n" +
                    describe_message(pec, False, show)), files
        return describe_message(pec, True, show), []


class PctCheckTool(Tool):
    name = "pct_check"
    read_only = True
    group = "documents"
    path_scope = "file_read"
    reads_external_files = True             # its result holds the file's text: fenced when the file came from outside
    path_arguments = ("path", "paths")
    description = (
        "Processo Civile Telematico: technical checklist, offline (not legal advice). action: envelope (path: the "
        "deposit envelope before encryption, folder / .zip / MIME .eml: native PDF, signatures, formats, names, "
        "size); receipts (path / paths: the deposit's PEC messages: acceptance, delivery, checks, court outcome)."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "action": {"type": "string", "default": "envelope", "description": "envelope|receipts (other = envelope)"},
            "path": {"type": "string", "description": "Envelope, or PEC file / folder"},
            "paths": {"type": "array", "items": {"type": "string"}, "description": "receipts: more files"},
            "main": {"type": "string", "description": "envelope: main act name"},
        },
        "required": [],
    }
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        values = arguments.get("paths") or [arguments.get("path")]
        return any(is_sensitive_path(value) for value in (values if isinstance(values, list) else [values]))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.signatures import trust_list
        from engine.formats.signatures.pct import check_envelope, describe_envelope, describe_receipts
        from engine.formats.signatures.pec import read_sources

        services: SettingsView = context.services
        settings = signatures_settings(services.settings)
        action = str(arguments.get("action") or "envelope").lower()
        await context.status(msg("Checking the PCT deposit {name}", name=str(arguments.get("path") or "")))
        try:
            paths = _paths(arguments, context)
            trust = trust_list(services.settings)
            if action == "receipts":
                messages, notes = await asyncio.to_thread(read_sources, paths, trust)
                text = describe_receipts(messages, notes)
            else:
                result = await asyncio.to_thread(check_envelope, paths[0], str(arguments.get("main") or ""), trust,
                                                 float(settings.pct_max_envelope_mb))
                text = describe_envelope(result)
        except ERRORS as exc:
            return _failure(exc)
        _mark_legal(context, ", ".join(p.name for p in paths)[:200])
        return ToolResult(truncate(text, services.settings.agent.max_tool_output_chars))
