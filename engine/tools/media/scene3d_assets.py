"""
create_3d_scene's side of the assets from the web (docs/SCENE3D.md "Assets from the web"): the person's 3D library
the composer prefers, the gaps of a rendered scene (what was asked and came out stylized or as a simple shape:
engine/formats/scene3d/fidelity.py) and the credits of the downloaded assets it shows (credits.py).

    library_folder(context) -> str          the library folder the plan may use
    credits(context, plan) -> list[dict]    every library asset the scene shows, with its licence (CC0 too)
    card_seconds(context, credits) -> float the end card's length (0: no card: none needs credit, or it is off)
    report(context, plan, credits) -> (lines, {"gaps", "credits"}, tools to enable)
"""

from __future__ import annotations

from engine.tools.framework.base import ToolContext

FIND = "find_3d_asset"


def _settings(context: ToolContext):
    return getattr(context.services, "settings", None)


def library_folder(context: ToolContext) -> str:
    from engine.formats.scene3d.assets_user import library_dir

    return str(library_dir(_settings(context)))


def _used(plan: dict) -> list[str]:
    sources = (plan.get("summary") or {}).get("sources") or ()
    return [s["asset"]["id"] for s in sources if isinstance(s, dict) and (s.get("asset") or {}).get("pack") == "user"]


def credits(context: ToolContext, plan: dict) -> list[dict]:
    from engine.formats.scene3d.assets_user import load_library

    used = _used(plan)
    library = load_library(plan.get("library_dir") or "") if used else None
    return library.credits_for(used) if library is not None else []


def card_seconds(context: ToolContext, found: list[dict]) -> float:
    settings = getattr(_settings(context), "assets3d", None)
    if not any(credit.get("attribution") for credit in found) or not getattr(settings, "credits_card", True):
        return 0.0
    return max(0.0, float(getattr(settings, "credits_seconds", 4) or 0))


def report(context: ToolContext, plan: dict, found: list[dict], card_s: float) -> tuple[list[str], dict, list[str]]:
    """The answer's lines on credits and gaps, their structured form, and find_3d_asset to enable when a gap is
    there and the tool is registered (the model may offer a search; it never runs one on its own)."""
    from engine.formats.scene3d.assets_user import load_library
    from engine.formats.scene3d.credits import line
    from engine.formats.scene3d.fidelity import gap_lines, gaps
    from engine.tools.media.photo_style import request_of

    lines = []
    for credit in found:
        if credit["attribution"]:
            lines.append(f"Credit (required, also in the video's metadata"
                         f"{' and on its last ' + format(card_s, 'g') + ' s' if card_s else ''}): {line(credit)}")
        else:
            lines.append(f"Provenance (CC0, no credit needed): {line(credit)}")
    library = load_library(library_folder(context))
    fidelities = {asset_id: str(entry.get("fidelity") or "unknown")
                  for asset_id, entry in (library.assets.items() if library is not None else ())}
    found_gaps = gaps(plan.get("summary") or {}, request_of(context), fidelities)
    registered = getattr(getattr(context.services, "tools", None), "get", lambda _n: None)(FIND) is not None
    if found_gaps:
        lines += gap_lines(found_gaps) if registered else [
            f"Not as asked: {gap['what']} (made from {gap['made_from']})." for gap in found_gaps]
    return lines, {"gaps": found_gaps, "credits": found}, [FIND] if found_gaps and registered else []
