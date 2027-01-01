"""
Static checks of an Arduino sketch (.ino / .cpp) against a board's pin map (boards.py), and porting notes between
two boards. The code is not compiled here (arduino.py does that with arduino-cli): this reads what the sketch does
with its pins and says what cannot work on the board, before anything is uploaded.

What is read: constants (#define, const / constexpr int pins, const arrays of pins), pinMode / digitalWrite /
digitalRead / analogWrite / analogRead / tone / pulseIn / attachInterrupt / ledcAttachPin / servo.attach calls,
Serial*.begin baud rates, Wire / SPI / WiFi use, the #include list. A pin held in a variable that is not a constant
is reported as "not resolved" (never guessed).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from engine.domains.engineering.electronics import ElectronicsError
from engine.domains.engineering.electronics.boards import Board

STANDARD_BAUDS = (300, 1200, 2400, 4800, 9600, 14400, 19200, 28800, 31250, 38400, 57600, 74880, 115200, 230400,
                  250000, 460800, 500000, 921600, 1000000, 2000000)
PIN_FUNCTIONS = ("pinMode", "digitalWrite", "digitalRead", "analogWrite", "analogRead", "tone", "noTone", "pulseIn",
                 "attachInterrupt", "ledcAttachPin", "ledcAttach")
_CALL = re.compile(r"\b(" + "|".join(PIN_FUNCTIONS) + r")\s*\(")
_ATTACH = re.compile(r"\b(\w+)\s*\.\s*attach\s*\(")
_BEGIN = re.compile(r"\b(Serial\d?|SerialUSB)\s*\.\s*begin\s*\(\s*([^,)]+)")
_INCLUDE = re.compile(r'#\s*include\s*[<"]([^>"]+)[>"]')
_DEFINE = re.compile(r"^[ \t]*#\s*define\s+(\w+)\s+([^\n]+?)[ \t]*$", re.M)
_CONST = re.compile(r"\b(?:static\s+)?(?:const|constexpr)\s+(?:unsigned\s+)?(?:int|byte|uint8_t|uint16_t|int8_t|short|"
                    r"long|pin_size_t|gpio_num_t|size_t|char)\s+(\w+)\s*=\s*([^;,]+)[;,]")
_PLAIN = re.compile(r"^(?:unsigned\s+)?(?:int|byte|uint8_t|uint16_t|pin_size_t|gpio_num_t)\s+(\w+)\s*=\s*([A-Za-z]*\d+)\s*;",
                    re.M)
_ARRAY = re.compile(r"\b(?:static\s+)?(?:const\s+|constexpr\s+)?(?:unsigned\s+)?(?:int|byte|uint8_t|uint16_t|"
                    r"pin_size_t)\s+(\w+)\s*\[\s*\w*\s*\]\s*=\s*\{([^}]*)\}")
OUTPUT_MODES = ("OUTPUT", "OUTPUT_OPEN_DRAIN")
AVR_ONLY_LIBRARIES = {"SoftwareSerial.h": "use a hardware Serial (Serial1 / Serial2) or the board's own "
                      "software-serial library", "avr/": "AVR registers / headers do not exist on this board",
                      "TimerOne.h": "AVR timers: use the board's timer API", "LowPower.h": "AVR sleep: use the "
                      "board's sleep API (esp_deep_sleep_start, LowPower for SAMD...)"}


@dataclass
class PinUse:
    pin: int | None
    written: str
    function: str
    line: int
    argument: str = ""


@dataclass
class SketchFacts:
    uses: list[PinUse] = field(default_factory=list)
    unresolved: list[PinUse] = field(default_factory=list)
    bauds: list[tuple[str, str, int]] = field(default_factory=list)       # (port, value, line)
    includes: list[str] = field(default_factory=list)
    wire: bool = False
    spi: bool = False
    wifi: bool = False
    serial_ports: set[str] = field(default_factory=set)
    constants: dict[str, str] = field(default_factory=dict)


def strip_comments(code: str) -> str:
    """Comments and string / char literals blanked, line breaks kept (line numbers stay right)."""
    out, i, n = [], 0, len(code)
    while i < n:
        c = code[i]
        if code.startswith("//", i):
            end = code.find("\n", i)
            end = n if end < 0 else end
            out.append(" " * (end - i))
            i = end
        elif code.startswith("/*", i):
            end = code.find("*/", i + 2)
            end = n if end < 0 else end + 2
            out.append("".join("\n" if ch == "\n" else " " for ch in code[i:end]))
            i = end
        elif c in "\"'":
            j = i + 1
            while j < n and code[j] != c and code[j] != "\n":
                j += 2 if code[j] == "\\" else 1
            out.append(c + " " * (min(j, n) - i - 1) + (c if j < n and code[j] == c else ""))
            i = j + 1 if j < n and code[j] == c else j
        else:
            out.append(c)
            i += 1
    return "".join(out)


def _arguments(text: str, start: int) -> list[str]:
    """The top-level arguments of the call whose "(" is at text[start - 1]."""
    depth, current, args, i = 0, [], [], start
    while i < len(text):
        c = text[i]
        if c == "(":
            depth += 1
        elif c == ")":
            if depth == 0:
                args.append("".join(current).strip())
                return args
            depth -= 1
        elif c == "," and depth == 0:
            args.append("".join(current).strip())
            current = []
            i += 1
            continue
        current.append(c)
        i += 1
    return [a for a in args if a]


def _line(text: str, index: int) -> int:
    return text.count("\n", 0, index) + 1


def read_sketch(code: str) -> tuple[SketchFacts, str]:
    """Facts of the sketch (board independent) and the stripped code."""
    text = strip_comments(code)
    raw_includes = _INCLUDE.findall(code)
    facts = SketchFacts(includes=list(dict.fromkeys(raw_includes)))
    for name, value in _DEFINE.findall(text):
        facts.constants.setdefault(name, value.strip())
    for name, value in _CONST.findall(text):
        facts.constants.setdefault(name, value.strip())
    for name, value in _PLAIN.findall(text):
        facts.constants.setdefault(name, value.strip())
    arrays = {name: [v.strip() for v in body.split(",") if v.strip()] for name, body in _ARRAY.findall(text)}
    facts.wire = bool(re.search(r"\bWire\d?\s*\.\s*begin\b", text)) or "Wire.h" in facts.includes
    facts.spi = bool(re.search(r"\bSPI\s*\.\s*begin\b", text)) or "SPI.h" in facts.includes
    facts.wifi = any(name in facts.includes for name in ("WiFi.h", "ESP8266WiFi.h", "WiFiNINA.h", "WiFiS3.h"))
    for match in _BEGIN.finditer(text):
        facts.serial_ports.add(match.group(1))
        facts.bauds.append((match.group(1), _resolve_text(match.group(2).strip(), facts.constants),
                            _line(text, match.start())))
    calls = [(m.group(1), m.end(), m.start()) for m in _CALL.finditer(text)]
    calls += [("servo.attach", m.end(), m.start()) for m in _ATTACH.finditer(text)
              if m.group(1) not in ("Serial", "Wire", "SPI") and not m.group(1).startswith("Serial")]
    for function, end, start in calls:
        args = _arguments(text, end)
        if not args:
            continue
        written = args[0]
        if function == "attachInterrupt":
            inner = re.match(r"digitalPinToInterrupt\s*\(\s*(.+?)\s*\)$", written)
            written = inner.group(1) if inner else f"interrupt {written}"
        argument = args[1] if len(args) > 1 else ""
        line = _line(text, start)
        array = re.match(r"(\w+)\s*\[", written)
        if array and array.group(1) in arrays:
            for item in arrays[array.group(1)]:
                facts.uses.append(PinUse(None, _resolve_text(item, facts.constants), function, line, argument))
            continue
        facts.uses.append(PinUse(None, _resolve_text(written, facts.constants), function, line,
                                 _resolve_text(argument, facts.constants)))
    return facts, text


def _resolve_text(value: str, constants: dict[str, str], depth: int = 0) -> str:
    value = value.strip().strip("()").strip()
    if value in constants and depth < 8:
        return _resolve_text(constants[value], constants, depth + 1)
    cast = re.match(r"\(?\s*(?:gpio_num_t|uint8_t|int|byte)\s*\)\s*(.+)", value)
    if cast and depth < 8:
        return _resolve_text(cast.group(1), constants, depth + 1)
    return value


def check(code: str, board: Board) -> dict:
    """The findings of a sketch on a board: errors (cannot work), warnings (risky), notes."""
    facts, _text = read_sketch(code)
    findings: list[dict] = []

    def add(level: str, line: int, text: str) -> None:
        item = {"level": level, "line": line, "text": text}
        if item not in findings:
            findings.append(item)

    modes: dict[int, str] = {}
    dynamic_mode = False
    resolved: list[PinUse] = []
    for use in facts.uses:
        pin = board.resolve(use.written)
        if pin is None:
            if re.fullmatch(r"A\d+", use.written) and board.digital:
                add("error", use.line, f"{use.function}({use.written}): {board.name} has no pin {use.written}")
                continue
            if use.function == "pinMode":
                dynamic_mode = True
            facts.unresolved.append(use)
            continue
        use.pin = pin
        resolved.append(use)
        if use.function == "pinMode":
            modes[pin] = use.argument
    pins_named = not board.digital and not board.adc
    serial_pins = set()
    if facts.serial_ports:
        for port in facts.serial_ports:
            if port in board.uart:
                serial_pins |= set(board.uart[port])
    busy = {}
    if facts.wire:
        busy.update({p: "I2C (Wire)" for p in board.i2c.values()})
    if facts.spi:
        busy.update({p: "SPI" for role, p in board.spi.items() if role != "ss"})
    for use in resolved:
        pin, function, line = use.pin, use.function, use.line
        label = f"{use.written}" + (f" (pin {pin})" if str(pin) != use.written else "")
        if pins_named:
            break
        known = pin in board.digital or pin in board.adc or pin in board.analog_only
        if not known:
            add("error", line, f"{function}({label}): this pin does not exist on the {board.name}")
            continue
        if pin in board.avoid:
            add("error", line, f"{function}({label}): this pin is wired to the flash / USB: never use it")
        digital_use = function in ("pinMode", "digitalWrite", "digitalRead", "tone", "pulseIn", "attachInterrupt")
        if pin in board.analog_only and digital_use:
            add("error", line, f"{function}({label}): this pin is an analog input only (analogRead)")
        output = function in ("digitalWrite", "analogWrite", "tone", "ledcAttachPin", "ledcAttach", "servo.attach") \
            or (function == "pinMode" and use.argument in OUTPUT_MODES)
        if pin in board.input_only and output:
            add("error", line, f"{function}({label}): GPIO {pin} is input only on the {board.name}")
        if pin in board.input_only and function == "pinMode" and use.argument in ("INPUT_PULLUP", "INPUT_PULLDOWN"):
            add("error", line, f"pinMode({label}, {use.argument}): GPIO {pin} has no internal pull resistors: "
                               "use an external resistor")
        if function == "analogWrite" and not board.has_pwm(pin):
            pwm = ", ".join(map(str, board.pwm)) if board.pwm != "all" else "any output pin"
            add("warning", line, f"analogWrite({label}): not a PWM pin on the {board.name} (the pin only goes "
                                 f"fully on / off); PWM pins: {pwm}")
        if function == "analogRead" and pin not in board.adc:
            add("error", line, f"analogRead({label}): no ADC on this pin; ADC pins: "
                               + ", ".join(f"{p}" for p in sorted(board.adc)))
        if function == "analogRead" and facts.wifi and pin in board.adc_wifi_conflict:
            adc1 = ", ".join(str(p) for p in sorted(set(board.adc) - set(board.adc_wifi_conflict)))
            add("warning", line, f"analogRead({label}): ADC2 pin, it cannot be read while WiFi is on: use an "
                                 f"ADC1 pin ({adc1} on the {board.name})")
        if function == "attachInterrupt" and board.interrupts != "all" and pin not in board.interrupts:
            add("error", line, f"attachInterrupt on {label}: not an interrupt pin; interrupt pins: "
                               + ", ".join(map(str, board.interrupts)))
        if pin in board.strapping and output:
            add("note", line, f"{label} is a boot-strapping pin: a load or pull-up on it can stop the board from "
                              "booting or uploading")
        if pin in serial_pins and (digital_use or output):
            add("warning", line, f"{function}({label}): pin used by the serial port that the sketch also opens "
                                 "(uploads and Serial output will clash)")
        if pin in busy and (digital_use or output) and function != "pinMode":
            add("warning", line, f"{function}({label}): pin used by {busy[pin]}, which the sketch also uses")
    written = {u.pin for u in resolved if u.function == "digitalWrite"}
    for pin in sorted(p for p in written if p is not None and p not in modes and not dynamic_mode):
        if pins_named or pin in board.analog_only:
            continue
        line = next(u.line for u in resolved if u.pin == pin and u.function == "digitalWrite")
        add("note", line, f"digitalWrite on pin {pin} without pinMode(..., OUTPUT): the pin stays an input "
                          "(writing HIGH only turns on its pull-up)")
    for port, value, line in facts.bauds:
        if value.isdigit() and int(value) not in STANDARD_BAUDS:
            add("warning", line, f"{port}.begin({value}): not a standard baud rate")
    for include in facts.includes:
        for key, advice in AVR_ONLY_LIBRARIES.items():
            if include.startswith(key) and board.family not in ("avr", "megaavr"):
                add("error" if key == "avr/" else "warning", 0, f"#include <{include}> on {board.family}: {advice}")
        if include == "Servo.h" and board.family == "esp32":
            add("error", 0, "#include <Servo.h> does not build for ESP32: use the ESP32Servo library")
        if include == "EEPROM.h" and board.family in ("esp32", "esp8266", "rp2040"):
            add("note", 0, "EEPROM is emulated in flash here: call EEPROM.begin(size) first and EEPROM.commit() "
                           "after writing")
    if board.family == "esp32" and any(u.function == "analogWrite" for u in resolved):
        add("note", 0, "analogWrite needs ESP32 core 3.x (older cores: ledcSetup / ledcAttachPin / ledcWrite)")
    if pins_named:
        add("note", 0, f"the {board.name} uses pin names (PA0...): pin numbers were not checked")
    pins = {}
    for use in resolved:
        pins.setdefault(use.pin, set()).add(use.function)
    return {"board": board.name, "fqbn": board.fqbn, "logic_voltage": board.logic_v,
            "pins": {str(pin): sorted(functions) for pin, functions in sorted(pins.items(), key=lambda i: i[0])},
            "not_resolved": [f"line {u.line}: {u.function}({u.written})" for u in facts.unresolved][:30],
            "serial": [{"port": p, "baud": v, "line": line} for p, v, line in facts.bauds],
            "libraries": facts.includes, "uses_i2c": facts.wire, "uses_spi": facts.spi, "uses_wifi": facts.wifi,
            "errors": sum(1 for f in findings if f["level"] == "error"),
            "findings": sorted(findings, key=lambda f: ({"error": 0, "warning": 1, "note": 2}[f["level"]], f["line"]))}


def _role(board: Board, pin: int) -> str:
    for role, value in board.i2c.items():
        if value == pin:
            return f"i2c_{role}"
    for role, value in board.spi.items():
        if value == pin:
            return f"spi_{role}"
    return ""


def port(code: str, source: Board, target: Board) -> dict:
    """Porting a sketch from one board to another: pin by pin, voltage, libraries, then the target's checks."""
    if source.key == target.key:
        raise ElectronicsError("the two boards are the same")
    facts, _text = read_sketch(code)
    used: dict[int, set] = {}
    for use in facts.uses:
        pin = source.resolve(use.written)
        if pin is not None:
            used.setdefault(pin, set()).add(use.function)
    taken: set[int] = set()
    mapping = []
    for pin, functions in sorted(used.items()):
        role = _role(source, pin)
        if (role.startswith("i2c_") and not facts.wire) or (role.startswith("spi_") and not facts.spi):
            role = ""                              # a bus pin used as a plain pin when the bus is not used
        suggestion, why = None, ""
        if role.startswith("i2c_"):
            suggestion, why = target.i2c.get(role[4:]), f"the {target.name}'s default I2C {role[4:].upper()}"
        elif role.startswith("spi_"):
            suggestion, why = target.spi.get(role[4:]), f"the {target.name}'s default SPI {role[4:].upper()}"
        else:
            needs_adc = "analogRead" in functions
            needs_pwm = bool(functions & {"analogWrite", "servo.attach", "tone", "ledcAttachPin"})
            needs_out = bool(functions & {"digitalWrite", "analogWrite", "tone", "servo.attach"})
            same_ok = (pin in target.digital or pin in target.adc) and pin not in target.avoid and \
                (not needs_adc or pin in target.adc) and (not needs_pwm or target.has_pwm(pin)) and \
                (not needs_out or pin not in target.input_only) and pin not in target.strapping
            if same_ok and pin not in taken:
                suggestion, why = pin, "same number works"
            else:
                pool = sorted(target.adc) if needs_adc else sorted(target.digital)
                for candidate in pool:
                    if candidate in taken or candidate in target.avoid or candidate in target.strapping:
                        continue
                    if needs_out and candidate in target.input_only:
                        continue
                    if needs_pwm and not target.has_pwm(candidate):
                        continue
                    if needs_adc and facts.wifi and candidate in target.adc_wifi_conflict:
                        continue
                    if candidate in target.i2c.values() and facts.wire:
                        continue
                    if candidate in target.uart.get("Serial", target.uart.get("Serial0", ())):
                        continue
                    suggestion, why = candidate, "free pin with the needed function"
                    break
        if suggestion is not None:
            taken.add(suggestion)
        mapping.append({"from": pin, "uses": sorted(functions), "to": suggestion,
                        "why": why or "no suitable pin found: choose one by hand"})
    notes = []
    if source.logic_v != target.logic_v:
        notes.append(f"logic voltage changes from {source.logic_v} V to {target.logic_v} V: "
                     + ("5 V sensors / modules need a level shifter or a divider on their outputs into the board"
                        if target.logic_v < source.logic_v else "3.3 V parts on 5 V outputs need level shifting"))
    if target.pin_ma < source.pin_ma:
        notes.append(f"pins give {target.pin_ma} mA (was {source.pin_ma}): recompute LED resistors, drive loads "
                     "through transistors")
    adc_bits = {"esp32": 12, "renesas": 14, "samd": 12, "rp2040": 12, "mbed": 12, "teensy": 10}
    if source.family in ("avr", "megaavr") and target.family in adc_bits:
        notes.append("analogRead range changes (10-bit 0-1023 on AVR): call analogReadResolution(10) or rescale; "
                     "the full-scale voltage is the 3.3 V reference")
    checked = check(code, target)
    return {"from": source.name, "to": target.name, "fqbn": target.fqbn, "core": target.core,
            "boards_manager_url": target.core_url, "pin_mapping": mapping, "notes": notes,
            "target_findings": checked["findings"]}
