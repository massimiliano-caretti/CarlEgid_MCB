"""
Wallet passes (.pkpass): a zip holding pass.json, images, manifest.json (SHA-1 of every file) and a PKCS #7 signature.

read_pass(data) returns the pass in plain terms: kind (boarding pass, event ticket, coupon, store card, generic),
transit type, organisation, description, serial, relevant / expiration dates, every field group (header, primary,
secondary, auxiliary, back) with the labels translated from the first .lproj strings file found (English preferred),
the barcodes (message, format, alt text: the message IS the barcode content, nothing to decode), the locations, and
the integrity: every file of the manifest present with the same SHA-1, and whether a signature file is there (the
certificate chain is not verified: said in the result).

write_pass(spec) builds a NEW pass from plain data (kind, fields, barcode...): pass.json + manifest.json, UNSIGNED.
Apple Wallet imports only passes signed with an Apple pass-type certificate (never available here), so the file is
for archives, other wallet apps that accept unsigned passes, and the round trip of the tests. Bounded: MAX_BYTES,
MAX_FILES.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import zipfile
from datetime import datetime

MAX_BYTES = 20 * 1024 * 1024
MAX_FILES = 200
KINDS = {"boardingPass": "boarding pass", "eventTicket": "event ticket", "coupon": "coupon",
         "storeCard": "store card", "generic": "generic pass"}
GROUPS = ("headerFields", "primaryFields", "secondaryFields", "auxiliaryFields", "backFields")
TRANSIT = {"PKTransitTypeAir": "air", "PKTransitTypeTrain": "train", "PKTransitTypeBus": "bus",
           "PKTransitTypeBoat": "boat", "PKTransitTypeGeneric": "generic"}
FORMATS = {"PKBarcodeFormatQR": "QR", "PKBarcodeFormatPDF417": "PDF417", "PKBarcodeFormatAztec": "Aztec",
           "PKBarcodeFormatCode128": "Code 128"}
FORMAT_CODES = {value.lower().replace(" ", ""): key for key, value in FORMATS.items()}
STRINGS_LINE = re.compile(r'^\s*"((?:[^"\\]|\\.)*)"\s*=\s*"((?:[^"\\]|\\.)*)"\s*;', re.MULTILINE)


class PassError(ValueError):
    """Not a readable .pkpass, or pass data that cannot be written."""


def _strings(raw: bytes) -> dict[str, str]:
    """A pass.strings file ("key" = "value";), UTF-16 with BOM or UTF-8."""
    for encoding in ("utf-16", "utf-8-sig"):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        return {}
    return {key.replace('\\"', '"'): value.replace('\\"', '"') for key, value in STRINGS_LINE.findall(text)}


def _translations(archive: zipfile.ZipFile) -> dict[str, str]:
    names = [n for n in archive.namelist() if n.endswith(".lproj/pass.strings")]
    names.sort(key=lambda n: (not n.startswith("en"), n))
    return _strings(archive.read(names[0])) if names else {}


def _field(item: dict, words: dict[str, str]) -> dict:
    label = str(item.get("label") or "")
    value = item.get("value")
    if isinstance(value, str):
        value = words.get(value, value)
    return {"key": str(item.get("key") or ""), "label": words.get(label, label), "value": value}


def read_pass(data: bytes) -> dict:
    """The pass as a dict (see the module docstring); PassError when it is not a .pkpass."""
    if len(data) > MAX_BYTES:
        raise PassError(f"the pass is larger than {MAX_BYTES // (1024 * 1024)} MB")
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise PassError("not a .pkpass (not a zip archive)") from exc
    with archive:
        names = archive.namelist()
        if len(names) > MAX_FILES:
            raise PassError(f"the pass holds more than {MAX_FILES} files")
        if "pass.json" not in names:
            raise PassError("not a .pkpass: pass.json is missing")
        try:
            info = json.loads(archive.read("pass.json").decode("utf-8-sig"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise PassError(f"pass.json is not valid JSON: {exc}") from exc
        if not isinstance(info, dict):
            raise PassError("pass.json is not an object")
        words = _translations(archive)
        integrity = _integrity(archive, names)
    kind_key = next((key for key in KINDS if isinstance(info.get(key), dict)), "")
    body = info.get(kind_key) or {}
    barcodes = info.get("barcodes") if isinstance(info.get("barcodes"), list) else []
    if not barcodes and isinstance(info.get("barcode"), dict):
        barcodes = [info["barcode"]]
    result = {
        "kind": KINDS.get(kind_key, "unknown"),
        "transit": TRANSIT.get(str(body.get("transitType") or ""), ""),
        "organization": str(info.get("organizationName") or ""),
        "description": str(info.get("description") or ""),
        "logo_text": str(info.get("logoText") or ""),
        "serial": str(info.get("serialNumber") or ""),
        "pass_type": str(info.get("passTypeIdentifier") or ""),
        "relevant_date": str(info.get("relevantDate") or ""),
        "expiration_date": str(info.get("expirationDate") or ""),
        "voided": bool(info.get("voided")),
        "fields": {group.removesuffix("Fields"): [_field(item, words) for item in body.get(group) or []
                                                  if isinstance(item, dict)]
                   for group in GROUPS if body.get(group)},
        "barcodes": [{"message": str(code.get("message") or ""),
                      "format": FORMATS.get(str(code.get("format") or ""), str(code.get("format") or "")),
                      "alt_text": str(code.get("altText") or "")}
                     for code in barcodes if isinstance(code, dict)],
        "locations": [{"latitude": loc.get("latitude"), "longitude": loc.get("longitude"),
                       "text": str(loc.get("relevantText") or "")}
                      for loc in info.get("locations") or [] if isinstance(loc, dict)],
        "integrity": integrity,
    }
    return result


def _integrity(archive: zipfile.ZipFile, names: list[str]) -> dict:
    """Every file listed in manifest.json is present with the same SHA-1; signature present (not verified)."""
    signed = "signature" in names
    if "manifest.json" not in names:
        return {"manifest": False, "signature": signed, "ok": False, "problems": ["manifest.json is missing"]}
    try:
        manifest = json.loads(archive.read("manifest.json").decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError):
        return {"manifest": True, "signature": signed, "ok": False, "problems": ["manifest.json is not valid JSON"]}
    problems = []
    for name, digest in (manifest.items() if isinstance(manifest, dict) else []):
        if name not in names:
            problems.append(f"{name} is listed but missing")
        elif hashlib.sha1(archive.read(name)).hexdigest() != str(digest).lower():
            problems.append(f"{name} was changed after the pass was made (SHA-1 differs)")
    unlisted = [n for n in names if n not in (manifest or {}) and n not in ("manifest.json", "signature")
                and not n.endswith("/")]
    problems += [f"{name} is not in the manifest" for name in unlisted]
    return {"manifest": True, "signature": signed, "ok": not problems, "problems": problems}


def describe_pass(info: dict) -> str:
    """The pass in a few readable lines."""
    lines = [f"Pass: {info['kind']}" + (f" ({info['transit']})" if info.get("transit") else "")
             + (f" — {info['organization']}" if info.get("organization") else "")]
    if info.get("description"):
        lines.append(f"Description: {info['description']}")
    for key, label in (("serial", "Serial"), ("relevant_date", "Date"), ("expiration_date", "Expires")):
        if info.get(key):
            lines.append(f"{label}: {info[key]}")
    if info.get("voided"):
        lines.append("VOIDED: the issuer cancelled this pass.")
    for group, fields in (info.get("fields") or {}).items():
        shown = "; ".join(f"{f['label'] or f['key']}: {f['value']}" for f in fields)
        lines.append(f"{group.capitalize()}: {shown}")
    for code in info.get("barcodes") or []:
        lines.append(f"Barcode {code['format']}: {code['message']}" + (f" ({code['alt_text']})" if code["alt_text"]
                                                                        else ""))
    for loc in info.get("locations") or []:
        lines.append(f"Place: {loc['latitude']}, {loc['longitude']} {loc['text']}".rstrip())
    check = info.get("integrity") or {}
    if check:
        state = "intact (every file matches its SHA-1 in the manifest)" if check.get("ok") else \
            "NOT intact: " + "; ".join(check.get("problems") or [])
        lines.append(f"Integrity: {state}; signature file {'present' if check.get('signature') else 'absent'} "
                     "(the certificate is not verified here)")
    return "\n".join(lines)


def _format_code(value: str) -> str:
    text = str(value or "QR")
    if text in FORMATS:
        return text
    key = text.lower().replace(" ", "").replace("-", "").replace("_", "")
    if key not in FORMAT_CODES:
        raise PassError(f"barcode format {value!r}: one of QR, PDF417, Aztec, Code 128")
    return FORMAT_CODES[key]


def write_pass(spec: dict, now: datetime | None = None) -> bytes:
    """
    A new UNSIGNED .pkpass from {kind: boardingPass | eventTicket | coupon | storeCard | generic, description,
    organization, serial, transit (air / train / bus / boat), relevant_date, fields: {primary: [{label, value}], ...},
    barcode: {message, format}, locations: [{latitude, longitude, text}]}.
    """
    kind = str(spec.get("kind") or "generic")
    kind = next((key for key, label in KINDS.items() if kind in (key, label)), kind)
    if kind not in KINDS:
        raise PassError(f"kind {spec.get('kind')!r}: one of {', '.join(KINDS)}")
    description = str(spec.get("description") or "").strip()
    if not description:
        raise PassError("a pass needs a description")
    body: dict = {}
    if kind == "boardingPass":
        transit = str(spec.get("transit") or "generic").lower()
        body["transitType"] = next((code for code, name in TRANSIT.items() if name == transit), "PKTransitTypeGeneric")
    for group, fields in (spec.get("fields") or {}).items():
        name = f"{str(group).removesuffix('Fields')}Fields"
        if name not in GROUPS:
            raise PassError(f"field group {group!r}: one of header, primary, secondary, auxiliary, back")
        body[name] = [{"key": str(f.get("key") or f"{group}{index}"), "label": str(f.get("label") or ""),
                       "value": f.get("value") if isinstance(f.get("value"), (int, float)) else str(f.get("value") or "")}
                      for index, f in enumerate(fields or []) if isinstance(f, dict)]
    stamp = (now or datetime.now()).strftime("%Y%m%d%H%M%S")
    info: dict = {"formatVersion": 1, "passTypeIdentifier": str(spec.get("pass_type") or "pass.local.carlegid"),
                  "serialNumber": str(spec.get("serial") or f"carlegid-{stamp}"),
                  "teamIdentifier": "CarlEgid", "organizationName": str(spec.get("organization") or "CarlEgid"),
                  "description": description, kind: body}
    if spec.get("relevant_date"):
        info["relevantDate"] = str(spec["relevant_date"])
    code = spec.get("barcode")
    if isinstance(code, dict) and str(code.get("message") or ""):
        entry = {"message": str(code["message"]), "format": _format_code(code.get("format") or "QR"),
                 "messageEncoding": "iso-8859-1"}
        if code.get("alt_text"):
            entry["altText"] = str(code["alt_text"])
        info["barcodes"] = [entry]
        info["barcode"] = entry                           # the pre-iOS 9 key, still read by many apps
    locations = [{"latitude": float(loc["latitude"]), "longitude": float(loc["longitude"]),
                  **({"relevantText": str(loc["text"])} if loc.get("text") else {})}
                 for loc in spec.get("locations") or [] if isinstance(loc, dict)
                 and loc.get("latitude") is not None and loc.get("longitude") is not None]
    if locations:
        info["locations"] = locations
    files = {"pass.json": json.dumps(info, ensure_ascii=False, indent=1).encode("utf-8")}
    manifest = {name: hashlib.sha1(content).hexdigest() for name, content in files.items()}
    files["manifest.json"] = json.dumps(manifest, indent=1).encode("utf-8")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return buffer.getvalue()
