"""
Serial ports (pyserial, optional): the boards plugged in, a read with baud detection, the numbers in the lines for a
chart, and sending a line. Sending is done only by the tool after the user's confirmation; reading never writes.

Opening a port resets most Arduino boards (DTR): read() says so. Permission problems get the per-OS guidance (on
Linux the user's account must be in the "dialout" group: a one-time command the USER runs).
"""

from __future__ import annotations

import glob
import re
import sys
import time

from engine.domains.engineering.electronics import ElectronicsError

COMMON_BAUDS = (115200, 9600, 57600, 38400, 19200, 74880, 230400, 4800)
NUMBER = re.compile(r"(?:([A-Za-z_][\w ]{0,24}?)\s*[:=]\s*)?([+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)")
USB_VENDORS = {"2341": "Arduino", "2a03": "Arduino (.org)", "1a86": "CH340 (clone boards)", "10c4": "CP210x (ESP32 / "
               "ESP8266 boards)", "0403": "FTDI", "303a": "Espressif (native USB)", "2e8a": "Raspberry Pi (RP2040)",
               "16c0": "Teensy", "0483": "STMicroelectronics", "239a": "Adafruit"}


def permission_help(port: str) -> str:
    if sys.platform.startswith("linux"):
        return (f"no permission to open {port}: the user runs once `sudo usermod -a -G dialout $USER` (Arch: uucp), "
                "then logs out and in again")
    if sys.platform == "darwin":
        return f"{port} could not be opened: use the /dev/cu.* name and close other serial monitors"
    return f"{port} could not be opened: close the Arduino IDE serial monitor or other programs using the COM port"


def _serial():
    try:
        import serial                                  # noqa: F401  (pyserial)
        import serial.tools.list_ports                  # noqa: F401
    except ImportError as exc:
        raise ElectronicsError("pyserial is not installed") from exc
    return serial


def list_ports() -> list[dict]:
    """The serial ports with their USB ids (pyserial), else the device names found (Linux / macOS)."""
    try:
        serial = _serial()
    except ElectronicsError:
        names = sorted(glob.glob("/dev/ttyUSB*") + glob.glob("/dev/ttyACM*") + glob.glob("/dev/cu.usb*"))
        return [{"port": name, "description": "", "usb": ""} for name in names]
    ports = []
    for info in serial.tools.list_ports.comports():
        vid = f"{info.vid:04x}" if info.vid is not None else ""
        pid = f"{info.pid:04x}" if info.pid is not None else ""
        ports.append({"port": info.device, "description": info.description or "", "vid": vid, "pid": pid,
                      "maker": USB_VENDORS.get(vid, ""), "serial_number": info.serial_number or ""})
    return ports


def _printable_ratio(data: bytes) -> float:
    if not data:
        return 0.0
    good = sum(1 for b in data if 32 <= b < 127 or b in (9, 10, 13))
    return good / len(data)


def _open(port: str, baud: int, timeout: float):
    serial = _serial()
    try:
        return serial.Serial(port, baud, timeout=timeout)
    except PermissionError as exc:
        raise ElectronicsError(permission_help(port)) from exc
    except serial.SerialException as exc:
        text = str(exc)
        if "Permission denied" in text or "Access is denied" in text:
            raise ElectronicsError(permission_help(port)) from exc
        raise ElectronicsError(f"{port} could not be opened: {text}") from exc


def _collect(handle, seconds: float, max_bytes: int) -> bytes:
    data = bytearray()
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline and len(data) < max_bytes:
        chunk = handle.read(min(4096, max_bytes - len(data)))
        if chunk:
            data += chunk
    return bytes(data)


def detect_baud(port: str, seconds_each: float = 1.5) -> dict:
    """Tries the common rates; the one whose bytes are mostly printable text wins."""
    scores = []
    for baud in COMMON_BAUDS:
        with _open(port, baud, 0.2) as handle:
            data = _collect(handle, seconds_each, 4096)
        scores.append((round(_printable_ratio(data), 3), len(data), baud))
        if scores[-1][0] > 0.97 and len(data) > 20:
            break
    best = max(scores, key=lambda s: (s[0], s[1]))
    return {"baud": best[2] if best[1] else None, "tried": [{"baud": b, "printable": r, "bytes": n}
                                                            for r, n, b in scores]}


def read(port: str, baud: int, seconds: float, max_bytes: int = 200_000) -> dict:
    with _open(port, baud, 0.2) as handle:
        data = _collect(handle, seconds, max_bytes)
    text = data.decode("utf-8", "replace")
    return {"port": port, "baud": baud, "seconds": seconds, "bytes": len(data), "text": text,
            "printable": round(_printable_ratio(data), 3),
            "note": "opening the port resets most Arduino boards: the first lines are the start of the sketch"}


def send(port: str, baud: int, text: str, newline: str = "\n", read_seconds: float = 2.0) -> dict:
    """Writes one line (the tool asks the user first) and reads the answer for a moment."""
    with _open(port, baud, 0.2) as handle:
        time.sleep(0.1)
        written = handle.write((text + newline).encode("utf-8"))
        answer = _collect(handle, read_seconds, 20_000)
    return {"port": port, "baud": baud, "sent": text, "bytes_written": written,
            "answer": answer.decode("utf-8", "replace")}


def numbers(text: str, max_series: int = 8) -> dict:
    """Numbers per line -> series by label ("temp: 21.5", "x=3") or by column (CSV / Serial Plotter style)."""
    series: dict[str, list[float]] = {}
    lines = 0
    for line in text.splitlines():
        found = NUMBER.findall(line)
        if not found:
            continue
        lines += 1
        for column, (label, value) in enumerate(found):
            key = label.strip() or f"value {column + 1}"
            if key not in series and len(series) >= max_series:
                continue
            series.setdefault(key, []).append(float(value))
    stats = {key: {"count": len(values), "min": min(values), "max": max(values),
                   "mean": round(sum(values) / len(values), 6), "last": values[-1]}
             for key, values in series.items() if values}
    return {"lines_with_numbers": lines, "series": series, "stats": stats}
