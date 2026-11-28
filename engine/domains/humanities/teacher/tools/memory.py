"""The TeachMemoryTool tool."""

from __future__ import annotations

from datetime import date

from engine.domains.humanities.teacher import mnemonics
from engine.domains.humanities.teacher.store import slug
from engine.domains.humanities.teacher import tool_schemas as schemas
from engine.domains.framework.domain_tool import finish, to_json

from engine.domains.humanities.teacher.tools.common import _TeachTool, _language, _store


# --------------------------------------------------------------------------- #
# Memory techniques
# --------------------------------------------------------------------------- #

class TeachMemoryTool(_TeachTool):
    name = "teach_memory"
    description = schemas.MEMORY_DESCRIPTION
    operations = schemas.MEMORY_OPERATIONS
    input_schema = schemas.MEMORY_SCHEMA
    annotations = schemas.LOCAL_UPDATES

    async def act(self, action, a, context):
        language = _language(a, context)
        if action == "major_hint":
            return finish(context, to_json(mnemonics.encode_hint(str(a.get("number") or ""), language,
                                                                int(a.get("size") or 2))))
        if action == "major_check":
            return finish(context, to_json(mnemonics.check_words(str(a.get("number") or ""), a.get("words") or [],
                                                                language)))
        if action == "chunk":
            return finish(context, to_json(mnemonics.chunks(str(a.get("text") or ""), int(a.get("size") or 3))))
        if action == "pegs":
            system = str(a.get("system") or ("it_forma" if language == "it" else "en_rhyme"))
            return finish(context, to_json({str(n): word for n, word in enumerate(mnemonics.PEGS[system])}))
        if action == "acrostic":
            return finish(context, to_json(mnemonics.acrostic_check(a.get("items") or [],
                                                                   str(a.get("sentence") or ""))))
        store = _store(context)
        palaces = store.read("palaces.json", default={}) or {}
        if action == "palace_list":
            return finish(context, to_json([{"name": p["name"], "loci": len(p["loci"]),
                                            "placed": sum(1 for s in p["placements"] if s.get("item"))}
                                           for p in palaces.values()]) if palaces else "No memory palace yet.")
        name = str(a.get("name") or "").strip()
        key = slug(name)
        if not key:
            raise ValueError("give the palace name")
        if action == "palace_create":
            loci = [str(l).strip() for l in a.get("loci") or [] if str(l).strip()]
            if len(loci) < 3:
                raise ValueError("a palace needs at least 3 loci, in walking order")
            palaces[key] = {"name": name, "loci": loci, "placements": [{"locus": l} for l in loci],
                            "created": date.today().isoformat()}
            store.write(palaces, "palaces.json")
            return finish(context, f"Palace {name!r}: {len(loci)} loci in order.")
        palace = palaces.get(key)
        if not palace:
            raise ValueError(f"no palace {name!r}")
        if action == "palace_place":
            items = [str(i) for i in a.get("items") or []]
            images = [str(i) for i in a.get("images") or []]
            if len(items) > len(palace["loci"]):
                raise ValueError(f"{len(items)} items but only {len(palace['loci'])} loci: add loci or split")
            palace["placements"] = [{"locus": locus, "item": items[n] if n < len(items) else "",
                                     "image": images[n] if n < len(images) else ""}
                                    for n, locus in enumerate(palace["loci"])]
            store.write(palaces, "palaces.json")
            return finish(context, to_json(palace["placements"][:len(items)]))
        if action == "palace_show":
            return finish(context, to_json(palace))
        if action == "palace_test":
            if not a.get("answers"):
                return finish(context, to_json({"walk": [s["locus"] for s in palace["placements"] if s.get("item")],
                                               "how": "walk the loci in order and say what is on each"}))
            return finish(context, to_json(mnemonics.palace_test(palace, [str(x) for x in a["answers"]])))
        raise ValueError("unknown action")
