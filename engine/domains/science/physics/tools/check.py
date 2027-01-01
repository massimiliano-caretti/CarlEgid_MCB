"""The PhysCheckTool tool."""

from __future__ import annotations

import math


from engine.core.i18n import msg
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool
from engine.domains.science.physics import tool_specs
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.science.physics.tools.common import ERRORS, _helper_failure, _require, _result


# --------------------------------------------------------------------------- #
# phys_check (the reference libraries of the agent's Python)
# --------------------------------------------------------------------------- #

class PhysCheckTool(DomainTool):
    name = "phys_check"
    group = "science"
    read_only = True                    # sandboxed computation, network off, nothing written
    description = (
        "Second, independent check of an important result with the reference libraries of the agent's Python "
        "(sandboxed, offline; they must be installed: availability: doctor / capability discovery): units (pint), "
        "constants (scipy.constants vs CarlEgid's CODATA table), cosmology (astropy, with and without radiation, "
        "vs CarlEgid's integrals). Says whether the two agree. Each kind's arguments: find_tools "
        "'phys_check <kind>'."
    )
    input_schema = {"type": "object", "properties": {
        "kind": {"type": "string", "enum": ["units", "constants", "cosmology"], "description": "What to check"},
        "args": {"type": "object", "description": "The kind's arguments"}}, "required": ["kind"]}
    operation_key = "kind"
    operations = tool_specs.CHECK_SPECS
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Physics check with the reference libraries: {kind}", kind=str(arguments.get("kind") or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.science.physics import PhysicsHelperError, constants, run_helper, theory, units

        kind = str(arguments.get("kind") or "").lower()
        args = dict(arguments.get("args") if isinstance(arguments.get("args"), dict) else {})
        try:
            if kind == "units":
                own = units.convert(float(args["value"]), str(args["from_unit"]), str(args["to_unit"]))
                key, request = "pint", {"value": float(args["value"]), "from": args["from_unit"],
                                        "to": args["to_unit"]}
            elif kind == "constants":
                names = args.get("names") or []
                found = [constants.lookup(str(n)) for n in (names if isinstance(names, list) else [names])]
                own = {c.key: c.value for c in found}
                key = "scipy"
                request = {"names": {c.key: constants.SCIPY_NAMES.get(c.key, c.name) for c in found}}
            elif kind == "cosmology":
                own = theory.cosmology(float(args.get("z", 0.0)), args.get("H0"), args.get("Om0"), args.get("Ode0"))
                key = "astropy"
                request = {"z": own["z"], "H0": own["parameters"]["H0_km_s_Mpc"], "Om0": own["parameters"]["Om0"],
                           "Ode0": own["parameters"]["Ode0"]}
            else:
                return ToolResult.failure("kind: units, constants or cosmology")
        except (KeyError, *ERRORS) as exc:
            return ToolResult.failure(f"not computed: {exc}")
        problem = _require(context, [key])
        if problem:
            return ToolResult.failure(problem)
        await context.status(msg("Physics: independent check ({kind})", kind=kind))
        try:
            answer = await run_helper(context, f"{kind}_check", request)
        except PhysicsHelperError as exc:
            return ToolResult.failure(f"not computed: {exc}")
        if not answer.get("ok"):
            return _helper_failure(answer)
        other = answer.get("result") or {}
        if kind == "units":
            agrees = math.isclose(own["result"], float(other["result"]), rel_tol=1e-9, abs_tol=1e-300)
            data = {"carlegid": own["result"], "reference": other["result"], "program": other.get("program"),
                    "agrees": agrees}
        elif kind == "constants":
            rows = other.get("constants") or {}
            data = {"program": other.get("program"), "constants": {
                k: {"carlegid": v, "reference": rows.get(k, {}).get("value"),
                    "agrees": rows.get(k) is not None and math.isclose(v, rows[k]["value"], rel_tol=1e-12)}
                for k, v in own.items()}}
            data["agrees"] = all(r["agrees"] for r in data["constants"].values())
        else:
            reference = other.get("matter_lambda_only") or {}
            fields = ("comoving_distance_Mpc", "luminosity_distance_Mpc", "lookback_time_Gyr", "age_at_z_Gyr")
            data = {"program": other.get("program"), "carlegid": {f: own[f] for f in fields},
                    "reference_matter_lambda": {f: reference.get(f) for f in fields},
                    "reference_with_radiation": other.get("with_radiation"),
                    "agrees": all(reference.get(f) is not None and math.isclose(own[f], reference[f], rel_tol=1e-4)
                                  for f in fields)}
        return _result(f"physics check ({kind})", data)
