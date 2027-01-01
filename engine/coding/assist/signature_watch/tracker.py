"""CallSiteTracker: the outstanding call sites of a turn, re-checked as their files are edited."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from engine.coding.assist.signature_watch.signatures import (
    SignatureChange,
    changed_signatures,
    incompatibilities,
    language_of,
    logger,
    signatures_of,
)
from engine.coding.assist.signature_watch.calls import _relative, call_sites, scan_file
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.coding.assist.signature_watch.signatures import CallSite, Signature


NOTE_CHARS = 700                 # budget of one note for the model
PENDING_CHARS = 900


# --------------------------------------------------------------------------- #
# Per-turn tracker
# --------------------------------------------------------------------------- #

@dataclass
class _Watch:
    path: Path                    # file defining the symbol
    original: Signature           # signature at the first edit of the turn
    change: SignatureChange
    sites: list[CallSite] = field(default_factory=list)
    scanned: tuple | None = None  # (new signature,) the project was last scanned against; None = never


def _sites_text(sites: list[CallSite], budget: int) -> str:
    shown, used = [], 0
    for site in sites:
        label = site.label()
        if shown and used + len(label) > budget:
            shown.append(f"... (+{len(sites) - len(shown)} more)")
            break
        shown.append(label)
        used += len(label) + 3
    return "; ".join(shown)


class CallSiteTracker:
    """
    Outstanding call sites of the signatures changed in one turn.

        tracker = CallSiteTracker(project_root)
        note = tracker.on_edit(path, before, after)    # after every successful edit: append the note when not ""
        tracker.pending_note()                          # at the end of the turn: "" when everything was fixed
        tracker.possible_note()                         # unresolved same-name sites: information only
    """

    def __init__(self, root: Path | str | None, limit: int = 15, budget_chars: int = NOTE_CHARS):
        self.root = Path(root).resolve() if root else None
        self.limit = limit
        self.budget_chars = budget_chars
        self._watches: dict[tuple[Path, str], _Watch] = {}

    def outstanding(self) -> list[tuple[SignatureChange, list[CallSite]]]:
        return [(w.change, list(w.sites)) for w in self._watches.values() if w.sites]

    def on_edit(self, path: Path | str, before: str | None, after: str | None) -> str:
        """Note to append to the edit result ("" when nothing to say). Never raises."""
        try:
            return self._on_edit(Path(path).resolve(), before, after)
        except Exception as exc:
            logger.warning("Signature watch failed on %s: %s", path, exc, exc_info=True)
            return ""

    def _on_edit(self, path: Path, before: str | None, after: str | None) -> str:
        if self.root is None or not language_of(path):
            return ""
        lines: list[str] = []
        rescanned: set[tuple[Path, str]] = set()
        # 1. New incompatible changes in this edit start a watch (the original signature is kept for the turn)
        for change in changed_signatures(path, before, after):
            self._watches.setdefault((path, change.name), _Watch(path, change.old, change))
        # 2. Watches of this file: compare the CURRENT signature with the original one
        current = signatures_of(path, after)
        # an unparsable edit (mid-refactor) says nothing: keep the watches as they were, not "every one removed"
        # (review 2026-10-29); a deleted file (after None) gives {} and does remove them
        for key in [k for k in self._watches if k[0] == path] if current is not None else []:
            watch = self._watches[key]
            now = current.get(key[1])
            reasons = ["removed"] if now is None else incompatibilities(watch.original, now)
            if not reasons:
                if watch.sites:
                    lines.append(f"{watch.original.display}: signature compatible again, its callers are fine.")
                del self._watches[key]
                continue
            watch.change = SignatureChange(path, key[1], "removed" if now is None else "params_changed",
                                           watch.original, now, reasons)
            if watch.scanned == (now,):
                continue                              # same signature as the last scan: step 3 re-checks this file
            watch.scanned = (now,)
            watch.sites = call_sites(self.root, watch.change, limit=self.limit)
            rescanned.add(key)
            certain = [site for site in watch.sites if site.certain]
            possible = [site for site in watch.sites if not site.certain]
            if certain:
                count = f"{len(certain)}{'+' if len(watch.sites) >= self.limit else ''}"
                use = "still call it" if now is None else "still use the old form"
                lines.append(f"You {watch.change.describe()}: {count} call site(s) {use}: "
                             f"{_sites_text(certain, self.budget_chars // 2)}. Update them (read each file first) "
                             "or keep the old signature compatible.")
            if possible:
                head = "" if certain else f"You {watch.change.describe()}. "
                lines.append(f"{head}Possible call sites of {watch.change.name} (same name, not resolved with "
                             f"certainty: check before changing them): {_sites_text(possible, self.budget_chars // 3)}.")
        # 3. Outstanding sites in this file (a caller was edited): re-check them
        rel = _relative(path, self.root)
        for key, watch in self._watches.items():
            if key in rescanned or not any(site.path.resolve() == path for site in watch.sites):
                continue
            old_count = len(watch.sites)
            remaining = scan_file(path, after, watch.change, rel, self.root) if after else []
            watch.sites = [s for s in watch.sites if s.path.resolve() != path] + remaining
            fixed = old_count - len(watch.sites)
            if fixed > 0:
                left = (f"{len(watch.sites)} still to check: {_sites_text(watch.sites, self.budget_chars // 3)}"
                        if watch.sites else "none left")
                lines.append(f"Call sites of {watch.change.name}: {fixed} fixed, {left}.")
        note = "\n".join(lines)
        return note if len(note) <= self.budget_chars else note[:self.budget_chars - 3].rstrip() + "..."

    def _pending(self, certain: bool) -> list[tuple[_Watch, list[CallSite]]]:
        found = []
        for watch in self._watches.values():
            sites = [site for site in watch.sites if site.certain == certain]
            if sites:
                found.append((watch, sites))
        return found

    def pending_note(self) -> str:
        """
        End of the turn: the CERTAIN call sites still using an old signature ("" when none): resolved to the changed
        symbol and certainly incompatible. The only ones that may send the model back.
        """
        pending = self._pending(True)
        if not pending:
            return ""
        parts = []
        share = max(120, PENDING_CHARS // len(pending))
        for watch, sites in pending:
            new = watch.change.new.display if watch.change.new else "removed"
            parts.append(f"{watch.original.display} -> {new}: {_sites_text(sites, share)}")
        return ("Call sites still using an old signature (fix them, or say why they are fine): "
                + " | ".join(parts))[:PENDING_CHARS]

    def possible_note(self) -> str:
        """End of the turn: the call sites NOT resolved with certainty (information only; "" when none)."""
        pending = self._pending(False)
        if not pending:
            return ""
        share = max(120, PENDING_CHARS // len(pending))
        parts = [f"{watch.change.name}: {_sites_text(sites, share)}" for watch, sites in pending]
        return ("Possible call sites of changed signatures (same name; not resolved with certainty, check if "
                "relevant): " + " | ".join(parts))[:PENDING_CHARS]
