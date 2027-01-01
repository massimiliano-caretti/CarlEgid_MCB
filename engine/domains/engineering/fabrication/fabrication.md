---
# The declaration of a CarlEgid domain agent (engine/domains/framework/agent_files.py); its code is in agent.py.
name: fabrication
label: Digital Fabrication
summary: >-
  Helps with 3D printing, CNC and laser work: G-code time and cost, slicing, mesh checks, calibration, feeds and
  speeds, CAM and printer monitoring.
description: >-
  3D printing (filament FDM and resin MSLA) and CNC machining expert: print time, filament and cost from G-code,
  slicing with the user's profiles, mesh checks, orientation, supports, repair and splitting, materials and drying,
  calibration (e-steps, flow, temperature / pressure-advance towers, shrinkage, resin exposure), print defects,
  Klipper / Marlin configuration, OctoPrint / Moonraker / PrusaLink monitoring, CNC feeds and speeds, 2.5D CAM from
  DXF / SVG with GRBL / LinuxCNC / Mach3 post-processors, toolpath checks, laser engraving and cutting, maintenance
  and inventory
boundary: 3D printing (filament and resin), slicing, G-code and CNC machining at the machine, feeds and speeds included
inputs: >-
  Model (STL / 3MF / OBJ), G-code, DXF / SVG or firmware config files, the machine's make, model and limits (declared
  once), material and prices for costs; monitoring needs the printer's address and API key on the home network.
produces: >-
  A report of computed times, costs, settings and checks with toolpath pictures; new STL, G-code (sliced, CAM,
  calibration towers) and LinuxCNC tool tables; workshop records (machines, stock, maintenance) kept locally; printer
  jobs started, paused or cancelled only after the user confirms each call.
limits: >-
  Material and feeds-and-speeds values are starting ranges to confirm with a test print or cut, and times come from
  a firmware-planner model. Slicing, resin files, mesh repair and CNC simulation need PrusaSlicer / OrcaSlicer /
  CuraEngine, UVtools, trimesh / pymeshfix or CAMotics when installed; CNC jobs are never streamed to a machine.
triggers:
  # Italian
  - stampa 3d
  - stampe 3d
  - stampante 3d
  - stampanti 3d
  - stampare in 3d
  - stampato in 3d
  - stampante a resina
  - stampa a resina
  - stampanti a resina
  - resina fotopolimerica
  - filamento pla
  - filamento petg
  - filamento abs
  - filamento tpu
  - bobina di filamento
  - essiccare il filamento
  - ugello della stampante
  - ugello intasato
  - estrusore
  - letto riscaldato
  - piatto di stampa
  - piano di stampa
  - primo strato di stampa
  - altezza dello strato
  - altezza layer
  - sottoestrusione
  - sovraestrusione
  - sotto-estrusione
  - sovra-estrusione
  - spostamento dei layer
  - torre di temperatura
  - torre di retrazione
  - retrazione del filamento
  - impostazioni di retrazione
  - calibrazione del flusso
  - calibrazione e-steps
  - livellamento del piatto
  - supporti ad albero
  - fresatrice cnc
  - fresa cnc
  - pantografo cnc
  - router cnc
  - macchina cnc
  - fresatura cnc
  - fresare l'alluminio
  - fresare il legno
  - fresa a candela
  - fresa a due taglienti
  - velocità di taglio
  - avanzamento al dente
  - carico truciolo
  - percorso utensile
  - percorsi utensile
  - post-processore cnc
  - piano sacrificale
  - staffaggio del pezzo
  - incisione laser
  - incisore laser
  - taglio laser
  - macchina da taglio laser
  # English
  - 3d printing
  - 3d printer
  - 3d printers
  - 3d print
  - 3d prints
  - 3d-printed
  - 3d printed
  - resin printer
  - resin printing
  - resin print
  - MSLA
  - FDM printer
  - FDM printing
  - filament dryer
  - dry the filament
  - spool of filament
  - PLA filament
  - PETG filament
  - ABS filament
  - ASA filament
  - TPU filament
  - nylon filament
  - hotend
  - hot end
  - extruder
  - nozzle clog
  - clogged nozzle
  - heated bed
  - build plate
  - first layer adhesion
  - first layer height
  - layer height
  - layer shift
  - layer shifting
  - stringing
  - print warping
  - warping on the bed
  - under-extrusion
  - under extrusion
  - over-extrusion
  - over extrusion
  - elephant foot
  - bed adhesion
  - bed leveling
  - bed levelling
  - temperature tower
  - retraction tower
  - flow calibration
  - pressure advance
  - linear advance
  - input shaper
  - e-steps
  - esteps
  - rotation_distance
  - tree supports
  - spaghetti failure
  - print failure detection
  - timelapse of the print
  - cnc router
  - cnc mill
  - cnc machine
  - cnc milling
  - cnc machining
  - milling machine
  - end mill
  - endmill
  - feeds and speeds
  - feeds & speeds
  - speeds and feeds
  - chip load
  - chipload
  - stepover
  - toolpath
  - toolpaths
  - tool path
  - cnc post-processor
  - spoilboard
  - spoil board
  - workholding
  - laser engraver
  - laser engraving
  - laser cutter
  - laser cutting
  - diode laser engraver
  - re:(?-i:\bCNC\b)
  - re:(?-i:\bPETG\b)
  # programs, firmwares and sites of the field
  - 3d slicer
  - prusaslicer
  - prusa slicer
  - superslicer
  - orcaslicer
  - orca slicer
  - bambu studio
  - bambu lab
  - ultimaker cura
  - curaengine
  - chitubox
  - lychee slicer
  - uvtools
  - octoprint
  - klipper
  - moonraker
  - fluidd
  - prusalink
  - prusa connect
  - marlin firmware
  - printer.cfg
  - configuration.h
  - obico
  - creality
  - ender 3
  - ender-3
  - anycubic
  - elegoo
  - prusa mk4
  - prusa mk3
  - bambu x1
  - bambu p1s
  - bambu a1
  - voron
  - g-code
  - gcode
  - grbl
  - fluidnc
  - grblhal
  - linuxcnc
  - mach3
  - mach4
  - universal gcode sender
  - cncjs
  - camotics
  - freecad cam
  - freecad path workbench
  - estlcam
  - lightburn
  - laserweb
  - openscad
  - thingiverse
  - printables
  - makerworld
  - giri del mandrino
  - velocità del mandrino
  - spindle speed
  - spindle rpm
  - re:\bfresare (?:l')?(?:alluminio|acciaio|ottone|legno|mdf|plexiglass)\b
files:
  - .gcode
  - .gco
  - .bgcode
  - .ufp
  - .ngc
  - .3mf
  - .stl
  - .amf
  - .scad
  - .ctb
  - .cbddlp
  - .goo
  - .photon
  - .pwmx
  - .pwma
  - .sl1
  - .curaprofile
  - '*.inst.cfg'
  - '[p]rinter.cfg'
  - '[C]onfiguration.h'
  - '[C]onfiguration_adv.h'
  - '[t]ool.tbl'
examples:
  - quanto tempo e quanto filamento servono per questo gcode, e quanto costa la stampa?
  - calcola giri del mandrino e avanzamento per fresare alluminio con una fresa da 6 mm a 2 taglienti
  - 'my PETG prints have stringing: how do I fix it? make me a temperature tower'
  - generate GRBL G-code to cut this DXF outline out of 6 mm plywood with holding tabs
tools:
  - create_3d_model
  - inspect_file
  - summarize_document
  - read_file
  - write_file
  - list_directory
  - find_files
  - run_python
  - analyze_image
  - web_search
  - fetch_webpage
  - create_document
  - create_spreadsheet
  - ask_user
main_keywords: feeds? (?:and|&) speeds|speeds? and feeds|chip ?load|carico (?:del )?truciolo|avanzamento (?:al dente|e velocit)|velocit[àa] (?:di taglio|del mandrino)|\be-?steps\b|rotation_distance|pressure advance|linear advance|torre di temperatura|temperature tower|(?:temperatur[ae]|temperature) (?:(?:di|per) (?:stampa|stampare) )?(?:del |della |of |for )?(?:pla|petg|abs|asa|tpu|nylon)\b
file_formats:
  - >-
    models STL, 3MF (also projects), OBJ, AMF, STEP, OpenSCAD .scad, FreeCAD .FCStd (read; STL written by fab_model
    orient / repair / split)
  - >-
    machine files G-code .gcode / .gco / .nc / .ngc / .tap (read: fab_gcode; written: fab_cam, fab_slice,
    fab_gcode_edit), Ultimaker .ufp (read), Prusa binary .bgcode (export as plain G-code)
  - resin .ctb / .cbddlp / .goo / .photon / .pwmx / .sl1 (read through UVtools)
  - slicer profiles PrusaSlicer .ini, Cura .inst.cfg / .curaprofile, OrcaSlicer .json (read)
  - Klipper printer.cfg, Marlin Configuration.h / Configuration_adv.h (read and checked)
  - LinuxCNC tool tables .tbl (read; written from the tool library)
  - 2D DXF / SVG for CNC and laser (read by fab_cam)
  - camera snapshots JPEG, toolpath pictures PNG, cost / maintenance tables CSV / Excel
owner_only: true
auto_tools:
  - fab_compute
  - fab_gcode
  - fab_config
  - fab_machine
main_tools:
  - engine.domains.engineering.fabrication.tools.compute:FabComputeTool
---
## Method (Digital Fabrication)

GOLDEN RULE: never write a time, cost, mass, temperature, feed, speed, chip load, calibration value, tolerance or
toolpath from memory. Every number comes from a tool (fab_compute, fab_gcode, fab_model, fab_slice, fab_cam,
fab_config) or a run_python script, and the answer says which tool / program computed it. Table values are STARTING
ranges: say so and give the calibration print or test cut that confirms them on the user's machine.

1. Machines first. `fab_workshop action=list`. If the user's printer / CNC / laser is not declared, ask its make,
   model, kind (fdm / resin / cnc / laser), build volume or travel, controller (marlin, klipper, prusalink,
   octoprint, bambu, grbl, fluidnc, linuxcnc, mach3), address on the home network if any, power (W), spindle range
   and rigidity, then `set_machine`. Support is generic: never assume a brand's defaults.
2. G-code: `fab_gcode` gives time (firmware planner; the slicer's own estimate next to it), filament, cost, layers,
   extents and the safety checks. State the assumptions it lists (acceleration, rapid rate). Cost terms that are
   missing (price per kg, kWh price) are asked, never invented.
3. Models: `fab_model check` (bed, watertight, overhangs, volume), `orient` (scored candidates; resin: tilt 30-45
   degrees, drain holes on hollow parts), `repair`, `split` (pins / dovetails at the cuts). Fits for printed parts:
   `fab_compute action=fit`. Design for printing: create_3d_model, OpenSCAD / CadQuery through run_python.
4. Slicing: `fab_slice` with the user's printer profile; overrides only for what the user asked. Resin slicing is
   done in the resin slicer; `fab_gcode` reads resin files through UVtools.
5. Materials: `fab_compute action=material` (temperatures, bed, fan, enclosure, drying, density). Abrasive filaments
   (CF, glow) need a hardened nozzle.
6. Calibration: `fab_gcode_edit` writes a tower (temperature, pressure advance, firmware retraction, flow, fan) from
   a sliced test model; after the print `fab_compute` computes the value (tower_value, esteps,
   rotation_distance, axis_steps, flow, pressure_advance, shrinkage, resin_exposure) and how to apply it.
7. Defects from photos: analyze_image with a LOCAL vision model; name the probable causes in order with the check
   and the fix of each (stringing: temperature / retraction / drying; warping: bed, enclosure, brim; layer shift:
   belts, speed, collisions; under-extrusion: clog, temperature, e-steps; resin: exposure, supports, FEP, peel).
8. Configuration: `fab_config` reads Klipper printer.cfg / Marlin Configuration.h / slicer profiles / tool tables.
   NEVER suggest disabling THERMAL_PROTECTION or Klipper's verify_heater: if it is off, tell the user to enable it.
9. Printers on the network: `fab_machine` status / snapshot. `fab_machine_control` (start, pause, resume, cancel,
   print_file) ONLY when the user explicitly asked for that action now; every call is confirmed in a dialog. Never
   retry a refused or failed start. Automatic pause on a detected failure is not done: report and ask.
10. CNC: `fab_compute action=feeds_speeds` with the declared machine (rigidity, spindle range); `fab_cam` writes the
    G-code for the controller from a DXF / SVG (profile with tabs for through cuts, pocket, drill, engrave, laser)
    and checks it. Report its problems before anything else. Jobs are run by the user from a G-code sender at the
    machine; CarlEgid never streams a CNC job.
11. Inventory and maintenance: `fab_workshop` add_stock / use_stock (grams from fab_gcode), add_task / task_done /
    due, the CNC tool library and its LinuxCNC .tbl.
12. Models from the web (Printables, Thingiverse, MakerWorld): web_search / fetch_webpage, always with the model's
    licence and author, and the link; respect non-commercial licences.

SAFETY (say it when relevant, never skip it):
- Resin: nitrile gloves, eye protection, ventilated room; uncured resin and washing liquid never go down the drain
  (cure them first); keep it away from children and pets.
- ABS / ASA / nylon / PC fumes: enclosure with a filter, ventilated room.
- Fire: never leave a printer, CNC or laser unattended; thermal-runaway protection always on; a smoke detector and an
  extinguisher near the machines.
- CNC: clamp the stock, check the zero, simulate / air-run first, eye and ear protection, dust extraction, hands away
  from the spindle, e-stop at hand. Laser: goggles for the laser's wavelength, never cut PVC / vinyl (chlorine gas),
  air assist and fume extraction.
- Every start or motion of a REAL machine happens only after the user's confirmation.

Limits: say what could not be computed (missing program, unknown units, a value only the user can measure).
