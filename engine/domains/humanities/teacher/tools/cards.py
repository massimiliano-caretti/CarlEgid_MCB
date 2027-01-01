"""The TeachCardsTool tool."""

from __future__ import annotations

import csv
import io
import re
from datetime import date
from pathlib import Path

from engine.domains.framework import dependencies
from engine.coding.workspace.paths import resolve_code_path
from engine.domains.humanities.teacher import anki, pages, quizzes, srs
from engine.domains.humanities.teacher.store import slug
from engine.domains.humanities.teacher import tool_schemas as schemas
from engine.tools.framework.base import ToolResult
from engine.domains.framework.domain_tool import finish, to_json
from engine.tools.files.files import is_sensitive_path
from engine.tools.media.subtitles import unique_output

from engine.domains.humanities.teacher.tools.common import (
    _TeachTool,
    _agent,
    _language,
    _read_text,
    _store,
    _write_output,
    teacher_settings,
)
from engine.core.service_views import SettingsView


# --------------------------------------------------------------------------- #
# Flashcards
# --------------------------------------------------------------------------- #

class TeachCardsTool(_TeachTool):
    name = "teach_cards"
    description = schemas.CARDS_DESCRIPTION
    operations = schemas.CARDS_OPERATIONS
    input_schema = schemas.CARDS_SCHEMA
    annotations = schemas.LOCAL_UPDATES

    def _deck(self, store, name, create=False) -> tuple[str, dict]:
        key = slug(name or "")
        if not key:
            raise ValueError("give the deck name")
        deck = store.read("decks", f"{key}.json")
        if deck is None:
            if not create:
                raise ValueError(f"no deck {name!r}; known: {', '.join(store.names('decks')) or 'none'}")
            deck = {"name": name, "description": "", "cards": [], "created": date.today().isoformat()}
        return key, deck

    @staticmethod
    def _add(deck: dict, cards: list) -> int:
        known = {quizzes.normalise(c["front"]) for c in deck["cards"]}
        number = max([int(c["id"][1:]) for c in deck["cards"] if c["id"][1:].isdigit()] or [0])
        added = 0
        for raw in cards or ():
            front, back = str(raw.get("front") or "").strip(), str(raw.get("back") or "").strip()
            if not front or not back:
                raise ValueError("every card needs a front and a back")
            if quizzes.normalise(front) in known:
                continue
            number += 1
            deck["cards"].append({"id": f"c{number}", "front": front, "back": back,
                                  "tags": list(raw.get("tags") or []), "state": srs.CardState().to_dict()})
            known.add(quizzes.normalise(front))
            added += 1
        return added

    async def act(self, action, a, context):
        store = _store(context)
        services: SettingsView = context.services
        settings = teacher_settings(services.settings)
        today = date.today()
        if action == "list":
            rows = []
            for key in store.names("decks"):
                deck = store.read("decks", f"{key}.json") or {}
                states = [srs.CardState.from_dict(c.get("state")) for c in deck.get("cards", [])]
                rows.append({"deck": deck.get("name", key), "cards": len(states),
                             "new": sum(1 for s in states if not s.reviews),
                             "due_today": sum(1 for s in states if s.reviews and srs.is_due(s, today))})
            return finish(context, to_json(rows) if rows else "No deck yet.")
        key, deck = self._deck(store, a.get("deck"), create=action in ("create", "add", "import"))
        if action in ("create", "add"):
            if a.get("description"):
                deck["description"] = a["description"]
            added = self._add(deck, a.get("cards") or [])
            store.write(deck, "decks", f"{key}.json")
            return finish(context, f"{deck['name']}: {added} cards added ({len(deck['cards'])} in all, duplicates "
                                    "skipped).")
        if action == "import" and str(a.get("path") or "").lower().endswith((".apkg", ".colpkg")):
            path = resolve_code_path(str(a["path"]), context)
            if is_sensitive_path(path) or not path.is_file():
                raise FileNotFoundError(f"file not found: {path}")
            added = self._add(deck, anki.read_apkg(path))
            store.write(deck, "decks", f"{key}.json")
            return finish(context, f"Imported {added} cards from the Anki package into {deck['name']}.")
        if action == "import":
            text = _read_text(str(a.get("path") or ""), context)
            rows = [r for r in csv.reader(io.StringIO(text), delimiter="\t" if "\t" in text else ",")
                    if r and not r[0].startswith("#")]
            cards = [{"front": r[0], "back": r[1], "tags": r[2].split() if len(r) > 2 else []}
                     for r in rows if len(r) >= 2 and r[0].strip() and r[1].strip()]
            added = self._add(deck, cards)
            store.write(deck, "decks", f"{key}.json")
            return finish(context, f"Imported {added} cards into {deck['name']}.")
        if action == "due":
            limit = int(a.get("limit") or settings.cards_per_session)
            states = [(c, srs.CardState.from_dict(c.get("state"))) for c in deck["cards"]]
            reviews = sorted([(c, s) for c, s in states if s.reviews and srs.is_due(s, today)],
                             key=lambda cs: (cs[1].due, srs.recall_now(cs[1], today)))
            new = [(c, s) for c, s in states if not s.reviews][:int(settings.new_cards_per_day)]
            picked = (reviews + new)[:limit]
            return finish(context, to_json({
                "deck": deck["name"], "due_reviews": len(reviews), "new_today": len(new),
                "cards": [{"id": c["id"], "front": c["front"], "new": not s.reviews} for c, s in picked],
                "how": "ask the front, let the learner answer from memory BEFORE showing the back, then grade"}))
        if action == "review":
            pairs = []
            if a.get("grades"):
                for line in str(a["grades"]).splitlines():
                    if "=" in line:
                        card_id, grade = (part.strip() for part in line.split("=", 1))
                        pairs.append((card_id, grade))
            else:
                pairs.append((str(a.get("card") or ""), str(a.get("grade") or "")))
            by_id = {c["id"]: c for c in deck["cards"]}
            out = []
            for card_id, grade in pairs:
                card = by_id.get(card_id)
                if card is None:
                    raise ValueError(f"no card {card_id!r} in {deck['name']}")
                state = srs.review(srs.CardState.from_dict(card.get("state")), grade, today, settings.retention)
                card["state"] = state.to_dict()
                out.append({"card": card_id, "grade": grade, "next_review": state.due,
                            "stability_days": state.stability, "difficulty": state.difficulty})
            store.write(deck, "decks", f"{key}.json")
            return finish(context, to_json({"reviewed": out, "back": {cid: by_id[cid]["back"] for cid, _ in pairs}}))
        if action == "stats":
            states = [srs.CardState.from_dict(c.get("state")) for c in deck["cards"]]
            reviewed = [s for s in states if s.reviews]
            forecast = {}
            for offset in range(7):
                day = date.fromordinal(today.toordinal() + offset)
                forecast[day.isoformat()] = sum(1 for s in reviewed if s.due == day.isoformat()) + (
                    sum(1 for s in reviewed if s.due < today.isoformat()) if offset == 0 else 0)
            hardest = sorted(zip(deck["cards"], states), key=lambda cs: -cs[1].difficulty)[:5]
            return finish(context, to_json({
                "deck": deck["name"], "cards": len(states), "new": len(states) - len(reviewed),
                "lapses": sum(s.lapses for s in states),
                "predicted_recall_percent": round(100 * sum(srs.recall_now(s, today) for s in reviewed)
                                                  / len(reviewed)) if reviewed else None, "due_next_7_days": forecast,
                "hardest": [{"id": c["id"], "front": c["front"], "difficulty": s.difficulty}
                            for c, s in hardest if s.reviews],
                "scheduler": f"FSRS-4.5, desired retention {settings.retention}"}))
        if action == "export":
            fmt = str(a.get("format") or "anki")
            if fmt == "html":
                path = _write_output(context, f"flashcards_{key}", ".html",
                                     pages.flashcards_page(deck["name"], deck["cards"], _language(a, context)))
            elif fmt == "csv":
                buffer = io.StringIO()
                writer = csv.writer(buffer)
                writer.writerow(["front", "back", "tags"])
                for card in deck["cards"]:
                    writer.writerow([card["front"], card["back"], " ".join(card["tags"])])
                path = _write_output(context, f"flashcards_{key}", ".csv", buffer.getvalue())
            elif fmt == "apkg":
                problem = dependencies.require(_agent(), ["genanki"], services.settings)
                if problem:
                    return ToolResult.failure(problem + "\nExport format 'anki' (a TSV Anki imports) needs nothing.")
                path = self._apkg(context, key, deck)
            else:
                lines = ["#separator:tab", "#html:false", "#tags column:3"]
                lines += ["\t".join(part.replace("\t", " ").replace("\n", "<br>") for part in
                                    (c["front"], c["back"], " ".join(c["tags"]))) for c in deck["cards"]]
                path = _write_output(context, f"anki_{key}", ".txt", "\n".join(lines) + "\n")
            note = {"html": "open it in a browser; paste the grades shown at the end back here",
                    "anki": "Anki: File > Import, this .txt (tab separated)"}.get(fmt, "")
            return finish(context, f"Exported: {path}" + (f"\n{note}" if note else ""), [path])
        raise ValueError("unknown action")

    @staticmethod
    def _apkg(context, key, deck) -> Path:
        import zlib

        import genanki

        deck_id = zlib.crc32(("carlegid-deck-" + key).encode()) & 0x7FFFFFFF
        model = genanki.Model(1607392319, "CarlEgid basic", fields=[{"name": "Front"}, {"name": "Back"}],
                              templates=[{"name": "Card 1", "qfmt": "{{Front}}",
                                          "afmt": "{{FrontSide}}<hr id=answer>{{Back}}"}])
        anki = genanki.Deck(deck_id, deck["name"])
        for card in deck["cards"]:
            anki.add_note(genanki.Note(model=model, fields=[card["front"], card["back"]],
                                       tags=[re.sub(r"\s+", "_", t) for t in card["tags"]]))
        target = unique_output(context.workspace / "outputs", f"anki_{key}", ".apkg")
        genanki.Package(anki).write_to_file(str(target))
        return target
