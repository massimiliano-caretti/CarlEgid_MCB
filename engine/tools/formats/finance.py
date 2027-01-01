"""
Accounting and bank files (engine/formats/finance) as a tool, and the reading used by inspect_file / summarize_document
(inspect_finance) and by uploads (a one-line description).

financial_files actions:
  read             any supported file: XBRL / iXBRL statement (main lines, ratios with formulas, checks), bank file
                   (CBI, camt.052/053/054, pain.001 / pain.008, MT940, OFX, QIF: balances, movements, checks), SAF-T
  compare          XBRL statements: the years of one file, or several files side by side, with changes and ratios
  match            movements of bank files (or the transactions of a pain file) against invoices: a list of dicts
                   (number, date, amount, counterparty, due_date, direction) or a JSON file holding them
  create_transfer  a SEPA credit transfer pain.001.001.09 from JSON, validated (IBAN mod 97, BIC form, amounts,
                   SEPA characters, NbOfTxs / CtrlSum) and read back before it is offered; written into the chat's
                   outputs folder, never sent

Every result ends with "Technical check, not tax/financial advice." and marks the turn as holding financial data
(engine/security/privacy/sensitive). Not a core tool: engine/agents/tool_choice/tool_selector/ offers it only when the request
names these formats or words (XBRL, bilancio, camt, SEPA, MT940, OFX, QIF, CBI, SAF-T, estratto conto,
riconciliazione...), so the prompt of unrelated turns stays byte-identical.

Invoices from FatturaPA: pass the dicts that reader produces as `invoices` (normalize_invoice in
engine/formats/finance/bank/ accepts the English and the Italian field names).
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from engine.coding.workspace.paths import resolve_code_path
from engine.core.i18n import msg
from engine.formats.finance.common import NOTICE, FinanceError, mark_financial
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec, brief_properties
from engine.tools.framework.base import PATH_SCOPE_READ, Tool, ToolContext, ToolResult, path_list, truncate
from engine.tools.files.files import is_sensitive_path
from engine.tools.media.subtitles import unique_output
from engine.formats.common.budget import check_size
from engine.core.service_views import SettingsView

ACTIONS = ("read", "compare", "match", "create_transfer")


def finance_settings(settings):
    from engine.core.settings import FinanceSettings

    return getattr(settings, "finance", None) or FinanceSettings()


def _size_checked(path: Path, settings) -> None:
    check_size(path, int(settings.max_file_mb) * 1024 * 1024, FinanceError, f"{{name}} is larger than {settings.max_file_mb} MB (finance.max_file_mb)")


def _failure(exc: Exception) -> ToolResult:
    return ToolResult.failure(f"{exc} ({NOTICE})")


async def inspect_finance(path: Path, context: ToolContext, mask: bool = True) -> ToolResult:
    """
    The readable view inspect_file / summarize_document give of an accounting or bank file; tax / registration
    numbers and IBANs masked unless mask is False (financial_files with show_identifiers, when the user asks).
    """
    from engine.formats.finance import describe_file

    services: SettingsView = context.services
    settings = finance_settings(services.settings)
    mark_financial(context, path.name)
    try:
        _size_checked(path, settings)
        text = await asyncio.to_thread(describe_file, path, int(settings.max_listed), mask)
    except (FinanceError, ValueError, OSError) as exc:
        return _failure(exc)
    return ToolResult(truncate(text, services.settings.agent.max_tool_output_chars))


def describe_upload(path: Path, settings) -> str:
    """One line for an uploaded financial file (finance.describe_attachments)."""
    from engine.formats.finance import short_description

    _size_checked(path, settings)
    return short_description(path)


def load_invoices(arguments: dict, context: ToolContext) -> list[dict]:
    """The invoices of a match request: the `invoices` list, or a JSON file (a list or {"invoices": [...]})."""
    invoices = arguments.get("invoices")
    if isinstance(invoices, str):                        # some models send the list as a JSON string
        invoices = json.loads(invoices)
    if not invoices and arguments.get("invoices_path"):
        path = resolve_code_path(str(arguments["invoices_path"]), context)
        if not path.is_file():
            raise FinanceError(f"invoices file not found: {path}")
        data = json.loads(path.read_text(encoding="utf-8"))
        invoices = data.get("invoices") if isinstance(data, dict) else data
    if not isinstance(invoices, list) or not invoices or not all(isinstance(i, dict) for i in invoices):
        raise FinanceError("match needs invoices: a list of {number, date, amount, counterparty} (or invoices_path)")
    return invoices


_AMOUNT = {"type": ["number", "string"], "description": "Amount in EUR (a number, or text such as \"1.234,50\")"}
_INVOICE = {
    "type": "object", "description": "One invoice; the Italian / FatturaPA field names are accepted too",
    "properties": {
        "number": {"type": "string", "description": "Invoice number"},
        "date": {"type": "string", "format": "date", "description": "Invoice date YYYY-MM-DD"},
        "amount": {**_AMOUNT, "description": "Total to be paid"},
        "counterparty": {"type": "string", "description": "Customer or supplier name"},
        "due_date": {"type": "string", "format": "date", "description": "Due date YYYY-MM-DD"},
        "direction": {"type": "string", "description": "issued (a payment comes in) or received (a payment goes "
                                                       "out); omitted: either"},
        "iban": {"type": "string", "description": "The counterparty's IBAN"}}}
_PARTY = {"name": {"type": "string", "description": "Name (SEPA characters, at most 70)"},
          "iban": {"type": "string", "description": "IBAN (checked: mod 97)"},
          "bic": {"type": "string", "description": "BIC (optional; checked when given)"}}
_TRANSFER = {
    "type": "object", "description": "create_transfer: the payment order (a JSON string is accepted too)",
    "properties": {
        "debtor": {"type": "object", "properties": _PARTY, "description": "The account that pays"},
        "execution_date": {"type": "string", "format": "date",
                           "description": "YYYY-MM-DD, not in the past (omitted: today)"},
        "message_id": {"type": "string", "description": "MsgId, at most 35 characters (omitted: MSG-<time>)"},
        "batch_booking": {"type": "boolean", "default": True, "description": "One debit for the whole batch"},
        "payments": {"type": "array", "description": "The credit transfers (one or more)", "items": {
            "type": "object", "properties": {
                **_PARTY,
                "amount": {**_AMOUNT, "description": "Amount in EUR, > 0, at most 2 decimals"},
                "currency": {"type": "string", "default": "EUR", "description": "Only EUR is accepted"},
                "remittance": {"type": "string", "description": "Unstructured remittance text, at most 140"},
                "end_to_end_id": {"type": "string", "description": "At most 35 characters, unique (omitted: "
                                                                   "<message_id>-<n>)"}}}}}}
# the full argument schemas: the catalogue (find_tools) shows them and validation merges them in (operation_schema)
FINANCE_PROPERTIES = {
    "action": {"type": "string", "enum": list(ACTIONS), "default": "read",
               "description": "What to do (see the description)"},
    "path": {"type": "string", "description": "read: the file; compare / match: a file (more in paths)"},
    "paths": {"type": "array", "items": {"type": "string"},
              "description": "compare: XBRL statements; match: bank files (path, when given, comes first)"},
    "invoices": {"type": ["array", "string"], "items": _INVOICE,
                 "description": "match: the invoices (a JSON string of the list is accepted too)"},
    "invoices_path": {"type": "string", "description": "match: a JSON file with the invoices (a list or "
                                                      "{\"invoices\": [...]}), used when invoices is empty"},
    "transfer": _TRANSFER,
    "filename": {"type": "string", "default": "sepa_transfer_pain001",
                 "description": "create_transfer: file name without extension"},
    "show_identifiers": {"type": "boolean", "default": False,
                         "description": "true ONLY if the user asks: IBANs and tax ids in full"},
}
# model-facing: short descriptions and the main keys of the nested objects (the rest is in the catalogue)
FINANCE_INPUT_SCHEMA = {
    "type": "object",
    "properties": {
        **brief_properties(FINANCE_PROPERTIES, {
            "action": "Action", "path": "The file", "paths": "compare / match: files",
            "invoices_path": "match: invoices JSON file", "filename": "create_transfer: file name",
            "show_identifiers": "Full IBANs / tax ids, only if the user asks"}),
        "invoices": {"type": "array", "description": "match: {number, date, amount, counterparty, direction}",
                     "items": {"type": "object", "properties": {"amount": {**_AMOUNT, "description": "Total"}}}},
        "transfer": {"type": "object", "description": "create_transfer: debtor, execution_date, payments",
                     "properties": {"execution_date": {"type": "string", "format": "date",
                                                       "description": "Omitted: today"}}},
    },
    "required": [],
}


def _action(*names: str, required: tuple[str, ...] = ()) -> dict:
    """The flat argument schema of one action."""
    return {"type": "object", "properties": {name: FINANCE_PROPERTIES[name] for name in names},
            "required": list(required)}


FINANCE_OPERATIONS = {
    "read": OperationSpec("Readable view and checks of one XBRL / bank / SAF-T file",
                          _action("path", "paths", "show_identifiers")),
    "compare": OperationSpec("XBRL statements side by side, with changes and ratios", _action("path", "paths")),
    "match": OperationSpec("Bank movements matched to invoices",
                           _action("path", "paths", "invoices", "invoices_path")),
    "create_transfer": OperationSpec("A validated SEPA credit transfer pain.001.001.09 file (never sent)",
                                     _action("transfer", "filename", "show_identifiers", required=("transfer",))),
}


class FinancialFilesTool(Tool):
    name = "financial_files"
    group = "documents"
    path_scope = PATH_SCOPE_READ                 # sources are only read; a new transfer file goes to the outputs folder
    reads_external_files = True             # its result holds the file's text: fenced when the file came from outside
    path_arguments = ("path", "paths", "invoices_path")
    description = (
        "Accounting and bank files, checked locally. action: read (XBRL / iXBRL statement -> main lines, ratios; bank file CBI, camt.052/053/054, pain.001 / 008, MT940, OFX, QIF -> balances, movements, checks; "
        "SAF-T -> accounts, ledger, checks); compare (XBRL statements of several years); match (bank "
        "movements matched to invoices); create_transfer (a checked SEPA pain.001.001.09 file in the outputs folder, "
        "never sent). Arguments: find_tools 'financial_files <action>'. IBANs / tax ids masked. FatturaPA: "
        "fiscal_files. Say results are a technical check, not tax / financial advice."
    )
    input_schema = FINANCE_INPUT_SCHEMA
    operations, operation_key = FINANCE_OPERATIONS, "action"
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        paths = [arguments.get("path"), arguments.get("invoices_path")] + path_list(arguments.get("paths"))
        return any(is_sensitive_path(str(p), context) for p in paths if p)

    def permission_summary(self, arguments: dict) -> str:
        action = arguments.get("action", "?")
        if action == "create_transfer":
            payments = (arguments.get("transfer") or {}).get("payments") or []
            return f"financial_files create_transfer: {len(payments)} payments -> pain.001 file (not sent)"
        target = arguments.get("path") or ", ".join(path_list(arguments.get("paths")))
        return f"financial_files {action}: {target}"

    def _paths(self, arguments: dict, context: ToolContext, minimum: int = 1) -> list[Path]:
        raw = path_list(arguments.get("paths"))
        if arguments.get("path"):
            raw.insert(0, arguments["path"])
        paths = [resolve_code_path(str(p), context) for p in raw]
        if len(paths) < minimum:
            raise FinanceError("give the file(s) in path / paths")
        services: SettingsView = context.services
        settings = finance_settings(services.settings)
        for path in paths:
            if not path.is_file():
                raise FinanceError(f"file not found: {path}")
            _size_checked(path, settings)
        return paths

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        action = str(arguments.get("action") or "read").lower()
        if action not in ACTIONS:
            return ToolResult.failure(f"unknown action {action!r}: use one of {', '.join(ACTIONS)}")
        services: SettingsView = context.services
        settings = finance_settings(services.settings)
        limit = services.settings.agent.max_tool_output_chars
        try:
            if action == "create_transfer":
                return await self._create_transfer(arguments, context)
            paths = self._paths(arguments, context)
            await context.status(msg("Checking the financial file {name}", name=", ".join(p.name for p in paths)))
            for path in paths:
                mark_financial(context, path.name)
            if action == "read":
                return await inspect_finance(paths[0], context, not arguments.get("show_identifiers"))
            if action == "compare":
                text = await asyncio.to_thread(self._compare, paths)
            else:
                invoices = load_invoices(arguments, context)
                text = await asyncio.to_thread(self._match, paths, invoices, int(settings.match_threshold),
                                               int(settings.max_listed))
        except (FinanceError, ValueError, OSError) as exc:
            return _failure(exc)
        return ToolResult(truncate(text, limit))

    @staticmethod
    def _compare(paths: list[Path]) -> str:
        from engine.formats.finance import finance_kind
        from engine.formats.finance.xbrl import compare_instances, read_file

        not_xbrl = [p.name for p in paths if finance_kind(p) not in ("xbrl", "ixbrl")]
        if not_xbrl:
            raise FinanceError(f"compare works on XBRL / iXBRL statements; not one: {', '.join(not_xbrl)}")
        return compare_instances([read_file(p) for p in paths])

    @staticmethod
    def _match(paths: list[Path], invoices: list[dict], threshold: int, max_listed: int) -> str:
        from engine.formats.finance.bank import describe_matching, match_movements, movements_of, read_bank_file

        movements = []
        for path in paths:
            _kind, content = read_bank_file(path)
            movements += movements_of(content)
        if not movements:
            raise FinanceError("the bank files hold no movements")
        result = match_movements(movements, invoices, threshold)
        return f"{len(movements)} movements from {', '.join(p.name for p in paths)}, {len(invoices)} invoices\n" \
               + describe_matching(result, max_listed)

    async def _create_transfer(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.finance.bank import build_pain001, describe_payment_order, mask_ibans, read_bank_bytes

        transfer = arguments.get("transfer")
        if isinstance(transfer, str):
            transfer = json.loads(transfer)
        if not isinstance(transfer, dict):
            return ToolResult.failure("create_transfer needs transfer = {debtor, execution_date, payments}")
        mark_financial(context, "SEPA credit transfer")
        await context.status(msg("Creating the SEPA credit transfer file"))
        data, errors, notes = await asyncio.to_thread(build_pain001, transfer)
        if errors:
            shown = errors if arguments.get("show_identifiers") else [mask_ibans(e) for e in errors]
            return ToolResult.failure("transfer file NOT written, fix these first: " + "; ".join(shown)
                                      + f" ({NOTICE})")
        stem = str(arguments.get("filename") or "sepa_transfer_pain001")
        target = unique_output(context.workspace / "outputs", stem, ".xml")
        target.write_bytes(data)
        kind, order = read_bank_bytes(data, ".xml")
        lines = [f"SEPA credit transfer written: {target} ({kind}). It is a file to upload to the bank's "
                 f"portal: nothing was sent."]
        lines += [f"Adapted: {note}" for note in notes]
        services: SettingsView = context.services
        lines.append(describe_payment_order(order, int(finance_settings(services.settings).max_listed),
                                            not arguments.get("show_identifiers")))
        result = ToolResult(truncate("\n".join(lines), services.settings.agent.max_tool_output_chars))
        result.files = [target]
        return result
