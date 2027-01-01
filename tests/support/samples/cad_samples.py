"""
Small KiCad / Gerber / Excellon files written by hand for the tests of engine/formats/cad (no KiCad needed).
"""

from __future__ import annotations

from pathlib import Path

R_SYMBOL = '''(symbol "{name}" (pin_numbers hide) (pin_names (offset 0)) (in_bom yes) (on_board yes)
      (property "Reference" "R" (at 2.032 0 90) (effects (font (size 1.27 1.27))))
      (property "Value" "R" (at 0 0 90) (effects (font (size 1.27 1.27))))
      (property "Footprint" "" (at -1.778 0 90) (effects (font (size 1.27 1.27)) hide))
      (property "Datasheet" "~" (at 0 0 0) (effects (font (size 1.27 1.27)) hide))
      (symbol "R_0_1"
        (rectangle (start -1.016 -2.54) (end 1.016 2.54) (stroke (width 0.254) (type default)) (fill (type none)))
      )
      (symbol "R_1_1"
        (pin passive line (at 0 3.81 270) (length 1.27) (name "~" (effects (font (size 1.27 1.27)))) (number "1" (effects (font (size 1.27 1.27)))))
        (pin passive line (at 0 -3.81 90) (length 1.27) (name "~" (effects (font (size 1.27 1.27)))) (number "2" (effects (font (size 1.27 1.27)))))
      )
    )'''

LED_SYMBOL = '''(symbol "{name}" (pin_numbers hide) (in_bom yes) (on_board yes)
      (property "Reference" "D" (at 0 2.54 0) (effects (font (size 1.27 1.27))))
      (property "Value" "LED" (at 0 -2.54 0) (effects (font (size 1.27 1.27))))
      (property "Footprint" "" (at 0 0 0) (effects (font (size 1.27 1.27)) hide))
      (symbol "LED_0_1"
        (polyline (pts (xy -1.27 -1.27) (xy -1.27 1.27)) (stroke (width 0.254) (type default)) (fill (type none)))
      )
      (symbol "LED_1_1"
        (pin passive line (at -3.81 0 0) (length 2.54) (name "K" (effects (font (size 1.27 1.27)))) (number "1" (effects (font (size 1.27 1.27)))))
        (pin passive line (at 3.81 0 180) (length 2.54) (name "A" (effects (font (size 1.27 1.27)))) (number "2" (effects (font (size 1.27 1.27)))))
      )
    )'''

GND_SYMBOL = '''(symbol "{name}" (power) (pin_names (offset 0)) (in_bom yes) (on_board yes)
      (property "Reference" "#PWR" (at 0 -6.35 0) (effects (font (size 1.27 1.27)) hide))
      (property "Value" "GND" (at 0 -3.81 0) (effects (font (size 1.27 1.27))))
      (symbol "GND_0_1"
        (polyline (pts (xy 0 0) (xy 0 -1.27) (xy 1.27 -1.27) (xy 0 -2.54) (xy -1.27 -1.27) (xy 0 -1.27)) (stroke (width 0) (type default)) (fill (type none)))
      )
      (symbol "GND_1_1"
        (pin power_in line (at 0 0 270) (length 0) hide (name "GND" (effects (font (size 1.27 1.27)))) (number "1" (effects (font (size 1.27 1.27)))))
      )
    )'''


def symbol_instance(lib_id, ref, value, x, y, footprint="", uuid="00000000-0000-0000-0000-000000000001",
                    pins=("1", "2")):
    pin_lines = " ".join(f'(pin "{p}" (uuid "{uuid[:-1]}{n}"))' for n, p in enumerate(pins))
    return f'''  (symbol (lib_id "{lib_id}") (at {x} {y} 0) (unit 1)
    (in_bom yes) (on_board yes) (dnp no)
    (uuid "{uuid}")
    (property "Reference" "{ref}" (at {x + 2} {y} 0) (effects (font (size 1.27 1.27))))
    (property "Value" "{value}" (at {x + 2} {y + 2} 0) (effects (font (size 1.27 1.27))))
    (property "Footprint" "{footprint}" (at {x} {y} 0) (effects (font (size 1.27 1.27)) (hide yes)))
    {pin_lines}
    (instances (project "blink" (path "/aaaaaaaa-0000-0000-0000-000000000000" (reference "{ref}") (unit 1))))
  )'''


def blink_schematic() -> str:
    """R1 (Device:R at 100,50) -- wire -- D1 (Device:LED at 110,53.81) -- GND; label VCC on R1.1."""
    return f'''(kicad_sch (version 20231120) (generator "eeschema") (generator_version "8.0")
  (uuid "aaaaaaaa-0000-0000-0000-000000000000")
  (paper "A4")
  (title_block (title "Blink"))
  (lib_symbols
    {R_SYMBOL.format(name="Device:R")}
    {LED_SYMBOL.format(name="Device:LED")}
    {GND_SYMBOL.format(name="power:GND")}
  )
  (wire (pts (xy 100 53.81) (xy 106.19 53.81)) (stroke (width 0) (type default)) (uuid "bbbbbbbb-0000-0000-0000-000000000001"))
  (label "VCC" (at 100 46.19 0) (effects (font (size 1.27 1.27)) (justify left bottom)) (uuid "bbbbbbbb-0000-0000-0000-000000000002"))
{symbol_instance("Device:R", "R1", "330", 100, 50, "Resistor_SMD:R_0603_1608Metric", "cccccccc-0000-0000-0000-000000000001")}
{symbol_instance("Device:LED", "D1", "red", 110, 53.81, "", "cccccccc-0000-0000-0000-000000000002")}
{symbol_instance("power:GND", "#PWR01", "GND", 113.81, 53.81, "", "cccccccc-0000-0000-0000-000000000003", pins=("1",))}
  (sheet_instances (path "/" (page "1")))
)
'''


def symbol_library() -> str:
    return f'''(kicad_symbol_lib (version 20231120) (generator "kicad_symbol_editor")
  {R_SYMBOL.format(name="R")}
  {LED_SYMBOL.format(name="LED")}
  (symbol "R_Small" (extends "R")
    (property "Reference" "R" (at 0 0 0) (effects (font (size 1.27 1.27))))
    (property "Value" "R_Small" (at 0 0 0) (effects (font (size 1.27 1.27))))
    (property "Description" "Small resistor" (at 0 0 0) (effects (font (size 1.27 1.27)) hide))
  )
)
'''


def board() -> str:
    """A 50 x 30 mm board, R1 and D1 with three nets, one track, one via, a GND zone."""
    return '''(kicad_pcb (version 20240108) (generator "pcbnew") (generator_version "8.0")
  (general (thickness 1.6) (legacy_teardrops no))
  (paper "A4")
  (layers
    (0 "F.Cu" signal)
    (31 "B.Cu" signal)
    (36 "B.SilkS" user "B.Silkscreen")
    (37 "F.SilkS" user "F.Silkscreen")
    (44 "Edge.Cuts" user)
  )
  (net 0 "")
  (net 1 "VCC")
  (net 2 "Net-(D1-K)")
  (net 3 "GND")
  (footprint "Resistor_SMD:R_0603_1608Metric" (layer "F.Cu") (uuid "dddddddd-0000-0000-0000-000000000001")
    (at 110 60 90)
    (property "Reference" "R1" (at 0 -1.43 90) (layer "F.SilkS") (uuid "dddddddd-0000-0000-0000-000000000002") (effects (font (size 1 1) (thickness 0.15))))
    (property "Value" "330" (at 0 1.43 90) (layer "F.Fab") (uuid "dddddddd-0000-0000-0000-000000000003") (effects (font (size 1 1) (thickness 0.15))))
    (pad "1" smd roundrect (at -0.825 0 90) (size 0.8 0.95) (layers "F.Cu" "F.Paste" "F.Mask") (net 1 "VCC"))
    (pad "2" smd roundrect (at 0.825 0 90) (size 0.8 0.95) (layers "F.Cu" "F.Paste" "F.Mask") (net 2 "Net-(D1-K)"))
  )
  (footprint "LED_THT:LED_D5.0mm" (layer "F.Cu") (uuid "dddddddd-0000-0000-0000-000000000004")
    (at 120 60)
    (fp_text reference "D1" (at 1.27 -3.96) (layer "F.SilkS") (effects (font (size 1 1) (thickness 0.15))))
    (fp_text value "red" (at 1.27 3.96) (layer "F.Fab") (effects (font (size 1 1) (thickness 0.15))))
    (pad "1" thru_hole rect (at 0 0) (size 1.8 1.8) (drill 0.9) (layers "*.Cu" "*.Mask") (net 2 "Net-(D1-K)"))
    (pad "2" thru_hole circle (at 2.54 0) (size 1.8 1.8) (drill 0.9) (layers "*.Cu" "*.Mask") (net 3 "GND"))
  )
  (gr_rect (start 100 40) (end 150 70) (stroke (width 0.1) (type default)) (fill none) (layer "Edge.Cuts") (uuid "eeeeeeee-0000-0000-0000-000000000001"))
  (segment (start 110 60.825) (end 120 60) (width 0.25) (layer "F.Cu") (net 2) (uuid "eeeeeeee-0000-0000-0000-000000000002"))
  (via (at 130 50) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net 3) (uuid "eeeeeeee-0000-0000-0000-000000000003"))
  (zone (net 3) (net_name "GND") (layer "B.Cu") (uuid "eeeeeeee-0000-0000-0000-000000000004")
    (polygon (pts (xy 101 41) (xy 149 41) (xy 149 69) (xy 101 69)))
  )
)
'''


LEGACY_SCH = '''EESchema Schematic File Version 4
EELAYER 30 0
EELAYER END
$Descr A4 11693 8268
$EndDescr
$Comp
L Device:R R1
U 1 1 5F000001
P 5000 3000
F 0 "R1" H 5070 3046 50  0000 L CNN
F 1 "10k" H 5070 2955 50  0000 L CNN
F 2 "Resistor_SMD:R_0603_1608Metric" V 4930 3000 50  0001 C CNN
$EndComp
Wire Wire Line
	5000 3150 5000 3500
$EndSCHEMATC
'''

GERBER_TOP = '''%TF.GenerationSoftware,KiCad,Pcbnew,8.0.0*%
%TF.FileFunction,Copper,L1,Top*%
%FSLAX46Y46*%
G04 Gerber Fmt 4.6, Leading zero omitted, Abs format (unit mm)*
%MOMM*%
%LPD*%
G01*
%ADD10C,0.250000*%
%ADD11R,1.800000X1.800000*%
%ADD12O,1.000000X2.000000*%
%AMRoundRect*
0 Rectangle with rounded corners*
21,1,$1,$2,0,0,0*%
%ADD13RoundRect,0.8X0.95*%
D10*
X110000000Y-60825000D02*
X120000000Y-60000000D01*
D11*
X120000000Y-60000000D03*
D12*
X122540000Y-60000000D03*
D13*
X110000000Y-60000000D03*
G36*
X101000000Y-41000000D02*
X102000000Y-41000000D01*
X102000000Y-42000000D01*
X101000000Y-42000000D01*
X101000000Y-41000000D01*
G37*
M02*
'''

GERBER_OUTLINE = '''%TF.FileFunction,Profile,NP*%
%FSLAX46Y46*%
%MOMM*%
%ADD10C,0.100000*%
D10*
X100000000Y-40000000D02*
X150000000Y-40000000D01*
X150000000Y-70000000D01*
X100000000Y-70000000D01*
X100000000Y-40000000D01*
M02*
'''

GERBER_ARCS = '''%FSLAX46Y46*%
%MOMM*%
%ADD10C,0.200000*%
D10*
X10000000Y0D02*
G75*
G03*
X10000000Y0I-10000000J0D01*
G74*
G02*
X0Y-10000000I10000000J0D01*
M02*
'''

RS274D = '''G54D10*
X1000Y1000D02*
X2000Y1000D01*
M02*
'''

EXCELLON = '''M48
; DRILL file {KiCad 8.0.0} date 2026-10-09
; FORMAT={-:-/ absolute / metric / decimal}
;TYPE=PLATED
FMAT,2
METRIC
T1C0.900
T2C0.300
%
G90
G05
T1
X120.0Y-60.0
X122.54Y-60.0
T2
X130.0Y-50.0
T1
X140.0Y-50.0G85X142.0Y-50.0
M30
'''

EXCELLON_INCH_TZ = '''M48
INCH,TZ
T01C0.0350
%
T01
X04724Y-02362
M30
'''


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path
