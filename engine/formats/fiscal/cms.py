"""
The signed content of a CAdES / PKCS#7 envelope (.p7m), extracted with a minimal BER/DER parse (no package).

Only what reading a signed e-invoice needs: ContentInfo (signedData, OID 1.2.840.113549.1.7.2) -> SignedData ->
encapContentInfo -> eContent, an OCTET STRING that may be primitive or constructed (BER, indefinite lengths: many
Italian signing tools write those). A signed .p7m that holds another .p7m (countersigned / signed twice) is opened
again, up to MAX_NESTING levels; a .p7m saved as base64 text (with or without PEM armour) is decoded first.

The signature itself is NOT verified here (signers, certificates, integrity, timestamps: engine/formats/signatures);
the result only says how many SignerInfos the envelope declares.
"""

from __future__ import annotations

import base64
import binascii
import re
from dataclasses import dataclass, field

SIGNED_DATA_OID = "1.2.840.113549.1.7.2"
DATA_OID = "1.2.840.113549.1.7.1"
MAX_NESTING = 5
MAX_NODES = 200_000                    # BER elements parsed in one envelope (a hostile file cannot loop for ever)
MAX_DEPTH = 64


class CmsError(ValueError):
    """The bytes are not a CMS SignedData envelope the minimal parser can open."""


@dataclass
class Node:
    tag: int                           # identifier octet (class + constructed bit + low tag number)
    number: int                        # tag number (high-tag-number form decoded)
    constructed: bool
    value: bytes = b""                 # primitive content
    children: list["Node"] = field(default_factory=list)

    @property
    def tag_class(self) -> int:
        return self.tag >> 6           # 0 universal, 2 context-specific


@dataclass
class SignedContent:
    content: bytes
    layers: int                        # signature envelopes opened (2 = signed twice / nested .p7m)
    signers: int                       # SignerInfos declared by the outermost envelope (not verified)
    content_type: str                  # eContentType OID of the innermost envelope


class _Parser:
    def __init__(self, data: bytes):
        self.data = data
        self.nodes = 0

    def element(self, pos: int, depth: int) -> tuple[Node, int]:
        data = self.data
        self.nodes += 1
        if self.nodes > MAX_NODES or depth > MAX_DEPTH:
            raise CmsError("envelope too complex (element or nesting limit)")
        if pos >= len(data):
            raise CmsError("truncated envelope")
        tag = data[pos]
        pos += 1
        number = tag & 0x1F
        if number == 0x1F:                                   # high-tag-number form
            number = 0
            while True:
                if pos >= len(data):
                    raise CmsError("truncated tag")
                byte = data[pos]
                pos += 1
                number = (number << 7) | (byte & 0x7F)
                if not byte & 0x80:
                    break
        constructed = bool(tag & 0x20)
        if pos >= len(data):
            raise CmsError("truncated length")
        first = data[pos]
        pos += 1
        node = Node(tag, number, constructed)
        if first == 0x80:                                    # indefinite length (BER): children up to 00 00
            if not constructed:
                raise CmsError("indefinite length on a primitive element")
            while True:
                if data[pos:pos + 2] == b"\x00\x00":
                    return node, pos + 2
                child, pos = self.element(pos, depth + 1)
                node.children.append(child)
        if first & 0x80:
            count = first & 0x7F
            if count > 4 or pos + count > len(data):
                raise CmsError("invalid length")
            length = int.from_bytes(data[pos:pos + count], "big")
            pos += count
        else:
            length = first
        end = pos + length
        if end > len(data):
            raise CmsError("element longer than the file")
        if constructed:
            while pos < end:
                child, pos = self.element(pos, depth + 1)
                node.children.append(child)
            if pos != end:
                raise CmsError("element length mismatch")
        else:
            node.value = data[pos:end]
        return node, end


def parse_ber(data: bytes) -> Node:
    node, _ = _Parser(data).element(0, 0)
    return node


def decode_oid(value: bytes) -> str:
    if not value:
        return ""
    first = value[0]
    parts = [str(min(first // 40, 2)), str(first - 40 * min(first // 40, 2))]
    number = 0
    for byte in value[1:]:
        number = (number << 7) | (byte & 0x7F)
        if not byte & 0x80:
            parts.append(str(number))
            number = 0
    return ".".join(parts)


def _octets(node: Node) -> bytes:
    """An OCTET STRING, primitive or constructed (BER chunks concatenated)."""
    if not node.constructed:
        return node.value
    return b"".join(_octets(child) for child in node.children)


def _maybe_base64(data: bytes) -> bytes:
    """A .p7m saved as base64 text (PEM armour or bare): the DER bytes; binary data unchanged."""
    if data[:1] == b"\x30":
        return data
    text = data.decode("ascii", errors="ignore")
    text = re.sub(r"-----(BEGIN|END)[^-]*-----", "", text)
    compact = re.sub(r"\s+", "", text)
    if not compact or not re.fullmatch(r"[A-Za-z0-9+/=_-]+", compact):
        return data
    try:
        decoded = base64.b64decode(compact + "=" * (-len(compact) % 4), altchars=b"-_" if "-" in compact or "_" in compact else None)
    except (binascii.Error, ValueError):
        return data
    return decoded if decoded[:1] == b"\x30" else data


def _signed_data(data: bytes) -> tuple[bytes | None, int, str]:
    """(eContent or None when detached, number of SignerInfos, eContentType) of one SignedData envelope."""
    root = parse_ber(data)
    if root.number != 16 or len(root.children) < 2 or root.children[0].number != 6:
        raise CmsError("not a CMS ContentInfo")
    oid = decode_oid(root.children[0].value)
    if oid != SIGNED_DATA_OID:
        raise CmsError(f"not a signed envelope (content type {oid})")
    wrapper = root.children[1]
    if wrapper.tag_class != 2 or not wrapper.children:
        raise CmsError("SignedData missing")
    signed = wrapper.children[0]
    if signed.number != 16 or len(signed.children) < 3:
        raise CmsError("malformed SignedData")
    encap = signed.children[2]
    if encap.number != 16 or not encap.children:
        raise CmsError("malformed encapContentInfo")
    content_type = decode_oid(encap.children[0].value)
    signer_infos = signed.children[-1]
    signers = len(signer_infos.children) if signer_infos.number == 17 and signer_infos.tag_class == 0 else 0
    if len(encap.children) < 2:
        return None, signers, content_type
    explicit = encap.children[1]
    if not explicit.children:
        return b"", signers, content_type
    return _octets(explicit.children[0]), signers, content_type


SIGNED_DATA_OID_DER = bytes.fromhex("06092a864886f70d010702")


def looks_like_cms(data: bytes) -> bool:
    """A CMS SignedData envelope (binary, or base64 text): the signedData OID sits in its first bytes."""
    data = _maybe_base64(data)
    return data[:1] == b"\x30" and SIGNED_DATA_OID_DER in data[:64]


def extract_signed_content(data: bytes) -> SignedContent:
    """The content signed in a .p7m (nested envelopes opened); CmsError when it cannot be extracted."""
    data = _maybe_base64(data)
    layers, signers, content_type = 0, 0, DATA_OID
    while True:
        content, count, content_type = _signed_data(data)
        layers += 1
        if layers == 1:
            signers = count
        if content is None:
            raise CmsError("detached signature: the signed content is not inside this .p7m file")
        inner = _maybe_base64(content)
        if layers < MAX_NESTING and inner[:1] == b"\x30" and SIGNED_DATA_OID_DER in inner[:64]:
            data = inner
            continue
        return SignedContent(content, layers, signers, content_type)
