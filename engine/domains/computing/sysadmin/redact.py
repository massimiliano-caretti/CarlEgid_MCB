"""
Secrets removed from log lines and configuration files before they reach the model.

Logs and configuration files are untrusted data and often hold credentials: Wi-Fi keys in NetworkManager profiles
(psk=), passwords in fstab / cifs options, tokens in service environments, cookies and Authorization headers in web
server logs, passwords inside URLs. redact() replaces the VALUES (the keys stay, so the diagnosis can still say "a
password is set") with a mask, on top of the known-format secret scanner of the coding tools (API keys, private keys,
connection strings). E-mail addresses are masked too (personal data). Booleans and empty values are kept: they are
settings, not secrets ("ask_password=false").
"""

from __future__ import annotations

import re

MASK = "[masked]"
EMAIL_MASK = "[e-mail masked]"
SECRET_KEYS = (r"pass(?:word|wd|phrase)?|pwd|psk|wep-key\d?|wpa-psk|secret|client[_-]?secret|token|access[_-]?token|"
               r"refresh[_-]?token|auth[_-]?token|api[_-]?key|apikey|access[_-]?key|secret[_-]?key|private[_-]?key|"
               r"credentials?|session[_-]?id|sessid|cookie|bearer|otp|pin[_-]?code|private-key-password")
KEY_VALUE = re.compile(
    r"(?i)(?P<key>\b[\w.\-]*(?:" + SECRET_KEYS + r")[\w.\-]*)(?P<sep>\"?\s*[=:]\s*|\s+=\s+)"
    r"(?P<value>\"[^\"\n]*\"|'[^'\n]*'|[^\s,;&\"'\n]+)")
HEADER = re.compile(r"(?i)\b(?P<key>authorization|proxy-authorization|cookie|set-cookie|x-api-key|x-auth-token)"
                    r"(?P<sep>\s*:\s*)(?P<value>[^\n]+)")
URL_CREDENTIALS = re.compile(r"(?P<scheme>\b[a-z][a-z0-9+.\-]*://)(?P<user>[^\s:/@]+):(?P<password>[^\s@/]+)@")
EMAIL = re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.(?!(?:service|socket|slice|scope|target|mount|timer|device|"
                   r"path|swap|automount)\b)[A-Za-z]{2,}\b")
# Keys that look like a secret word but are not secrets (the working directory in sudo / shell logs)
NOT_SECRET_KEYS = {"pwd", "oldpwd"}
KEPT_VALUES = {"", "true", "false", "yes", "no", "on", "off", "none", "null", "0", "1", "required", "optional",
               "ask", "prompt", "*", "-", "\"\"", "''", "[masked]"}


def redact(text: str) -> tuple[str, int]:
    """(the text with secrets and e-mail addresses masked, how many values were masked)."""
    if not text:
        return text, 0
    count = 0

    def key_value(match: re.Match) -> str:
        nonlocal count
        value = match.group("value")
        if (value.strip("\"'").lower() in KEPT_VALUES or value.startswith("$")
                or match.group("key").lower() in NOT_SECRET_KEYS):
            return match.group(0)
        count += 1
        return f"{match.group('key')}{match.group('sep')}{MASK}"

    def header(match: re.Match) -> str:
        nonlocal count
        count += 1
        return f"{match.group('key')}{match.group('sep')}{MASK}"

    def url(match: re.Match) -> str:
        nonlocal count
        count += 1
        return f"{match.group('scheme')}{match.group('user')}:{MASK}@"

    def email(match: re.Match) -> str:
        nonlocal count
        count += 1
        return EMAIL_MASK

    text = HEADER.sub(header, text)
    text = URL_CREDENTIALS.sub(url, text)
    text = KEY_VALUE.sub(key_value, text)
    text = EMAIL.sub(email, text)
    try:
        text, extra = _known_formats(text)
        count += extra
    except Exception:                                   # the extra scanner is a help: the patterns above still ran
        pass
    return text, count


def _working_directory(text: str, hit) -> bool:
    """sudo / shell logs write "PWD=/home/..." (the working directory), which looks like an ODBC "Pwd=" password."""
    value = text[hit.start:hit.end]
    return value.startswith(("/", "~")) and text[max(0, hit.start - 4):hit.start].upper() == "PWD="


def _known_formats(text: str) -> tuple[str, int]:
    """The coding tools' scanner (API keys, private keys, connection strings), minus what is masked already."""
    from engine.coding.verification.security.secret_scan import scan_secrets

    hits = [hit for hit in scan_secrets(text, "", allow_fixtures=False)
            if hit.end > hit.start and MASK not in text[hit.start:hit.end]
            and not _working_directory(text, hit)]
    if not hits:
        return text, 0
    pieces, last, count = [], 0, 0
    for hit in sorted(hits, key=lambda h: h.start):
        if hit.start < last:
            continue
        pieces += [text[last:hit.start], MASK]
        last, count = hit.end, count + 1
    pieces.append(text[last:])
    return "".join(pieces), count


def redact_text(text: str) -> str:
    return redact(text)[0]
