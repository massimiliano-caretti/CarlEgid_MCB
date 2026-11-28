"""
Schematic review: rules of good practice checked on the netlist of a KiCad schematic (engine/formats/cad/kicad/) or a
Fritzing sketch (engine/formats/fritzing), so the findings come from the connections actually drawn, not from a reading of
the picture.

Rules (each finding names its rule, its parts and nets):
  led_resistor        an LED (or a chain of LEDs) with no resistor in its path
  decoupling          an IC / microcontroller chip on a supply net with no capacitor from that net to ground
  i2c_pullups         SDA / SCL without a resistor to a supply (modules often carry them: confirm)
  floating_input      an input pin connected to nothing (KiCad pin types)
  reverse_polarity    a supply coming in from a connector / battery with no diode, MOSFET or fuse on that net
  flyback             a relay, motor or solenoid with no diode across its terminals
  pin_drives_load     a relay / motor / solenoid wired straight to a microcontroller pin
  five_volt_into_3v3  a 5 V net on a pin of a 3.3 V part that is not its 5 V / VIN input
  mains               nets or parts that look like mains (230 V / 110 V AC): strong warning
  grounds             several ground nets never joined
The power budget adds the currents given per part on each supply net and compares them with what the supply gives.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from engine.domains.engineering.electronics import ElectronicsError

POWER_NET = re.compile(r"^(?:\+?\d+(?:[.,]\d+)?V\d*|\+?\d+V\d+|VCC\w*|VDD\w*|V\+|VIN|VBAT\w*|VBUS|VSYS|3V3|5V0?|"
                       r"\+3\.3V|\+5V|\+12V|\+24V|VUSB|RAW|IOREF)$", re.I)
GROUND_NET = re.compile(r"^(?:GND\w*|\w*GND|VSS\w*|0V|COM|EARTH|PE)$", re.I)
MAINS = re.compile(r"(?:^|[^\d])(?:230|220|240|110|115|120)\s?V(?:AC)?\b|\bmains\b|\bVAC\b|\bAC_?(?:L|N|IN|LINE)\b|"
                   r"\bLINE\b|\bNEUTRAL\b|\brete elettrica\b", re.I)
FIVE_VOLT = re.compile(r"^\+?5(?:[.,]0)?V\d*$|^5V0$|^VBUS$|^VUSB$", re.I)
FIVE_VOLT_INPUTS = re.compile(r"^(?:5V|\+5V|VIN|VBUS|VUSB|USB|RAW|VSYS|VCC_?IN|VIN\d*)$", re.I)
THREE_VOLT_PARTS = re.compile(r"esp32|esp8266|esp-?\d\d|rp2040|pico|nano ?33|samd|stm32|teensy|nrf52|wemos|nodemcu|"
                              r"raspberry ?pi|bme280|bmp280|mpu-?6050|sd ?card", re.I)
MCU = re.compile(r"arduino|esp32|esp8266|atmega|attiny|rp2040|\bpico\b|stm32|teensy|samd|nrf52|nodemcu|wemos|"
                 r"microcontroller|\bmcu\b", re.I)
MODULE = re.compile(r"arduino|nodemcu|wemos|devkit|module|breakout|\bboard\b|\bpico\b|raspberry", re.I)
INDUCTIVE = re.compile(r"relay|rel[eè]\b|motor|motore|solenoid|solenoide|elettrovalvola|valve|buzzer \(magnetic\)", re.I)


@dataclass
class Part:
    ref: str
    value: str
    kind: str
    description: str = ""
    pins: dict[str, tuple[str, str]] = field(default_factory=dict)     # pin id -> (pin name, net)


@dataclass
class Circuit:
    source: str
    parts: dict[str, Part] = field(default_factory=dict)
    nets: dict[str, list[tuple[str, str, str]]] = field(default_factory=dict)   # net -> (ref, pin id, pin name)
    floating_inputs: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def net_parts(self, net: str) -> set[str]:
        return {ref for ref, _pin, _name in self.nets.get(net, [])}

    def nets_of(self, ref: str) -> set[str]:
        return {net for _name, net in self.parts[ref].pins.values() if net}


def classify(ref: str, text: str) -> str:
    """Kind of a part from its reference and its value / library / title text."""
    prefix = re.match(r"[A-Za-z]+", ref or "")
    letters = prefix.group(0).upper() if prefix else ""
    if "led" in text.lower() or letters == "LED":
        return "led"
    if MCU.search(text):
        return "module" if MODULE.search(text) or letters in ("A", "J", "M", "MOD") else "mcu"
    if INDUCTIVE.search(text) or letters in ("K", "RLY"):
        return "inductive"
    if letters in ("R", "RN", "RV", "POT") or re.search(r"\bresist", text, re.I):
        return "resistor"
    if letters == "C" or re.search(r"\bcapacit|condensator", text, re.I):
        return "capacitor"
    if letters == "D" or re.search(r"\bdiode|\bzener|\bschottky", text, re.I):
        return "diode"
    if letters == "Q" or re.search(r"transistor|mosfet|\bbjt\b", text, re.I):
        return "transistor"
    if letters in ("F", "FU", "PTC") or re.search(r"\bfuse|polyfuse", text, re.I):
        return "fuse"
    if letters in ("J", "P", "CN", "X", "BT", "CON") or re.search(r"connector|jack|header|battery|batteria|"
                                                                   r"terminal|usb", text, re.I):
        return "connector"
    if letters == "M" and re.search(r"motor", text, re.I):
        return "inductive"
    if letters in ("L",):
        return "inductor"
    if letters in ("U", "IC"):
        return "ic"
    if letters in ("SW", "S", "BTN"):
        return "switch"
    return "other"


# --------------------------------------------------------------------------- #
# Netlists from the files
# --------------------------------------------------------------------------- #

def from_kicad(path: Path) -> Circuit:
    from engine.formats.cad import kicad

    doc = kicad.load(path)
    if doc.kind != "schematic":
        raise ElectronicsError("the review reads KiCad schematics (.kicad_sch); boards: elx_pcb drc")
    sch = kicad.read_schematic(doc)
    nets, unconnected, _full = kicad.schematic_nets(sch)
    circuit = Circuit(source=f"KiCad schematic {path.name}")
    for component in sch.parts():
        text = " ".join([component.value, component.lib_id, component.properties.get("Description", "")])
        circuit.parts.setdefault(component.ref, Part(component.ref, component.value,
                                                     classify(component.ref, text), component.lib_id))
    for net in nets:
        members = []
        for pin in net.pins:
            members.append((pin.ref, pin.number, pin.name if pin.name not in ("~", "") else pin.number))
            part = circuit.parts.get(pin.ref)
            if part is not None:
                part.pins[pin.number] = (members[-1][2], net.name)
        circuit.nets[net.name] = members
    for pin in unconnected:
        part = circuit.parts.get(pin.ref)
        if part is not None:
            part.pins.setdefault(pin.number, (pin.name, ""))
        if pin.electrical in ("input", "bidirectional") and not pin.hidden:
            circuit.floating_inputs.append(f"{pin.ref}.{pin.number}" + (f" ({pin.name})" if pin.name not in
                                                                         ("~", "", pin.number) else ""))
    return circuit


def _fritzing_net_name(names: list[str], number: int) -> str:
    for name in names:
        cleaned = name.strip().upper().replace(" ", "")
        if GROUND_NET.match(cleaned):
            return "GND"
    for name in names:
        cleaned = name.strip().upper().replace(" ", "").replace("3.3V", "3V3")
        if POWER_NET.match(cleaned):
            return cleaned
    return f"Net-{number}"


def from_fritzing(path: Path) -> Circuit:
    from engine.formats.fritzing.sketch import load_sketch, netlist, part_properties

    sketch, _container = load_sketch(path)
    views = netlist(sketch)
    view = "schematic" if views["schematic"].nets and len(views["schematic"].nets) >= len(views["breadboard"].nets) \
        else "breadboard"
    circuit = Circuit(source=f"Fritzing sketch {path.name} ({view} view)")
    for instance in sketch.parts():
        definition = sketch.definition(instance)
        properties = part_properties(sketch, instance)
        value = properties.get("resistance") or properties.get("capacitance") or properties.get("color") or \
            properties.get("type") or ""
        text = " ".join([instance.title, instance.module, definition.title if definition else "",
                         properties.get("family", ""), value])
        ref = instance.title or instance.index
        circuit.parts[ref] = Part(ref, value, classify(ref, text), definition.title if definition else instance.module)
    used: dict[str, int] = {}
    for number, net in enumerate(views[view].nets, 1):
        members, names = [], []
        for index, cid in net:
            instance = sketch.by_index.get(index)
            if instance is None or instance.kind != "part":
                continue
            definition = sketch.definition(instance)
            connector = definition.connectors.get(cid) if definition else None
            pin_name = connector.name if connector and connector.name else cid
            members.append((instance.title or index, cid, pin_name))
            names.append(pin_name)
        if len(members) < 2:
            continue
        name = _fritzing_net_name(names, number)
        if name in used and not name.startswith("Net-"):
            used[name] += 1
            name = name if name == "GND" else f"{name}#{used[name]}"
        used.setdefault(name, 1)
        circuit.nets.setdefault(name, []).extend(members)
        for ref, cid, pin_name in members:
            part = circuit.parts.get(ref)
            if part is not None:
                part.pins[cid] = (pin_name, name)
    circuit.notes.append("Fritzing nets are named from the connector names on them (GND, 5V...); pin types are "
                         "not in Fritzing parts, so floating inputs are not checked")
    return circuit


def load(path: Path) -> Circuit:
    suffix = path.suffix.lower()
    if suffix in (".kicad_sch",):
        return from_kicad(path)
    if suffix in (".fzz", ".fz"):
        return from_fritzing(path)
    raise ElectronicsError("schematic review: a KiCad .kicad_sch or a Fritzing .fzz / .fz")


# --------------------------------------------------------------------------- #
# Rules
# --------------------------------------------------------------------------- #

def _is_power(net: str) -> bool:
    return bool(POWER_NET.match(net.replace(" ", "")))


def _is_ground(net: str) -> bool:
    return bool(GROUND_NET.match(net.replace(" ", "")))


def review(circuit: Circuit, loads_ma: dict | None = None, supplies_ma: dict | None = None) -> dict:
    findings: list[dict] = []

    def add(level: str, rule: str, text: str) -> None:
        findings.append({"level": level, "rule": rule, "text": text})

    parts = circuit.parts
    kinds = {ref: part.kind for ref, part in parts.items()}

    # LEDs: follow chains of LEDs / diodes; a resistor anywhere on the chain's nets is enough
    seen_leds: set[str] = set()
    for ref, kind in kinds.items():
        if kind != "led" or ref in seen_leds or not circuit.nets_of(ref):
            continue
        chain, nets, queue = {ref}, set(), [ref]
        while queue:
            current = queue.pop()
            for net in circuit.nets_of(current):
                nets.add(net)
                for other in circuit.net_parts(net):
                    if kinds.get(other) == "led" and other not in chain and len(circuit.net_parts(net)) == 2:
                        chain.add(other)
                        queue.append(other)
        seen_leds |= chain
        # only the chain's own signal nets: a resistor elsewhere on VCC / GND limits nothing (review 2026-10-29)
        if not any(kinds.get(other) in ("resistor", "transistor", "ic") for net in nets
                   if not _is_power(net) and not _is_ground(net) for other in circuit.net_parts(net)):
            add("error", "led_resistor", f"{', '.join(sorted(chain))}: LED without a series resistor (nets "
                                         f"{', '.join(sorted(nets))}): the LED and the pin driving it can burn")

    ground_nets = [net for net in circuit.nets if _is_ground(net)]
    power_nets = [net for net in circuit.nets if _is_power(net)]

    # Decoupling capacitors
    decoupled = set()
    for ref, kind in kinds.items():
        if kind != "capacitor":
            continue
        nets = circuit.nets_of(ref)
        if any(_is_ground(n) for n in nets):
            decoupled |= {n for n in nets if _is_power(n)}
    for ref, kind in kinds.items():
        if kind not in ("ic", "mcu"):
            continue
        for net in sorted(n for n in circuit.nets_of(ref) if _is_power(n)):
            if net not in decoupled:
                add("warning", "decoupling", f"{ref} ({parts[ref].value}): no capacitor from {net} to ground "
                                             "(100 nF close to each supply pin, plus a bulk capacitor on the rail)")

    # I2C pull-ups
    for line in ("SDA", "SCL"):
        nets = {net for net, members in circuit.nets.items()
                if re.search(rf"\b{line}\b", net, re.I) or any(re.search(rf"(?:^|[/_ ]){line}(?:$|[/_ \d])",
                                                                         name, re.I) for _r, _p, name in members)}
        for net in sorted(nets):
            pulled = any(kinds.get(ref) == "resistor" and any(_is_power(n) for n in circuit.nets_of(ref))
                         for ref in circuit.net_parts(net))
            if not pulled:
                modules = [ref for ref in circuit.net_parts(net) if kinds.get(ref) == "module"]
                add("warning" if not modules else "note", "i2c_pullups",
                    f"{line} (net {net}): no pull-up resistor to the supply (typically 4.7 kΩ"
                    + (f"; {', '.join(modules)} may carry them on board: check" if modules else "") + ")")

    # Floating inputs
    for pin in circuit.floating_inputs[:30]:
        add("error", "floating_input", f"input pin {pin} is connected to nothing: tie it to a defined level "
                                       "(pull-up / pull-down) or mark it as not connected")

    # Reverse polarity
    protected_kinds = ("diode", "transistor", "fuse")
    for net in power_nets:
        sources = [ref for ref in circuit.net_parts(net) if kinds.get(ref) == "connector"]
        consumers = [ref for ref in circuit.net_parts(net) if kinds.get(ref) in ("ic", "mcu", "module")]
        if sources and consumers and not any(kinds.get(ref) in protected_kinds for ref in circuit.net_parts(net)):
            add("note", "reverse_polarity", f"{net} comes in from {', '.join(sorted(sources))} with no "
                                            "reverse-polarity protection (series diode / P-MOSFET) or fuse")

    # Inductive loads
    for ref, kind in kinds.items():
        if kind != "inductive":
            continue
        nets = circuit.nets_of(ref)
        if len(nets) >= 2:
            has_diode = any(kinds.get(other) == "diode" and len(circuit.nets_of(other) & nets) >= 2
                            for net in nets for other in circuit.net_parts(net) if other != ref)
            if not has_diode:
                add("error", "flyback", f"{ref} ({parts[ref].value or parts[ref].description}): no flyback diode "
                                        "across it: switching it off makes a voltage spike that kills the driver")
        for net in nets:
            if _is_power(net) or _is_ground(net):
                continue
            drivers = [other for other in circuit.net_parts(net) if kinds.get(other) in ("mcu", "module")]
            if drivers:
                add("error", "pin_drives_load", f"{ref} is wired straight to {', '.join(drivers)} (net {net}): a "
                                                "pin cannot power a relay / motor; use a transistor or MOSFET "
                                                "driver (or a driver module) with a flyback diode")

    # 5 V into a 3.3 V part
    for ref, part in parts.items():
        text = f"{part.value} {part.description} {ref}"
        if not THREE_VOLT_PARTS.search(text):
            continue
        for _pin, (name, net) in part.pins.items():
            if net and FIVE_VOLT.match(net.replace(" ", "")) and not FIVE_VOLT_INPUTS.match(name.replace(" ", "")):
                add("error", "five_volt_into_3v3", f"{ref} ({part.value or part.description}) pin {name} is on "
                                                   f"{net}: a 3.3 V part is damaged by 5 V; use a level shifter "
                                                   "or a divider")

    # Mains
    mains_nets = [net for net in circuit.nets if MAINS.search(net)]
    mains_parts = [ref for ref, part in parts.items() if MAINS.search(f"{part.value} {part.description}")]
    if mains_nets or mains_parts:
        add("danger", "mains", "MAINS VOLTAGE in this circuit (" + ", ".join(mains_nets + mains_parts) + "): it can "
                               "kill. Use only certified modules (enclosed power supplies, certified relay boards "
                               "with proper isolation), never work on it powered, and have mains wiring done by a "
                               "qualified electrician")

    # Grounds
    if len(ground_nets) > 1:
        add("note", "grounds", "separate ground nets: " + ", ".join(sorted(ground_nets)) + " - they must be joined "
                               "somewhere (a common ground) unless the isolation is intended")

    result = {"source": circuit.source, "parts": len(parts), "nets": len(circuit.nets),
              "kinds": {kind: sorted(ref for ref, k in kinds.items() if k == kind) for kind in sorted(set(kinds.values()))},
              "power_nets": sorted(power_nets), "ground_nets": sorted(ground_nets),
              "findings": sorted(findings, key=lambda f: ({"danger": 0, "error": 1, "warning": 2, "note": 3}[f["level"]],
                                                          f["rule"])),
              "notes": circuit.notes}
    if loads_ma:
        result["power_budget"] = power_budget(circuit, loads_ma, supplies_ma or {})
    return result


def power_budget(circuit: Circuit, loads_ma: dict, supplies_ma: dict) -> dict:
    """Sum of the given part currents on each supply net, against what each supply can give."""
    rails: dict[str, dict] = {}
    unknown = []
    for ref, current in loads_ma.items():
        if ref not in circuit.parts:
            unknown.append(ref)
            continue
        pins = circuit.parts[ref].pins.values()
        # the net of a supply pin (VCC, 3V3, VIN...) first: a signal pin wrongly on a rail is not the supply
        nets = sorted({net for name, net in pins if net and _is_power(net) and _is_power(name)}) or \
            sorted({net for _name, net in pins if net and _is_power(net)}) or ["(no supply net found)"]
        rail = rails.setdefault(nets[0], {"parts": {}, "total_ma": 0.0})
        rail["parts"][ref] = float(current)
        rail["total_ma"] = round(rail["total_ma"] + float(current), 3)
    for net, rail in rails.items():
        available = supplies_ma.get(net)
        if available is not None and float(available) <= 0:      # no division by zero (review 2026-10-29)
            rail.update({"available_ma": float(available), "margin_pct": None, "ok": False,
                         "warning": "the supply gives no current: check the value given for this rail"})
        elif available is not None:
            rail["available_ma"] = float(available)
            rail["margin_pct"] = round((float(available) - rail["total_ma"]) / float(available) * 100, 1)
            rail["ok"] = rail["total_ma"] <= float(available) * 0.8
            if not rail["ok"]:
                rail["warning"] = "over 80 % of the supply: choose a bigger supply / regulator"
    return {"rails": rails, "unknown_parts": unknown}
