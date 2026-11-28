"""
Defences of the document readers against hostile files (every indexed or attached document is untrusted input).

  XML       safe_xml() refuses entity declarations (<!ENTITY ...>, an internal DTD subset: "billion laughs" and
            external-entity attacks) before ElementTree sees the bytes; a plain <!DOCTYPE ...> without a subset is
            allowed (EPUB 2 NCX files and XHTML carry one). ElementTree never loads external DTDs or entities.
            UTF-16 / UTF-32 documents are decoded before the check, so the declaration cannot hide in another encoding.
  zip       SafeZip opens a zip-based document (EPUB, ODF, OOXML, FB2.ZIP, iWork...) after the checks of the safe
            extractor (engine/formats/common/budget.check_listing: number of members, declared sizes, compression
            ratio) and reads each member with a byte cap (declared sizes can lie). Nothing is written to disk.
  errors    UnsafeDocument (refused for safety), DrmProtected (the file is encrypted by its seller: CarlEgid never
            tries to remove DRM), FormatUnavailable (the program or package the format needs is missing: the text
            says what to install), DamagedDocument (truncated or not of its format; DamagedXml is also an
            ElementTree.ParseError, DamagedZip a zipfile.BadZipFile). All are ValueError, so the callers' existing
            error paths report them.
"""

from __future__ import annotations

import re
import zipfile
import zlib
from pathlib import Path
from xml.etree import ElementTree

MAX_XML_BYTES = 128 * 1024 * 1024          # one XML part of a document (content.xml of a huge spreadsheet fits)
MAX_ZIP_MEMBER_READ = 256 * 1024 * 1024    # bytes read from one member of a zip document
ENTITY_DECLARATION = re.compile(r"<!ENTITY|<!DOCTYPE[^>\[]*\[", re.IGNORECASE)


class UnsafeDocument(ValueError):
    """The document is refused for safety (hostile XML, archive bomb, too large): never retried another way."""


class DrmProtected(ValueError):
    """The e-book is encrypted with DRM: it is reported, never decrypted."""

    def __init__(self, what: str):
        super().__init__(f"{what} is protected by DRM (encrypted by the seller): CarlEgid does not remove DRM. "
                         "Read it in the application it was bought for, or use a DRM-free copy.")


class FormatUnavailable(ValueError):
    """The format is known but nothing on this computer can read it: the message names what to install."""


class DamagedDocument(ValueError):
    """The file is damaged or not of the format its name says (truncated, random bytes): reported, never retried."""


class DamagedXml(ElementTree.ParseError, DamagedDocument):
    """Malformed XML (truncated, not XML at all): still an ElementTree.ParseError, and a ValueError for the callers."""


class MissingMember(KeyError, DamagedDocument):
    """A zip document without a part its format needs: still a KeyError, and a ValueError for the callers."""


class DamagedZip(zipfile.BadZipFile, DamagedDocument):
    """A zip document that is not a zip or is damaged: still a zipfile.BadZipFile, and a ValueError for the callers."""


# Encodings of an XML document recognised from its first bytes (XML 1.0, appendix F), BOM or not: expat detects the
# same ones, so a declaration can never hide from the check in an encoding the parser reads and the check does not
_XML_SIGNATURES = ((b"\xff\xfe\x00\x00", "utf-32-le"), (b"\x00\x00\xfe\xff", "utf-32-be"),
                   (b"\x3c\x00\x00\x00", "utf-32-le"), (b"\x00\x00\x00\x3c", "utf-32-be"),
                   (b"\xff\xfe", "utf-16-le"), (b"\xfe\xff", "utf-16-be"),
                   (b"\x3c\x00", "utf-16-le"), (b"\x00\x3c", "utf-16-be"))


def _xml_text_for_check(data: bytes) -> str:
    head = data[:4]
    for signature, encoding in _XML_SIGNATURES:
        if head.startswith(signature):
            return data.decode(encoding, errors="replace")
    if len(head) == 4 and (head[0] == 0 or head[1] == 0):
        # Other zero bytes at the start (whitespace before the markup, unusual): every 16-bit reading is checked
        return data.decode("utf-16-le", errors="replace") + data.decode("utf-16-be", errors="replace")
    return data.decode("latin-1")                     # ASCII-compatible encodings: the markup is plain ASCII


def check_xml(data: bytes | str) -> bytes:
    """The XML as bytes, after refusing entity declarations and oversized parts (UnsafeDocument)."""
    raw = data.encode("utf-8") if isinstance(data, str) else data
    if len(raw) > MAX_XML_BYTES:
        raise UnsafeDocument(f"XML part too large ({len(raw):,} bytes)")
    if ENTITY_DECLARATION.search(_xml_text_for_check(raw)):
        raise UnsafeDocument("XML with entity declarations refused (possible entity-expansion attack)")
    return raw


def safe_xml(data: bytes | str) -> ElementTree.Element:
    """ElementTree root of untrusted XML (UnsafeDocument for entity declarations, DamagedXml when malformed)."""
    checked = check_xml(data)
    try:
        return ElementTree.fromstring(checked)
    except ElementTree.ParseError as exc:
        damaged = DamagedXml(f"malformed XML: {exc}")
        damaged.code, damaged.position = getattr(exc, "code", None), getattr(exc, "position", None)
        raise damaged from None
    except LookupError as exc:                        # an unknown encoding in the declaration (encoding="UTo-8")
        raise DamagedXml(f"malformed XML: {exc}") from None


class SafeZip:
    """A zip document opened within the archive limits; members read in memory with a byte cap."""

    def __init__(self, path: Path, max_member_read: int = MAX_ZIP_MEMBER_READ):
        from engine.formats.common.budget import ArchiveUnsafe, check_listing, zip_members

        self.path = Path(path)
        self.max_member_read = max_member_read
        try:
            self._zip = zipfile.ZipFile(self.path)
        except (zipfile.BadZipFile, EOFError, NotImplementedError) as exc:
            raise DamagedZip(f"{self.path.name} is not a readable zip document: {exc}") from None
        try:
            members = zip_members(self._zip.infolist(), kind=lambda info: "dir" if info.is_dir() else "file")
            check_listing(members, self.path.stat().st_size)
        except ArchiveUnsafe as exc:
            self._zip.close()
            raise UnsafeDocument(f"archive refused: {exc}") from exc
        except BaseException:
            self._zip.close()
            raise
        self._names = {info.filename for info in self._zip.infolist()}
        self._lower = {name.lower(): name for name in self._names}

    def __enter__(self) -> "SafeZip":
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    def close(self) -> None:
        self._zip.close()

    def namelist(self) -> list[str]:
        return [info.filename for info in self._zip.infolist()]

    @property
    def archive(self) -> zipfile.ZipFile:
        """The open zipfile, for readers that apply their own per-member caps (the listing was checked)."""
        return self._zip

    def infolist(self) -> list[zipfile.ZipInfo]:
        return self._zip.infolist()

    def find(self, name: str) -> str | None:
        """The member called name (exact, then ignoring case: some writers change the case of paths)."""
        return name if name in self._names else self._lower.get(name.lower())

    def __contains__(self, name: str) -> bool:
        return self.find(name) is not None

    def read(self, name: str, max_bytes: int | None = None) -> bytes:
        """Bytes of a member (KeyError when missing; UnsafeDocument beyond the cap; encrypted members refused)."""
        found = self.find(name)
        if found is None:
            raise MissingMember(name)
        cap = max_bytes or self.max_member_read
        info = self._zip.getinfo(found)
        if info.flag_bits & 0x1:
            raise ValueError(f"{found} is encrypted (password-protected document)")
        if info.file_size > cap:
            raise UnsafeDocument(f"member too large: {found} ({info.file_size:,} bytes)")
        chunks, total = [], 0
        try:
            with self._zip.open(info) as handle:
                while chunk := handle.read(1024 * 1024):
                    total += len(chunk)
                    if total > cap:
                        raise UnsafeDocument(f"member too large: {found} (more than declared)")
                    chunks.append(chunk)
        except (zipfile.BadZipFile, EOFError, zlib.error, NotImplementedError) as exc:
            raise DamagedZip(f"{found} is damaged: {exc}") from None
        return b"".join(chunks)

    def xml(self, name: str) -> ElementTree.Element:
        return safe_xml(self.read(name, MAX_XML_BYTES))


def check_zip_document(path: Path) -> None:
    """The archive checks alone, before a package (python-docx, python-pptx, openpyxl) opens the zip by itself."""
    SafeZip(path).close()
