"""
CRM-lite kept on this computer: contacts, deals and follow-ups of one CarlEgid user, in one JSON file
(<data_dir>/business/<user>/crm.json, written atomically, a lock around every change).

  contacts   {id, name, company, email, phone, tags, notes, created, archived}
  deals      {id, contact, title, value, currency, stage, probability, expected_close, created, updated, history}
  followups  {id, contact, deal, due, note, done, created}

Stages: lead -> qualified -> proposal -> negotiation -> won | lost; the probability of a stage is the default
weight of the pipeline (an explicit probability wins). The pipeline value and the weighted value are computed here.
Nothing is ever deleted: a contact is archived, a follow-up is marked done (the history of a deal keeps every stage
change). The reminders themselves are scheduled by the agent with schedule_task, after the user's OK.
"""

from __future__ import annotations

import json
import re
import threading
from datetime import date, datetime, timedelta
from pathlib import Path

from engine.domains.professional.business import BusinessError, money, number

STAGES = ("lead", "qualified", "proposal", "negotiation", "won", "lost")
STAGE_PROBABILITY = {"lead": 10, "qualified": 25, "proposal": 50, "negotiation": 75, "won": 100, "lost": 0}
MAX_TEXT = 2000
MAX_RECORDS = 20_000
_lock = threading.Lock()


def _slug(text: str) -> str:
    return re.sub(r"[^\w.-]+", "_", str(text).strip().lower()).strip("._") or "owner"


def _text(value, what: str, required: bool = False, limit: int = 300) -> str:
    text = str(value if value is not None else "").strip()
    if required and not text:
        raise BusinessError(f"{what}: missing")
    return text[:limit]


def _date(value, what: str) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        return date.fromisoformat(text[:10]).isoformat()
    except ValueError as exc:
        raise BusinessError(f"{what} {value!r}: use YYYY-MM-DD") from exc


class CrmStore:
    def __init__(self, data_dir: Path, user_id: str | None = None):
        self.path = Path(data_dir) / "business" / _slug(user_id or "owner") / "crm.json"

    # ---- storage ---------------------------------------------------------------- #

    def load(self) -> dict:
        if not self.path.is_file():
            return {"contacts": [], "deals": [], "followups": [], "next_id": 1}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except ValueError as exc:
            raise BusinessError(f"the CRM file {self.path} is not valid JSON: it was left untouched ({exc})") from exc
        for key in ("contacts", "deals", "followups"):
            data.setdefault(key, [])
        data.setdefault("next_id", 1 + max([r.get("id", 0) for k in ("contacts", "deals", "followups")
                                            for r in data[k]] or [0]))
        return data

    def _save(self, data: dict) -> None:
        from engine.core.atomic_write import atomic_write

        self.path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(self.path, json.dumps(data, ensure_ascii=False, indent=1))

    def _change(self, action):
        with _lock:
            data = self.load()
            result = action(data)
            if sum(len(data[k]) for k in ("contacts", "deals", "followups")) > MAX_RECORDS:
                raise BusinessError(f"the CRM holds at most {MAX_RECORDS} records")
            self._save(data)
            return result

    @staticmethod
    def _new_id(data: dict) -> int:
        value = int(data.get("next_id") or 1)
        data["next_id"] = value + 1
        return value

    @staticmethod
    def _now() -> str:
        return datetime.now().isoformat(timespec="seconds")

    # ---- lookups ------------------------------------------------------------------ #

    @staticmethod
    def _find(records: list[dict], ref, what: str) -> dict:
        text = str(ref if ref is not None else "").strip()
        if not text:
            raise BusinessError(f"{what}: give its id or name")
        if text.isdigit():
            for record in records:
                if record.get("id") == int(text):
                    return record
        lowered = text.lower()
        matches = [r for r in records if lowered in str(r.get("name") or r.get("title") or "").lower()
                   and not r.get("archived")]
        exact = [r for r in matches if str(r.get("name") or r.get("title") or "").lower() == lowered]
        if len(exact) == 1:
            return exact[0]
        if len(matches) == 1:
            return matches[0]
        if not matches:
            raise BusinessError(f"{what} {text!r} not found")
        raise BusinessError(f"{what} {text!r} is ambiguous: " + ", ".join(
            f"#{r['id']} {r.get('name') or r.get('title')}" for r in matches[:10]))

    # ---- contacts ----------------------------------------------------------------- #

    def add_contact(self, fields: dict) -> dict:
        def action(data):
            contact = {"id": self._new_id(data), "name": _text(fields.get("name"), "name", required=True),
                       "company": _text(fields.get("company"), "company"), "email": _text(fields.get("email"), "email"),
                       "phone": _text(fields.get("phone"), "phone", limit=60),
                       "tags": [str(t)[:40] for t in (fields.get("tags") or [])][:20],
                       "notes": _text(fields.get("notes"), "notes", limit=MAX_TEXT), "created": self._now(),
                       "archived": False}
            data["contacts"].append(contact)
            return contact
        return self._change(action)

    def update_contact(self, ref, fields: dict) -> dict:
        def action(data):
            contact = self._find(data["contacts"], ref, "contact")
            for key in ("name", "company", "email", "phone"):
                if fields.get(key) not in (None, ""):
                    contact[key] = _text(fields[key], key)
            if fields.get("notes") not in (None, ""):
                contact["notes"] = (contact.get("notes", "") + "\n" + _text(fields["notes"], "notes",
                                                                            limit=MAX_TEXT)).strip()[-MAX_TEXT * 4:]
            if fields.get("tags"):
                contact["tags"] = list(dict.fromkeys([*contact.get("tags", []), *[str(t)[:40] for t in fields["tags"]]]))[:20]
            if fields.get("archived") is not None:
                contact["archived"] = bool(fields["archived"])
            return contact
        return self._change(action)

    def find(self, query: str = "", include_archived: bool = False) -> list[dict]:
        data = self.load()
        needle = str(query or "").strip().lower()
        found = []
        for contact in data["contacts"]:
            if contact.get("archived") and not include_archived:
                continue
            blob = " ".join(str(contact.get(k) or "") for k in ("name", "company", "email", "phone", "notes")).lower()
            blob += " " + " ".join(contact.get("tags") or []).lower()
            if not needle or needle in blob:
                deals = [d for d in data["deals"] if d.get("contact") == contact["id"]]
                found.append({**contact, "deals": [{k: d[k] for k in ("id", "title", "stage", "value")} for d in deals]})
        return found

    # ---- deals ---------------------------------------------------------------------- #

    def add_deal(self, fields: dict) -> dict:
        def action(data):
            contact = self._find(data["contacts"], fields.get("contact"), "contact") if fields.get("contact") else None
            stage = str(fields.get("stage") or "lead").lower()
            if stage not in STAGES:
                raise BusinessError(f"stage {stage!r}: one of {', '.join(STAGES)}")
            deal = {"id": self._new_id(data), "contact": contact["id"] if contact else None,
                    "title": _text(fields.get("title"), "title", required=True),
                    "value": money(number(fields.get("value") or 0, "value")),
                    "currency": _text(fields.get("currency") or "EUR", "currency", limit=3).upper(),
                    "stage": stage, "probability": self._probability(fields.get("probability"), stage),
                    "expected_close": _date(fields.get("expected_close"), "expected_close"),
                    "created": self._now(), "updated": self._now(), "history": [{"stage": stage, "at": self._now()}],
                    "notes": _text(fields.get("notes"), "notes", limit=MAX_TEXT)}
            data["deals"].append(deal)
            return deal
        return self._change(action)

    @staticmethod
    def _probability(value, stage: str) -> float:
        if value in (None, ""):
            return float(STAGE_PROBABILITY[stage])
        result = number(value, "probability")
        if not 0 <= result <= 100:
            raise BusinessError("probability must be between 0 and 100")
        return result

    def update_deal(self, ref, fields: dict) -> dict:
        def action(data):
            deal = self._find(data["deals"], ref, "deal")
            if fields.get("stage"):
                stage = str(fields["stage"]).lower()
                if stage not in STAGES:
                    raise BusinessError(f"stage {stage!r}: one of {', '.join(STAGES)}")
                if stage != deal["stage"]:
                    deal["stage"] = stage
                    deal["history"].append({"stage": stage, "at": self._now()})
                    if fields.get("probability") in (None, ""):
                        deal["probability"] = float(STAGE_PROBABILITY[stage])
            if fields.get("probability") not in (None, ""):
                deal["probability"] = self._probability(fields["probability"], deal["stage"])
            if fields.get("value") not in (None, ""):
                deal["value"] = money(number(fields["value"], "value"))
            if fields.get("expected_close") not in (None, ""):
                deal["expected_close"] = _date(fields["expected_close"], "expected_close")
            if fields.get("title") not in (None, ""):
                deal["title"] = _text(fields["title"], "title")
            if fields.get("notes") not in (None, ""):
                deal["notes"] = (deal.get("notes", "") + "\n" + _text(fields["notes"], "notes", limit=MAX_TEXT)).strip()
            deal["updated"] = self._now()
            return deal
        return self._change(action)

    def pipeline(self) -> dict:
        """Count, value and weighted value per stage (open deals), won / lost totals, the win rate of closed deals."""
        data = self.load()
        stages = {stage: {"deals": 0, "value": 0.0, "weighted": 0.0} for stage in STAGES}
        for deal in data["deals"]:
            row = stages[deal["stage"]]
            row["deals"] += 1
            row["value"] = money(row["value"] + deal["value"])
            row["weighted"] = money(row["weighted"] + deal["value"] * deal["probability"] / 100)
        open_stages = [s for s in STAGES if s not in ("won", "lost")]
        closed = stages["won"]["deals"] + stages["lost"]["deals"]
        currencies = sorted({d["currency"] for d in data["deals"]})
        return {"stages": stages,
                "open_value": money(sum(stages[s]["value"] for s in open_stages)),
                "open_weighted_value": money(sum(stages[s]["weighted"] for s in open_stages)),
                "won_value": stages["won"]["value"],
                "win_rate_pct": round(stages["won"]["deals"] / closed * 100, 2) if closed else None,
                "currencies": currencies,
                "note": "values in different currencies are added as they are" if len(currencies) > 1 else ""}

    # ---- follow-ups ------------------------------------------------------------------ #

    def add_followup(self, fields: dict) -> dict:
        def action(data):
            contact = self._find(data["contacts"], fields.get("contact"), "contact") if fields.get("contact") else None
            deal = self._find(data["deals"], fields.get("deal"), "deal") if fields.get("deal") else None
            due = _date(fields.get("due"), "due")
            if not due:
                raise BusinessError("due: the date of the follow-up (YYYY-MM-DD)")
            followup = {"id": self._new_id(data), "contact": contact["id"] if contact else (deal or {}).get("contact"),
                        "deal": deal["id"] if deal else None, "due": due,
                        "note": _text(fields.get("note"), "note", required=True, limit=MAX_TEXT), "done": False,
                        "created": self._now()}
            data["followups"].append(followup)
            return followup
        return self._change(action)

    def complete_followup(self, ref) -> dict:
        def action(data):
            text = str(ref or "").strip()
            if not text.isdigit():
                raise BusinessError("followup: give its id")
            for followup in data["followups"]:
                if followup["id"] == int(text):
                    followup["done"] = True
                    followup["completed"] = self._now()
                    return followup
            raise BusinessError(f"follow-up #{text} not found")
        return self._change(action)

    def due(self, days: int = 7, today: date | None = None) -> dict:
        """Open follow-ups overdue and due in the next `days` days, with the names of their contact and deal."""
        data = self.load()
        today = today or date.today()
        limit = today + timedelta(days=max(0, int(days)))
        names = {c["id"]: c["name"] for c in data["contacts"]}
        titles = {d["id"]: d["title"] for d in data["deals"]}
        overdue, upcoming = [], []
        for followup in sorted(data["followups"], key=lambda f: f["due"]):
            if followup.get("done"):
                continue
            when = date.fromisoformat(followup["due"])
            row = {**followup, "contact_name": names.get(followup.get("contact"), ""),
                   "deal_title": titles.get(followup.get("deal"), "")}
            if when < today:
                overdue.append(row)
            elif when <= limit:
                upcoming.append(row)
        return {"today": today.isoformat(), "overdue": overdue, "upcoming": upcoming}

    def export_rows(self, what: str) -> tuple[list[str], list[list]]:
        data = self.load()
        if what == "contacts":
            columns = ["id", "name", "company", "email", "phone", "tags", "notes", "created", "archived"]
            return columns, [[("; ".join(c.get(k) or []) if k == "tags" else c.get(k, "")) for k in columns]
                             for c in data["contacts"]]
        if what == "deals":
            columns = ["id", "contact", "title", "value", "currency", "stage", "probability", "expected_close",
                       "created", "updated"]
            return columns, [[d.get(k, "") for k in columns] for d in data["deals"]]
        if what == "followups":
            columns = ["id", "contact", "deal", "due", "note", "done", "created"]
            return columns, [[f.get(k, "") for k in columns] for f in data["followups"]]
        raise BusinessError("export: contacts, deals or followups")
