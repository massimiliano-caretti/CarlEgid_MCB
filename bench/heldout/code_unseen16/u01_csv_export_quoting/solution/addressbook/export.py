"""CSV export of the address book (opened in Excel / LibreOffice by the office)."""

from __future__ import annotations

import csv
import io

from addressbook.models import Contact

DEFAULT_COLUMNS = ("name", "email", "phone", "city", "notes")


def _cell(contact: Contact, column: str) -> str:
    value = getattr(contact, column)
    if value is None:
        return ""
    if isinstance(value, list):
        return ";".join(value)
    return str(value)


def to_csv(contacts: list[Contact], columns: tuple[str, ...] = DEFAULT_COLUMNS) -> str:
    """The contacts as CSV text: a header line, then one line per contact (RFC 4180 quoting, "\n" line ends)."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n", quoting=csv.QUOTE_MINIMAL)
    writer.writerow(columns)
    for contact in contacts:
        writer.writerow([_cell(contact, column) for column in columns])
    return buffer.getvalue()
