"""
The home as Home Assistant describes it: areas, devices and entities with their states, and the resolution of the
names the user says ("the living-room lights", "luci del soggiorno", "bedroom thermostat") into entity ids.

Built from one WebSocket session (area / device / entity registries) and the REST states. An entity's area is its
own registry area, else its device's area. Resolution (resolve):
  1. an exact entity id wins;
  2. an area named in the text (its name or alias, accents and case ignored) restricts the search to that area;
  3. a domain word ("lights", "luci", "tapparelle", "thermostat"...) or the given domain restricts the domain;
  4. the remaining words are matched against the friendly names / ids (plurals and small typos tolerated); no
     remaining words = every entity of that domain in that area ("turn off the living-room lights").
Ambiguous results are returned as such: the tool lists them and the model asks the user which one.

Access: for a network user the owner opened the agent to, only the allowed areas / entities exist (visible()).
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Any, Iterable

DOMAIN_WORDS = {
    "light": ("light", "lights", "lamp", "lamps", "luce", "luci", "lampada", "lampade", "lampadario", "faretti"),
    "switch": ("switch", "switches", "plug", "plugs", "socket", "presa", "prese", "interruttore", "interruttori"),
    "climate": ("thermostat", "thermostats", "climate", "heating", "termostato", "termostati", "riscaldamento",
                "clima", "condizionatore", "climatizzatore", "air conditioner", "ac"),
    "cover": ("blind", "blinds", "shutter", "shutters", "cover", "covers", "curtain", "curtains", "awning",
              "tapparella", "tapparelle", "persiana", "persiane", "tenda", "tende", "serranda", "serrande"),
    "fan": ("fan", "fans", "ventilatore", "ventilatori", "ventola"),
    "media_player": ("tv", "television", "speaker", "speakers", "media player", "televisore", "televisione",
                     "cassa", "casse", "stereo"),
    "vacuum": ("vacuum", "robot vacuum", "aspirapolvere", "robot"),
    "lock": ("lock", "locks", "serratura", "serrature"),
    "scene": ("scene", "scenes", "scena", "scene"),
    "script": ("script", "scripts"),
    "automation": ("automation", "automations", "automazione", "automazioni"),
    "camera": ("camera", "cameras", "telecamera", "telecamere"),
    "alarm_control_panel": ("alarm", "allarme", "antifurto"),
    "sensor": ("sensor", "sensors", "sensore", "sensori"),
    "binary_sensor": ("door sensor", "window sensor", "motion sensor"),
}
# "camera" is also the Italian for a room ("la luce della camera"): it names the camera domain only when no other
# domain word is in the text (review 2026-10-29)
WEAK_DOMAIN_WORDS = {"camera"}
STOP_WORDS = {
    "the", "a", "an", "of", "in", "on", "at", "to", "all", "my", "and", "please",
    "il", "lo", "la", "i", "gli", "le", "un", "una", "di", "del", "dello", "della", "dei", "degli", "delle", "nel",
    "nello", "nella", "nei", "negli", "nelle", "tutte", "tutti", "tutto", "mio", "mia", "miei", "mie", "e",
}


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def words(text: str) -> list[str]:
    return [word for word in normalize(text).split() if word]


def _similar(a: str, b: str) -> bool:
    if a == b:
        return True
    if min(len(a), len(b)) >= 4 and (a.startswith(b[:-1]) or b.startswith(a[:-1])):
        return True                                   # light / lights, luce / luci (stem), camera / camere
    return min(len(a), len(b)) >= 5 and SequenceMatcher(None, a, b).ratio() >= 0.85


@dataclass
class Entity:
    entity_id: str
    name: str
    state: str
    area_id: str = ""
    area: str = ""
    device_id: str = ""
    device: str = ""
    attributes: dict = field(default_factory=dict)
    last_changed: str = ""

    @property
    def domain(self) -> str:
        return self.entity_id.split(".", 1)[0]

    @property
    def unit(self) -> str:
        return str(self.attributes.get("unit_of_measurement") or "")

    def line(self, details: bool = False) -> str:
        state = f"{self.state} {self.unit}".strip()
        where = f" [{self.area}]" if self.area else ""
        text = f"{self.entity_id} \"{self.name}\"{where}: {state}"
        if details:
            shown = {k: v for k, v in self.attributes.items()
                     if k not in ("friendly_name", "icon", "entity_picture", "supported_features", "access_token")}
            if shown:
                text += " " + ", ".join(f"{k}={v}" for k, v in list(shown.items())[:25])
        return text


@dataclass
class Resolution:
    entities: list[Entity]
    area: str = ""                 # the area named in the text ("" = none)
    domain: str = ""
    ambiguous: bool = False        # several different candidates for a specific name: ask the user
    unknown: bool = False          # nothing matched


class Home:
    def __init__(self, entities: dict[str, Entity], areas: dict[str, str], aliases: dict[str, list[str]] | None = None,
                 devices: dict[str, dict] | None = None):
        self.entities = entities
        self.areas = areas                         # area_id -> name
        self.aliases = aliases or {}               # area_id -> aliases
        self.devices = devices or {}

    # ------------------------------------------------------------------ #
    @classmethod
    def build(cls, states: list[dict], areas: list[dict] | None = None, devices: list[dict] | None = None,
              registry: list[dict] | None = None) -> "Home":
        area_names = {str(a.get("area_id")): str(a.get("name") or a.get("area_id")) for a in areas or ()}
        aliases = {str(a.get("area_id")): [str(x) for x in a.get("aliases") or ()] for a in areas or ()}
        device_map = {str(d.get("id")): d for d in devices or ()}
        entries = {str(e.get("entity_id")): e for e in registry or ()}
        entities = {}
        for item in states or ():
            entity_id = str(item.get("entity_id") or "")
            if "." not in entity_id:
                continue
            entry = entries.get(entity_id, {})
            device = device_map.get(str(entry.get("device_id") or ""), {})
            area_id = str(entry.get("area_id") or device.get("area_id") or "")
            attributes = dict(item.get("attributes") or {})
            name = str(attributes.get("friendly_name") or entry.get("name") or entry.get("original_name")
                       or entity_id.split(".", 1)[1].replace("_", " "))
            entities[entity_id] = Entity(entity_id, name, str(item.get("state")), area_id, area_names.get(area_id, ""),
                                         str(entry.get("device_id") or ""),
                                         str(device.get("name_by_user") or device.get("name") or ""), attributes,
                                         str(item.get("last_changed") or ""))
        return cls(entities, area_names, aliases, device_map)

    def visible(self, access: Any) -> "Home":
        """Only what a network user may reach (access = config.UserAccess; None = everything, the owner)."""
        if access is None:
            return self
        allowed_areas = {normalize(a) for a in access.areas}
        area_ids = {area_id for area_id, name in self.areas.items()
                    if {normalize(area_id), normalize(name), *map(normalize, self.aliases.get(area_id, []))}
                    & allowed_areas}
        allowed = set(access.entities)
        entities = {k: v for k, v in self.entities.items() if k in allowed or (v.area_id and v.area_id in area_ids)}
        return Home(entities, {k: v for k, v in self.areas.items() if k in area_ids}, self.aliases, self.devices)

    # ------------------------------------------------------------------ #
    def find_area(self, text: str) -> tuple[str, str]:
        """(area_id, matched words) of the longest area name / alias contained in the text."""
        padded = f" {normalize(text)} "
        best = ("", "")
        for area_id, name in self.areas.items():
            for label in [name, area_id.replace("_", " ")] + self.aliases.get(area_id, []):
                key = normalize(label)
                if key and f" {key} " in padded and len(key) > len(best[1]):
                    best = (area_id, key)
        return best

    @staticmethod
    def find_domain(text: str) -> tuple[str, str]:
        padded = f" {normalize(text)} "
        best = ("", "")
        for domain, labels in DOMAIN_WORDS.items():
            for label in labels:
                key = normalize(label)
                weak, best_weak = key in WEAK_DOMAIN_WORDS, best[1] in WEAK_DOMAIN_WORDS
                if f" {key} " in padded and (not best[1] or (best_weak and not weak)
                                             or (weak == best_weak and len(key) > len(best[1]))):
                    best = (domain, key)
        return best

    def resolve(self, text: str, domain: str = "", area: str = "", find_area: bool = True) -> Resolution:
        """find_area=False: the words of an area name in the text are read as part of the device name."""
        text = str(text or "").strip()
        if text in self.entities:
            return Resolution([self.entities[text]], domain=self.entities[text].domain)
        rest = normalize(text)
        area_id = ""
        if area:
            area_id = self.find_area(area)[0] or next((a for a in self.areas if normalize(a) == normalize(area)), "")
            if not area_id:
                return Resolution([], area=area, unknown=True)
        elif find_area:
            area_id, matched = self.find_area(text)
            if matched:
                rest = f" {rest} ".replace(f" {matched} ", " ")
        if not domain:
            domain, matched = self.find_domain(rest)
            if matched:
                rest = f" {rest} ".replace(f" {matched} ", " ")
        pool = [e for e in self.entities.values()
                if (not area_id or e.area_id == area_id) and (not domain or e.domain == domain)]
        remaining = [w for w in rest.split() if w not in STOP_WORDS]
        area_name = self.areas.get(area_id, "")
        if not remaining:
            if not (area_id or domain):
                return Resolution([], unknown=True)
            return Resolution(sorted(pool, key=lambda e: e.entity_id), area_name, domain, unknown=not pool)
        scored = []
        for entity in pool:
            labels = words(entity.name) + words(entity.entity_id.split(".", 1)[1]) + words(entity.device)
            hits = sum(1 for w in remaining if any(_similar(w, label) for label in labels))
            if hits:
                scored.append((hits / len(remaining), entity))
        if not scored:
            if area_id and not area:                   # the "area" may be part of the name: search everywhere
                retry = self.resolve(normalize(text), domain, find_area=False)
                if not retry.unknown:
                    return retry
            return Resolution([], area_name, domain, unknown=True)
        best = max(score for score, _ in scored)
        chosen = sorted((e for score, e in scored if score == best), key=lambda e: e.entity_id)
        # a word of the request that matches nothing ("kitchen HEATER" when only the kitchen light exists) means the
        # best candidate is a guess, even when it is the only one: the user is asked instead of acting on it
        return Resolution(chosen, area_name, domain, ambiguous=best < 1.0)

    def resolve_many(self, names: Iterable[str], domain: str = "", area: str = "") -> tuple[list[Entity], list[str]]:
        """(entities, problems): every name resolved; problems say which names were unknown or ambiguous."""
        found: dict[str, Entity] = {}
        problems = []
        targets = [n for n in names if str(n).strip()] or ([area] if area else [])
        for name in targets:
            result = self.resolve(name, domain, area if name != area else "")
            if result.unknown:
                problems.append(f"nothing matches \"{name}\"" + (f" in {area}" if area else "")
                                + (f" ({domain})" if domain else ""))
            elif result.ambiguous:
                options = "; ".join(f"{e.entity_id} \"{e.name}\"" for e in result.entities[:10])
                problems.append(f"\"{name}\" is ambiguous: {options}")
            else:
                found.update((e.entity_id, e) for e in result.entities)
        return list(found.values()), problems

    def area_summary(self) -> list[str]:
        counts: dict[str, dict[str, int]] = {}
        for entity in self.entities.values():
            counts.setdefault(entity.area_id, {}).setdefault(entity.domain, 0)
            counts[entity.area_id][entity.domain] += 1
        lines = []
        for area_id in sorted(counts, key=lambda a: (a == "", self.areas.get(a, a))):
            label = self.areas.get(area_id, "") or "(no area)"
            parts = ", ".join(f"{n} {d}" for d, n in sorted(counts[area_id].items()))
            lines.append(f"{label}" + (f" ({area_id})" if area_id else "") + f": {parts}")
        return lines

    def unavailable(self) -> list[Entity]:
        return sorted((e for e in self.entities.values() if e.state in ("unavailable", "unknown")),
                      key=lambda e: e.entity_id)
