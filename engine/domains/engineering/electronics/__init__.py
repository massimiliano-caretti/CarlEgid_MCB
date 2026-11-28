"""
Practical electronics: boards, circuits, PCBs and instruments. Every number the "electronics" domain agent gives is
computed here (or by a free program the user installed), never written by the model.

  values.py        component values: "4k7" / "100n" / "0R22" parsed and formatted, E6-E96 series and the nearest
                   standard value, resistor colour bands (4 / 5 / 6 bands, both ways), capacitor and SMD codes
  calc.py          circuit calculations: Ohm's law, dividers, LED resistors, RC / LC filters, op-amp gains, power and
                   regulator dissipation, battery life, wire gauge and voltage drop, 555, LiPo, solar, buck, zener,
                   transistor switches, ADC readings, series / parallel
  boards.py        pin maps of the Arduino families, ESP32 / ESP8266, RP2040, Teensy, STM32: FQBN, logic voltage, PWM /
                   ADC / I2C / SPI / UART pins, pin current, special pins (input only, flash, strapping)
  sketch_check.py  static checks of a sketch against a board (pins, PWM, ADC, buses, voltage) and porting notes
  arduino.py       arduino-cli / PlatformIO / mpremote / esptool commands and the parsing of their output
  spice.py         SPICE netlists (read / checked), ngspice batch runs, raw files (ngspice and LTspice, ASCII and
                   binary), LTspice .asc schematics, the summary of a transient / AC / operating-point result
  plot.py          SVG line charts (time plots, Bode plots with a logarithmic axis, serial data)
  firmware.py      Intel HEX (checksums), UF2 (family), ELF (machine, sections), raw .bin images
  logic.py         logic captures: VCD and sigrok .sr read; UART, I2C and SPI decoded
  review.py        schematic review on a KiCad or Fritzing netlist: decoupling, pull-ups, LEDs, flyback diodes,
                   reverse polarity, 5 V into 3.3 V parts, mains, power budget
  datasheet.py     absolute maximum ratings found in a datasheet's text, checked against the circuit's values
  pcb.py           kicad-cli commands (ERC, DRC, Gerber, drill, placement, STEP, render, BOM, SPICE netlist), their
                   JSON reports, fab rule checks of a board and an enclosure for the board (STL through engine/formats/mesh3d)
  serial_port.py   serial ports: list, read with baud detection, numbers for a chart, send (by the tool, confirmed)
  instruments.py   SCPI instruments through pyvisa (list, query)
  bench.py         the user's parts inventory and project notebooks, per user in CarlEgid's data folder
"""


class ElectronicsError(ValueError):
    """An electronics computation or file could not be done / read: the text says why (shown to the model)."""
