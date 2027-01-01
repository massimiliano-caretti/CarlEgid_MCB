"""
Bookings read from the user's e-mails (.eml) and PDF tickets, offline.

E-mails: the sender, subject and date; the schema.org reservations most booking mails carry as JSON-LD
(<script type="application/ld+json">: FlightReservation, TrainReservation, BusReservation, LodgingReservation,
RentalCarReservation, EventReservation, FoodEstablishmentReservation, BoatReservation, TaxiReservation) turned into
plain SEGMENTS {kind, title, reference, start, end, origin, destination, place, provider, seat, passenger, source};
the attachments listed, and the .pkpass / .ics / PDF attachments read in memory (nothing is written).

Plain text (the mail body, the text of a PDF ticket): only HINTS found by patterns — booking references after their
label ("PNR", "booking reference", "codice prenotazione"...), flight numbers after "flight / volo", dates and times —
always marked as text matches the model must check against the document, never as certain data.
"""

from __future__ import annotations

import email
import html
import json
import re
from email import policy
from io import BytesIO

MAX_EML_BYTES = 40 * 1024 * 1024
MAX_TEXT = 200_000

RESERVATION_KINDS = {"FlightReservation": "flight", "TrainReservation": "train", "BusReservation": "bus",
                     "LodgingReservation": "hotel", "RentalCarReservation": "car", "EventReservation": "event",
                     "FoodEstablishmentReservation": "restaurant", "BoatReservation": "boat",
                     "TaxiReservation": "taxi", "Reservation": "booking"}
JSON_LD = re.compile(r'<script[^>]+type\s*=\s*["\']application/ld\+json["\'][^>]*>(.*?)</script>',
                     re.IGNORECASE | re.DOTALL)
REFERENCE = re.compile(
    r"(?:booking\s*(?:reference|ref\.?|code|number)|reservation\s*(?:number|code)|confirmation\s*(?:number|code)|"
    r"record\s*locator|\bPNR\b|codice\s*(?:di\s*)?prenotazione|numero\s*(?:di\s*)?prenotazione|"
    r"riferimento\s*(?:della\s*)?prenotazione|codice\s*(?:del\s*)?biglietto|ticket\s*(?:number|code)|"
    r"numero\s*(?:del\s*)?biglietto|buchungsnummer|référence\s*de\s*réservation|localizador)"
    r"\s*(?:[:#]|n\.?|no\.?|nr\.?)?\s*([A-Z0-9]{5,14})\b", re.IGNORECASE)
FLIGHT = re.compile(r"\b(?:flight|volo|vol|flug|vuelo)\s*(?:no\.?|n\.?|nr\.?|number|numero)?\s*[:#]?\s*"
                    r"\b([A-Z]{2}|[A-Z]\d|\d[A-Z])\s?(\d{1,4})\b", re.IGNORECASE)
DATE = re.compile(r"\b(\d{4}-\d{2}-\d{2}|\d{1,2}[/.]\d{1,2}[/.]\d{2,4})\b")
TIME = re.compile(r"\b([01]?\d|2[0-3])[:.]([0-5]\d)\b")


def _text(value) -> str:
    if isinstance(value, dict):
        return str(value.get("name") or value.get("iataCode") or value.get("@id") or "")
    if isinstance(value, list):
        return ", ".join(filter(None, (_text(v) for v in value)))
    return str(value or "")


def _place(value) -> str:
    if not isinstance(value, dict):
        return _text(value)
    address = value.get("address")
    if isinstance(address, dict):
        address = ", ".join(str(address.get(k)) for k in ("streetAddress", "postalCode", "addressLocality",
                                                           "addressCountry") if address.get(k))
    parts = [str(value.get("name") or ""), str(address or "")]
    code = value.get("iataCode")
    if code:
        parts.insert(0, str(code))
    return " — ".join(p for p in parts if p)


def segment_from_reservation(item: dict, source: str = "") -> dict | None:
    """One schema.org reservation as a plain segment (None for anything else)."""
    kind_name = str(item.get("@type") or "")
    if isinstance(item.get("@type"), list):
        kind_name = next((t for t in item["@type"] if t in RESERVATION_KINDS), "")
    if kind_name not in RESERVATION_KINDS:
        return None
    kind = RESERVATION_KINDS[kind_name]
    trip = item.get("reservationFor") if isinstance(item.get("reservationFor"), dict) else {}
    segment = {"kind": kind, "reference": str(item.get("reservationNumber") or ""), "source": source,
               "status": str(item.get("reservationStatus") or "").rsplit("/", 1)[-1],
               "passenger": _text(item.get("underName")), "seat": "", "origin": "", "destination": "", "place": "",
               "provider": "", "start": "", "end": "", "title": ""}
    if kind == "flight":
        airline = trip.get("airline") if isinstance(trip.get("airline"), dict) else {}
        code = str(airline.get("iataCode") or "")
        segment.update(provider=_text(airline), origin=_place(trip.get("departureAirport")),
                       destination=_place(trip.get("arrivalAirport")), start=str(trip.get("departureTime") or ""),
                       end=str(trip.get("arrivalTime") or ""),
                       title=f"Flight {code}{trip.get('flightNumber') or ''}".strip())
        ticket = item.get("reservedTicket") if isinstance(item.get("reservedTicket"), dict) else {}
        seat = ticket.get("ticketedSeat") if isinstance(ticket.get("ticketedSeat"), dict) else {}
        segment["seat"] = str(seat.get("seatNumber") or item.get("airplaneSeat") or "")
    elif kind in ("train", "bus", "boat"):
        segment.update(provider=_text(trip.get("provider")),
                       origin=_place(trip.get("departureStation") or trip.get("departureBusStop")
                                     or trip.get("departureBoatTerminal")),
                       destination=_place(trip.get("arrivalStation") or trip.get("arrivalBusStop")
                                          or trip.get("arrivalBoatTerminal")),
                       start=str(trip.get("departureTime") or ""), end=str(trip.get("arrivalTime") or ""),
                       title=f"{kind.capitalize()} {trip.get('trainNumber') or trip.get('busNumber') or ''}".strip())
        ticket = item.get("reservedTicket") if isinstance(item.get("reservedTicket"), dict) else {}
        seat = ticket.get("ticketedSeat") if isinstance(ticket.get("ticketedSeat"), dict) else {}
        segment["seat"] = " ".join(str(seat.get(k)) for k in ("seatSection", "seatNumber") if seat.get(k))
    elif kind == "hotel":
        segment.update(provider=_text(trip), place=_place(trip), start=str(item.get("checkinTime")
                                                                          or item.get("checkinDate") or ""),
                       end=str(item.get("checkoutTime") or item.get("checkoutDate") or ""),
                       title=f"Hotel {_text(trip)}".strip())
    elif kind == "car":
        segment.update(provider=_text(item.get("provider") or trip.get("rentalCompany")),
                       origin=_place(item.get("pickupLocation")), destination=_place(item.get("dropoffLocation")),
                       start=str(item.get("pickupTime") or ""), end=str(item.get("dropoffTime") or ""),
                       title=f"Car rental {_text(item.get('provider') or trip.get('rentalCompany'))}".strip())
    else:
        segment.update(provider=_text(item.get("provider")), place=_place(trip.get("location") or trip),
                       start=str(trip.get("startDate") or item.get("startTime") or ""),
                       end=str(trip.get("endDate") or item.get("endTime") or ""), title=_text(trip) or kind)
    return segment


def _walk(data):
    """Every dict of a JSON-LD document (lists and @graph included)."""
    if isinstance(data, list):
        for item in data:
            yield from _walk(item)
    elif isinstance(data, dict):
        yield data
        if isinstance(data.get("@graph"), list):
            yield from _walk(data["@graph"])


def reservations_in_html(markup: str, source: str = "") -> list[dict]:
    segments = []
    for block in JSON_LD.findall(markup or ""):
        try:
            data = json.loads(html.unescape(block.strip()))
        except ValueError:
            continue
        for item in _walk(data):
            segment = segment_from_reservation(item, source)
            if segment is not None:
                segments.append(segment)
    return segments


def text_hints(text: str) -> dict:
    """References, flight numbers, dates and times found by patterns in plain text (to be checked)."""
    text = (text or "")[:MAX_TEXT]
    references = list(dict.fromkeys(m.group(1).upper() for m in REFERENCE.finditer(text)
                                    if re.search(r"\d", m.group(1)) or m.group(1).isupper()))
    flights = list(dict.fromkeys(f"{m.group(1).upper()}{m.group(2)}" for m in FLIGHT.finditer(text)))
    dates = list(dict.fromkeys(m.group(1) for m in DATE.finditer(text)))
    times = list(dict.fromkeys(f"{int(m.group(1)):02d}:{m.group(2)}" for m in TIME.finditer(text)))
    return {"references": references[:10], "flights": flights[:10], "dates": dates[:20], "times": times[:20]}


def html_to_text(markup: str) -> str:
    markup = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", markup or "")
    markup = re.sub(r"(?i)<br\s*/?>|</p>|</tr>|</div>|</li>", "\n", markup)
    text = html.unescape(re.sub(r"<[^>]+>", " ", markup))
    return re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n", text)).strip()


def pdf_text(data: bytes, max_pages: int = 30) -> str:
    from pypdf import PdfReader

    reader = PdfReader(BytesIO(data))
    parts = []
    for page in reader.pages[:max_pages]:
        try:
            parts.append(page.extract_text() or "")
        except Exception:                                      # a page pypdf cannot read: the others still count
            continue
    return "\n".join(parts)[:MAX_TEXT]


def read_eml(data: bytes) -> dict:
    """{subject, from, date, segments, hints, attachments: [{name, type, size, parsed}], text}."""
    if len(data) > MAX_EML_BYTES:
        raise ValueError(f"the e-mail is larger than {MAX_EML_BYTES // (1024 * 1024)} MB")
    message = email.message_from_bytes(data, policy=policy.default)
    plain, markup, attachments = [], [], []
    for part in message.walk():
        if part.is_multipart():
            continue
        name = part.get_filename()
        kind = part.get_content_type()
        if name or part.get_content_disposition() == "attachment":
            payload = part.get_payload(decode=True) or b""
            attachments.append({"name": name or "(unnamed)", "type": kind, "size": len(payload),
                                "parsed": _attachment(name or "", kind, payload)})
            continue
        try:
            content = part.get_content()
        except (LookupError, ValueError):
            content = (part.get_payload(decode=True) or b"").decode("utf-8", "replace")
        if kind == "text/html":
            markup.append(str(content))
        elif kind == "text/plain":
            plain.append(str(content))
    html_text = "\n".join(markup)
    body = "\n".join(plain) or html_to_text(html_text)
    source = f"e-mail \"{message.get('subject', '')}\""
    segments = reservations_in_html(html_text, source)
    for attachment in attachments:
        segments += (attachment.get("parsed") or {}).get("segments") or []
    return {"subject": str(message.get("subject", "")), "from": str(message.get("from", "")),
            "date": str(message.get("date", "")), "segments": segments, "hints": text_hints(body),
            "attachments": attachments, "text": body[:MAX_TEXT]}


def _iso(value) -> str:
    return value.isoformat() if hasattr(value, "isoformat") else str(value or "")


def _attachment(name: str, kind: str, payload: bytes) -> dict:
    """A ticket attachment read in memory: .pkpass, .ics, PDF (text hints)."""
    lower = name.lower()
    try:
        if lower.endswith(".pkpass") or kind == "application/vnd.apple.pkpass":
            from engine.domains.everyday.travel.pkpass import read_pass
            return {"pass": read_pass(payload)}
        if lower.endswith(".ics") or kind == "text/calendar":
            from engine.formats.pim.ics import parse_calendar
            items, _ = parse_calendar(payload)
            return {"segments": [{"kind": "event", "title": item.summary, "start": _iso(item.start), "end": _iso(item.end),
                                  "place": item.location, "reference": "", "source": name, "origin": "",
                                  "destination": "", "provider": "", "seat": "", "passenger": "", "status": ""}
                                 for item in items[:50] if item.kind == "event"]}
        if lower.endswith(".pdf") or kind == "application/pdf":
            return {"hints": text_hints(pdf_text(payload))}
    except Exception as exc:                                   # one unreadable attachment never hides the mail
        return {"error": f"{type(exc).__name__}: {str(exc)[:200]}"}
    return {}
