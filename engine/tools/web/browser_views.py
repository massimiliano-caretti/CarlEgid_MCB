"""
What the browser tool shows: the snapshot of a page as text for the model (one line per interactive element with its ref,
the visible text) and the preview of the explicit confirmation dialog (the page, the button or key, every field of the
form with its value; secrets hidden). Used for the agent's own browser and for the user's browser (target user_browser).
"""

from __future__ import annotations

from typing import Any

from engine.core.i18n import localization_fields, mark, msg
from engine.integrations.browser.backend import Element, PageSnapshot
from engine.integrations.browser.safety import CommitCheck, classify_action, host_of, sensitive_field, sensitive_text

EDITABLE_KINDS = {"textbox", "password", "date", "color", "range"}

# --------------------------------------------------------------------------- #
# The confirmation dialog: titles, warning and preview
# --------------------------------------------------------------------------- #

# Titles of the confirmation dialog (interface translation through the catalogs)
CONFIRM_TITLES = {
    "purchase": mark("Buy or pay on {site}"),
    "booking": mark("Book or reserve on {site}"),
    "delete": mark("Delete or remove on {site}"),
    "login": mark("Log in, sign up or log out on {site}"),
    "account": mark("Change or confirm account data on {site}"),
    "send": mark("Send or publish on {site}"),
    "submit": mark("Submit a form on {site}"),
}
CONFIRM_WARNING = mark("This web action can send data, spend money or change an account. Check the page, the button and "
                       "the values below: CarlEgid never confirms it on its own.")


def confirmation_preview(check: CommitCheck, live: PageSnapshot, element: Element | None, action: str,
                         arguments: dict) -> dict[str, Any]:
    """Preview of the dialog: the page, the button / key, and every field of the form with its value."""
    host = host_of(live.url) or live.url
    template = CONFIRM_TITLES.get(check.kind) or CONFIRM_TITLES["submit"]
    title = msg(template, site=host)
    if action == "press":
        target = f"{arguments.get('text')}" + (f" on \"{element.display_name}\"" if element is not None else "")
    else:
        target = f"\"{element.display_name}\"" if element is not None else str(arguments.get("ref") or "")
    lines = [f"Page: {live.title or '(no title)'}", f"URL: {live.url[:300]}", f"Action: {action} {target}"]
    if element is not None and element.form_action:
        lines.append(f"Form sends to: {element.form_action[:300]}")
    fields = live.form_elements(element.form) if element is not None and element.form else []
    values = []
    for field in fields:
        if field.kind in ("button", "link"):
            continue
        label = field.display_name or field.ref
        if field.checked is not None:
            value = "[x]" if field.checked else "[ ]"
        elif sensitive_field(field) or sensitive_text(field.value):
            value = "******** (hidden)" if field.value else "(empty)"
        else:
            value = field.value or "(empty)"
        values.append(f"  {label}: {value}")
    if values:
        lines.append("Form fields:")
        lines += values
    warning = msg(CONFIRM_WARNING)
    item = {"kind": "browser", "command": f"{action} {target} @ {live.url[:200]}", "title": title,
            **localization_fields(title), "severity": "full", "lines": lines[:60], "count": len(lines),
            "size": None}
    return {"kind": "browser", "severity": "full", "items": [item], "warning": warning,
            **localization_fields(warning, "warning_")}


# --------------------------------------------------------------------------- #
# The snapshot as text for the model
# --------------------------------------------------------------------------- #

def _quote(text: str, limit: int = 60) -> str:
    text = " ".join(str(text or "").split())
    return f'"{text[:limit]}{"…" if len(text) > limit else ""}"'


def describe_element(element: Element, page: PageSnapshot | None = None) -> str:
    """One line of the snapshot: [e5] button "Sign in" (form f1) ..."""
    parts = [f"[{element.ref}] {element.kind}"]
    if element.display_name:
        parts.append(_quote(element.display_name))
    details = []
    if element.form:
        details.append(f"form {element.form}")
    if element.disabled:
        details.append("disabled")
    if element.checked is not None:
        details.append("checked" if element.checked else "unchecked")
    if details:
        parts.append(f"({', '.join(details)})")
    sensitive = sensitive_field(element)
    if element.value and element.kind not in ("button", "link"):
        parts.append("value=" + ('"********"' if sensitive else _quote(element.value, 40)))
    if element.tag == "select" and element.options:
        shown = " | ".join(element.options[:12]) + (" | …" if len(element.options) > 12 else "")
        parts.append(f"options: {shown}")
    if element.kind == "link" and element.href:
        parts.append(f"-> {element.href[:100]}")
    if sensitive:
        parts.append(f"[{sensitive}: only a value the user gives]")
    if page is not None and element.kind not in EDITABLE_KINDS | {"select", "checkbox", "radio"}:
        check = classify_action("click", page, element.ref)
        if check is not None:
            parts.append(f"[{check.kind}: asks the user's confirmation]")
    return " ".join(parts)


def format_snapshot(page: PageSnapshot, header: str = "") -> str:
    lines = [header] if header else []
    lines += [f"Page: {page.title or '(no title)'}", f"URL: {page.url}"]
    if page.elements:
        count = len(page.elements)
        more = f" of {page.total_elements}; scroll or use more specific steps for the rest" if page.total_elements > count else ""
        lines.append(f"Interactive elements ({count}{more}; refs stay valid on this page):")
        lines += [describe_element(element, page) for element in page.elements]
    else:
        lines.append("No interactive elements visible.")
    if page.text.strip():
        size = f"first {len(page.text)} of {page.text_length} characters" if page.text_length > len(page.text) else "all"
        lines += [f"Visible text ({size}):", page.text.strip()]
    return "\n".join(lines)
