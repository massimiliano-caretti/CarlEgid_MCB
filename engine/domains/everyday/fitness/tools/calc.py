"""The FitnessCalcTool tool."""

from __future__ import annotations

from datetime import date


from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import finish, to_json
from engine.domains.everyday.fitness.tool_schemas import (
    CALC_DESCRIPTION, CALC_KINDS, CALC_OPERATIONS, CALC_PROPERTIES, OFFLINE_READ)

from engine.domains.everyday.fitness.tools.common import NOT_ADVICE, _FitnessTool, fitness_settings
from engine.core.service_views import SettingsView


# --------------------------------------------------------------------------- #
# Calculator (main loop + agent)
# --------------------------------------------------------------------------- #

class FitnessCalcTool(_FitnessTool):
    name = "fitness_calc"
    read_only = True
    description = CALC_DESCRIPTION
    input_schema = {"type": "object", "properties": CALC_PROPERTIES, "required": ["kind"]}
    operation_key = "kind"
    operations = CALC_OPERATIONS
    annotations = OFFLINE_READ

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        kind = str(arguments.get("kind") or "")
        try:
            result = await self._compute(kind, arguments, context)
        except (ValueError, TypeError, KeyError) as exc:
            return ToolResult.failure(f"fitness_calc {kind}: {exc}")
        if kind in ("energy", "body_fat_navy", "body_fat_skinfolds", "bmi", "hr_zones", "acwr"):
            self.mark(context)
            result["disclaimer"] = NOT_ADVICE
        return finish(context, f"fitness_calc {kind} (computed):\n" + to_json(result))

    async def _compute(self, kind: str, a: dict, context: ToolContext) -> dict:
        from engine.domains.everyday.fitness import body, nutrition, points, strength

        services: SettingsView = context.services
        settings = fitness_settings(services.settings)
        if kind == "one_rm":
            weight, reps = float(a["weight"]), int(a["reps"])
            rpe = a.get("rpe") if a.get("rpe") is not None else (
                strength.rpe_from_rir(a["rir"]) if a.get("rir") is not None else None)
            out = {"weight": weight, "reps": reps, "epley": round(strength.epley(weight, reps), 1)}
            if reps < 37:
                out["brzycki"] = round(strength.brzycki(weight, reps), 1)
            if rpe is not None:
                out["rpe"] = rpe
                out["rpe_chart"] = round(strength.one_rep_max(weight, reps, rpe=float(rpe)), 1)
            out["estimate"] = "estimated 1RM" + (f"; above {strength.MAX_RELIABLE_REPS} reps it is less reliable"
                                                 if reps > strength.MAX_RELIABLE_REPS else "")
            return out
        if kind == "rpe_load":
            rpe = float(a["rpe"]) if a.get("rpe") is not None else strength.rpe_from_rir(float(a["rir"]))
            out = strength.next_load(float(a["e1rm"]), int(a["reps"]), rpe, settings.plate_increment_kg)
            return {"e1rm": a["e1rm"], "reps": int(a["reps"]), "rpe": rpe, "rir": 10 - rpe, **out,
                    "chart": "RPE chart (Tuchscherer / RTS), an estimate"}
        if kind == "energy":
            change = a.get("change_percent")
            return nutrition.energy_plan(
                float(a["weight_kg"]), str(a.get("activity") or "moderate"), str(a.get("goal") or "maintain"),
                height_cm=a.get("height_cm"), age=a.get("age"), sex=str(a.get("sex") or ""),
                body_fat_percent=a.get("body_fat_percent"), change=None if change is None else float(change) / 100,
                meals=int(a.get("meals") or 0))
        if kind == "body_fat_navy":
            value = body.navy_body_fat(a["sex"], float(a["height_cm"]), float(a["neck_cm"]), float(a["waist_cm"]),
                                       a.get("hip_cm"))
            return {"method": "US Navy (Hodgdon & Beckett), circumferences", "body_fat_percent": round(value, 1),
                    "estimate": "typical error about +-3-4 percentage points"}
        if kind == "body_fat_skinfolds":
            return {"method": "Jackson-Pollock + Siri", **body.jackson_pollock(a["sex"], float(a["age"]),
                                                                               a.get("skinfolds_mm") or {}),
                    "estimate": "depends on the caliper and the measurer (about +-3-5 points)"}
        if kind == "bmi":
            out = {"bmi": round(body.bmi(float(a["weight_kg"]), float(a["height_cm"])), 1),
                   "note": "BMI does not distinguish muscle from fat"}
            if a.get("body_fat_percent"):
                out.update(body.ffmi(float(a["weight_kg"]), float(a["height_cm"]), float(a["body_fat_percent"])))
            return out
        if kind == "points":
            total, bodyweight = float(a["total_kg"]), float(a["bodyweight_kg"])
            return {"total_kg": total, "bodyweight_kg": bodyweight, "sex": a.get("sex"),
                    **points.all_points(total, bodyweight, a.get("sex", ""), a.get("equipment") or "classic",
                                        a.get("event") or "powerlifting"),
                    "coefficients": "published Wilks (original), DOTS, IPF GL 2020"}
        if kind == "hr_zones":
            return body.heart_rate_zones(a.get("max_hr"), a.get("age"), a.get("resting_hr"))
        if kind == "acwr":
            return self._acwr(a, context)
        raise ValueError("kind must be one of " + ", ".join(CALC_KINDS))

    @staticmethod
    def _acwr(a: dict, context: ToolContext) -> dict:
        from engine.domains.everyday.fitness import load

        loads: dict[date, float] = {}
        source = "given loads"
        if a.get("source") == "garmin":
            services: SettingsView = context.services
            loads, why = load.garmin_daily_loads(services.settings)
            if not loads:
                raise ValueError(why + ": give the daily loads, or sessions with minutes and session RPE")
            source = "Garmin store (Banister TRIMP per day)"
        elif a.get("sessions"):
            source = "sessions (sRPE: minutes x session RPE)"
            for item in a["sessions"]:
                day = date.fromisoformat(str(item["date"])[:10])
                loads[day] = loads.get(day, 0.0) + load.session_load(float(item["minutes"]), float(item["rpe"]))
        else:
            for item in a.get("loads") or []:
                day = date.fromisoformat(str(item["date"])[:10])
                loads[day] = loads.get(day, 0.0) + float(item["load"])
        return {"source": source, **load.acwr(loads)}
