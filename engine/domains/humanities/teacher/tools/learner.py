"""The TeachLearnerTool tool."""

from __future__ import annotations

from datetime import date, datetime

from engine.domains.humanities.teacher import courses, srs
from engine.domains.humanities.teacher.store import TeachingStore, slug
from engine.domains.humanities.teacher import tool_schemas as schemas
from engine.tools.framework.base import ToolContext
from engine.domains.framework.domain_tool import finish, to_json

from engine.domains.humanities.teacher.tools.common import _TeachTool, _store, _write_output


# --------------------------------------------------------------------------- #
# Learner
# --------------------------------------------------------------------------- #

class TeachLearnerTool(_TeachTool):
    name = "teach_learner"
    description = schemas.LEARNER_DESCRIPTION
    operations = schemas.LEARNER_OPERATIONS
    input_schema = schemas.LEARNER_SCHEMA
    annotations = schemas.LOCAL_UPDATES
    FIELDS = ("level", "subjects", "goals", "interests", "attention_minutes", "preferences", "age_band", "notes",
              "language")

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return arguments.get("action") == "forget"

    async def act(self, action, a, context):
        store = _store(context)
        name = str(a.get("learner") or "me")
        profile = store.learner(name)
        if action == "get":
            profile = dict(profile)
            profile["log"] = profile.get("log", [])[-10:]
            return finish(context, to_json(profile))
        if action == "update":
            fields = a.get("fields") or {}
            unknown = set(fields) - set(self.FIELDS)
            if unknown:
                raise ValueError(f"unknown fields {sorted(unknown)}; allowed: {', '.join(self.FIELDS)}")
            for key, value in fields.items():
                if key == "subjects":
                    if not isinstance(value, dict):
                        raise ValueError("subjects is an object: subject -> level")
                    value = {**(profile.get("subjects") or {}), **value}
                if key in ("goals", "interests", "preferences") and isinstance(value, str):
                    value = [part.strip() for part in value.split(",") if part.strip()]
                profile[key] = value
            store.save_learner(profile)
            return finish(context, "Profile saved:\n" + to_json({k: profile.get(k) for k in self.FIELDS}))
        if action in ("misconception", "mastered"):
            text = str(a.get("text") or "").strip()
            if not text:
                raise ValueError("give the text")
            key = "misconceptions" if action == "misconception" else "mastered"
            items = profile.setdefault(key, [])
            if a.get("resolve"):
                profile[key] = [i for i in items if i.get("text", i) != text]
                if action == "misconception":
                    profile.setdefault("mastered", []).append({"text": text, "date": date.today().isoformat()})
            elif text not in [i.get("text") for i in items]:
                items.append({"text": text, "date": date.today().isoformat()})
            store.save_learner(profile)
            return finish(context, to_json({key: profile[key]}))
        if action == "log":
            entry = {"date": datetime.now().isoformat()[:16], "topic": str(a.get("topic") or ""),
                     "minutes": float(a.get("minutes") or 0)}
            if a.get("score") is not None:
                entry["score"] = float(a["score"])
            profile.setdefault("log", []).append(entry)
            store.save_learner(profile)
            return finish(context, "Logged: " + to_json(entry))
        if action == "progress":
            return finish(context, to_json(self.progress(store, profile)))
        if action == "export":
            data = {"profile": profile, "progress": self.progress(store, profile)}
            path = _write_output(context, f"learner_{slug(name)}", ".json", to_json(data))
            return finish(context, f"Exported to {path}", [path])
        if action == "forget":
            ok = store.forget_learner(name)
            return finish(context, f"Profile of {name} moved to the teacher's trash folder." if ok else
                           f"No profile named {name}.")
        raise ValueError("unknown action")

    @staticmethod
    def progress(store: TeachingStore, profile: dict) -> dict:
        log = profile.get("log", [])
        today = date.today()
        days = sorted({entry["date"][:10] for entry in log})
        streak = 0
        cursor = today
        while cursor.isoformat() in days:
            streak += 1
            cursor = date.fromordinal(cursor.toordinal() - 1)
        decks = []
        for deck_name in store.names("decks"):
            deck = store.read("decks", f"{deck_name}.json", default={}) or {}
            states = [srs.CardState.from_dict(c.get("state")) for c in deck.get("cards", [])]
            reviewed = [s for s in states if s.reviews]
            # new cards are counted apart, not as due (as in teach_cards / teach_due) (review 2026-10-29)
            decks.append({"deck": deck.get("name", deck_name), "cards": len(states),
                          "due_today": sum(srs.is_due(s, today) for s in reviewed), "new": len(states) - len(reviewed),
                          "predicted_recall_percent": round(100 * sum(srs.recall_now(s, today) for s in reviewed)
                                                            / len(reviewed)) if reviewed else None})
        course_rows = []
        for course_id in store.names("courses"):
            course = store.read("courses", f"{course_id}.json")
            if course:
                p = courses.progress(course, today)
                course_rows.append({k: p[k] for k in ("title", "percent", "next", "mean_score")})
        scores = [e["score"] for e in log if "score" in e]
        return {"learner": profile.get("name"), "study_minutes_total": round(sum(e["minutes"] for e in log)),
                "study_days": len(days), "streak_days": streak,
                "mean_score": round(sum(scores) / len(scores), 1) if scores else None,
                "open_misconceptions": [m["text"] for m in profile.get("misconceptions", [])],
                "decks": decks, "courses": course_rows}
