"""
The ten domains of the reasoning benchmark (RSN-BENCH) and the words each problem template takes from them. The same
structure is told in every domain's words, so a capability is measured across domains; one whole domain is held out
from method building (eval/reasoning/split.json). No person appears anywhere: things, places and processes only.
"""

from __future__ import annotations

DOMAINS = ("scheduling", "logistics", "networking", "finance", "manufacturing", "biology", "physics", "games",
           "chemistry", "agriculture")
HELD_OUT_DOMAIN = "agriculture"

# conflict: thing, things, group, groups, why two things cannot share a group
# network: places, link, links, cost unit (undirected, non-negative weights)
# flow: source, sink, node noun, link noun, capacity unit (directed)
# pack: items, weight unit, value unit, what holds them
# cycle: things that repeat, time unit
# causal: five quantities of a process (names used in equations)
# jobs: job, machine, time unit
# jugs: container, content, unit
# slots: five things, slot noun, resource noun, five resources
# trip: what travels, distance unit, speed unit
VOCAB = {
    "scheduling": {
        "conflict": ("activity", "activities", "shift", "shifts", "need the same supervisor"),
        "network": ("offices", "corridor", "corridors", "minutes"),
        "flow": ("the main office", "the archive", "desk", "courier lane", "folders per hour"),
        "pack": ("training modules", "hours", "skill points", "a one-week course"),
        "cycle": ("maintenance checks", "days"),
        "causal": ("staff_on_duty", "tasks_started", "tasks_finished", "overtime_hours", "backlog"),
        "jobs": ("report", "printer", "minutes"),
        "jugs": ("timer", "sand", "minutes of sand"),
        "slots": ("tasks", "time slot", "room", ("red", "blue", "green", "white", "grey")),
        "trip": ("the shuttle", "km", "km/h"),
    },
    "logistics": {
        "conflict": ("delivery", "deliveries", "truck", "trucks", "go to opposite ends of the region"),
        "network": ("depots", "road", "roads", "km"),
        "flow": ("the port", "the warehouse", "hub", "road", "pallets per hour"),
        "pack": ("parcels", "kg", "euro of revenue", "a van"),
        "cycle": ("supply ships", "days"),
        "causal": ("orders", "parcels_packed", "vans_loaded", "late_parcels", "refunds"),
        "jobs": ("container", "crane", "minutes"),
        "jugs": ("drum", "diesel", "litres"),
        "slots": ("parcels", "loading bay", "label colour", ("red", "blue", "green", "white", "grey")),
        "trip": ("the van", "km", "km/h"),
    },
    "networking": {
        "conflict": ("radio link", "radio links", "frequency channel", "frequency channels", "interfere"),
        "network": ("routers", "cable", "cables", "ms of latency"),
        "flow": ("the server", "the client", "switch", "link", "Gbit/s"),
        "pack": ("services", "GB of memory", "requests per second", "one server"),
        "cycle": ("backups", "hours"),
        "causal": ("requests", "cache_hits", "db_queries", "latency_ms", "timeouts"),
        "jobs": ("batch job", "server", "minutes"),
        "jugs": ("buffer", "data", "MB"),
        "slots": ("packets", "queue position", "tag", ("red", "blue", "green", "white", "grey")),
        "trip": ("the signal relay drone", "km", "km/h"),
    },
    "finance": {
        "conflict": ("audit", "audits", "week", "weeks", "need the same auditor"),
        "network": ("accounts", "transfer route", "transfer routes", "euro of fees"),
        "flow": ("the treasury", "the payroll account", "account", "transfer channel", "thousand euro per day"),
        "pack": ("projects", "thousand euro of budget", "thousand euro of expected return", "the annual budget"),
        "cycle": ("coupon payments", "months"),
        "causal": ("deposits", "loans", "interest_income", "defaults", "reserves"),
        "jobs": ("reconciliation", "clerk desk", "minutes"),
        "jugs": ("cash box", "coins", "coins"),
        "slots": ("invoices", "position in the queue", "stamp colour", ("red", "blue", "green", "white", "grey")),
        "trip": ("the armoured van", "km", "km/h"),
    },
    "manufacturing": {
        "conflict": ("job", "jobs", "machine slot", "machine slots", "need the same fixture"),
        "network": ("stations", "conveyor", "conveyors", "seconds"),
        "flow": ("the press", "the packing line", "station", "conveyor", "parts per minute"),
        "pack": ("orders", "machine hours", "euro of margin", "one machine day"),
        "cycle": ("tool changes", "hours"),
        "causal": ("raw_parts", "machined_parts", "rejects", "rework_hours", "shipped_parts"),
        "jobs": ("work order", "lathe", "minutes"),
        "jugs": ("tank", "coolant", "litres"),
        "slots": ("parts", "station position", "bin colour", ("red", "blue", "green", "white", "grey")),
        "trip": ("the forklift", "km", "km/h"),
    },
    "biology": {
        "conflict": ("sample", "samples", "incubator", "incubators", "would cross-contaminate"),
        "network": ("lab rooms", "passage", "passages", "minutes"),
        "flow": ("the sterile store", "the sequencing room", "room", "pass-through hatch", "racks per hour"),
        "pack": ("assays", "plate wells", "information points", "one plate"),
        "cycle": ("feeding cycles", "hours"),
        "causal": ("nutrient", "cell_count", "metabolite", "toxin", "viability"),
        "jobs": ("culture", "centrifuge", "minutes"),
        "jugs": ("flask", "medium", "ml"),
        "slots": ("tubes", "rack position", "cap colour", ("red", "blue", "green", "white", "grey")),
        "trip": ("the sample courier", "km", "km/h"),
    },
    "physics": {
        "conflict": ("experiment", "experiments", "beam-time block", "beam-time blocks", "need the same detector"),
        "network": ("relay stations", "fibre", "fibres", "microseconds"),
        "flow": ("the source chamber", "the detector hall", "chamber", "beam line", "units of flux"),
        "pack": ("instruments", "kg of payload", "science points", "the balloon gondola"),
        "cycle": ("calibration pulses", "seconds"),
        "causal": ("voltage", "current", "heat", "temperature", "resistance_drift"),
        "jobs": ("measurement run", "cryostat", "minutes"),
        "jugs": ("dewar", "liquid nitrogen", "litres"),
        "slots": ("lenses", "bench position", "mount colour", ("red", "blue", "green", "white", "grey")),
        "trip": ("the probe cart", "m", "m/s"),
    },
    "games": {
        "conflict": ("match", "matches", "round", "rounds", "share a team"),
        "network": ("dungeon rooms", "corridor", "corridors", "steps"),
        "flow": ("the spawn gate", "the castle", "camp", "trail", "units per turn"),
        "pack": ("artefacts", "weight points", "gold", "the backpack"),
        "cycle": ("bonus events", "turns"),
        "causal": ("gold", "troops", "battles_won", "morale", "territory"),
        "jobs": ("quest", "forge", "minutes"),
        "jugs": ("potion flask", "potion", "units"),
        "slots": ("cards", "slot", "suit colour", ("red", "blue", "green", "white", "grey")),
        "trip": ("the airship", "leagues", "leagues per hour"),
    },
    "chemistry": {
        "conflict": ("reagent", "reagents", "storage cabinet", "storage cabinets", "react dangerously together"),
        "network": ("tanks", "pipe", "pipes", "seconds"),
        "flow": ("the feed tank", "the reactor", "valve node", "pipe", "litres per minute"),
        "pack": ("compounds", "grams", "yield points", "the reaction vessel"),
        "cycle": ("purge cycles", "minutes"),
        "causal": ("catalyst", "reaction_rate", "product", "byproduct", "purity"),
        "jobs": ("synthesis", "fume hood", "minutes"),
        "jugs": ("beaker", "solvent", "ml"),
        "slots": ("vials", "shelf position", "label colour", ("red", "blue", "green", "white", "grey")),
        "trip": ("the tanker", "km", "km/h"),
    },
    "agriculture": {
        "conflict": ("crop", "crops", "field", "fields", "share a pest"),
        "network": ("farms", "track", "tracks", "minutes"),
        "flow": ("the well", "the greenhouse", "channel junction", "channel", "litres per minute"),
        "pack": ("seed lots", "kg", "expected harvest points", "the seed drill"),
        "cycle": ("irrigation rounds", "days"),
        "causal": ("rainfall", "soil_moisture", "growth", "pests", "harvest"),
        "jobs": ("harvest lot", "dryer", "minutes"),
        "jugs": ("sprayer tank", "water", "litres"),
        "slots": ("plots", "row", "marker colour", ("red", "blue", "green", "white", "grey")),
        "trip": ("the tractor", "km", "km/h"),
    },
}


def domain_of(index: int) -> str:
    """The domain of the index-th problem of a capability (two per domain over 20 problems)."""
    return DOMAINS[index % len(DOMAINS)]
