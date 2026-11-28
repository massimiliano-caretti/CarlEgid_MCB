"""
vCard 2.1 / 3.0 / 4.0 (.vcf, .vcard): a pure-Python reader and writer.

Reading:
  - lines unfolded (CRLF / LF followed by a space or a tab); vCard 2.1 quoted-printable values (ENCODING=QUOTED-
    PRINTABLE, soft line breaks "=" at the end of a line) decoded with their CHARSET;
  - "group.NAME;PARAM=a,b;FLAG:value": names upper case, groups dropped (item1.TEL), 2.1 bare parameters
    (TEL;HOME;VOICE) read as TYPE values, 3.0 TYPE=home,work and 4.0 TYPE="home,work" / PREF=1 alike;
  - values unescaped (\\n \\, \\; \\\\), the structured N and ADR split at unescaped semicolons, 4.0 "tel:" URIs
    stripped; BASE64 / binary values (PHOTO, LOGO, KEY, SOUND) are never decoded: only their presence and size
    are kept;
  - bounded: MAX_CONTACTS cards, MAX_LINE characters per unfolded line.
A .vcf can also be a genomic Variant Call Format file: is_vcard() looks at the content, not only at the name.

Writing (write_vcards): version 3.0 (default: the most widely imported, Google / Apple / Outlook / Thunderbird) or
4.0 or 2.1; CRLF line ends, lines folded at 75 octets without splitting a UTF-8 character, text escaped; FN is
derived from N (or ORG / EMAIL) when it is missing because every version requires it.
"""

from __future__ import annotations

import quopri
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from engine.formats.common.budget import check_size

MAX_CONTACTS = 50_000
MAX_LINE = 1_000_000
BINARY_PROPERTIES = {"PHOTO", "LOGO", "KEY", "SOUND"}
SNIFF_BYTES = 4096
VERSIONS = ("2.1", "3.0", "4.0")
LIST_PROPERTIES = ("TEL", "EMAIL", "ADR", "URL", "IMPP")
ADR_PARTS = ("po_box", "extended", "street", "city", "region", "postal_code", "country")
N_PARTS = ("family", "given", "additional", "prefix", "suffix")


class VCardError(ValueError):
    """Not a vCard file, or too large."""


@dataclass
class Property:
    name: str
    value: str
    params: dict[str, list[str]] = field(default_factory=dict)

    @property
    def types(self) -> list[str]:
        return [t.lower() for t in self.params.get("TYPE", [])]


@dataclass
class Contact:
    version: str = "3.0"
    properties: list[Property] = field(default_factory=list)

    def first(self, name: str) -> str:
        return next((p.value for p in self.properties if p.name == name), "")

    def all(self, name: str) -> list[Property]:
        return [p for p in self.properties if p.name == name]

    @property
    def name(self) -> str:
        if self.first("FN"):
            return self.first("FN")
        parts = split_structured(self.first("N"))
        given = " ".join(part for part in (parts[1:2] + parts[0:1]) if part) if parts else ""
        return given or self.first("ORG").split(";")[0] or self.first("EMAIL")

    def summary(self) -> dict:
        """The common fields as plain data (what the tools show and the index stores)."""
        def typed(prop: Property) -> str:
            kinds = [t for t in prop.types if t not in ("internet", "pref", "voice")]
            return f"{prop.value} ({', '.join(kinds)})" if kinds else prop.value

        addresses = []
        for prop in self.all("ADR"):
            parts = dict(zip(ADR_PARTS, split_structured(prop.value)))
            text = ", ".join(v for v in (parts.get("street"), parts.get("extended"), parts.get("po_box"),
                                         " ".join(x for x in (parts.get("postal_code"), parts.get("city")) if x),
                                         parts.get("region"), parts.get("country")) if v)
            addresses.append(f"{text} ({', '.join(prop.types)})" if prop.types and text else text)
        return {"name": self.name, "organization": ", ".join(p for p in split_structured(self.first("ORG")) if p),
                "title": self.first("TITLE"), "phones": [typed(p) for p in self.all("TEL")],
                "emails": [typed(p) for p in self.all("EMAIL")], "addresses": [a for a in addresses if a],
                "urls": [p.value for p in self.all("URL")], "birthday": self.first("BDAY"),
                "nickname": self.first("NICKNAME"), "note": self.first("NOTE"),
                "categories": self.first("CATEGORIES"), "photo": any(p.name in BINARY_PROPERTIES for p in self.properties),
                "uid": self.first("UID")}


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------

def is_vcard(path: Path) -> bool:
    try:
        with Path(path).open("rb") as handle:
            head = handle.read(SNIFF_BYTES)
    except OSError:
        return False
    return b"BEGIN:VCARD" in head.upper()


def _decode(data: bytes) -> str:
    if data.startswith(b"\xef\xbb\xbf"):
        return data[3:].decode("utf-8", errors="replace")
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", errors="replace")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def unfold(text: str) -> list[str]:
    """Logical lines: folded continuations joined, 2.1 quoted-printable soft breaks joined."""
    raw = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    lines: list[str] = []
    for line in raw:
        if lines and lines[-1].endswith("=") and "QUOTED-PRINTABLE" in lines[-1].split(":", 1)[0].upper():
            lines[-1] = lines[-1][:-1] + line       # quoted-printable soft break: spaces kept (review 2026-10-29)
        elif line[:1] in (" ", "\t") and lines:
            lines[-1] += line[1:]
        else:
            lines.append(line)
        if lines and len(lines[-1]) > MAX_LINE:
            raise VCardError("a vCard line is too long")
    return lines


def _split_unescaped(text: str, separator: str) -> list[str]:
    parts, current, escaped = [], [], False
    for char in text:
        if escaped:
            current.append("\\" + char)
            escaped = False
        elif char == "\\":
            escaped = True
        elif char == separator:
            parts.append("".join(current))
            current = []
        else:
            current.append(char)
    parts.append("".join(current))
    return parts


def unescape(text: str) -> str:
    return re.sub(r"\\(.)", lambda m: "\n" if m.group(1) in "nN" else m.group(1), text)


def split_structured(value: str) -> list[str]:
    """N / ADR components (the value is stored escaped for structured properties)."""
    return [unescape(part) for part in _split_unescaped(value, ";")]


def _parse_line(line: str) -> Property | None:
    # the name and parameters end at the first ":" outside double quotes
    quoted, cut = False, -1
    for index, char in enumerate(line):
        if char == '"':
            quoted = not quoted
        elif char == ":" and not quoted:
            cut = index
            break
    if cut <= 0:
        return None
    head, value = line[:cut], line[cut + 1:]
    pieces = head.split(";")
    name = pieces[0].split(".")[-1].strip().upper()
    params: dict[str, list[str]] = {}
    for piece in pieces[1:]:
        if "=" in piece:
            key, raw = piece.split("=", 1)
            values = [v.strip().strip('"') for v in raw.strip('"').split(",")]
            params.setdefault(key.strip().upper(), []).extend(v for v in values if v)
        elif piece.strip():
            params.setdefault("TYPE", []).append(piece.strip())          # vCard 2.1: TEL;HOME;VOICE
    encoding = [v.upper() for v in params.get("ENCODING", [])]
    if name in BINARY_PROPERTIES or any(e in ("B", "BASE64") for e in encoding) or value.startswith("data:"):
        return Property(name, f"[binary, {len(value)} characters]", params)
    if "QUOTED-PRINTABLE" in encoding or "QUOTED-PRINTABLE" in (v.upper() for v in params.get("TYPE", [])):
        # vCard 2.1 also writes the bare ";QUOTED-PRINTABLE" (read as a TYPE before: review 2026-10-29)
        params["TYPE"] = [v for v in params.get("TYPE", []) if v.upper() != "QUOTED-PRINTABLE"]
        params = {k: v for k, v in params.items() if v}
        charset = (params.get("CHARSET") or ["utf-8"])[0]
        try:
            value = quopri.decodestring(value.encode("latin-1", errors="replace")).decode(charset, errors="replace")
        except LookupError:
            value = quopri.decodestring(value.encode("latin-1", errors="replace")).decode("utf-8", errors="replace")
    if name in ("N", "ADR", "ORG"):
        return Property(name, value, params)                               # structured: split later
    value = unescape(value)
    if name == "TEL" and value.lower().startswith("tel:"):
        value = value[4:]
    if name == "EMAIL" and value.lower().startswith("mailto:"):
        value = value[7:]
    return Property(name, value, params)


def parse_vcards(text: str) -> list[Contact]:
    contacts: list[Contact] = []
    current: Contact | None = None
    for line in unfold(text):
        stripped = line.strip()
        if not stripped:
            continue
        upper = stripped.upper()
        if upper == "BEGIN:VCARD":
            current = Contact()
            continue
        if upper == "END:VCARD":
            if current is not None:
                contacts.append(current)
                if len(contacts) > MAX_CONTACTS:
                    raise VCardError(f"more than {MAX_CONTACTS:,} contacts")
            current = None
            continue
        if current is None:
            continue
        prop = _parse_line(stripped)
        if prop is None:
            continue
        if prop.name == "VERSION":
            current.version = prop.value.strip()
        else:
            current.properties.append(prop)
    if not contacts:
        raise VCardError("no vCard (BEGIN:VCARD ... END:VCARD) found")
    return contacts


def read_vcards(path: Path, max_bytes: int = 64 * 1024 * 1024) -> list[Contact]:
    path = Path(path)
    check_size(path, max_bytes, VCardError, "{name} is larger than {mb} MB")
    return parse_vcards(_decode(path.read_bytes()))


def describe_contact(contact: Contact) -> str:
    info = contact.summary()
    lines = [info["name"] or "(no name)"]
    for label, key in (("Organization", "organization"), ("Title", "title"), ("Nickname", "nickname"),
                       ("Birthday", "birthday"), ("Categories", "categories")):
        if info[key]:
            lines.append(f"  {label}: {info[key]}")
    for label, key in (("Phone", "phones"), ("Email", "emails"), ("Address", "addresses"), ("Web", "urls")):
        lines += [f"  {label}: {value}" for value in info[key]]
    if info["note"]:
        lines.append(f"  Note: {' '.join(info['note'].split())[:500]}")
    if info["photo"]:
        lines.append("  (has a photo)")
    return "\n".join(lines)


def describe_vcards(contacts: list[Contact], max_listed: int = 200) -> str:
    versions = sorted({c.version for c in contacts})
    lines = [f"vCard file: {len(contacts)} contacts (version {', '.join(versions)}), "
             f"{sum(1 for c in contacts if c.all('EMAIL'))} with an email, {sum(1 for c in contacts if c.all('TEL'))} "
             "with a phone number."]
    lines += [describe_contact(contact) for contact in contacts[:max_listed]]
    if len(contacts) > max_listed:
        lines.append(f"... and {len(contacts) - max_listed} more contacts")
    return "\n".join(lines)


def short_description(path: Path) -> str:
    contacts = read_vcards(path)
    names = ", ".join(c.name for c in contacts[:5] if c.name)
    return f"vCard: {len(contacts)} contacts" + (f" ({names}{', ...' if len(contacts) > 5 else ''})" if names else "")


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------

def escape(text: str) -> str:
    return (str(text).replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
            .replace("\r\n", "\n").replace("\n", "\\n"))


def fold(line: str) -> str:
    """Lines of at most 75 octets (continuations start with a space), never splitting a UTF-8 character."""
    out, current, size = [], [], 0
    for char in line:
        width = len(char.encode("utf-8"))
        limit = 75 if not out else 74
        if size + width > limit:
            out.append("".join(current))
            current, size = [], 0
        current.append(char)
        size += width
    out.append("".join(current))
    return "\r\n ".join(out)


def _types(value, version: str) -> str:
    # control characters (CR / LF started a new property) and the delimiters :;," are dropped (review 2026-10-29)
    kinds = [re.sub(r'[\x00-\x1f\x7f:;,"]', "", str(v)).strip().lower()
             for v in (value if isinstance(value, list) else [value])]
    kinds = [kind for kind in kinds if kind]
    if not kinds:
        return ""
    if version == "2.1":
        return "".join(f";{kind.upper()}" for kind in kinds)
    joined = ",".join(kinds)
    return f";TYPE={joined}" if version == "3.0" or "," not in joined else f';TYPE="{joined}"'


def _entries(value) -> list[tuple[str, object]]:
    """[(value, types)] from "x", ["x", "y"] or [{"value": "x", "type": "work"}]."""
    items = value if isinstance(value, list) else [value] if value else []
    result = []
    for item in items:
        if isinstance(item, dict):
            text = item.get("value") or item.get("number") or item.get("address") or ""
            if text:
                result.append((str(text), item.get("type") or item.get("types") or ""))
        elif str(item).strip():
            result.append((str(item), ""))
    return result


def _uri_value(value) -> str:
    """A URI value (URL, UID) as written: not text-escaped, but without line breaks or other control characters,
    which would start a new property ("x\\nEMAIL:..." must not add an address to the card)."""
    return re.sub(r"[\x00-\x1f\x7f]", "", str(value)).strip()


def contact_lines(data: dict, version: str = "3.0") -> list[str]:
    """The lines of one contact from a dict: name / given / family, organization, title, phones, emails, addresses
    (strings or {street, city, region, postal_code, country, type}), urls, birthday, nickname, note, categories."""
    if version not in VERSIONS:
        raise VCardError(f"vCard version must be one of {', '.join(VERSIONS)}")
    family, given = str(data.get("family") or data.get("last_name") or ""), str(data.get("given") or data.get("first_name") or "")
    full = str(data.get("name") or data.get("fn") or " ".join(x for x in (given, family) if x) or data.get("organization")
               or next((e for e, _ in _entries(data.get("emails") or data.get("email"))), "")).strip()
    if not full:
        raise VCardError("a contact needs a name, an organization or an email")
    if not (family or given) and " " in full and not data.get("organization"):
        given, family = full.rsplit(" ", 1)
    lines = ["BEGIN:VCARD", f"VERSION:{version}"]
    if version == "4.0":
        lines.append("KIND:individual" if (family or given) else "KIND:org")
    lines.append(f"FN:{escape(full)}")
    lines.append(f"N:{escape(family)};{escape(given)};{escape(data.get('additional') or '')};"
                 f"{escape(data.get('prefix') or '')};{escape(data.get('suffix') or '')}")
    for key, prop in (("nickname", "NICKNAME"), ("title", "TITLE"), ("birthday", "BDAY"), ("note", "NOTE")):
        if data.get(key):
            lines.append(f"{prop}:{escape(data[key])}")
    if data.get("organization"):
        lines.append(f"ORG:{escape(data['organization'])}")
    if data.get("categories"):
        categories = data["categories"] if isinstance(data["categories"], list) else str(data["categories"]).split(",")
        lines.append("CATEGORIES:" + ",".join(escape(c.strip()).replace("\\,", ",") for c in categories if c.strip()))
    for value, types in _entries(data.get("phones") or data.get("phone")):
        if version == "4.0":
            lines.append(f"TEL;VALUE=uri{_types(types, version)}:tel:{re.sub(r'[^0-9+*#;=a-zA-Z-]', '', value) or value}")
        else:
            lines.append(f"TEL{_types(types, version)}:{escape(value)}")
    for value, types in _entries(data.get("emails") or data.get("email")):
        internet = ";INTERNET" if version == "2.1" else ""
        lines.append(f"EMAIL{internet}{_types(types, version)}:{escape(value)}")
    addresses = data.get("addresses") or data.get("address")
    for item in addresses if isinstance(addresses, list) else [addresses] if addresses else []:
        if isinstance(item, dict):
            parts = [escape(item.get(part) or "") for part in ADR_PARTS]
            types = item.get("type") or item.get("types") or ""
        else:
            parts, types = ["", "", escape(item), "", "", "", ""], ""
        lines.append(f"ADR{_types(types, version)}:{';'.join(parts)}")
    for value, _types_unused in _entries(data.get("urls") or data.get("url")):
        lines.append(f"URL:{_uri_value(value)}")
    lines.append(f"UID:{_uri_value(data.get('uid') or '') or 'urn:uuid:' + str(uuid.uuid4())}")
    lines.append("END:VCARD")
    return lines


def write_vcards(contacts: list[dict], version: str = "3.0") -> str:
    if not contacts:
        raise VCardError("no contact to write")
    if len(contacts) > MAX_CONTACTS:
        raise VCardError(f"more than {MAX_CONTACTS:,} contacts")
    return "".join(fold(line) + "\r\n" for data in contacts for line in contact_lines(data, version))
