from __future__ import annotations


def label(order_id: str, name: str, address: list[str], country: str, express: bool = False) -> str:
    lines = [f"ORDER {order_id}{'  ** EXPRESS **' if express else ''}", name.upper(), *address, country.upper()]
    width = max(len(line) for line in lines)
    border = "+" + "-" * (width + 2) + "+"
    return "\n".join([border, *(f"| {line:<{width}} |" for line in lines), border])
