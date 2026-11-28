"""
Prices with their source and time: parsed from the pages the browser REALLY showed, never taken on the model's word.

PageLog       the pages the travel agent's browser showed in a chat (url, title, time, text), recorded by the tool
              itself after every action (bounded: PAGES_PER_CHAT per chat, CHATS chats, TEXT_CHARS per page).
parse_prices  every price written in a text: amount (Decimal) + currency, European and English number formats
              ("1.234,56 €", "€1,234.56", "EUR 12", "CHF 9.90", "12,99€", "£7").
verify        an offer is CONFIRMED when its amount (and currency, when given) is written on the latest page shown for
              its address (else on its site) in this chat; otherwise NOT CONFIRMED, with the reason.
compare       offers ranked by total (price + shipping + fees), unit prices when a quantity is given, grouped by
              currency (never converted), each with its source and the time it was seen.
"""

from __future__ import annotations

import re
import threading
from collections import OrderedDict, deque
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit

PAGES_PER_CHAT = 40
CHATS = 200
TEXT_CHARS = 60_000

SYMBOLS = {"€": "EUR", "$": "USD", "US$": "USD", "£": "GBP", "¥": "JPY", "CHF": "CHF", "Fr.": "CHF", "kr": "SEK",
           "zł": "PLN", "Kč": "CZK", "₹": "INR", "R$": "BRL", "C$": "CAD", "A$": "AUD"}
CODES = ("EUR", "USD", "GBP", "CHF", "JPY", "SEK", "NOK", "DKK", "PLN", "CZK", "HUF", "RON", "BGN", "CAD", "AUD",
         "NZD", "BRL", "INR", "CNY", "TRY")
_CUR = "|".join(sorted([re.escape(s) for s in SYMBOLS] + list(CODES), key=len, reverse=True))
_NUM = r"\d{1,3}(?:[.,\s  ]\d{3})+(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?"
PRICE = re.compile(rf"(?P<c1>{_CUR})\s?(?P<n1>{_NUM})(?:,-)?|(?P<n2>{_NUM})(?:,-)?\s?(?P<c2>{_CUR})(?![A-Za-z])")


@dataclass
class Price:
    amount: Decimal
    currency: str
    raw: str


@dataclass
class Page:
    url: str
    title: str
    seen_at: datetime
    text: str
    prices: list[Price] = field(default_factory=list)


def to_amount(number: str) -> Decimal | None:
    """'1.234,56' / '1,234.56' / '1 234,56' / '12,99' / '1.234' as a Decimal (None when it is not a number)."""
    text = re.sub(r"[\s  ]", "", str(number or "")).removesuffix(",-")
    if not text:
        return None
    decimal = ""
    if "," in text and "." in text:
        decimal = "," if text.rfind(",") > text.rfind(".") else "."     # the last separator is the decimal one
    elif "," in text or "." in text:
        separator = "," if "," in text else "."
        # one separator followed by 1-2 digits is decimal ("12,99"); by 3 digits, or repeated, thousands ("1.234")
        if text.count(separator) == 1 and len(text.rsplit(separator, 1)[1]) != 3:
            decimal = separator
    cleaned = text
    for separator in (",", "."):
        if separator != decimal:
            cleaned = cleaned.replace(separator, "")
    cleaned = cleaned.replace(decimal, ".") if decimal else cleaned
    try:
        return Decimal(cleaned)
    except InvalidOperation:
        return None


def currency_code(symbol: str) -> str:
    symbol = str(symbol or "").strip()
    return SYMBOLS.get(symbol, symbol.upper())


def parse_prices(text: str, limit: int = 400) -> list[Price]:
    found = []
    for match in PRICE.finditer(text or ""):
        number = match.group("n1") or match.group("n2")
        amount = to_amount(number)
        if amount is None:
            continue
        found.append(Price(amount, currency_code(match.group("c1") or match.group("c2")), match.group(0).strip()))
        if len(found) >= limit:
            break
    return found


def normal_url(url: str) -> str:
    parts = urlsplit(str(url or "").strip())
    host = (parts.hostname or "").lower().removeprefix("www.")
    return f"{host}{parts.path.rstrip('/')}" + (f"?{parts.query}" if parts.query else "")


def host(url: str) -> str:
    return (urlsplit(str(url or "").strip()).hostname or "").lower().removeprefix("www.")


class PageLog:
    """The pages shown in each chat (see the module docstring); thread-safe, bounded."""

    def __init__(self):
        self._chats: OrderedDict[str, deque] = OrderedDict()
        self._lock = threading.Lock()

    def record(self, conversation_id: str, url: str, title: str, text: str, when: datetime | None = None) -> Page:
        page = Page(url, title, when or datetime.now(), (text or "")[:TEXT_CHARS])
        page.prices = parse_prices(page.text)
        with self._lock:
            pages = self._chats.pop(conversation_id, None) or deque(maxlen=PAGES_PER_CHAT)
            pages.append(page)
            self._chats[conversation_id] = pages
            while len(self._chats) > CHATS:
                self._chats.popitem(last=False)
        return page

    def pages(self, conversation_id: str) -> list[Page]:
        with self._lock:
            return list(self._chats.get(conversation_id) or [])

    def latest(self, conversation_id: str, url: str = "", site: str = "") -> Page | None:
        """The latest page of that address (else of that site) shown in the chat."""
        pages = self.pages(conversation_id)
        if url:
            wanted = normal_url(url)
            same = [p for p in pages if normal_url(p.url) == wanted]
            if same:
                return same[-1]
        site = (site or host(url)).lower().removeprefix("www.")
        same_site = [p for p in pages if site and (host(p.url) == site or host(p.url).endswith("." + site))]
        return same_site[-1] if same_site else None


PAGE_LOG = PageLog()


def verify(conversation_id: str, offer: dict, log: PageLog | None = None) -> dict:
    """{confirmed, reason, seen_at, url, title} for one offer {url | site, price, currency}."""
    log = log if log is not None else PAGE_LOG
    amount = to_amount(str(offer.get("price") or ""))
    if amount is None:
        return {"confirmed": False, "reason": "no price given"}
    currency = currency_code(offer.get("currency") or "")
    page = log.latest(conversation_id, str(offer.get("url") or ""), str(offer.get("site") or ""))
    if page is None:
        return {"confirmed": False, "reason": "the page was not opened in the browser in this chat"}
    matches = [p for p in page.prices if p.amount == amount and (not currency or p.currency == currency)]
    base = {"seen_at": page.seen_at.isoformat(timespec="minutes"), "url": page.url, "title": page.title}
    if matches:
        return {**base, "confirmed": True, "reason": f"written on the page as {matches[0].raw}",
                "currency": matches[0].currency}
    return {**base, "confirmed": False, "reason": "this amount is not written on the page shown (the price may have "
                                                  "changed, or it needs options chosen on the page)"}


def compare(conversation_id: str, offers: list[dict], log: PageLog | None = None) -> dict:
    """Offers ranked by total per currency, each verified (see the module docstring)."""
    rows = []
    for index, offer in enumerate(offers, 1):
        if not isinstance(offer, dict):
            raise ValueError(f"offer {index} is not an object")
        price = to_amount(str(offer.get("price") or ""))
        if price is None:
            raise ValueError(f"offer {index}: price {offer.get('price')!r} is not a number")
        extras = Decimal(0)
        for key in ("shipping", "fees"):
            if offer.get(key) not in (None, ""):
                value = to_amount(str(offer[key]))
                if value is None:
                    raise ValueError(f"offer {index}: {key} {offer[key]!r} is not a number")
                extras += value
        check = verify(conversation_id, offer, log)
        currency = currency_code(offer.get("currency") or check.get("currency") or "") or "?"
        row = {"name": str(offer.get("name") or offer.get("site") or host(str(offer.get("url") or "")) or index),
               "url": str(offer.get("url") or check.get("url") or ""), "price": price, "extras": extras,
               "total": price + extras, "currency": currency, "check": check}
        quantity = offer.get("quantity")
        if quantity not in (None, ""):
            qty = to_amount(str(quantity))
            if qty is None or qty <= 0:
                raise ValueError(f"offer {index}: quantity {quantity!r} must be a positive number")
            row["unit_price"] = (row["total"] / qty).quantize(Decimal("0.0001"))
            row["unit"] = str(offer.get("unit") or "unit")
        rows.append(row)
    groups: dict[str, list[dict]] = {}
    for row in rows:
        groups.setdefault(row["currency"], []).append(row)
    for items in groups.values():
        items.sort(key=lambda r: (r.get("unit_price", r["total"]) if all("unit_price" in i for i in items)
                                  else r["total"]))
    return {"groups": groups, "currencies": sorted(groups)}


def describe_comparison(result: dict) -> str:
    lines = []
    for currency in result["currencies"]:
        items = result["groups"][currency]
        by_unit = all("unit_price" in item for item in items)
        lines.append(f"Offers in {currency} (ranked by {'unit price' if by_unit else 'total'}; not converted):")
        for rank, item in enumerate(items, 1):
            check = item["check"]
            state = (f"CONFIRMED on the page at {check['seen_at']}" if check.get("confirmed")
                     else f"NOT CONFIRMED: {check['reason']}")
            unit = f", {item['unit_price']} {currency}/{item['unit']}" if "unit_price" in item else ""
            extra = f" (price {item['price']} + shipping / fees {item['extras']})" if item["extras"] else ""
            lines.append(f"{rank}. {item['name']}: {item['total']} {currency}{extra}{unit} — {state}"
                         + (f" — {item['url']}" if item["url"] else ""))
        best = items[0]
        if not best["check"].get("confirmed"):
            confirmed = [i for i in items if i["check"].get("confirmed")]
            lines.append("The lowest offer is NOT confirmed on its page"
                         + (f"; the lowest confirmed one is {confirmed[0]['name']} ({confirmed[0]['total']} "
                            f"{currency})." if confirmed else "; none is confirmed."))
    if len(result["currencies"]) > 1:
        lines.append("Different currencies are not compared with each other (no exchange rate was used).")
    return "\n".join(lines)
