"""
FEAT-20: a minimal LDAPv3 client of our own (RFC 4511, the standard library only; no ldap3 to install): simple bind,
a subtree search, unbind, StartTLS; BER encoding and decoding; RFC 4515 filters with the user's input escaped.

  connect(url, timeout, start_tls, ca_file)   ldaps:// (TLS from the first byte), or ldap:// with StartTLS; a plain
                                              ldap:// is refused unless the server is this computer (a password is
                                              never sent in clear over a network); certificates always verified
  Connection.bind(dn, password) -> (code, message)     0 = success
  Connection.search(base, filter_text, attributes, size_limit) -> [(dn, {attribute: [values]})]
  escape(value)                               RFC 4515 value escaping (*, (, ), \\, NUL), for a template's {username}
  compile_filter(text)                        the filter's BER (and, or, not, equality, presence); ValueError
"""

from __future__ import annotations

import socket
import ssl
from urllib.parse import urlsplit

SEQUENCE, INTEGER, OCTETS, ENUMERATED, BOOLEAN = 0x30, 0x02, 0x04, 0x0A, 0x01
BIND_REQUEST, BIND_RESPONSE, UNBIND, SEARCH_REQUEST = 0x60, 0x61, 0x42, 0x63
SEARCH_ENTRY, SEARCH_DONE, SEARCH_REFERENCE = 0x64, 0x65, 0x73
EXTENDED_REQUEST, EXTENDED_RESPONSE = 0x77, 0x78
SIMPLE_AUTH = 0x80
START_TLS_OID = b"1.3.6.1.4.1.1466.20037"
SCOPE_SUBTREE, DEREF_NEVER = 2, 0
MAX_MESSAGE = 1 << 20
LOCAL = ("localhost", "127.0.0.1", "::1")


class LdapError(Exception):
    """The directory cannot be read (connection, protocol): never shown with a password."""


# --------------------------------------------------------------------------- #
# BER
# --------------------------------------------------------------------------- #

def _length(size: int) -> bytes:
    if size < 0x80:
        return bytes([size])
    body = size.to_bytes((size.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(body)]) + body


def element(tag: int, content: bytes) -> bytes:
    return bytes([tag]) + _length(len(content)) + content


def integer(value: int, tag: int = INTEGER) -> bytes:
    size = max(1, (value.bit_length() + 8) // 8)
    return element(tag, value.to_bytes(size, "big", signed=True))


def octets(value: bytes | str, tag: int = OCTETS) -> bytes:
    return element(tag, value.encode() if isinstance(value, str) else value)


def parse(data: bytes, at: int = 0) -> tuple[int, bytes, int]:
    """(tag, content, next offset) of the element at `at`; LdapError on a truncated or oversized element."""
    if at + 2 > len(data):
        raise LdapError("a truncated LDAP element")
    tag, first = data[at], data[at + 1]
    at += 2
    if first & 0x80:
        count = first & 0x7F
        if not 0 < count <= 4 or at + count > len(data):
            raise LdapError("a malformed LDAP length")
        size = int.from_bytes(data[at:at + count], "big")
        at += count
    else:
        size = first
    if size > MAX_MESSAGE or at + size > len(data):
        raise LdapError("a truncated LDAP element")
    return tag, data[at:at + size], at + size


def children(content: bytes) -> list[tuple[int, bytes]]:
    found, at = [], 0
    while at < len(content):
        tag, value, at = parse(content, at)
        found.append((tag, value))
    return found


def as_int(content: bytes) -> int:
    return int.from_bytes(content, "big", signed=True) if content else 0


# --------------------------------------------------------------------------- #
# Filters (RFC 4515): and, or, not, equality, presence
# --------------------------------------------------------------------------- #

def escape(value: str) -> str:
    """A value for a filter template: the characters a filter gives a meaning to become \\XX."""
    out = []
    for char in str(value):
        out.append(f"\\{ord(char):02x}" if char in "*()\\\x00" else char)
    return "".join(out)


def _unescape(text: str) -> bytes:
    raw, at, data = bytearray(), 0, text.encode()
    while at < len(data):
        if data[at] == 0x5C:                                   # \XX
            try:
                raw.append(int(data[at + 1:at + 3], 16))
            except ValueError:
                raise ValueError("a bad \\XX escape in the filter") from None
            at += 3
        else:
            raw.append(data[at])
            at += 1
    return bytes(raw)


def compile_filter(text: str) -> bytes:
    filtered, at = _filter(text.strip(), 0)
    if at != len(text.strip()):
        raise ValueError("text after the filter")
    return filtered


def _filter(text: str, at: int) -> tuple[bytes, int]:
    if at >= len(text) or text[at] != "(":
        raise ValueError("a filter starts with (")
    at += 1
    if at < len(text) and text[at] in "&|!":
        operator = text[at]
        at += 1
        parts = []
        while at < len(text) and text[at] == "(":
            part, at = _filter(text, at)
            parts.append(part)
        if at >= len(text) or text[at] != ")" or not parts or (operator == "!" and len(parts) != 1):
            raise ValueError("a malformed &, | or ! filter")
        tag = {"&": 0xA0, "|": 0xA1, "!": 0xA2}[operator]
        return element(tag, b"".join(parts)), at + 1
    end = text.find(")", at)
    if end < 0:
        raise ValueError("a filter without its )")
    item = text[at:end]
    attribute, equals, value = item.partition("=")
    if not equals or not attribute or attribute[-1] in "~<>:" or not all(c.isalnum() or c in "-." for c in attribute):
        raise ValueError(f"only equality and presence filters here: ({item})")
    if value == "*":
        return element(0x87, attribute.encode()), end + 1          # present
    if "*" in value:
        raise ValueError(f"substring filters are not supported here: ({item})")
    return element(0xA3, octets(attribute) + octets(_unescape(value))), end + 1


# --------------------------------------------------------------------------- #
# The connection
# --------------------------------------------------------------------------- #

class Connection:
    def __init__(self, sock: socket.socket):
        self._sock, self._id, self._buffer = sock, 0, b""

    def _send(self, operation: bytes) -> int:
        self._id += 1
        self._sock.sendall(element(SEQUENCE, integer(self._id) + operation))
        return self._id

    def _read(self) -> tuple[int, int, bytes]:
        """(message id, operation tag, operation content) of the next message."""
        while True:
            try:
                tag, content, used = parse(self._buffer)
            except LdapError:
                chunk = self._sock.recv(65536)
                if not chunk:
                    raise LdapError("the directory closed the connection") from None
                self._buffer += chunk
                if len(self._buffer) > MAX_MESSAGE:
                    raise LdapError("an LDAP message too large") from None
                continue
            self._buffer = self._buffer[used:]
            if tag != SEQUENCE:
                raise LdapError("not an LDAP message")
            parts = children(content)
            if len(parts) < 2 or parts[0][0] != INTEGER:
                raise LdapError("a malformed LDAP message")
            return as_int(parts[0][1]), parts[1][0], parts[1][1]

    @staticmethod
    def _result(content: bytes) -> tuple[int, str]:
        parts = children(content)
        if len(parts) < 3 or parts[0][0] != ENUMERATED:
            raise LdapError("a malformed LDAP result")
        return as_int(parts[0][1]), parts[2][1].decode("utf-8", "replace")[:200]

    def bind(self, dn: str, password: str) -> tuple[int, str]:
        message = self._send(element(BIND_REQUEST, integer(3) + octets(dn) + octets(password, SIMPLE_AUTH)))
        answered, tag, content = self._read()
        if answered != message or tag != BIND_RESPONSE:
            raise LdapError("an unexpected answer to the bind")
        return self._result(content)

    def start_tls(self) -> tuple[int, str]:
        message = self._send(element(EXTENDED_REQUEST, octets(START_TLS_OID, 0x80)))
        answered, tag, content = self._read()
        if answered != message or tag != EXTENDED_RESPONSE:
            raise LdapError("an unexpected answer to StartTLS")
        return self._result(content)

    def search(self, base: str, filter_text: str, attributes: list[str], size_limit: int = 2,
               time_limit: int = 10) -> list[tuple[str, dict[str, list[str]]]]:
        request = (octets(base) + integer(SCOPE_SUBTREE, ENUMERATED) + integer(DEREF_NEVER, ENUMERATED)
                   + integer(size_limit) + integer(time_limit) + element(BOOLEAN, b"\x00")
                   + compile_filter(filter_text) + element(SEQUENCE, b"".join(octets(name) for name in attributes)))
        message = self._send(element(SEARCH_REQUEST, request))
        entries = []
        while True:
            answered, tag, content = self._read()
            if answered != message:
                raise LdapError("an answer to another request")
            if tag == SEARCH_ENTRY:
                parts = children(content)
                values: dict[str, list[str]] = {}
                for _, attribute in children(parts[1][1]) if len(parts) > 1 else []:
                    pair = children(attribute)
                    if len(pair) == 2:
                        values[pair[0][1].decode("utf-8", "replace").lower()] = [
                            value.decode("utf-8", "replace") for _, value in children(pair[1][1])]
                entries.append((parts[0][1].decode("utf-8", "replace"), values))
            elif tag == SEARCH_DONE:
                code, text = self._result(content)
                if code not in (0, 4):                         # 4: sizeLimitExceeded (more than one: refused later)
                    raise LdapError(f"the directory search failed (result {code}: {text})")
                return entries
            elif tag != SEARCH_REFERENCE:
                raise LdapError("an unexpected answer to the search")

    def close(self) -> None:
        try:
            self._sock.sendall(element(SEQUENCE, integer(self._id + 1) + element(UNBIND, b"")))
        except OSError:
            pass
        try:
            self._sock.close()
        except OSError:
            pass


def connect(url: str, timeout: float = 10.0, start_tls: bool = False, ca_file: str = "") -> Connection:
    parts = urlsplit(str(url or ""))
    if parts.scheme not in ("ldap", "ldaps") or not parts.hostname:
        raise LdapError("integrations.ldap.url: ldaps://host[:port] or ldap://host[:port]")
    host = parts.hostname
    port = parts.port or (636 if parts.scheme == "ldaps" else 389)
    if parts.scheme == "ldap" and not start_tls and host not in LOCAL:
        raise LdapError("a plain ldap:// address would send the password in clear: use ldaps:// or start_tls")
    context = ssl.create_default_context(cafile=ca_file or None)
    try:
        sock = socket.create_connection((host, port), timeout=timeout)
    except OSError as exc:
        raise LdapError(f"the directory cannot be reached ({type(exc).__name__})") from None
    try:
        if parts.scheme == "ldaps":
            sock = context.wrap_socket(sock, server_hostname=host)
            return Connection(sock)
        connection = Connection(sock)
        if start_tls:
            code, text = connection.start_tls()
            if code != 0:
                raise LdapError(f"the directory refused StartTLS ({code}: {text})")
            connection._sock = context.wrap_socket(sock, server_hostname=host)
        return connection
    except (OSError, ssl.SSLError) as exc:
        sock.close()
        raise LdapError(f"the directory's TLS failed ({type(exc).__name__})") from None


__all__ = ["Connection", "LdapError", "compile_filter", "connect", "escape"]
