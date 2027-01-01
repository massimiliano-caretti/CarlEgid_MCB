"""Reviewing a package before it is installed, and installing it."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

from engine.coding.verification.security.secret_scan import scan_secrets
from engine.core.i18n import msg

from engine.integrations.packages.common import MAX_REVIEWS, PREVIEW_CHARS, PackageError, REVIEW_TTL_S, _empty_requires
from engine.integrations.packages.handlers import HANDLERS
from engine.integrations.packages.build import _sorted_requires
from engine.core.service_views import UserExtensions


def review(services: UserExtensions, user_id: str | None, package: dict[str, Any]) -> dict[str, Any]:
    """What the owner sees before installing: every item, its content, target, conflicts and the needs."""
    detected = _empty_requires()
    rows = []
    for item in package["items"]:
        handler = HANDLERS[item["kind"]]
        problems = []
        try:
            handler.validate(item["content"])
            for key, values in handler.requires(item["content"]).items():
                detected.setdefault(key, set()).update(values)
        except PackageError as exc:
            problems.append(exc.args[0])
        installable = handler.available(services) and not problems
        if not handler.available(services):
            problems.append(msg("This kind of item cannot be installed here: {kind}", kind=item["kind"]))
        conflict = installable and handler.exists(services, user_id, item["name"])
        if scan_secrets(item["content"], "", allow_fixtures=False):
            problems.append(msg("It contains what looks like a secret"))
        rows.append({"kind": item["kind"], "name": item["name"], "description": item["description"],
                     "content": item["content"][:PREVIEW_CHARS], "truncated": len(item["content"]) > PREVIEW_CHARS,
                     "target": handler.target(services, user_id, item["name"]) if handler.available(services) else "",
                     "installable": installable and not conflict, "conflict": conflict, "problems": problems})
    detected_lists = _sorted_requires(detected)
    undeclared = {key: [v for v in values if v not in set(package["declared"].get(key, []))]
                  for key, values in detected_lists.items()}
    return {"name": package["name"], "description": package["description"], "items": rows,
            "requires": {"declared": package["declared"], "detected": detected_lists,
                         "undeclared": {k: v for k, v in undeclared.items() if v}}}


@dataclass
class _PendingReview:
    account: str
    package: dict[str, Any]
    created: float


class PackageReviews:
    """Packages inspected and waiting for the owner's choice (in memory, bound to the account, single use)."""

    def __init__(self):
        self._pending: dict[str, _PendingReview] = {}

    def add(self, account: str, package: dict[str, Any]) -> str:
        import secrets
        now = time.monotonic()
        for key in [k for k, v in self._pending.items() if now - v.created > REVIEW_TTL_S]:
            del self._pending[key]
        while len(self._pending) >= MAX_REVIEWS:
            del self._pending[min(self._pending, key=lambda k: self._pending[k].created)]
        review_id = secrets.token_urlsafe(16)
        self._pending[review_id] = _PendingReview(account, package, now)
        return review_id

    def take(self, review_id: str, account: str) -> dict[str, Any] | None:
        pending = self._pending.get(review_id or "")
        if pending is None or pending.account != account or time.monotonic() - pending.created > REVIEW_TTL_S:
            return None
        del self._pending[review_id]
        return pending.package


async def install(services: UserExtensions, user_id: str | None, package: dict[str, Any], selection: list[dict[str, str]]) -> dict[str, list]:
    """Installs the selected items of a reviewed package; conflicts and invalid items are skipped with the reason."""
    wanted = {(str(s.get("kind")), str(s.get("name"))) for s in selection}
    installed, skipped = [], []
    for item in package["items"]:
        if (item["kind"], item["name"]) not in wanted:
            continue
        handler = HANDLERS[item["kind"]]
        label = f"{item['kind']}/{item['name']}"
        try:
            if not handler.available(services):
                raise PackageError(msg("This kind of item cannot be installed here: {kind}", kind=item["kind"]))
            handler.validate(item["content"])
            if handler.exists(services, user_id, item["name"]):
                raise PackageError(msg("Already exists: {item}", item=label))
            target = await handler.install(services, user_id, item["name"], item["content"], item["description"],
                                           package["name"])
            installed.append({"kind": item["kind"], "name": item["name"], "target": target})
        except (PackageError, ValueError) as exc:
            skipped.append({"kind": item["kind"], "name": item["name"], "reason": exc.args[0] if exc.args else str(exc)})
    return {"installed": installed, "skipped": skipped}
