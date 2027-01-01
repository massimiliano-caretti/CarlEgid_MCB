"""
Validation of a FatturaPA invoice against the official XSD of the technical specifications, OFFLINE.

The schema is not shipped with CarlEgid (the user downloads it once from fatturapa.gov.it, after CarlEgid asks):
find_xsd() looks for it at the given path or in DEFAULT_DIR. The official XSD imports the XML-Signature schema from
w3.org: the resolver maps that import to a xmldsig-core-schema.xsd next to the XSD, and the parser never goes on the
network (no_network), so a missing import is reported with what to download instead of a silent fetch.

The invoice is untrusted: entity declarations are refused (engine/knowledge/format_safety.check_xml) and it is
parsed without entities or network; a signed .p7m is opened first (engine/formats/fiscal/cms). validate() returns the
schema errors with their line ([] = valid). The other checks (totals, codes, VAT numbers) stay in fatturapa.py.
"""

from __future__ import annotations

from pathlib import Path

DEFAULT_DIR = Path("~/.local/share/carlegid/fiscal").expanduser()
DEFAULT_NAME = "Schema_del_file_xml_FatturaPA_v1.2.2.xsd"
XSD_URL = "https://www.fatturapa.gov.it/export/documenti/fatturapa/v1.2.2/Schema_del_file_xml_FatturaPA_v1.2.2.xsd"
DSIG_NAME = "xmldsig-core-schema.xsd"
DSIG_URL = "https://www.w3.org/TR/2002/REC-xmldsig-core-20020212/xmldsig-core-schema.xsd"
MAX_ERRORS = 50


class SchemaUnavailable(ValueError):
    """The XSD (or what it imports) is not on this computer, or lxml is missing: the message says what to get."""


def find_xsd(explicit: str | Path | None = None) -> Path | None:
    """The given XSD, else DEFAULT_DIR/DEFAULT_NAME, else the newest Schema_del_file_xml_FatturaPA*.xsd there."""
    if explicit:
        path = Path(str(explicit)).expanduser()
        return path if path.is_file() else None
    default = DEFAULT_DIR / DEFAULT_NAME
    if default.is_file():
        return default
    found = sorted(DEFAULT_DIR.glob("Schema_del_file_xml_FatturaPA*.xsd")) if DEFAULT_DIR.is_dir() else []
    return found[-1] if found else None


def _schema(xsd: Path):
    try:
        from lxml import etree
    except ImportError as exc:
        raise SchemaUnavailable("lxml is not installed in CarlEgid's engine environment") from exc

    class _Local(etree.Resolver):
        """Imports of the XSD resolved to files next to it; anything else stays unresolved (no network)."""
        def resolve(self, url, public_id, context):
            name = str(url or "").rsplit("/", 1)[-1]
            local = xsd.parent / name
            if name.endswith(".xsd") and local.is_file():
                return self.resolve_filename(str(local), context)
            return None

    parser = etree.XMLParser(no_network=True, load_dtd=False, resolve_entities=True)   # the official XSD: trusted
    parser.resolvers.add(_Local())
    try:
        document = etree.parse(str(xsd), parser)
        return etree.XMLSchema(document)
    except (etree.XMLSchemaParseError, etree.XMLSyntaxError) as exc:
        hint = ""
        if not (xsd.parent / DSIG_NAME).is_file():
            hint = f" (its import of the XML-Signature schema needs {DSIG_NAME} in {xsd.parent}: {DSIG_URL})"
        raise SchemaUnavailable(f"the schema {xsd.name} could not be loaded: {exc}{hint}") from exc


def invoice_bytes(path: Path) -> bytes:
    """The XML of an invoice file (.xml, or the content of a signed .p7m)."""
    from engine.formats.fiscal.cms import extract_signed_content, looks_like_cms

    data = Path(path).read_bytes()
    if Path(path).suffix.lower() == ".p7m" or looks_like_cms(data):
        data = extract_signed_content(data).content
    return data


def validate(data: bytes, xsd: Path) -> list[str]:
    """Schema errors of the invoice XML ("line N: message"); [] = valid against the XSD."""
    from lxml import etree

    from engine.formats.common.safety import check_xml

    schema = _schema(Path(xsd))
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    parser = etree.XMLParser(no_network=True, load_dtd=False, resolve_entities=False, huge_tree=False)
    try:
        document = etree.fromstring(check_xml(data), parser)
    except etree.XMLSyntaxError as exc:
        return [f"malformed XML: {exc}"]
    if schema.validate(document):
        return []
    return [f"line {error.line}: {error.message}" for error in list(schema.error_log)[:MAX_ERRORS]]
