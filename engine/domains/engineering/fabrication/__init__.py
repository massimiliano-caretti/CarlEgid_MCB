"""
Digital fabrication: 3D printing (filament FDM and resin MSLA / SLA) and CNC machining (milling, routing, simple
laser work). Every number the "fabrication" domain agent gives is computed here, never written by the model.

  materials.py     reference tables: filaments, resins and CNC stock materials (temperatures, drying, density,
                   cutting speeds, chip loads, safety notes); starting values to confirm with a test print / cut
  gcode.py         G-code analysis: kind (FDM / CNC / laser), time with an acceleration + junction-deviation planner,
                   filament, layers, bounds, tool changes, temperatures, safety checks (rapids into the stock, cuts
                   with the spindle stopped, laser left on, moves beyond the machine); band post-processing of
                   calibration towers (a command inserted at each height band)
  feeds.py         feeds and speeds: spindle speed, feed, chip load with radial chip thinning, stepover / stepdown,
                   removal rate and spindle power, scaled by the machine's rigidity and limits
  costs.py         cost of a print (filament / resin, electricity, machine wear, failures) and of a CNC job
  calibration.py   e-steps, rotation distance, flow, pressure advance, temperature / tower bands, shrinkage scale
  printability.py  checks of a mesh for printing (bed, watertight, overhangs, inverted normals), the best
                   orientation among candidate rotations, the split plan of a model larger than the bed
  cam.py           2.5D CAM from DXF / SVG outlines: profiles with tool-radius offset, pockets, drilling, laser /
                   engraving passes, and the toolpath check before cutting
  posts.py         post-processors: GRBL, FluidNC, LinuxCNC, Mach3 / Mach4, Marlin laser
  configs.py       machine files: Klipper printer.cfg, Marlin Configuration.h (thermal protection checked), slicer
                   profiles (PrusaSlicer .ini, Cura .inst.cfg / .curaprofile, OrcaSlicer .json), LinuxCNC tool tables
  workshop.py      the user's machines (make / model / sizes / controller), filament and resin inventory and the
                   maintenance calendar, per user in CarlEgid's data folder
  machines.py      printers and CNC controllers on the local network: OctoPrint, Moonraker (Klipper), PrusaLink
                   (status, and start / pause / resume / cancel only after the user's confirmation, by the tool)
"""


class FabricationError(ValueError):
    """A fabrication computation or file could not be done / read: the text says why (shown to the model)."""
