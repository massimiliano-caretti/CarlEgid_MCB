"""Items that can be lent and the members who borrow them."""
from __future__ import annotations

KINDS = ("book", "dvd", "tool")


class Item:
    """One physical copy, identified by its barcode."""

    def __init__(
        self,
        code: str,
        title: str,
        kind: str = "book",
        reference_only: bool = False,
    ) -> None:
        if kind not in KINDS:
            raise ValueError(f"unknown item kind: {kind}")
        if not code:
            raise ValueError("an item needs a barcode")
        self.code = code
        self.title = title
        self.kind = kind
        self.reference_only = reference_only

    def __repr__(self) -> str:
        return f"Item({self.code!r}, {self.title!r}, kind={self.kind!r})"


class Member:
    """A library card holder."""

    def __init__(
        self,
        member_id: str,
        name: str,
        max_loans: int = 3,
        blocked: bool = False,
    ) -> None:
        if max_loans < 1:
            raise ValueError("a member must be allowed at least one loan")
        self.member_id = member_id
        self.name = name
        self.max_loans = max_loans
        self.blocked = blocked

    def __repr__(self) -> str:
        return f"Member({self.member_id!r}, {self.name!r})"
