"""
Bench instruments over USB / LAN through pyvisa (optional; pyvisa-py works without a vendor VISA): the resources
found, and SCPI exchanges. Every command is sent by the tool only after the user's confirmation (a command can
switch an output on); the readings come back exactly as the instrument sent them, plus a float when they are one.
"""

from __future__ import annotations

import re

from engine.domains.engineering.electronics import ElectronicsError

SCPI = re.compile(r"^[*:A-Za-z][\w:*?.,; +\-\"']{0,200}$")
COMMON = {"identify": "*IDN?", "dc_voltage": "MEAS:VOLT:DC?", "ac_voltage": "MEAS:VOLT:AC?",
          "dc_current": "MEAS:CURR:DC?", "resistance": "MEAS:RES?", "frequency": "MEAS:FREQ?",
          "errors": "SYST:ERR?"}


def _manager():
    try:
        import pyvisa
    except ImportError as exc:
        raise ElectronicsError("pyvisa is not installed") from exc
    try:
        return pyvisa.ResourceManager()
    except Exception:                                   # no vendor VISA: the pure-Python backend
        try:
            return pyvisa.ResourceManager("@py")
        except Exception as exc:
            raise ElectronicsError(f"no VISA backend (install pyvisa-py): {exc}") from exc


def resources() -> list[str]:
    return list(_manager().list_resources())


def exchange(resource: str, commands: list[str], timeout_ms: int = 5000) -> list[dict]:
    """Sends each command; a query (ending in "?") reads the answer."""
    for command in commands:
        if not SCPI.match(command or ""):
            raise ElectronicsError(f"{command!r} is not a SCPI command")
    manager = _manager()
    try:
        instrument = manager.open_resource(resource)
    except Exception as exc:
        raise ElectronicsError(f"{resource} could not be opened: {exc}") from exc
    rows: list[dict] = []
    command = ""
    try:
        instrument.timeout = timeout_ms
        for command in commands:
            if command.rstrip().endswith("?"):
                answer = str(instrument.query(command)).strip()
                row = {"command": command, "answer": answer}
                try:
                    row["value"] = float(answer.split(",")[0])
                except ValueError:
                    pass
            else:
                instrument.write(command)
                row = {"command": command, "sent": True}
            rows.append(row)
    except Exception as exc:                            # the failing command named: the tool fails (review 2026-10-29)
        rows.append({"command": command, "error": f"{type(exc).__name__}: {exc}"})
    finally:
        instrument.close()
    return rows
