"""
Pin maps of the common microcontroller boards, for checking a sketch (sketch_check.py), porting it, and answering
"which pins can I use?" from data instead of memory.

Pins are the numbers a sketch uses (Arduino pin numbers; GPIO numbers on ESP32 / RP2040), with the analog aliases
(A0 = 14 on an Uno) and the board silkscreen names (D1 = GPIO5 on a NodeMCU). Sources: the boards' official pinout
sheets and the cores' variant files (pins_arduino.h). Current limits: `pin_ma` is the recommended continuous current
of one pin, `pin_ma_max` the absolute maximum (never a design value).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from engine.domains.engineering.electronics import ElectronicsError

ALL = "all"             # every digital pin has the feature


@dataclass(frozen=True)
class Board:
    key: str
    name: str
    fqbn: str
    family: str                                # avr | megaavr | renesas | samd | mbed | esp32 | esp8266 | rp2040 | teensy | stm32
    mcu: str
    logic_v: float
    five_v_tolerant: bool
    digital: tuple[int, ...]                   # usable pin numbers
    analog: dict[str, int]                     # "A0" -> pin number (the pin also used as digital unless analog_only)
    pwm: tuple[int, ...] | str
    adc: tuple[int, ...]                       # pins with an ADC input
    i2c: dict[str, int]
    spi: dict[str, int]
    uart: dict[str, tuple[int, int]]           # "Serial1" -> (rx, tx)
    pin_ma: float
    pin_ma_max: float
    flash_kb: int
    ram_kb: float
    clock_mhz: int
    interrupts: tuple[int, ...] | str = ALL
    analog_only: tuple[int, ...] = ()          # ADC-only pins (Nano A6 / A7)
    input_only: tuple[int, ...] = ()
    avoid: tuple[int, ...] = ()                # wired to the flash / USB: never use
    strapping: tuple[int, ...] = ()            # boot-mode pins: careful with pull-ups / loads at reset
    adc_wifi_conflict: tuple[int, ...] = ()    # ESP32 ADC2: no analogRead while WiFi is on
    dac: tuple[int, ...] = ()
    names: dict[str, int] = field(default_factory=dict)    # silkscreen names ("D1") -> pin number
    core: str = ""                             # arduino-cli core ("arduino:avr")
    core_url: str = ""                         # additional boards-manager URL of a third-party core
    vin: str = ""                              # input voltage range of the board's regulator
    notes: tuple[str, ...] = ()

    def resolve(self, pin) -> int | None:
        """A pin written in a sketch ("A0", 13, "D2", "GPIO5", "LED_BUILTIN") -> its number, None if unknown here."""
        text = str(pin).strip()
        if text.upper() in self.analog:
            return self.analog[text.upper()]
        if text.upper() in self.names:
            return self.names[text.upper()]
        if text.upper().startswith("GPIO") and text[4:].isdigit():
            return int(text[4:])
        if text.lstrip("-").isdigit():
            return int(text)
        return None

    def has_pwm(self, pin: int) -> bool:
        return (pin in self.digital and pin not in self.input_only) if self.pwm == ALL else pin in self.pwm

    def to_dict(self) -> dict:
        data = {"board": self.name, "key": self.key, "fqbn": self.fqbn, "mcu": self.mcu, "logic_voltage": self.logic_v,
                "five_volt_tolerant": self.five_v_tolerant, "digital_pins": _ranges(self.digital),
                "analog_pins": self.analog, "pwm_pins": self.pwm if self.pwm == ALL else _ranges(self.pwm),
                "adc_pins": _ranges(self.adc), "i2c": self.i2c, "spi": self.spi,
                "uart": {k: {"rx": v[0], "tx": v[1]} for k, v in self.uart.items()},
                "interrupt_pins": self.interrupts if self.interrupts == ALL else _ranges(self.interrupts),
                "pin_current_ma": {"recommended": self.pin_ma, "absolute_max": self.pin_ma_max},
                "flash_kb": self.flash_kb, "ram_kb": self.ram_kb, "clock_mhz": self.clock_mhz,
                "core": self.core}
        for key in ("analog_only", "input_only", "avoid", "strapping", "adc_wifi_conflict", "dac"):
            if getattr(self, key):
                data[key] = list(getattr(self, key))
        if self.names:
            data["silkscreen_names"] = self.names
        if self.core_url:
            data["boards_manager_url"] = self.core_url
        if self.vin:
            data["vin"] = self.vin
        if self.notes:
            data["notes"] = list(self.notes)
        return data


def _ranges(pins) -> str:
    """(0, 1, 2, 3, 5) -> "0-3, 5"."""
    values = sorted(set(pins))
    if not values:
        return ""
    parts, start, previous = [], values[0], values[0]
    for value in values[1:] + [None]:
        if value is not None and value == previous + 1:
            previous = value
            continue
        parts.append(f"{start}-{previous}" if previous > start else str(start))
        if value is not None:
            start = previous = value
    return ", ".join(parts)


def _analog(first: int, count: int, offset: int = 0) -> dict[str, int]:
    return {f"A{i + offset}": first + i for i in range(count)}


ESP32_CORE = "https://espressif.github.io/arduino-esp32/package_esp32_index.json"
ESP8266_CORE = "https://arduino.esp8266.com/stable/package_esp8266com_index.json"
RP2040_CORE = "https://github.com/earlephilhower/arduino-pico/releases/download/global/package_rp2040_index.json"
TEENSY_CORE = "https://www.pjrc.com/teensy/package_teensy_index.json"
STM32_CORE = "https://github.com/stm32duino/BoardManagerFiles/raw/main/package_stmicroelectronics_index.json"

AVR_UNO = dict(family="avr", mcu="ATmega328P", logic_v=5.0, five_v_tolerant=True, digital=tuple(range(20)),
               analog=_analog(14, 6), pwm=(3, 5, 6, 9, 10, 11), adc=tuple(range(14, 20)),
               i2c={"sda": 18, "scl": 19}, spi={"mosi": 11, "miso": 12, "sck": 13, "ss": 10},
               uart={"Serial": (0, 1)}, pin_ma=20, pin_ma_max=40, flash_kb=32, ram_kb=2, clock_mhz=16,
               interrupts=(2, 3), core="arduino:avr", vin="7-12 V recommended (6-20 V limits)",
               names={"LED_BUILTIN": 13})

BOARDS: dict[str, Board] = {}


def _add(board: Board, *aliases: str) -> None:
    BOARDS[board.key] = board
    for alias in aliases:
        ALIASES[alias] = board.key


ALIASES: dict[str, str] = {}

_add(Board(key="uno", name="Arduino Uno R3", fqbn="arduino:avr:uno",
           notes=("pins 0 / 1 are the USB serial: avoid them while Serial is used",
                  "total current of all pins: 200 mA at most"), **AVR_UNO),
     "arduino uno", "uno r3", "genuino uno")
_add(Board(key="nano", name="Arduino Nano (ATmega328P)", fqbn="arduino:avr:nano:cpu=atmega328",
           **{**AVR_UNO, "digital": tuple(range(20)), "analog": _analog(14, 8), "adc": tuple(range(14, 22)),
              "analog_only": (20, 21)},
           notes=("A6 / A7 are analog inputs only (no digitalRead / digitalWrite / pinMode)",
                  "clones with the old bootloader need cpu=atmega328old to upload")),
     "arduino nano", "nano v3")
_add(Board(key="pro_mini", name="Arduino Pro Mini (5 V / 16 MHz)", fqbn="arduino:avr:pro:cpu=16MHzatmega328",
           **{**AVR_UNO, "analog": _analog(14, 8), "adc": tuple(range(14, 22)), "analog_only": (20, 21),
              "vin": "RAW pin: 5-12 V"},
           notes=("the 3.3 V / 8 MHz version is fqbn arduino:avr:pro:cpu=8MHzatmega328 with 3.3 V logic",
                  "no USB: upload through a USB-serial adapter (FTDI) with DTR to reset")),
     "pro mini", "arduino pro mini")
_add(Board(key="mega", name="Arduino Mega 2560", fqbn="arduino:avr:mega:cpu=atmega2560", family="avr",
           mcu="ATmega2560", logic_v=5.0, five_v_tolerant=True, digital=tuple(range(70)), analog=_analog(54, 16),
           pwm=tuple(range(2, 14)) + (44, 45, 46), adc=tuple(range(54, 70)), i2c={"sda": 20, "scl": 21},
           spi={"mosi": 51, "miso": 50, "sck": 52, "ss": 53},
           uart={"Serial": (0, 1), "Serial1": (19, 18), "Serial2": (17, 16), "Serial3": (15, 14)},
           pin_ma=20, pin_ma_max=40, flash_kb=256, ram_kb=8, clock_mhz=16, interrupts=(2, 3, 18, 19, 20, 21),
           core="arduino:avr", vin="7-12 V recommended", names={"LED_BUILTIN": 13},
           notes=("I2C is on 20 / 21 (not A4 / A5 as on the Uno)", "SPI is on 50-53 (not 11-13 as on the Uno)")),
     "arduino mega", "mega 2560", "mega2560")
_add(Board(key="leonardo", name="Arduino Leonardo", fqbn="arduino:avr:leonardo", family="avr", mcu="ATmega32U4",
           logic_v=5.0, five_v_tolerant=True, digital=tuple(range(24)),
           analog={**_analog(18, 6), "A6": 4, "A7": 6, "A8": 8, "A9": 9, "A10": 10, "A11": 12},
           pwm=(3, 5, 6, 9, 10, 11, 13), adc=tuple(range(18, 24)) + (4, 6, 8, 9, 10, 12), i2c={"sda": 2, "scl": 3},
           spi={"mosi": 16, "miso": 14, "sck": 15, "ss": 17}, uart={"Serial1": (0, 1)}, pin_ma=20, pin_ma_max=40,
           flash_kb=32, ram_kb=2.5, clock_mhz=16, interrupts=(0, 1, 2, 3, 7), core="arduino:avr",
           names={"LED_BUILTIN": 13},
           notes=("Serial is the native USB; pins 0 / 1 are Serial1", "SPI is only on the ICSP header",
                  "I2C is on 2 / 3: those pins are not free when Wire is used")),
     "arduino leonardo")
_add(Board(key="micro", name="Arduino Micro", fqbn="arduino:avr:micro", family="avr", mcu="ATmega32U4", logic_v=5.0,
           five_v_tolerant=True, digital=tuple(range(24)),
           analog={**_analog(18, 6), "A6": 4, "A7": 6, "A8": 8, "A9": 9, "A10": 10, "A11": 12},
           pwm=(3, 5, 6, 9, 10, 11, 13), adc=tuple(range(18, 24)) + (4, 6, 8, 9, 10, 12), i2c={"sda": 2, "scl": 3},
           spi={"mosi": 16, "miso": 14, "sck": 15, "ss": 17}, uart={"Serial1": (0, 1)}, pin_ma=20, pin_ma_max=40,
           flash_kb=32, ram_kb=2.5, clock_mhz=16, interrupts=(0, 1, 2, 3, 7), core="arduino:avr",
           names={"LED_BUILTIN": 13}), "arduino micro")
_add(Board(key="nano_every", name="Arduino Nano Every", fqbn="arduino:megaavr:nona4809", family="megaavr",
           mcu="ATmega4809", logic_v=5.0, five_v_tolerant=True, digital=tuple(range(22)), analog=_analog(14, 8),
           pwm=(3, 5, 6, 9, 10), adc=tuple(range(14, 22)), i2c={"sda": 18, "scl": 19},
           spi={"mosi": 11, "miso": 12, "sck": 13, "ss": 8}, uart={"Serial1": (0, 1)}, pin_ma=20, pin_ma_max=40,
           flash_kb=48, ram_kb=6, clock_mhz=16, core="arduino:megaavr", names={"LED_BUILTIN": 13},
           notes=("pin 11 is not PWM (unlike the Uno)",)), "nano every", "arduino nano every")
_add(Board(key="uno_wifi_rev2", name="Arduino Uno WiFi Rev2", fqbn="arduino:megaavr:uno2018", family="megaavr",
           mcu="ATmega4809", logic_v=5.0, five_v_tolerant=True, digital=tuple(range(20)), analog=_analog(14, 6),
           pwm=(3, 5, 6, 9, 10), adc=tuple(range(14, 20)), i2c={"sda": 18, "scl": 19},
           spi={"mosi": 11, "miso": 12, "sck": 13, "ss": 10}, uart={"Serial1": (0, 1)}, pin_ma=20, pin_ma_max=40,
           flash_kb=48, ram_kb=6, clock_mhz=16, core="arduino:megaavr", names={"LED_BUILTIN": 25}),
     "uno wifi rev2")
_add(Board(key="uno_r4_minima", name="Arduino Uno R4 Minima", fqbn="arduino:renesas_uno:minima", family="renesas",
           mcu="Renesas RA4M1", logic_v=5.0, five_v_tolerant=True, digital=tuple(range(20)), analog=_analog(14, 6),
           pwm=(3, 5, 6, 9, 10, 11), adc=tuple(range(14, 20)), i2c={"sda": 18, "scl": 19},
           spi={"mosi": 11, "miso": 12, "sck": 13, "ss": 10}, uart={"Serial1": (0, 1)}, pin_ma=8, pin_ma_max=8,
           flash_kb=256, ram_kb=32, clock_mhz=48, dac=(14,), core="arduino:renesas_uno", vin="6-24 V",
           names={"LED_BUILTIN": 13},
           notes=("only 8 mA per pin: drive LEDs at a few mA or through a transistor",
                  "ADC up to 14 bits (analogReadResolution), DAC on A0")),
     "uno r4", "uno r4 minima")
_add(Board(key="uno_r4_wifi", name="Arduino Uno R4 WiFi", fqbn="arduino:renesas_uno:unor4wifi", family="renesas",
           mcu="Renesas RA4M1 + ESP32-S3", logic_v=5.0, five_v_tolerant=True, digital=tuple(range(20)),
           analog=_analog(14, 6), pwm=(3, 5, 6, 9, 10, 11), adc=tuple(range(14, 20)), i2c={"sda": 18, "scl": 19},
           spi={"mosi": 11, "miso": 12, "sck": 13, "ss": 10}, uart={"Serial1": (0, 1)}, pin_ma=8, pin_ma_max=8,
           flash_kb=256, ram_kb=32, clock_mhz=48, dac=(14,), core="arduino:renesas_uno", vin="6-24 V",
           names={"LED_BUILTIN": 13}, notes=("only 8 mA per pin", "12x8 LED matrix and Qwiic (Wire1) connector")),
     "uno r4 wifi")
_add(Board(key="nano_33_iot", name="Arduino Nano 33 IoT", fqbn="arduino:samd:nano_33_iot", family="samd",
           mcu="SAMD21G18", logic_v=3.3, five_v_tolerant=False, digital=tuple(range(22)), analog=_analog(14, 8),
           pwm=(2, 3, 5, 6, 9, 10, 11, 12, 16, 17, 19), adc=tuple(range(14, 22)), i2c={"sda": 18, "scl": 19},
           spi={"mosi": 11, "miso": 12, "sck": 13, "ss": 10}, uart={"Serial1": (0, 1)}, pin_ma=7, pin_ma_max=7,
           flash_kb=256, ram_kb=32, clock_mhz=48, dac=(14,), core="arduino:samd", vin="VIN 4.5-21 V",
           names={"LED_BUILTIN": 13},
           notes=("3.3 V logic, NOT 5 V tolerant: 5 V on a pin damages it", "the 5 V pin is off unless its jumper "
                  "is soldered")), "nano 33 iot")
_add(Board(key="mkr_wifi_1010", name="Arduino MKR WiFi 1010", fqbn="arduino:samd:mkrwifi1010", family="samd",
           mcu="SAMD21G18", logic_v=3.3, five_v_tolerant=False, digital=tuple(range(22)), analog=_analog(15, 7),
           pwm=(0, 1, 2, 3, 4, 5, 6, 7, 8, 10, 18, 19), adc=tuple(range(15, 22)), i2c={"sda": 11, "scl": 12},
           spi={"mosi": 8, "miso": 10, "sck": 9, "ss": 7}, uart={"Serial1": (13, 14)}, pin_ma=7, pin_ma_max=7,
           flash_kb=256, ram_kb=32, clock_mhz=48, dac=(15,), core="arduino:samd", names={"LED_BUILTIN": 6},
           notes=("3.3 V logic, NOT 5 V tolerant", "LiPo connector with charger (single cell 3.7 V, >= 700 mAh)")),
     "mkr wifi 1010", "mkr 1010")
_add(Board(key="zero", name="Arduino Zero", fqbn="arduino:samd:arduino_zero_edbg", family="samd", mcu="SAMD21G18",
           logic_v=3.3, five_v_tolerant=False, digital=tuple(range(20)), analog=_analog(14, 6),
           pwm=(3, 4, 5, 6, 8, 9, 10, 11, 12, 13), adc=tuple(range(14, 20)), i2c={"sda": 20, "scl": 21},
           spi={"mosi": 23, "miso": 22, "sck": 24, "ss": 10}, uart={"Serial1": (0, 1)}, pin_ma=7, pin_ma_max=7,
           flash_kb=256, ram_kb=32, clock_mhz=48, dac=(14,), core="arduino:samd", names={"LED_BUILTIN": 13},
           notes=("3.3 V logic, NOT 5 V tolerant",)), "arduino zero")
_add(Board(key="nano_33_ble", name="Arduino Nano 33 BLE / BLE Sense", fqbn="arduino:mbed_nano:nano33ble",
           family="mbed", mcu="nRF52840", logic_v=3.3, five_v_tolerant=False, digital=tuple(range(22)),
           analog=_analog(14, 8), pwm=ALL, adc=tuple(range(14, 22)), i2c={"sda": 18, "scl": 19},
           spi={"mosi": 11, "miso": 12, "sck": 13, "ss": 10}, uart={"Serial1": (0, 1)}, pin_ma=2, pin_ma_max=15,
           flash_kb=1024, ram_kb=256, clock_mhz=64, core="arduino:mbed_nano", names={"LED_BUILTIN": 13},
           notes=("3.3 V logic, NOT 5 V tolerant", "pins give only a few mA (standard drive): use transistors",
                  "at most 4 PWM outputs at the same time (hardware PWM modules)")),
     "nano 33 ble", "nano 33 ble sense")
_add(Board(key="nano_rp2040_connect", name="Arduino Nano RP2040 Connect", fqbn="arduino:mbed_nano:nanorp2040connect",
           family="mbed", mcu="RP2040", logic_v=3.3, five_v_tolerant=False, digital=tuple(range(22)),
           analog=_analog(14, 8), pwm=tuple(range(14)) + (14, 15, 16, 17), adc=tuple(range(14, 22)),
           i2c={"sda": 18, "scl": 19}, spi={"mosi": 11, "miso": 12, "sck": 13, "ss": 10}, uart={"Serial1": (0, 1)},
           pin_ma=4, pin_ma_max=12, flash_kb=16384, ram_kb=264, clock_mhz=133, core="arduino:mbed_nano",
           names={"LED_BUILTIN": 13},
           notes=("3.3 V logic, NOT 5 V tolerant", "A4-A7 go through the WiFi module (slower, no digital use)")),
     "nano rp2040", "nano rp2040 connect")
_add(Board(key="pico", name="Raspberry Pi Pico (RP2040, Earle Philhower core)", fqbn="rp2040:rp2040:rpipico",
           family="rp2040", mcu="RP2040", logic_v=3.3, five_v_tolerant=False, digital=tuple(range(29)),
           analog={"A0": 26, "A1": 27, "A2": 28}, pwm=ALL, adc=(26, 27, 28), i2c={"sda": 4, "scl": 5},
           spi={"miso": 16, "ss": 17, "sck": 18, "mosi": 19}, uart={"Serial1": (1, 0)}, pin_ma=4, pin_ma_max=12,
           flash_kb=2048, ram_kb=264, clock_mhz=133, core="rp2040:rp2040", core_url=RP2040_CORE,
           names={"LED_BUILTIN": 25}, vin="VSYS 1.8-5.5 V",
           notes=("3.3 V logic, NOT 5 V tolerant", "GPIO 23-25 / 29 are used on the board (SMPS, VBUS, LED, VSYS)",
                  "the Arduino mbed core uses fqbn arduino:mbed_rp2040:pico", "Pico W: rp2040:rp2040:rpipicow, the "
                  "LED is on the WiFi chip (LED_BUILTIN still works)")),
     "raspberry pi pico", "rpi pico", "rp2040", "pico w")
_add(Board(key="esp32", name="ESP32 DevKit (ESP32-WROOM-32)", fqbn="esp32:esp32:esp32", family="esp32",
           mcu="ESP32 (Xtensa dual core)", logic_v=3.3, five_v_tolerant=False,
           digital=tuple(p for p in range(40) if p not in (20, 24, 28, 29, 30, 31)),
           analog={"A0": 36, "A3": 39, "A4": 32, "A5": 33, "A6": 34, "A7": 35, "A10": 4, "A11": 0, "A12": 2,
                   "A13": 15, "A14": 13, "A15": 12, "A16": 14, "A17": 27, "A18": 25, "A19": 26},
           pwm=ALL, adc=(32, 33, 34, 35, 36, 37, 38, 39, 0, 2, 4, 12, 13, 14, 15, 25, 26, 27),
           i2c={"sda": 21, "scl": 22}, spi={"mosi": 23, "miso": 19, "sck": 18, "ss": 5},
           uart={"Serial": (3, 1), "Serial2": (16, 17)}, pin_ma=20, pin_ma_max=40, flash_kb=4096, ram_kb=520,
           clock_mhz=240, input_only=(34, 35, 36, 37, 38, 39), avoid=(6, 7, 8, 9, 10, 11), strapping=(0, 2, 5, 12, 15),
           adc_wifi_conflict=(0, 2, 4, 12, 13, 14, 15, 25, 26, 27), dac=(25, 26), core="esp32:esp32",
           core_url=ESP32_CORE, names={"LED_BUILTIN": 2},
           notes=("3.3 V logic, NOT 5 V tolerant", "GPIO 34-39 are inputs only, without internal pull-ups",
                  "GPIO 6-11 are the SPI flash: never use them", "ADC2 pins cannot be read while WiFi is on",
                  "GPIO 12 high at boot sets the flash voltage to 1.8 V: the board will not boot",
                  "analogWrite works on any output pin from core 3.x (LEDC); older cores need ledcWrite")),
     "esp32 devkit", "esp32 wroom", "esp32-wroom-32", "nodemcu-32s", "esp32 dev module")
_add(Board(key="esp32s3", name="ESP32-S3 DevKitC", fqbn="esp32:esp32:esp32s3", family="esp32", mcu="ESP32-S3",
           logic_v=3.3, five_v_tolerant=False, digital=tuple(range(22)) + tuple(range(26, 49)),
           analog={f"A{i}": i + 1 for i in range(20)},
           pwm=ALL, adc=tuple(range(1, 21)), i2c={"sda": 8, "scl": 9}, spi={"mosi": 11, "miso": 13, "sck": 12, "ss": 10},
           uart={"Serial0": (44, 43)}, pin_ma=20, pin_ma_max=40, flash_kb=8192, ram_kb=512, clock_mhz=240,
           avoid=(26, 27, 28, 29, 30, 31, 32), strapping=(0, 3, 45, 46), adc_wifi_conflict=tuple(range(11, 21)),
           core="esp32:esp32", core_url=ESP32_CORE,
           notes=("3.3 V logic, NOT 5 V tolerant", "GPIO 26-32 are the flash (and 33-37 the PSRAM on octal-PSRAM "
                  "modules)", "native USB on GPIO 19 / 20")), "esp32-s3", "esp32 s3")
_add(Board(key="esp32c3", name="ESP32-C3 DevKitM", fqbn="esp32:esp32:esp32c3", family="esp32", mcu="ESP32-C3 (RISC-V)",
           logic_v=3.3, five_v_tolerant=False, digital=tuple(range(22)), analog=_analog(0, 6), pwm=ALL,
           adc=(0, 1, 2, 3, 4),            # A5 (GPIO5) is on ADC2: listed as analog, not as an ADC1 pin
           # the Arduino core's variants/esp32c3/pins_arduino.h (checked 2026-10-29): SS 7, MOSI 6, MISO 5, SCK 4
           i2c={"sda": 8, "scl": 9}, spi={"mosi": 6, "miso": 5, "sck": 4, "ss": 7}, uart={"Serial0": (20, 21)},
           pin_ma=20, pin_ma_max=40, flash_kb=4096, ram_kb=400, clock_mhz=160, avoid=(11, 12, 13, 14, 15, 16, 17),
           strapping=(2, 8, 9), core="esp32:esp32", core_url=ESP32_CORE,
           notes=("3.3 V logic, NOT 5 V tolerant", "GPIO 12-17 are the SPI flash on most modules",
                  "native USB on GPIO 18 / 19")), "esp32-c3", "esp32 c3")
_add(Board(key="esp8266", name="ESP8266 NodeMCU 1.0 (ESP-12E)", fqbn="esp8266:esp8266:nodemcuv2", family="esp8266",
           mcu="ESP8266", logic_v=3.3, five_v_tolerant=False, digital=(0, 1, 2, 3, 4, 5, 12, 13, 14, 15, 16),
           analog={"A0": 17}, pwm=(0, 1, 2, 3, 4, 5, 12, 13, 14, 15), adc=(17,), analog_only=(17,),
           i2c={"sda": 4, "scl": 5}, spi={"mosi": 13, "miso": 12, "sck": 14, "ss": 15}, uart={"Serial": (3, 1)},
           pin_ma=12, pin_ma_max=20, flash_kb=4096, ram_kb=80, clock_mhz=80, interrupts=(0, 1, 2, 3, 4, 5, 12, 13, 14, 15),
           avoid=(6, 7, 8, 9, 10, 11), strapping=(0, 2, 15), core="esp8266:esp8266", core_url=ESP8266_CORE,
           names={"D0": 16, "D1": 5, "D2": 4, "D3": 0, "D4": 2, "D5": 14, "D6": 12, "D7": 13, "D8": 15, "RX": 3,
                  "TX": 1, "LED_BUILTIN": 2},
           notes=("3.3 V logic, NOT 5 V tolerant", "the D numbers printed on the board are not GPIO numbers "
                  "(D1 = GPIO5)", "D3 / D4 must be high and D8 low at boot", "A0 reads 0-3.3 V on a NodeMCU "
                  "(0-1 V on the bare chip)", "D0 (GPIO16) has no PWM and no interrupt; it wakes from deep sleep")),
     "nodemcu", "esp-12e", "wemos d1 mini", "d1 mini")
_add(Board(key="teensy40", name="Teensy 4.0", fqbn="teensy:avr:teensy40", family="teensy", mcu="i.MX RT1062",
           logic_v=3.3, five_v_tolerant=False, digital=tuple(range(40)), analog=_analog(14, 14),
           pwm=(0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 18, 19, 22, 23, 24, 25, 28, 29, 33, 34, 35, 36,
                37, 38, 39), adc=tuple(range(14, 28)), i2c={"sda": 18, "scl": 19},
           spi={"mosi": 11, "miso": 12, "sck": 13, "ss": 10}, uart={"Serial1": (0, 1), "Serial2": (7, 8)},
           pin_ma=4, pin_ma_max=10, flash_kb=2048, ram_kb=1024, clock_mhz=600, core="teensy:avr",
           core_url=TEENSY_CORE, names={"LED_BUILTIN": 13},
           notes=("3.3 V logic, NOT 5 V tolerant", "uploads go through the Teensy Loader (button press may be "
                  "needed)")), "teensy 4.0", "teensy4")
_add(Board(key="bluepill", name="STM32 Blue Pill (STM32F103C8)", fqbn="STMicroelectronics:stm32:GenF1:pnum=BLUEPILL_F103C8",
           family="stm32", mcu="STM32F103C8", logic_v=3.3, five_v_tolerant=False, digital=(), analog={}, pwm=(),
           adc=(), i2c={}, spi={}, uart={}, pin_ma=8, pin_ma_max=25, flash_kb=64, ram_kb=20, clock_mhz=72,
           core="STMicroelectronics:stm32", core_url=STM32_CORE,
           notes=("pins are named PA0..PC15 in STM32duino: the pin checks of this tool do not cover them",
                  "pins marked FT on the datasheet are 5 V tolerant (only as digital inputs)",
                  "default I2C PB7 SDA / PB6 SCL, SPI PA7 MOSI / PA6 MISO / PA5 SCK, Serial1 PA10 RX / PA9 TX",
                  "upload with an ST-Link or a USB-serial adapter (BOOT0 = 1)")),
     "blue pill", "stm32f103")


def get(name: str) -> Board:
    """A board by key, alias, FQBN or a part of its name."""
    text = str(name or "").strip().lower()
    if not text:
        raise ElectronicsError("which board? " + ", ".join(sorted(BOARDS)))
    key = ALIASES.get(text, text.replace(" ", "_").replace("-", "_"))
    if key in BOARDS:
        return BOARDS[key]
    for board in BOARDS.values():
        if text == board.fqbn.lower() or board.fqbn.lower().startswith(text + ":"):
            return board
    matches = [b for b in BOARDS.values() if text in b.name.lower()]
    if len(matches) == 1:
        return matches[0]
    raise ElectronicsError(f"unknown board {name!r}: " + ", ".join(sorted(BOARDS)))


def by_fqbn(fqbn: str) -> Board | None:
    base = ":".join(str(fqbn or "").split(":")[:3]).lower()
    return next((b for b in BOARDS.values() if ":".join(b.fqbn.split(":")[:3]).lower() == base), None)


def listing() -> list[dict]:
    return [{"key": b.key, "name": b.name, "fqbn": b.fqbn, "logic_voltage": b.logic_v, "core": b.core}
            for b in BOARDS.values()]
