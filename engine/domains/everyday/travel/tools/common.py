"""Helpers shared by the tools."""

from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path

from engine.domains.framework import dependencies, online
from engine.domains.framework.spec import OnlineService
from engine.integrations.browser.safety import KIND_CARD, KIND_IBAN, KIND_PASSWORD, host_of, sensitive_field, sensitive_text
from engine.core.i18n import msg
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool
from engine.tools.web.browser import BrowserTool
from engine.tools.files.files import is_sensitive_path
from engine.domains.everyday.travel import barcodes, bookings, documents, pkpass, prices
from engine.domains.everyday.travel.trips import TravelStore
from engine.formats.common.budget import check_size
from engine.core.service_views import SettingsView


PICTURES = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff")
SITE_PREFIX = "travel_web:"


def _agent():
    from engine.domains.everyday.travel.agent import AGENT
    return AGENT


def travel_settings(settings):
    from engine.core.settings import TravelSettings

    return getattr(settings, "travel", None) or TravelSettings()


def _store(context: ToolContext) -> TravelStore:
    services: SettingsView = context.services
    return TravelStore(services.settings.paths.data_dir, context.user_id)


def _date(value, name: str) -> date:
    try:
        return date.fromisoformat(str(value or "").strip()[:10])
    except ValueError as exc:
        raise ValueError(f"{name} must be a date YYYY-MM-DD, not {value!r}") from exc


def _checked_file(path: Path, context: ToolContext, max_mb: float) -> Path:
    if is_sensitive_path(str(path), context):
        raise ValueError(f"{path.name} is a protected file")
    if not path.is_file():
        raise FileNotFoundError(f"file not found: {path}")
    check_size(path, max_mb * 1024 * 1024, ValueError, f"{{name}} is larger than {max_mb:g} MB")
    return path


class _TravelTool(DomainTool):
    group = "travel"
    owner_only = True

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        action = str(arguments.get("action") or "")
        try:
            return await self.act(action, arguments, context)
        except (ValueError, TypeError, KeyError, FileNotFoundError) as exc:
            return ToolResult.failure(f"{self.name} {action}: {exc}".replace("  ", " "))
        except (OSError, RuntimeError) as exc:                # damaged files, programs that failed
            return ToolResult.failure(f"{self.name} {action}: {type(exc).__name__}: {str(exc)[:300]}")

    async def act(self, action: str, a: dict, context: ToolContext) -> ToolResult:   # pragma: no cover
        raise NotImplementedError


# --------------------------------------------------------------------------- #
# Reading tickets and bookings
# --------------------------------------------------------------------------- #

def _codes_text(codes: list[barcodes.Code], tool: str, notes: list[str]) -> list[str]:
    lines = []
    if not tool:
        lines.append(dependencies.require(_agent(), ["zxingcpp"]) or "no barcode decoder installed")
        return lines
    lines.append(f"Barcodes decoded with {tool}" + (f" ({barcodes.ZBAR_FORMATS})" if tool == "zbarimg" else "")
                 + f": {len(codes)} found." + (" " + "; ".join(notes) if notes else ""))
    for code in codes:
        lines.append(f"- {code.format} ({code.source}): {code.text}")
        if barcodes.looks_like_bcbp(code.text):
            try:
                lines.append(barcodes.describe_bcbp(barcodes.parse_bcbp(code.text)))
            except ValueError as exc:
                lines.append(f"  (boarding-pass code not parsed: {exc})")
    return lines


def read_ticket(path: Path) -> tuple[str, list[dict]]:
    """(the readable description, the segments found) of one ticket / booking file."""
    suffix = path.suffix.lower()
    segments: list[dict] = []
    if suffix == ".pkpass":
        info = pkpass.read_pass(path.read_bytes())
        lines = [pkpass.describe_pass(info)]
        segments.append(segment_from_pass(info, path.name))
        for code in info["barcodes"]:
            if barcodes.looks_like_bcbp(code["message"]):
                parsed = barcodes.parse_bcbp(code["message"])
                lines.append(barcodes.describe_bcbp(parsed))
                segments = segments_from_bcbp(parsed, path.name) or segments
        return "\n".join(lines), segments
    if suffix == ".eml":
        mail = bookings.read_eml(path.read_bytes())
        lines = [f"E-mail: {mail['subject']} — from {mail['from']} — {mail['date']}"]
        segments = mail["segments"]
        if segments:
            lines.append(f"Reservations (schema.org data of the mail): {len(segments)}")
            lines += [_segment_line(s) for s in segments]
        else:
            lines.append("No structured reservation in the mail: hints found in the text (check them):")
        lines.append("Text hints: " + json.dumps(mail["hints"], ensure_ascii=False))
        for item in mail["attachments"]:
            lines.append(f"Attachment {item['name']} ({item['type']}, {item['size']} bytes)")
            parsed = item.get("parsed") or {}
            if parsed.get("pass"):
                lines.append(pkpass.describe_pass(parsed["pass"]))
                segments.append(segment_from_pass(parsed["pass"], item["name"]))
            if parsed.get("hints"):
                lines.append("  PDF text hints: " + json.dumps(parsed["hints"], ensure_ascii=False))
            if parsed.get("error"):
                lines.append(f"  not read: {parsed['error']}")
        lines.append("Body (start):\n" + mail["text"][:3000])
        return "\n".join(lines), segments
    if suffix == ".pdf":
        text = bookings.pdf_text(path.read_bytes())
        codes, tool, notes = barcodes.decode_pdf(path)
        lines = ["PDF ticket text hints (check them against the text): "
                 + json.dumps(bookings.text_hints(text), ensure_ascii=False)]
        lines += _codes_text(codes, tool, notes)
        for code in codes:
            if barcodes.looks_like_bcbp(code.text):
                segments += segments_from_bcbp(barcodes.parse_bcbp(code.text), path.name)
        lines.append("Text (start):\n" + text[:4000])
        return "\n".join(lines), segments
    if suffix in PICTURES:
        codes, tool = barcodes.decode_image(path)
        for code in codes:
            if barcodes.looks_like_bcbp(code.text):
                segments += segments_from_bcbp(barcodes.parse_bcbp(code.text), path.name)
        return "\n".join(_codes_text(codes, tool, [])), segments
    if suffix in (".ics", ".ical"):
        from engine.formats.pim.ics import describe_calendar, read_calendar
        items, info = read_calendar(path)
        segments = [{"kind": "event", "title": item.summary, "start": _iso(item.start), "end": _iso(item.end),
                     "place": item.location, "source": path.name} for item in items if item.kind == "event"]
        return describe_calendar(items, info), segments
    raise ValueError(f"{path.suffix or 'this file'}: travel_read reads .pkpass, .eml, .pdf, .ics and pictures of "
                     "tickets (GTFS feeds: travel_transit)")


def _iso(value) -> str:
    return value.isoformat() if hasattr(value, "isoformat") else str(value or "")


def _segment_line(segment: dict) -> str:
    route = " → ".join(p for p in (segment.get("origin"), segment.get("destination")) if p)
    parts = [f"[{segment.get('kind')}] {segment.get('title') or ''} {route}".strip(),
             " – ".join(p for p in (segment.get("start"), segment.get("end")) if p),
             f"ref {segment['reference']}" if segment.get("reference") else "",
             f"seat {segment['seat']}" if segment.get("seat") else "", segment.get("place") or ""]
    return "- " + " · ".join(p for p in parts if p)


def segment_from_pass(info: dict, source: str) -> dict:
    kind = {"air": "flight", "train": "train", "bus": "bus", "boat": "boat"}.get(info.get("transit") or "")
    kind = kind or ("event" if info.get("kind") == "event ticket" else "other")
    fields = [f for group in (info.get("fields") or {}).values() for f in group]
    reference = next((str(f["value"]) for f in fields
                      if re.search(r"pnr|booking|reserv|confirm|prenotaz|codice", f"{f['key']} {f['label']}", re.I)),
                     "")
    seat = next((str(f["value"]) for f in fields if re.search(r"seat|posto", f"{f['key']} {f['label']}", re.I)), "")
    primary = (info.get("fields") or {}).get("primary") or []
    origin = str(primary[0]["value"]) if len(primary) >= 2 else ""
    destination = str(primary[1]["value"]) if len(primary) >= 2 else ""
    return {"kind": kind, "title": info.get("description") or info.get("organization") or "pass",
            "start": info.get("relevant_date") or "", "origin": origin, "destination": destination,
            "reference": reference or info.get("serial") or "", "seat": seat,
            "provider": info.get("organization") or "", "source": source}


def segments_from_bcbp(parsed: dict, source: str) -> list[dict]:
    person = parsed["passenger"]
    return [{"kind": "flight", "title": f"Flight {leg['carrier']}{leg['flight']}", "start": leg["date"],
             "origin": leg["from"], "destination": leg["to"], "reference": leg["booking_reference"],
             "seat": leg["seat"], "provider": leg["carrier"],
             "passenger": f"{person['given_name']} {person['surname']}".strip(), "source": source}
            for leg in parsed["legs"]]


# --------------------------------------------------------------------------- #
# The browser of this agent
# --------------------------------------------------------------------------- #

CHECKOUT_STEP = re.compile(
    r"\b(?:check[\s-]?out|proceed to checkout|go to checkout|go to (?:the )?(?:cart|basket)|view (?:cart|basket)|"
    r"proceed to payment|continue to payment|vai alla cassa|vai al carrello|procedi all'acquisto|"
    r"procedi al pagamento|procedi con l'ordine|zur kasse|weiter zur kasse|tramitar pedido|ir a la caja|"
    r"aller au panier|voir le panier)\b", re.IGNORECASE)
STOP_TEXT = ("STOPPED for the user ({what} on {site}). This agent NEVER pays, logs in, signs up or changes an account "
             "and never confirms the final purchase: the user does this step themselves in the browser window "
             "(open the page with visible=true). Tell the user exactly what is ready (page, items, dates, total "
             "shown with its time) and that the payment / login is theirs. Do not look for another way to do it.")
TYPING_REFUSED = ("REFUSED: {ref} is a {kind} field (or the text is {kind} data). The Travel & Shopping agent never "
                  "types passwords, payment cards, IBAN or one-time codes, not even when the user writes them: the "
                  "user types them in the browser window themselves.")


def site_service(host: str) -> OnlineService:
    """The online service of one site: official pages are public reads, every other site needs the user's OK."""
    if documents.is_official_host(host):
        return OnlineService(f"{SITE_PREFIX}{host}", f"{host} (official site)",
                             "official travel requirements and authorisations", consent=False,
                             note="public official page, read in CarlEgid's browser")
    return OnlineService(f"{SITE_PREFIX}{host}", f"{host} (web site, through the browser)",
                         "travel / shopping search, offers, prices and the booking steps before payment",
                         consent=True,
                         note="The site sees this computer's address and what the agent types into its forms. "
                              "CarlEgid never logs in, never pays and never types passwords or card data.")


def stop_reason(check, live, element) -> str:
    """Why a committing step is the user's alone ("" = the normal confirmation of the browser applies)."""
    if check.kind in ("login", "account"):
        return "log in, sign up or account change"
    payment_fields = any(sensitive_field(item) in (KIND_CARD, KIND_IBAN, KIND_PASSWORD) for item in live.elements)
    if payment_fields:
        return "payment or login form on the page"
    if check.kind == "purchase":
        words = " ".join(part for part in (getattr(element, "display_name", ""), getattr(element, "name", ""),
                                           getattr(element, "label", ""), getattr(element, "value", ""))
                         if part) if element is not None else ""
        if not (words and CHECKOUT_STEP.search(words)):
            return "the purchase / payment"
    return ""


class TravelBrowserTool(BrowserTool):
    """The `browser` of the Travel & Shopping agent's runs (it replaces the main one there, same name and policy)."""
    description = (BrowserTool.description + " In this agent: each site needs the user's OK first (asked once per "
                   "site); payment, final purchase, login and account steps STOP for the user; card / password "
                   "data is never typed; prices are checked against the pages shown (travel_prices).")

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        action = str(arguments.get("action") or "").strip().lower()
        site = ""
        if action == "open":
            site = host_of(self._normalize_url(str(arguments.get("url") or "")))
        elif action in ("click", "type", "select", "press", "back"):
            site = self._current_site(context)
        if site:
            refusal = await online.ensure_online(context, site_service(site),
                                                 msg("{action} on {site}", action=action, site=site))
            if refusal:
                return ToolResult.failure(refusal)
        result = await super().run(arguments, context)
        landed = self._current_site(context)
        if result.ok and landed and landed != site and action != "close":
            # A click or a redirect took the browser to another site: its OK is needed before its page is used
            refusal = await online.ensure_online(context, site_service(landed),
                                                 msg("{action} on {site}", action="open", site=landed))
            if refusal:
                manager = getattr(context.services, "browsers", None)
                if manager is not None:
                    await manager.close_conversation(context.conversation_id)
                return ToolResult.failure(f"the browser moved to {landed}, which the user did not allow: its page "
                                          f"is not shown and the browser was closed. {refusal}")
        self._record(context)
        return result

    def _current_site(self, context: ToolContext) -> str:
        session = self._session(context)
        page = session.snapshot if session is not None else None
        return host_of(page.url) if page is not None and page.url.startswith(("http://", "https://")) else ""

    def _record(self, context: ToolContext) -> None:
        session = self._session(context)
        page = session.snapshot if session is not None else None
        if page is not None and page.url.startswith(("http://", "https://")):
            prices.PAGE_LOG.record(context.conversation_id, page.url, page.title, page.text)

    async def _gate(self, check, action, arguments, context, live, element):
        if check is not None:
            what = stop_reason(check, live, element)
            if what:
                return ToolResult.failure(STOP_TEXT.format(what=what, site=host_of(live.url) or live.url))
        return await super()._gate(check, action, arguments, context, live, element)

    async def _check_value(self, action, element, text, ref, arguments, context, session):
        kind = sensitive_field(element) or sensitive_text(text)
        if kind:
            return ToolResult.failure(TYPING_REFUSED.format(ref=ref, kind=kind))
        return await super()._check_value(action, element, text, ref, arguments, context, session)
