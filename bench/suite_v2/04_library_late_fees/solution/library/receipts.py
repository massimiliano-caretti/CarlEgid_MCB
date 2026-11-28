from __future__ import annotations

from library.catalog import Catalog
from library.loans import Loan


def format_receipt(loan: Loan, catalog: Catalog) -> str:
    book = catalog.get(loan.book_id)
    lines = [f"Book: {book.title} ({book.author})",
             f"Member: {loan.member.name}",
             f"Borrowed: {loan.borrowed_on.isoformat()}",
             f"Due: {loan.due_on.isoformat()}"]
    if loan.returned_on:
        lines.append(f"Returned: {loan.returned_on.isoformat()}")
    if loan.fee > 0:
        lines.append(f"Late fee: €{loan.fee:.2f}")
    return "\n".join(lines)
