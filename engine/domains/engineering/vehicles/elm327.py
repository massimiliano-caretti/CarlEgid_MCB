"""
An ELM327 / STN11xx (OBDLink) adapter session: the OBD-II requests of SAE J1979 sent as text, the hex answers parsed
(single frames, ISO-TP multi-frame "0: ... 1: ..." answers, several ECUs answering), decoded by pids.py and dtc.py.

Transports (the adapter's link, chosen from the "port" text):
  - serial: USB adapters and Bluetooth classic (SPP) adapters bound to a serial port (/dev/ttyUSB0, /dev/rfcomm0,
    /dev/cu.OBDII-SPPDev, COM5): pyserial, optional;
  - Wi-Fi: "192.168.0.10:35000" or "tcp://host:port": the standard library's socket;
  - Bluetooth LE: "ble:<MAC address or macOS UUID>": bleak, optional (its own event loop in a helper thread, closed with
    the session).

SAFETY: send() accepts only a WHITELIST — the adapter's own setup commands (reset, echo / spaces / headers off,
protocol auto-detection, read the protocol and the battery voltage) and the READ modes 01 (live data), 02 (freeze
frame), 03 / 07 / 0A (stored / pending / permanent codes) and 09 (VIN). Nothing else ever reaches the car: no
programmable parameters, no monitor-all, no raw frames, no other service. The only write, mode 04 (clear the codes and
the freeze frame, reset the readiness monitors), exists only as clear_codes(confirmed=True), which the tool calls after
the user's explicit confirmation in the dialog. No tuning, no coding, no remapping.
"""

from __future__ import annotations

import asyncio
import re
import socket
import sys
import threading
import time
from typing import Callable, Protocol, Sequence

from engine.domains.engineering.vehicles import VehicleError, dtc, pids

PROMPT = b">"
ERRORS = {
    "UNABLE TO CONNECT": "the adapter could not talk to the car: ignition ON (or the engine running), adapter fully "
                         "plugged into the OBD socket under the dashboard",
    "CAN ERROR": "CAN bus error: check the adapter in the socket and the ignition; try another protocol",
    "BUS ERROR": "bus error: the adapter may be faulty or the socket wiring damaged",
    "BUS INIT: ...ERROR": "the K-line / KWP initialisation failed: ignition ON and try again",
    "BUFFER FULL": "the adapter's buffer is full: the request returned too much data",
    "STOPPED": "the adapter stopped the request",
    "ACT ALERT": "the adapter went to low power: try again",
    "LV RESET": "the adapter reset on low voltage: check the car battery",
    "?": "the adapter did not understand the request",
}
PROTOCOLS = {"0": "automatic", "1": "SAE J1850 PWM", "2": "SAE J1850 VPW", "3": "ISO 9141-2", "4": "ISO 14230-4 KWP "
             "(5 baud init)", "5": "ISO 14230-4 KWP (fast init)", "6": "ISO 15765-4 CAN (11 bit, 500 kbaud)",
             "7": "ISO 15765-4 CAN (29 bit, 500 kbaud)", "8": "ISO 15765-4 CAN (11 bit, 250 kbaud)",
             "9": "ISO 15765-4 CAN (29 bit, 250 kbaud)", "A": "SAE J1939 CAN (29 bit, 250 kbaud)"}
# the adapter's own commands that never reach the car
SETUP_COMMANDS = frozenset({"ATZ", "ATWS", "ATE0", "ATL0", "ATS0", "ATS1", "ATH0", "ATDPN", "ATDP", "ATRV", "ATI",
                            "AT@1", "ATAT1", "ATAT2"})
SETUP_PATTERNS = (re.compile(r"ATSP[0-9A]"), re.compile(r"ATST[0-9A-F]{2}"))
READ_MODES = {"01": r"01[0-9A-F]{2}", "02": r"02[0-9A-F]{2}[0-9A-F]{2}", "03": r"03", "07": r"07", "0A": r"0A",
              "09": r"09[0-9A-F]{2}"}
CLEAR = "04"
MAC = re.compile(r"^(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}$")
UUID = re.compile(r"^[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}$")
SERIAL_PORT = re.compile(r"^(?:/dev/[A-Za-z0-9_.+-]+|COM\d+|\\\\\.\\COM\d+)$")
TCP = re.compile(r"^(?:tcp://)?([A-Za-z0-9.-]+):(\d{2,5})$")


class Transport(Protocol):
    def write(self, data: bytes) -> None: ...

    def read_until_prompt(self, timeout: float) -> bytes: ...

    def close(self) -> None: ...


def allowed(command: str) -> bool:
    """True when the whitelist lets this request reach the adapter (the clear command never: see clear_codes)."""
    text = re.sub(r"\s+", "", str(command or "")).upper()
    if text.startswith("AT"):
        return text in SETUP_COMMANDS or any(p.fullmatch(text) for p in SETUP_PATTERNS)
    pattern = READ_MODES.get(text[:2])
    return bool(pattern and re.fullmatch(pattern, text))


def describe_port(port: str) -> dict:
    """{"kind": serial | tcp | ble, ...} from the port text; VehicleError with the per-OS forms when unknown."""
    text = str(port or "").strip()
    if text.lower().startswith("ble:"):
        address = text[4:].strip()
        if not (MAC.match(address) or UUID.match(address)):
            raise VehicleError("ble:<address>: a MAC address (AA:BB:CC:DD:EE:FF) on Linux / Windows, the device "
                               "UUID on macOS")
        return {"kind": "ble", "address": address}
    if MAC.match(text) or UUID.match(text):
        return {"kind": "ble", "address": text}
    match = TCP.match(text)
    if match:
        return {"kind": "tcp", "host": match.group(1), "port": int(match.group(2))}
    if SERIAL_PORT.match(text):
        return {"kind": "serial", "port": text}
    raise VehicleError(f"{port!r} is not an adapter address: {port_examples()}")


def port_examples() -> str:
    if sys.platform.startswith("win"):
        serial = "COM5 (USB or paired Bluetooth: Device Manager > Ports)"
    elif sys.platform == "darwin":
        serial = "/dev/cu.usbserial-XXXX or /dev/cu.OBDII-SPPDev"
    else:
        serial = "/dev/ttyUSB0 (USB) or /dev/rfcomm0 (Bluetooth bound with rfcomm)"
    return f"{serial}; Wi-Fi adapters 192.168.0.10:35000; Bluetooth LE ble:<address>"


# --------------------------------------------------------------------------- #
# Transports
# --------------------------------------------------------------------------- #

class SerialTransport:
    def __init__(self, port: str, baud: int, timeout: float):
        try:
            import serial  # noqa: F401  (pyserial)
        except ImportError as exc:
            raise VehicleError("pyserial is not installed") from exc
        from engine.domains.engineering.electronics import ElectronicsError
        from engine.domains.engineering.electronics.serial_port import _open

        try:
            self.handle = _open(port, baud, min(timeout, 0.5))
        except ElectronicsError as exc:
            raise VehicleError(str(exc)) from exc

    def write(self, data: bytes) -> None:
        self.handle.reset_input_buffer()
        self.handle.write(data)

    def read_until_prompt(self, timeout: float) -> bytes:
        data, deadline = bytearray(), time.monotonic() + timeout
        while time.monotonic() < deadline:
            chunk = self.handle.read(self.handle.in_waiting or 1)
            if chunk:
                data += chunk
                if PROMPT in chunk:
                    break
        return bytes(data)

    def close(self) -> None:
        self.handle.close()


class TcpTransport:
    def __init__(self, host: str, port: int, timeout: float):
        try:
            self.sock = socket.create_connection((host, port), timeout=timeout)
        except OSError as exc:
            raise VehicleError(f"the Wi-Fi adapter {host}:{port} did not answer ({exc}): join the adapter's Wi-Fi "
                               "network first") from exc

    def write(self, data: bytes) -> None:
        self.sock.sendall(data)

    def read_until_prompt(self, timeout: float) -> bytes:
        data, deadline = bytearray(), time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.sock.settimeout(max(0.05, deadline - time.monotonic()))
            try:
                chunk = self.sock.recv(4096)
            except socket.timeout:
                break
            if not chunk:
                break
            data += chunk
            if PROMPT in chunk:
                break
        return bytes(data)

    def close(self) -> None:
        self.sock.close()


class BleTransport:
    """Bluetooth LE adapters (bleak): the notify characteristic carries the answers, the write one the requests."""

    def __init__(self, address: str, timeout: float):
        try:
            import bleak
        except ImportError as exc:
            raise VehicleError("bleak is not installed") from exc
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, name="carlegid-obd-ble", daemon=True)
        self.thread.start()
        self.buffer = bytearray()
        self.lock = threading.Lock()
        self.client = bleak.BleakClient(address)
        try:
            self._run(self.client.connect(timeout=timeout), timeout + 5)
            notify, write = self._characteristics()
            self.write_char, self.with_response = write
            self._run(self.client.start_notify(notify, self._received), timeout)
        except Exception as exc:                         # noqa: BLE001  (bleak raises many kinds)
            self.close()
            raise VehicleError(f"Bluetooth LE adapter {address}: {exc}") from exc

    def _run(self, coroutine, timeout: float):
        return asyncio.run_coroutine_threadsafe(coroutine, self.loop).result(timeout)

    def _characteristics(self):
        notify = write = None
        for service in self.client.services:
            for char in service.characteristics:
                props = set(char.properties)
                if notify is None and "notify" in props:
                    notify = char
                if write is None and props & {"write", "write-without-response"}:
                    write = (char, "write" in props)
        if notify is None or write is None:
            raise VehicleError("no serial-like characteristics found: is it an OBD adapter?")
        return notify, write

    def _received(self, _char, data: bytearray) -> None:
        with self.lock:
            self.buffer += data

    def write(self, data: bytes) -> None:
        with self.lock:
            self.buffer.clear()
        self._run(self.client.write_gatt_char(self.write_char, data, response=self.with_response), 5)

    def read_until_prompt(self, timeout: float) -> bytes:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self.lock:
                if PROMPT in self.buffer:
                    break
            time.sleep(0.02)
        with self.lock:
            data, self.buffer = bytes(self.buffer), bytearray()
        return data

    def close(self) -> None:
        try:
            if getattr(self, "client", None) is not None and self.client.is_connected:
                self._run(self.client.disconnect(), 5)
        except Exception:                                # noqa: BLE001
            pass
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(timeout=5)


def open_transport(port: str, baud: int = 38400, timeout: float = 10.0) -> Transport:
    where = describe_port(port)
    if where["kind"] == "tcp":
        return TcpTransport(where["host"], where["port"], timeout)
    if where["kind"] == "ble":
        return BleTransport(where["address"], timeout)
    return SerialTransport(where["port"], baud, timeout)


# --------------------------------------------------------------------------- #
# Answers
# --------------------------------------------------------------------------- #

def answer_lines(raw: bytes | str, command: str = "") -> list[str]:
    """The answer's lines without the prompt, the echo and the adapter's progress messages."""
    text = raw.decode("ascii", "replace") if isinstance(raw, bytes) else str(raw)
    echo = re.sub(r"\s+", "", command).upper()
    lines = []
    for line in re.split(r"[\r\n]+", text.replace(">", "\n")):
        line = line.strip()
        if not line or line.upper().startswith("SEARCHING") or re.sub(r"\s+", "", line).upper() == echo:
            continue
        if line.upper().startswith("BUS INIT") and line.upper().endswith("OK"):
            continue
        lines.append(line)
    return lines


def messages(lines: Sequence[str]) -> list[list[int]]:
    """Hex lines -> one byte list per message (ISO-TP multi-frame answers joined, "NO DATA" = none)."""
    out: list[list[int]] = []
    current: list[int] | None = None
    for line in lines:
        compact = re.sub(r"\s+", "", line).upper()
        if compact == "NODATA":
            continue
        for error, hint in ERRORS.items():
            if compact == error.replace(" ", ""):
                raise VehicleError(f"{error}: {hint}")
        if re.fullmatch(r"[0-9A-F]{3}", compact):            # ISO-TP length line: a multi-frame message starts
            current = []
            out.append(current)
            continue
        frame = re.fullmatch(r"([0-9A-F]):([0-9A-F]+)", compact)
        if frame:
            if current is None:
                current = []
                out.append(current)
            digits = frame.group(2)
            current += list(bytes.fromhex(digits[:len(digits) // 2 * 2]))
            continue
        if re.fullmatch(r"(?:[0-9A-F]{2})+", compact):
            out.append(list(bytes.fromhex(compact)))
            current = None
    return out


# --------------------------------------------------------------------------- #
# Session
# --------------------------------------------------------------------------- #

class Elm327:
    """One adapter session. Every request goes through send(), which enforces the whitelist."""

    def __init__(self, transport: Transport, timeout: float = 5.0):
        self.transport = transport
        self.timeout = timeout
        self.protocol = ""
        self.adapter = ""
        self.sent: list[str] = []

    # -- low level --------------------------------------------------------- #

    def _exchange(self, command: str, timeout: float | None = None) -> list[str]:
        self.sent.append(command)
        self.transport.write((command + "\r").encode("ascii"))
        return answer_lines(self.transport.read_until_prompt(timeout or self.timeout), command)

    def send(self, command: str, timeout: float | None = None) -> list[str]:
        """One whitelisted request (setup or READ); VehicleError for anything else, before it is sent."""
        text = re.sub(r"\s+", "", str(command or "")).upper()
        if not allowed(text):
            raise VehicleError(f"request {command!r} refused: CarlEgid only reads the car (modes 01, 02, 03, 07, 09, "
                               "0A); clearing the codes needs the user's confirmation; no other write exists")
        return self._exchange(text, timeout)

    def close(self) -> None:
        try:
            self.transport.close()
        except Exception:                                # noqa: BLE001
            pass

    # -- setup ------------------------------------------------------------- #

    def connect(self, protocol: str = "0") -> dict:
        lines = self.send("ATZ", timeout=max(self.timeout, 3))
        self.adapter = next((line for line in lines if "ELM" in line.upper() or "STN" in line.upper()), "")
        for command in ("ATE0", "ATL0", "ATS0", "ATH0"):
            self.send(command)
        self.send(f"ATSP{protocol if protocol in PROTOCOLS else '0'}")
        try:
            first = messages(self.send("0100", timeout=max(self.timeout, 10)))
        except VehicleError as exc:
            raise VehicleError(f"no answer from the car: {exc}") from exc
        if not first:
            raise VehicleError("the car did not answer: ignition ON (or the engine running) and try again")
        code = "".join(self.send("ATDPN")).strip().upper()
        if len(code) == 2 and code[0] == "A":                # "A6": found by the automatic search
            code = code[1:]
        self.protocol = code[:1]
        return {"adapter": self.adapter or "unknown (no ELM327 / STN banner)", "protocol":
                PROTOCOLS.get(self.protocol, code or "unknown"), "battery_voltage": self.battery_voltage()}

    @property
    def is_can(self) -> bool:
        return self.protocol in ("6", "7", "8", "9", "A", "B", "C")

    def battery_voltage(self) -> float | None:
        """The voltage at the OBD socket measured by the adapter (ATRV)."""
        text = " ".join(self.send("ATRV"))
        match = re.search(r"(\d+(?:\.\d+)?)\s*V", text, re.IGNORECASE)
        return float(match.group(1)) if match else None

    # -- reads ------------------------------------------------------------- #

    def query(self, mode: int, pid: int, frame: int | None = None) -> list[int] | None:
        """The data bytes of the first ECU answering mode 01 / 09 (or 02 with the frame), None when nobody does."""
        command = f"{mode:02X}{pid:02X}" + (f"{frame:02X}" if frame is not None else "")
        skip = 3 if frame is not None else 2
        for message in messages(self.send(command)):
            if len(message) >= skip and message[0] == 0x40 + mode and message[1] == pid:
                return message[skip:]
        return None

    def supported_pids(self) -> list[int]:
        found: list[int] = []
        for base in (0x00, 0x20, 0x40):
            data = self.query(1, base)
            if not data:
                break
            found += pids.supported(data, base)
            if base + 0x20 not in found:
                break
        return found

    def read(self, names: Sequence[str], available: Sequence[int] | None = None) -> dict[str, dict]:
        out = {}
        for name in names:
            spec = pids.lookup(name)
            if available is not None and spec.pid not in available:
                continue
            data = self.query(1, spec.pid)
            if data:
                out[spec.name] = pids.decode(spec.pid, data)
        return out

    def codes(self, mode: int) -> list[str]:
        """Stored (03), pending (07) or permanent (0A) codes of every ECU answering."""
        found: list[str] = []
        for message in messages(self.send(f"{mode:02X}")):
            if not message or message[0] != 0x40 + mode:
                continue
            body = message[1:]
            if self.is_can and body:
                body = body[1:1 + 2 * body[0]]                  # CAN: a count, then the pairs
            for i in range(0, len(body) - 1, 2):
                code = dtc.from_bytes(body[i], body[i + 1])
                if code:
                    found.append(code)
        return list(dict.fromkeys(found))

    def readiness(self) -> dict:
        data = self.query(1, 0x01)
        if not data:
            raise VehicleError("the car did not give the monitor status (PID 01)")
        return pids.readiness(data)

    def freeze_frame(self, names: Sequence[str] = pids.FREEZE_FRAME) -> dict:
        """Frame 0: the code that stored it and the values at that moment."""
        out: dict = {}
        cause = self.query(2, 0x02, 0)
        if cause and len(cause) >= 2:
            out["code"] = dtc.from_bytes(cause[0], cause[1])
        values = {}
        for name in names:
            spec = pids.lookup(name)
            data = self.query(2, spec.pid, 0)
            if data:
                values[spec.name] = pids.decode(spec.pid, data)
        out["values"] = values
        return out

    def vin(self) -> str:
        chars: list[int] = []
        for message in messages(self.send("0902")):
            if len(message) > 3 and message[0] == 0x49 and message[1] == 0x02:
                chars += message[3:]
        text = "".join(chr(c) for c in chars if 32 < c < 127)
        return text[-17:] if len(text) >= 17 else text

    def sample(self, names: Sequence[str], seconds: float, interval: float = 0.5,
               available: Sequence[int] | None = None, stop: Callable[[], bool] | None = None,
               clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep) -> list[dict]:
        """Rows {t (s), name: value...} for `seconds` (the caller caps it), at most one round per `interval`."""
        rows, start = [], clock()
        while clock() - start < seconds and not (stop and stop()):
            began = clock()
            row = {"t": round(began - start, 2)}
            for name, item in self.read(names, available).items():
                row[name] = item["value"]
            rows.append(row)
            rest = interval - (clock() - began)
            if rest > 0:
                sleep(rest)
        return rows

    # -- the one write ------------------------------------------------------ #

    def clear_codes(self, confirmed: bool = False) -> dict:
        """
        Mode 04: clears the stored and pending codes and the freeze frame, and RESETS the readiness monitors (they
        need drive cycles before an inspection). Only with confirmed=True (the user said yes in the dialog).
        """
        if confirmed is not True:
            raise VehicleError("clearing the codes needs the user's explicit confirmation")
        found = messages(self._exchange(CLEAR, timeout=max(self.timeout, 10)))
        done = any(message and message[0] == 0x44 for message in found)
        return {"cleared": done, "answer": "44 (positive)" if done else "no positive answer: engine off, ignition "
                "ON, then try again"}
