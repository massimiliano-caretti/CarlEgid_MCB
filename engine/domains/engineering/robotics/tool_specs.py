"""
Operation catalogues of the robotics tools (engine/domains/engineering/robotics/tools.py), read by the strict
argument check and by find_tools / operation="catalogue" (engine/tools/framework/operations.py). Every operation calls
one Python function with **args, so its arguments come from the signature (no other key accepted, as the call itself
refuses it); the keys the tool reads or fills in itself are adjusted here.
"""

from __future__ import annotations

from engine.domains.framework.operation_specs import LazyCatalogue, from_signature
from engine.tools.framework.operations import OperationSpec

MAP = {"map": {"type": "string", "description": "Occupancy map (.yaml + .pgm, ROS map_server) instead of grid: "
                                                "unknown cells are blocked, its resolution is used"}}


def _specs(functions: dict, names) -> dict[str, OperationSpec]:
    specs = {}
    for name in names:
        if name == "astar":                 # a map file can stand in for the grid (_map_args)
            specs[name] = from_signature(functions[name], extra=MAP, optional=("grid",))
        else:
            specs[name] = from_signature(functions[name])
    return specs


def compute_catalogue(operations, names) -> LazyCatalogue:
    """robot_compute: every operation, plus "catalogue"."""
    return LazyCatalogue(lambda: _specs(operations(), names))


def plot_catalogue(operations, names) -> LazyCatalogue:
    """robot_plot: the computation each chart draws."""
    return LazyCatalogue(lambda: _specs(operations(), names), with_catalogue=False)


def program_catalogue(kinds) -> LazyCatalogue:
    """robot_program: the arguments of each kind (the speed / altitude limits come from the settings)."""
    def build() -> dict[str, OperationSpec]:
        from engine.domains.engineering.robotics import programs

        return {kind: from_signature(getattr(programs, kind), drop=("speed_limit", "max_altitude")) for kind in kinds}
    return LazyCatalogue(build, with_catalogue=False)
