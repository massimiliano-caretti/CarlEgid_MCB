"""Helpers shared by the tools."""

from __future__ import annotations

import inspect
import json
from pathlib import Path
from typing import Any, Callable

import numpy as np

from engine.tools.framework.base import ToolContext, ToolResult, truncate
from engine.formats.common.budget import check_size


MAX_RESULT_CHARS = 24_000
MAX_FILE_BYTES = 30_000_000
RESULT_NOTE = ("Report these computed values as they are (never add numbers of your own); give the units and the "
               "assumptions, say whether the check agrees and repeat every ATTENTION line. For a real boat, say that "
               "these calculations do not replace a qualified naval architect, the class society's approval or, "
               "for CE marking, the notified body.")


def _errors() -> tuple[type[Exception], ...]:
    from engine.domains.engineering.naval import NavalError

    return (NavalError, ValueError, KeyError, IndexError, TypeError, ZeroDivisionError, OverflowError,
            np.linalg.LinAlgError, OSError)


def _result(title: str, data: Any, inputs: list[str], files: list[Path] | None = None) -> ToolResult:
    from engine.domains.engineering.mechanics.main_tools import _clean, _flags

    clean = _clean(data)
    text = f"{title} — computed by CarlEgid."
    if inputs:
        text += "\nInputs understood (SI): " + "; ".join(inputs)
    text += "\nResult: " + truncate(json.dumps(clean, ensure_ascii=False, separators=(", ", ": ")), MAX_RESULT_CHARS)
    flags = list(dict.fromkeys(_flags(clean)))
    failing = _failing_criteria(clean)
    if failing:
        flags.append("criteria NOT met: " + "; ".join(failing))
    if flags:
        text += "\nATTENTION: " + " | ".join(flags)
    if files:
        text += "\nCreated:\n" + "\n".join(f"- {f}" for f in files)
    return ToolResult(f"{text}\n{RESULT_NOTE}", files=list(files or []))


def _failing_criteria(data: Any, found: list[str] | None = None) -> list[str]:
    found = [] if found is None else found
    if isinstance(data, dict):
        if "criterion" in data and data.get("passes") is False:
            found.append(str(data["criterion"]))
        for value in data.values():
            _failing_criteria(value, found)
    elif isinstance(data, list):
        for value in data:
            _failing_criteria(value, found)
    return found


def _call(function: Callable, args: dict) -> Any:
    signature = inspect.signature(function)
    try:
        signature.bind(**args)
    except TypeError as exc:
        accepted = ", ".join(signature.parameters)
        raise ValueError(f"arguments do not fit ({exc}); accepted: {accepted}") from None
    return function(**args)


def _read_text(path: Path) -> str:
    check_size(path, MAX_FILE_BYTES, ValueError, f"{{name}} is larger than {MAX_FILE_BYTES // 1_000_000} MB")
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "latin-1"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


def _input_path(arguments: dict, context: ToolContext) -> Path | None:
    from engine.coding.workspace.paths import resolve_code_path

    raw = str(arguments.get("path") or "").strip()
    if not raw:
        return None
    path = resolve_code_path(raw, context)
    if not path.is_file():
        raise ValueError(f"{path} does not exist or is not a file")
    return path


def _loaded_hull(path: Path | None, args: dict):
    """The hull of an offsets CSV given as `path` (None without a path)."""
    from engine.domains.engineering.naval import hull as hulls

    if path is None:
        return None
    spec = args.get("hull") if isinstance(args.get("hull"), dict) else {}
    unit = str(spec.get("unit") or args.get("offsets_unit") or "m")
    return hulls.read_offsets_csv(_read_text(path), unit, path.stem)


# --------------------------------------------------------------------------- #
# Operations on a hull
# --------------------------------------------------------------------------- #

def _hull(args: dict, loaded=None):
    from engine.domains.engineering.naval import hull as hulls

    return hulls.build(args.get("hull"), loaded)


def _rho(args: dict) -> float:
    from engine.domains.engineering.naval.hydrostatics import density

    return density(args.get("water", "sea"))


def _q(args: dict, key: str, kind: str, required: bool = True, default: Any = None) -> Any:
    from engine.domains.engineering.mechanics import units

    value = args.get(key, default)
    if value is None:
        if required:
            raise ValueError(f"{key} is required")
        return None
    return units.q(value, kind, key)


def op_hull(args: dict, loaded=None) -> dict:
    hull = _hull(args, loaded)
    rows = hull.offsets_rows()
    return {"summary": hull.summary(), "offsets_m": rows if len(rows) * len(rows[0]) <= 1500 else
            "large table: write it with naval_files offsets"}


def op_hydrostatics(args: dict, loaded=None) -> dict:
    from engine.domains.engineering.naval import hydrostatics as hs

    hull = _hull(args, loaded)
    return hs.hydrostatics(hull, _q(args, "draft", "length"), _q(args, "trim", "length", False, 0) or 0.0,
                           _rho(args))


def _drafts(args: dict, hull) -> list[float]:
    from engine.domains.engineering.mechanics import units

    if isinstance(args.get("drafts"), list):
        return [units.q(v, "length", "draft") for v in args["drafts"]]
    top = _q(args, "max_draft", "length", False) or 0.8 * hull.depth
    count = int(args.get("count") or 10)
    if not 2 <= count <= 60:
        raise ValueError("count between 2 and 60")
    return list(np.linspace(top / count, top, count))


def op_curves(args: dict, loaded=None) -> dict:
    from engine.domains.engineering.naval import hydrostatics as hs

    hull = _hull(args, loaded)
    return {"rows": hs.curves(hull, _drafts(args, hull), _rho(args)), "note": "even keel"}


def op_bonjean(args: dict, loaded=None) -> dict:
    from engine.domains.engineering.naval import hydrostatics as hs

    hull = _hull(args, loaded)
    return hs.bonjean(hull, _drafts(args, hull) if args.get("drafts") else None)


def op_equilibrium(args: dict, loaded=None) -> dict:
    from engine.domains.engineering.naval import hydrostatics as hs

    hull = _hull(args, loaded)
    rho = _rho(args)
    found = hs.equilibrium(hull, _q(args, "displacement", "mass"), _q(args, "lcg", "length"), rho)
    data = hs.hydrostatics(hull, found["draft_mid_m"], found["trim_m"], rho)
    kg = _q(args, "kg", "length", False)
    if kg is not None:
        data["GMt_m"] = data["KMt_m"] - kg
        data["GMl_m"] = data["KMl_m"] - kg
    data["check"] = {"method": "buoyancy equals weight and LCB under LCG",
                     "agrees": bool(abs(data["LCB_m"] - found["LCB_m"]) < 1e-6 * hull.length + 1e-9)}
    return data


def _angles(args: dict) -> list[float] | None:
    if isinstance(args.get("angles"), list):
        return [float(a) for a in args["angles"]]
    top = float(args.get("max_angle", 90))
    step = float(args.get("step", 5))
    if not (0 < step <= 30 and 10 <= top <= 180):
        raise ValueError("step 0-30 deg, max_angle 10-180 deg")
    return list(np.arange(0, top + 1e-9, step))


def op_gz(args: dict, loaded=None) -> dict:
    from engine.domains.engineering.naval import stability as st

    hull = _hull(args, loaded)
    curve = st.gz_curve(hull, _q(args, "displacement", "mass"), _q(args, "lcg", "length"), _q(args, "kg", "length"),
                        _q(args, "tcg", "length", False, 0) or 0.0, _rho(args), _angles(args))
    flood = args.get("downflooding_angle")
    if max(r["heel_deg"] for r in curve["curve"]) >= 40:
        curve["imo"] = st.imo_check(curve, float(flood) if flood is not None else None)
    return curve


def op_loading(args: dict, loaded=None) -> dict:
    from engine.domains.engineering.naval import stability as st

    hull = _hull(args, loaded)
    flood = args.get("downflooding_angle")
    return st.loading_condition(hull, args.get("items") or [], _rho(args), bool(args.get("gz", True)),
                                float(flood) if flood is not None else None)


def op_damage(args: dict, loaded=None) -> dict:
    from engine.domains.engineering.naval import stability as st

    hull = _hull(args, loaded)
    return st.damage(hull, _q(args, "displacement", "mass"), _q(args, "lcg", "length"), _q(args, "kg", "length"),
                     args.get("compartments") or [], _rho(args), bool(args.get("gz", False)))


def op_lines(args: dict, loaded=None) -> dict:
    from engine.domains.engineering.naval import hull as hulls

    hull = _hull(args, loaded)
    return hulls.lines_plan(hull, args.get("buttocks"), args.get("waterlines"))


HULL_OPERATIONS: dict[str, Callable] = {
    "hull": op_hull, "hydrostatics": op_hydrostatics, "curves": op_curves, "bonjean": op_bonjean,
    "equilibrium": op_equilibrium, "gz": op_gz, "loading": op_loading, "damage": op_damage, "lines": op_lines,
}


def _plain_operations() -> dict[str, Callable]:
    from engine.domains.engineering.naval import develop, practice, resistance, sailing, stability, structure

    return {
        "free_surface": stability.free_surface_moment,
        "holtrop": resistance.holtrop, "savitsky": resistance.savitsky, "friction": resistance.friction,
        "hull_speed": resistance.hull_speed, "froude_scale": resistance.froude_scale,
        "power_chain": resistance.power_chain, "crouch": resistance.crouch, "electric": resistance.electric,
        "sail_ratios": sailing.ratios, "rig": sailing.rig, "sail_balance": sailing.balance,
        "plate": structure.plate, "stiffener": structure.stiffener, "ply": structure.ply,
        "laminate": structure.laminate,
        "wave_spectrum": practice.wave_spectrum, "encounter": practice.encounter,
        "natural_periods": practice.natural_periods, "accelerations": practice.accelerations,
        "anchor": practice.anchor, "wind_load": practice.wind_load, "tonnage": practice.tonnage,
        "rcd_category": practice.rcd_category, "weights": practice.weights, "ownership": practice.ownership,
        "develop": develop.develop, "nest": develop.nest,
    }


def compute(operation: str, args: dict, loaded=None) -> tuple[Any, list[str]]:
    from engine.domains.engineering.mechanics import units

    with units.recording() as inputs:
        if operation in HULL_OPERATIONS:
            data = HULL_OPERATIONS[operation](args, loaded)
        else:
            data = _call(_plain_operations()[operation], args)
    return data, list(inputs)


# --------------------------------------------------------------------------- #
# naval_trial
# --------------------------------------------------------------------------- #

NMEA_SUFFIXES = (".nmea", ".nma", ".log", ".txt", ".0183")
