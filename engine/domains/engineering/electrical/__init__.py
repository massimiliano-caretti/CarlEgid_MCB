"""
Electrical engineering and energy computations of the "Electrical & Energy" domain agent. Everything here is plain
Python + numpy in CarlEgid's own process, offline, and every result is COMPUTED (the model only reports it):

  units.py          the electrical quantity kinds (V, A, Ω, H, F, VA, var, Ω/km...) joined to the shared unit
                    reader of engine/domains/engineering/mechanics/units.py, plus phasors and impedances written as text
  circuits.py       AC circuits: impedances, complex power, power-factor correction, three-phase systems (balanced,
                    unbalanced, star-delta), nodal analysis of AC / DC networks, harmonics and THD
  machines.py       transformers (test data, efficiency, regulation), induction / DC / synchronous machines, motor
                    nameplates, rectifiers and DC-DC converters
  installations.py  low-voltage installations (IEC 60364 / CEI 64-8): cable ampacity, voltage drop, protection
                    coordination, short-circuit currents, earthing, MCB / RCD selectivity
  grid.py           transmission and distribution: per unit, line parameters and models, Newton-Raphson load flow,
                    symmetrical faults, frequency droop, transient stability (equal area)
  plants.py         power plants: LCOE, capacity factor, thermal plants and emissions, combined cycle, cogeneration
                    (PES), hydro, wind (power curve, Weibull energy), merit-order dispatch, nuclear fuel basics
  home.py           home energy: PV from irradiation or an hourly weather file, self-consumption with a battery,
                    payback (NPV / IRR), EV charging, heat pump vs boiler, solar thermal, Italian F1 / F2 / F3
                    bands, meter load curves, offers comparison, CO2
  files.py          readers: meter / Home Assistant CSV exports, EPW and PVGIS TMY weather files, MATPOWER cases,
                    QElectroTech .qet projects
  pvgis.py          the PVGIS (EU JRC) client: URLs and answer parsing (the tool declares the online use first)

Heavier tools (pandapower, pvlib, PyPSA, oemof, lcapy, ngspice, OpenModelica) run through run_python when the user
installed them; CarlEgid never installs them.
"""


class ElectricalError(ValueError):
    """An input the computation cannot accept (the message says what to give instead)."""
