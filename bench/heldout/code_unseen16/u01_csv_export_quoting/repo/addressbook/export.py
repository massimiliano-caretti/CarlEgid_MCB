"""CSV export of the address book (opened in Excel / LibreOffice by the office)."""

from __future__ import annotations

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
    """The contacts as CSV text: a header line, then one line per contact."""
    lines = [",".join(columns)]
    for contact in contacts:
        lines.append(",".join(_cell(contact, column) for column in columns))
    return "\n".join(lines) + "\n"
