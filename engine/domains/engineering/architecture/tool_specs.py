"""
Operation catalogues of the architecture tools (engine/domains/engineering/architecture/tools.py), read by the strict
argument check and by find_tools / operation="catalogue" (engine/tools/framework/operations.py). The compute and chart
operations call one Python function with **args (arguments from the signature); arch_read and arch_export are flat
(their arguments are first-level properties, the spec names the required ones).
"""

from __future__ import annotations

from engine.domains.framework.operation_specs import LazyCatalogue, from_signature, obj
from engine.tools.framework.operations import OperationSpec


def plot_catalogue() -> LazyCatalogue:
    """arch_plot: the computation each chart draws."""
    def build() -> dict[str, OperationSpec]:
        from engine.domains.engineering.architecture import geotech, physics, quantities, seismic, survey

        return {
            "spectrum": OperationSpec("NTC 2018 elastic (and design, with q) spectrum, TB / TC / TD marked",
                                      from_signature(seismic.spectrum, drop=("periods",)).args),
            "glaser": OperationSpec("Glaser diagram of one design condition (T_out, RH_out)",
                                    from_signature(physics.glaser).args),
            "gantt": OperationSpec("Gantt chart of a CPM schedule, critical tasks marked",
                                   from_signature(quantities.schedule).args),
            "traverse": OperationSpec("Adjusted traverse", from_signature(survey.traverse).args),
            "slope": OperationSpec("Slope profile and Bishop critical circle",
                                   from_signature(geotech.slope_stability).args),
            "reverberation": OperationSpec("Sabine and Eyring reverberation times per band",
                                           from_signature(physics.reverberation).args),
        }
    return LazyCatalogue(build, with_catalogue=False)


PATH_ONLY = obj({}, ("path",))
READ_SPECS = {
    "gsi": OperationSpec("Leica GSI-8 / GSI-16 observations", PATH_ONLY),
    "landxml": OperationSpec("LandXML CgPoint points", PATH_ONLY),
    "rinex": OperationSpec("RINEX observation header: marker, receiver, approximate position", PATH_ONLY),
    "las": OperationSpec("LAS / LAZ point cloud header", PATH_ONLY),
    "ifc": OperationSpec("IFC 2x3 / 4 summary (quantities with IfcOpenShell when installed)", PATH_ONLY),
    "sh3d": OperationSpec("Sweet Home 3D home: levels, rooms with areas, walls, doors / windows, furniture, plan "
                          "PNG / SVG", PATH_ONLY),
    "price_list": OperationSpec("CSV / Excel price list, optionally searched", obj({}, ("path",))),
    "seismic_site": OperationSpec("NTC 2018 ag, F0, Tc* at a point for a return period (Allegato B grid)",
                                  obj({}, ("lat", "lon", "return_period"))),
}

EXPORT_SPECS = {
    "schedule_xml": OperationSpec("A CPM schedule (arch_compute schedule arguments in args) as Microsoft Project XML",
                                  obj({}, ("args",))),
    "dwg_to_dxf": OperationSpec("DWG -> DXF with ODA File Converter or LibreDWG", obj({}, ("path",))),
    "dxf_to_dwg": OperationSpec("DXF -> DWG with ODA File Converter", obj({}, ("path",))),
}
