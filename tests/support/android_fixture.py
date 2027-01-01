"""
A tiny APK-like zip made at test time (inspect_binary, RG-12): a binary AndroidManifest.xml (Android's compiled XML,
written here from scratch: string pool, resource map, namespace and elements) declaring a package, one permission
and an exported activity, plus a stub classes.dex. Nothing downloaded, nothing real.
"""

from __future__ import annotations

import struct
import zipfile
from pathlib import Path

ANDROID_URI = "http://schemas.android.com/apk/res/android"
ATTR_IDS = {"name": 0x01010003, "exported": 0x01010010}
# attribute names with a resource id come first (the resource map indexes them)
STRINGS = ["name", "exported", "android", ANDROID_URI, "manifest", "package", "com.example.fixture",
           "uses-permission", "android.permission.INTERNET", "application", "activity", ".Main"]
NONE = 0xFFFFFFFF


def _index(text: str) -> int:
    return STRINGS.index(text)


def _chunk(kind: int, header_size: int, body: bytes) -> bytes:
    return struct.pack("<HHI", kind, header_size, 8 + len(body)) + body


def _string_pool() -> bytes:
    encoded = []
    for text in STRINGS:
        data = text.encode("utf-16-le")
        encoded.append(struct.pack("<H", len(text)) + data + b"\0\0")
    offsets, position = [], 0
    for item in encoded:
        offsets.append(position)
        position += len(item)
    strings = b"".join(encoded)
    strings += b"\0" * (-len(strings) % 4)
    start = 28 + 4 * len(STRINGS)
    header = struct.pack("<IIIII", len(STRINGS), 0, 0, start, 0)
    return _chunk(0x0001, 28, header + struct.pack(f"<{len(offsets)}I", *offsets) + strings)


def _attribute(name: str, value: str | bool) -> bytes:
    if isinstance(value, bool):
        typed = struct.pack("<HBBI", 8, 0, 0x12, NONE if value else 0)         # TYPE_INT_BOOLEAN
        raw = NONE
    else:
        typed = struct.pack("<HBBI", 8, 0, 0x03, _index(value))                # TYPE_STRING
        raw = _index(value)
    namespace = _index(ANDROID_URI) if name in ATTR_IDS else NONE
    return struct.pack("<III", namespace, _index(name), raw) + typed


def _start(name: str, attributes: list[tuple[str, str | bool]]) -> bytes:
    body = struct.pack("<II", 1, NONE) + struct.pack("<IIHHHHHH", NONE, _index(name), 20, 20, len(attributes), 0, 0, 0)
    return _chunk(0x0102, 16, body + b"".join(_attribute(key, value) for key, value in attributes))


def _end(name: str) -> bytes:
    return _chunk(0x0103, 16, struct.pack("<IIII", 1, NONE, NONE, _index(name)))


def binary_manifest() -> bytes:
    resource_map = _chunk(0x0180, 8, struct.pack("<II", ATTR_IDS["name"], ATTR_IDS["exported"]))
    namespace = struct.pack("<IIII", 1, NONE, _index("android"), _index(ANDROID_URI))
    body = (_string_pool() + resource_map + _chunk(0x0100, 16, namespace)
            + _start("manifest", [("package", "com.example.fixture")])
            + _start("uses-permission", [("name", "android.permission.INTERNET")]) + _end("uses-permission")
            + _start("application", [])
            + _start("activity", [("name", ".Main"), ("exported", True)]) + _end("activity")
            + _end("application") + _end("manifest") + _chunk(0x0101, 16, namespace))
    return _chunk(0x0003, 8, body)


def write_apk(path: Path) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("AndroidManifest.xml", binary_manifest())
        archive.writestr("classes.dex", b"dex\n035\0" + b"\0" * 104)
        archive.writestr("lib/arm64-v8a/libfixture.so", b"\x7fELF")
        archive.writestr("assets/readme.txt", "fixture")
    return path
