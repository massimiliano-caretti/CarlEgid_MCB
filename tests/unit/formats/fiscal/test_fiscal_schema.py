"""
engine/formats/fiscal/schema.py without any download (F101): a small hand-written XSD shaped like the official FatturaPA
one (target namespace, unqualified children, the `versione` enumeration, a `ds:Signature` reference and the import of
the XML-Signature schema from w3.org) and a stub xmldsig-core-schema.xsd next to it. The check against the official
FatturaPA / ISO 20022 XSDs still needs their download (the owner's OK).
"""

from __future__ import annotations

import http.server
import sys
import threading
from pathlib import Path

import pytest

from engine.formats.common.safety import UnsafeDocument
from engine.formats.fiscal import schema
from engine.formats.fiscal.fatturapa_write import create_invoice
from tests.unit.formats.fiscal.test_fiscal_fatturapa import _sign, spec

NAMESPACE = "http://ivaservizi.agenziaentrate.gov.it/docs/xsd/fatture/v1.2"
DSIG_NAMESPACE = "http://www.w3.org/2000/09/xmldsig#"
DSIG_STUB = f"""<?xml version="1.0" encoding="UTF-8"?>
<schema xmlns="http://www.w3.org/2001/XMLSchema" xmlns:ds="{DSIG_NAMESPACE}" targetNamespace="{DSIG_NAMESPACE}"
        elementFormDefault="qualified">
  <element name="Signature">
    <complexType><sequence><element name="SignatureValue" type="base64Binary"/></sequence></complexType>
  </element>
</schema>
"""


def _xsd(dsig_location: str = schema.DSIG_URL) -> str:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns:ds="{DSIG_NAMESPACE}" xmlns="{NAMESPACE}"
           targetNamespace="{NAMESPACE}" version="1.2.2">
  <xs:import namespace="{DSIG_NAMESPACE}" schemaLocation="{dsig_location}"/>
  <xs:element name="FatturaElettronica" type="FatturaElettronicaType"/>
  <xs:complexType name="FatturaElettronicaType">
    <xs:sequence>
      <xs:element name="FatturaElettronicaHeader" type="xs:anyType"/>
      <xs:element name="FatturaElettronicaBody" type="xs:anyType" maxOccurs="unbounded"/>
      <xs:element ref="ds:Signature" minOccurs="0"/>
    </xs:sequence>
    <xs:attribute name="versione" type="FormatoTrasmissioneType" use="required"/>
    <xs:attribute name="SistemaEmittente" type="xs:string"/>
  </xs:complexType>
  <xs:simpleType name="FormatoTrasmissioneType">
    <xs:restriction base="xs:string">
      <xs:enumeration value="FPA12"/>
      <xs:enumeration value="FPR12"/>
    </xs:restriction>
  </xs:simpleType>
</xs:schema>
"""


def _schema_dir(folder: Path, dsig: bool = True, dsig_location: str = schema.DSIG_URL) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    xsd = folder / schema.DEFAULT_NAME
    xsd.write_text(_xsd(dsig_location), encoding="utf-8")
    if dsig:
        (folder / schema.DSIG_NAME).write_text(DSIG_STUB, encoding="utf-8")
    return xsd


def _invoice() -> bytes:
    data, _invoice_record = create_invoice(spec())
    return data


def test_a_valid_invoice_has_no_errors_with_or_without_a_bom(tmp_path):
    xsd = _schema_dir(tmp_path)
    data = _invoice()
    assert b"xsi:schemaLocation" in data                       # the location it names is never fetched either
    assert schema.validate(data, xsd) == []
    assert schema.validate(b"\xef\xbb\xbf" + data, xsd) == []
    signed = data.replace(b"</p:FatturaElettronica>", f'<ds:Signature xmlns:ds="{DSIG_NAMESPACE}"><ds:SignatureValue>'
                          f"AAAA</ds:SignatureValue></ds:Signature></p:FatturaElettronica>".encode())
    assert schema.validate(signed, xsd) == []                  # the element of the imported schema resolves


def test_schema_errors_name_their_line(tmp_path):
    xsd = _schema_dir(tmp_path)
    data = _invoice()
    wrong = data.replace(b"<FatturaElettronicaBody>", b"<Wrong/><FatturaElettronicaBody>", 1)
    line = wrong[:wrong.index(b"<Wrong/>")].count(b"\n") + 1
    errors = schema.validate(wrong, xsd)
    assert len(errors) == 1 and errors[0].startswith(f"line {line}: Element 'Wrong'")
    version = schema.validate(data.replace(b'versione="FPR12"', b'versione="FPX99"'), xsd)
    assert len(version) == 1 and version[0].startswith("line 2: ") and "'FPX99'" in version[0]
    assert schema.validate(data[:200], xsd)[0].startswith("malformed XML: ")


def test_errors_are_capped_at_max_errors(tmp_path):
    xsd = tmp_path / "amounts.xsd"
    xsd.write_text('<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema"><xs:element name="R"><xs:complexType>'
                   '<xs:sequence><xs:element name="Importo" type="xs:decimal" maxOccurs="unbounded"/></xs:sequence>'
                   '</xs:complexType></xs:element></xs:schema>', encoding="utf-8")
    data = ("<R>\n" + "<Importo>x</Importo>\n" * (schema.MAX_ERRORS + 10) + "</R>").encode()
    errors = schema.validate(data, xsd)
    assert len(errors) == schema.MAX_ERRORS
    assert errors[0].startswith("line 2: ") and errors[-1].startswith(f"line {schema.MAX_ERRORS + 1}: ")


def test_a_missing_xmldsig_import_says_what_to_download(tmp_path):
    xsd = _schema_dir(tmp_path, dsig=False)
    with pytest.raises(schema.SchemaUnavailable) as raised:
        schema.validate(_invoice(), xsd)
    message = str(raised.value)
    assert xsd.name in message and schema.DSIG_NAME in message and schema.DSIG_URL in message
    assert str(tmp_path) in message


class _Recorder(http.server.BaseHTTPRequestHandler):
    hits: list[str] = []

    def do_GET(self):                                          # noqa: N802 (the standard library's name)
        _Recorder.hits.append(self.path)
        body = DSIG_STUB.encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/xml")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def test_an_import_over_http_is_never_fetched(tmp_path):
    """libxml2 loads imports in C, below the suite's Python network guard: a real loopback server that WOULD answer
    with a valid schema counts the requests, and gets none. (libxml2 2.14, the engine's, has no HTTP client at all,
    so today no_network is a second lock; this test keeps the guarantee if a build with one comes back.)"""
    _Recorder.hits = []
    server = http.server.HTTPServer(("127.0.0.1", 0), _Recorder)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        location = f"http://127.0.0.1:{server.server_port}/elsewhere/xmldsig-stub.xsd"
        xsd = _schema_dir(tmp_path, dsig=False, dsig_location=location)
        with pytest.raises(schema.SchemaUnavailable):
            schema.validate(_invoice(), xsd)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)
    assert _Recorder.hits == []


def test_the_http_import_resolves_to_the_local_copy(tmp_path):
    xsd = _schema_dir(tmp_path / "with-stub", dsig_location="http://127.0.0.1:9/any/path/xmldsig-core-schema.xsd")
    assert schema.validate(_invoice(), xsd) == []              # by its file name, next to the XSD


def test_find_xsd_explicit_default_and_newest(tmp_path, monkeypatch):
    folder = tmp_path / "fiscal"
    monkeypatch.setattr(schema, "DEFAULT_DIR", folder)
    assert schema.find_xsd() is None                           # no folder at all
    folder.mkdir()
    assert schema.find_xsd() is None                           # an empty folder
    explicit = tmp_path / "mine.xsd"
    assert schema.find_xsd(explicit) is None                   # a named file that does not exist: not the default
    explicit.write_text("<x/>", encoding="utf-8")
    assert schema.find_xsd(explicit) == explicit and schema.find_xsd(str(explicit)) == explicit
    older, newer = folder / "Schema_del_file_xml_FatturaPA_v1.2.1.xsd", folder / "Schema_del_file_xml_FatturaPA_v1.2.3.xsd"
    (folder / "other.xsd").write_text("<x/>", encoding="utf-8")
    older.write_text("<x/>", encoding="utf-8")
    newer.write_text("<x/>", encoding="utf-8")
    assert schema.find_xsd() == newer
    (folder / schema.DEFAULT_NAME).write_text("<x/>", encoding="utf-8")
    assert schema.find_xsd() == folder / schema.DEFAULT_NAME
    assert schema.find_xsd(explicit) == explicit               # an explicit path always wins


def test_an_entity_declaration_is_refused(tmp_path):
    xsd = _schema_dir(tmp_path)
    data = _invoice().replace(b"<p:FatturaElettronica ",
                              b'<!DOCTYPE p:FatturaElettronica [<!ENTITY x "expanded">]>\n<p:FatturaElettronica ', 1)
    with pytest.raises(UnsafeDocument):
        schema.validate(data, xsd)


def test_invoice_bytes_opens_a_signed_p7m(tmp_path):
    data = _invoice()
    plain = tmp_path / "IT01234567897_00001.xml"
    plain.write_bytes(data)
    signed = tmp_path / "IT01234567897_00001.xml.p7m"
    signed.write_bytes(_sign(data))
    unnamed = tmp_path / "invoice.bin"                         # a CMS envelope under another name
    unnamed.write_bytes(_sign(data))
    assert schema.invoice_bytes(plain) == data
    assert schema.invoice_bytes(signed) == data == schema.invoice_bytes(unnamed)
    assert schema.validate(schema.invoice_bytes(signed), _schema_dir(tmp_path / "xsd")) == []


def test_no_lxml_is_reported_as_schema_unavailable(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "lxml", None)
    with pytest.raises(schema.SchemaUnavailable, match="lxml"):
        schema._schema(_schema_dir(tmp_path))
