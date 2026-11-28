"""
L5.3c - serial ports (engine/domains/engineering/electronics/serial_port.py) on a fake pyserial (no board, no device):

  - the ports listed with their USB maker, or the device names found when pyserial is missing;
  - opening errors turned into the per-OS permission guidance or a clear message;
  - baud detection by printable text (early stop, nothing received), a timed read, a line sent and its answer;
  - the numbers of the lines as labelled / column series with their statistics.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from engine.domains.engineering.electronics import ElectronicsError
from engine.domains.engineering.electronics import serial_port

TEXT = b"temp: 21.5 hum=40\r\n"


class SerialException(Exception):
    pass


class FakePort:
    """Answers printable lines at `good_baud`, noise at any other rate; records what is written."""

    opened: list = []

    def __init__(self, port, baud, timeout, good_baud=9600, payload=TEXT, fail=None):
        if fail is not None:
            raise fail
        self.port, self.baud, self.written = port, baud, b""
        self.payload = payload if baud == good_baud else bytes(range(128, 160))
        FakePort.opened.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, size):
        chunk, self.payload = self.payload[:size], self.payload[size:]
        return chunk

    def write(self, data):
        self.written += data
        self.payload = b"OK " + data
        return len(data)


@pytest.fixture
def fake_serial(monkeypatch):
    FakePort.opened = []
    state = SimpleNamespace(options={}, comports=[])
    module = SimpleNamespace(
        Serial=lambda port, baud, timeout: FakePort(port, baud, timeout, **state.options),
        SerialException=SerialException,
        tools=SimpleNamespace(list_ports=SimpleNamespace(comports=lambda: state.comports)))
    monkeypatch.setattr(serial_port, "_serial", lambda: module)
    return state


def test_list_ports_with_usb_ids(fake_serial):
    fake_serial.comports = [
        SimpleNamespace(device="/dev/ttyACM0", description="Arduino Uno", vid=0x2341, pid=0x43, serial_number="85"),
        SimpleNamespace(device="/dev/ttyS0", description=None, vid=None, pid=None, serial_number=None)]
    ports = serial_port.list_ports()
    assert ports[0] == {"port": "/dev/ttyACM0", "description": "Arduino Uno", "vid": "2341", "pid": "0043",
                        "maker": "Arduino", "serial_number": "85"}
    assert ports[1]["vid"] == "" and ports[1]["maker"] == "" and ports[1]["description"] == ""


def test_list_ports_without_pyserial(monkeypatch):
    def missing():
        raise ElectronicsError("pyserial is not installed")

    monkeypatch.setattr(serial_port, "_serial", missing)
    monkeypatch.setattr(serial_port.glob, "glob",
                        lambda pattern: ["/dev/ttyUSB0"] if "USB" in pattern and "tty" in pattern else [])
    assert serial_port.list_ports() == [{"port": "/dev/ttyUSB0", "description": "", "usb": ""}]


def test_serial_import_error(monkeypatch):
    import builtins

    real_import = builtins.__import__

    def no_serial(name, *args, **kwargs):
        if name == "serial" or name.startswith("serial."):
            raise ImportError(name)
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_serial)
    with pytest.raises(ElectronicsError, match="pyserial is not installed"):
        serial_port._serial()


@pytest.mark.parametrize("platform, expected", [("linux", "dialout"), ("darwin", "/dev/cu.*"), ("win32", "COM port")])
def test_permission_help_per_os(monkeypatch, platform, expected):
    monkeypatch.setattr(serial_port.sys, "platform", platform)
    assert expected in serial_port.permission_help("/dev/ttyACM0")


def test_open_errors(fake_serial, monkeypatch):
    monkeypatch.setattr(serial_port.sys, "platform", "linux")
    fake_serial.options = {"fail": PermissionError(13, "denied")}
    with pytest.raises(ElectronicsError, match="dialout"):
        serial_port.read("/dev/ttyACM0", 9600, 0.01)
    fake_serial.options = {"fail": SerialException("[Errno 13] Permission denied: '/dev/ttyACM0'")}
    with pytest.raises(ElectronicsError, match="dialout"):
        serial_port.read("/dev/ttyACM0", 9600, 0.01)
    fake_serial.options = {"fail": SerialException("could not open port: No such file")}
    with pytest.raises(ElectronicsError, match="could not be opened: could not open port"):
        serial_port.read("/dev/ttyACM9", 9600, 0.01)


def test_detect_baud_stops_at_clear_text(fake_serial):
    fake_serial.options = {"good_baud": 57600, "payload": TEXT * 4}
    found = serial_port.detect_baud("/dev/ttyACM0", seconds_each=0.02)
    assert found["baud"] == 57600
    assert [t["baud"] for t in found["tried"]] == [115200, 9600, 57600]   # stopped once the text was clear
    assert found["tried"][0]["printable"] == 0.0 and found["tried"][2]["printable"] == 1.0


def test_detect_baud_best_of_all_and_nothing_received(fake_serial):
    fake_serial.options = {"good_baud": 4800, "payload": b"short"}       # too short to stop early
    found = serial_port.detect_baud("/dev/ttyACM0", seconds_each=0.01)
    assert found["baud"] == 4800 and len(found["tried"]) == len(serial_port.COMMON_BAUDS)
    fake_serial.options = {"good_baud": 0}                               # every rate: noise...

    class Silent(FakePort):
        def read(self, size):                                         # ...or rather nothing at all
            return b""

    serial_port._serial().Serial = lambda port, baud, timeout: Silent(port, baud, timeout)
    assert serial_port.detect_baud("/dev/ttyACM0", seconds_each=0.005)["baud"] is None


def test_read_and_max_bytes(fake_serial):
    fake_serial.options = {"payload": TEXT * 3}
    result = serial_port.read("/dev/ttyACM0", 9600, 0.02)
    assert result["bytes"] == len(TEXT) * 3 and result["text"].startswith("temp: 21.5")
    assert result["printable"] == 1.0 and "resets most Arduino boards" in result["note"]
    fake_serial.options = {"payload": TEXT * 3}
    assert serial_port.read("/dev/ttyACM0", 9600, 5.0, max_bytes=10)["bytes"] == 10   # stops at the cap


def test_send_writes_one_line_and_reads_the_answer(fake_serial):
    result = serial_port.send("/dev/ttyACM0", 9600, "LED ON", newline="\r\n", read_seconds=0.02)
    assert result["bytes_written"] == 8 and FakePort.opened[-1].written == b"LED ON\r\n"
    assert result["answer"] == "OK LED ON\r\n" and result["sent"] == "LED ON"


def test_printable_ratio():
    assert serial_port._printable_ratio(b"") == 0.0
    assert serial_port._printable_ratio(b"ab\t\n\x00\xff") == pytest.approx(4 / 6)


def test_numbers_labelled_and_columns():
    text = "temp: 21.5 hum=40\nnoise line\ntemp: 22.5 hum=42\n1,2,-3.5e1\n"
    result = serial_port.numbers(text)
    assert result["lines_with_numbers"] == 3
    assert result["series"]["temp"] == [21.5, 22.5] and result["series"]["hum"] == [40.0, 42.0]
    assert result["series"]["value 3"] == [-35.0]
    assert result["stats"]["temp"] == {"count": 2, "min": 21.5, "max": 22.5, "mean": 22.0, "last": 22.5}
    capped = serial_port.numbers("1 2 3 4\n5 6 7 8\n", max_series=2)
    assert list(capped["series"]) == ["value 1", "value 2"] and capped["series"]["value 2"] == [2.0, 6.0]
    assert serial_port.numbers("") == {"lines_with_numbers": 0, "series": {}, "stats": {}}
