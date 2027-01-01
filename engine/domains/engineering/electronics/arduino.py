"""
Command lines of the board tools and the parsing of what they print. Nothing is run here: the tools
(engine/domains/engineering/electronics/tools/) run them, compile / search in the task sandbox, upload only after the user's
confirmation.

  arduino-cli   board list (JSON), compile (gcc diagnostics, program / RAM size), upload, burn-bootloader,
                core / lib search and install (index downloads need the user's online OK)
  PlatformIO    pio run (build), pio run -t upload
  mpremote      MicroPython / CircuitPython boards: copy a file, run a script
  esptool       firmware images written to ESP32 / ESP8266 flash (a separate, warned action)

arduino-cli builds a sketch only from a folder named like its .ino file: prepare_sketch() copies a loose .ino (and
the .h / .cpp next to it) into such a folder in the chat's outputs, never moving or renaming the user's files.
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

from engine.domains.engineering.electronics import ElectronicsError
from engine.storage.output_names import clean_stem, free_folder

SKETCH_SUFFIXES = (".ino", ".pde")
SOURCE_SUFFIXES = (".ino", ".pde", ".h", ".hpp", ".c", ".cpp", ".S")
_FQBN = re.compile(r"^[A-Za-z0-9_.-]+:[A-Za-z0-9_.-]+:[A-Za-z0-9_.-]+(?::[A-Za-z0-9_.=,-]+)?$")
_PORT = re.compile(r"^(?:/dev/[A-Za-z0-9_./-]+|COM\d+|\\\\\.\\COM\d+|[0-9.]+(?::\d+)?)$")
_DIAGNOSTIC = re.compile(r"^(?P<file>[^\n:]+?):(?P<line>\d+):(?:(?P<column>\d+):)?\s*(?P<level>fatal error|error|"
                         r"warning|note):\s*(?P<text>.+)$", re.M)
_SIZE = re.compile(r"Sketch uses (\d+) bytes \((\d+)%\) of program storage space\. Maximum is (\d+) bytes")
_RAM = re.compile(r"Global variables use (\d+) bytes \((\d+)%\) of dynamic memory, leaving (-?\d+) bytes for local "
                  r"variables\. Maximum is (\d+) bytes")
_MISSING_HEADER = re.compile(r"fatal error: ([\w./-]+\.h): No such file or directory")
_LIBRARY_SPEC = re.compile(r"^[A-Za-z0-9 _.+-]{1,80}(?:@[0-9][0-9A-Za-z.+-]*)?$")
_CORE_SPEC = re.compile(r"^[A-Za-z0-9_.-]+:[A-Za-z0-9_.-]+(?:@[0-9][0-9A-Za-z.+-]*)?$")


def valid_fqbn(fqbn: str) -> str:
    text = str(fqbn or "").strip()
    if not _FQBN.match(text):
        raise ElectronicsError(f"{fqbn!r} is not a board FQBN (vendor:architecture:board, e.g. arduino:avr:uno)")
    return text


def valid_port(port: str) -> str:
    text = str(port or "").strip()
    if not _PORT.match(text):
        raise ElectronicsError(f"{port!r} is not a serial port (/dev/ttyUSB0, /dev/ttyACM0, /dev/cu.usbmodem..., COM3)")
    return text


# --------------------------------------------------------------------------- #
# Sketch folders
# --------------------------------------------------------------------------- #

def sketch_folder(path: Path) -> Path | None:
    """The folder arduino-cli can build as is (a folder named like its main .ino), None otherwise."""
    folder = path if path.is_dir() else path.parent
    if (folder / f"{folder.name}.ino").is_file() or (folder / f"{folder.name}.pde").is_file():
        return folder
    return None


def prepare_sketch(path: Path, outputs: Path) -> tuple[Path, bool]:
    """
    The folder to build: the user's own when it is already a valid sketch folder (read only, never written), else a
    COPY in the outputs folder (the .ino renamed inside the copy, its .h / .cpp neighbours copied with it).
    Returns (folder, copied).
    """
    if path.is_dir():
        inos = sorted(p for p in path.iterdir() if p.suffix.lower() in SKETCH_SUFFIXES)
        if not inos:
            raise ElectronicsError(f"{path} has no .ino sketch")
        main = inos[0]
    else:
        main = path
    if main.suffix.lower() not in SKETCH_SUFFIXES:
        raise ElectronicsError("give a .ino sketch or its folder (PlatformIO projects: platformio.ini)")
    folder = sketch_folder(main)
    if folder is not None:
        return folder, False
    target = free_folder(outputs, clean_stem(main.stem, "sketch", dots=False))
    shutil.copy2(main, target / f"{target.name}.ino")
    for neighbour in main.parent.iterdir():
        if neighbour != main and neighbour.is_file() and neighbour.suffix in SOURCE_SUFFIXES[2:]:
            shutil.copy2(neighbour, target / neighbour.name)
        elif neighbour != main and neighbour.is_file() and neighbour.suffix.lower() in SKETCH_SUFFIXES and \
                not _own_sketch(neighbour):              # the other tabs of the sketch (review 2026-10-29)
            shutil.copy2(neighbour, target / neighbour.name)
    return target, True


def _own_sketch(path: Path) -> bool:
    """A .ino with its own setup() / loop() is another sketch, not a tab of this one."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return True
    return bool(re.search(r"\bvoid\s+(?:setup|loop)\s*\(", text))


def is_platformio(path: Path) -> Path | None:
    folder = path if path.is_dir() else path.parent
    for candidate in (folder, *folder.parents[:2]):
        if (candidate / "platformio.ini").is_file():
            return candidate
    return None


# --------------------------------------------------------------------------- #
# Commands
# --------------------------------------------------------------------------- #

def board_list_command(cli: str) -> list[str]:
    return [cli, "board", "list", "--format", "json"]


def compile_command(cli: str, folder: Path, fqbn: str, build: Path, warnings: str = "default") -> list[str]:
    return [cli, "compile", "--fqbn", valid_fqbn(fqbn), "--build-path", str(build), "--warnings", warnings,
            str(folder)]


def upload_command(cli: str, folder: Path, fqbn: str, port: str, build: Path, verify: bool = True) -> list[str]:
    command = [cli, "upload", "-p", valid_port(port), "--fqbn", valid_fqbn(fqbn), "--input-dir", str(build)]
    if verify:
        command.append("--verify")
    return command + [str(folder)]


def bootloader_command(cli: str, fqbn: str, port: str, programmer: str) -> list[str]:
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,40}", programmer or ""):
        raise ElectronicsError("programmer: the arduino-cli programmer id (arduinoasisp, usbasp, avrispmkii...)")
    return [cli, "burn-bootloader", "-b", valid_fqbn(fqbn), "-P", programmer, "-p", valid_port(port)]


def search_command(cli: str, what: str, query: str) -> list[str]:
    if what not in ("core", "lib"):
        raise ElectronicsError("search: core or lib")
    if not re.fullmatch(r"[\w .:+-]{1,80}", query or ""):
        raise ElectronicsError("query: letters, digits, spaces and . : + - only")
    return [cli, what, "search", query, "--format", "json"]


def install_command(cli: str, what: str, spec: str, url: str = "") -> list[str]:
    """core install vendor:arch@version / lib install "Name@version" (the version pinned when the user gave one)."""
    if what == "core":
        if not _CORE_SPEC.match(spec or ""):
            raise ElectronicsError("core: vendor:architecture[@version], e.g. esp32:esp32@3.0.7")
        command = [cli, "core", "install", spec]
        if url:
            if not re.match(r"^https://[\w.-]+/[\w./%@+-]+\.json$", url):
                raise ElectronicsError("additional boards URL: an https URL of a package_*_index.json")
            command += ["--additional-urls", url]
        return command
    if what == "lib":
        if not _LIBRARY_SPEC.match(spec or ""):
            raise ElectronicsError("library: its name as in the Library Manager, optionally @version")
        return [cli, "lib", "install", spec]
    raise ElectronicsError("install: core or lib")


def platformio_command(pio: str, project: Path, target: str = "", port: str = "", environment: str = "") -> list[str]:
    command = [pio, "run", "-d", str(project)]
    if environment:
        if not re.fullmatch(r"[\w.-]{1,60}", environment):
            raise ElectronicsError("environment: the [env:NAME] of platformio.ini")
        command += ["-e", environment]
    if target:
        command += ["-t", target]
    if port:
        command += ["--upload-port", valid_port(port)]
    return command


def mpremote_copy_command(mpremote: str, port: str, source: Path, remote_name: str) -> list[str]:
    if not re.fullmatch(r"[\w./-]{1,80}", remote_name or "") or ".." in remote_name:
        raise ElectronicsError("remote name: a file name on the board such as main.py or lib/sensor.py")
    return [mpremote, "connect", valid_port(port), "cp", str(source), f":{remote_name}"]


def esptool_flash_command(esptool: str, port: str, image: Path, address: str = "0x0", chip: str = "auto") -> list[str]:
    if not re.fullmatch(r"0x[0-9a-fA-F]{1,8}", address or ""):
        raise ElectronicsError("address: hexadecimal, e.g. 0x0 (ESP32-S3 / C3 / ESP8266) or 0x1000 (ESP32)")
    if chip not in ("auto", "esp32", "esp32s2", "esp32s3", "esp32c3", "esp32c6", "esp8266"):
        raise ElectronicsError("chip: auto, esp32, esp32s2, esp32s3, esp32c3, esp32c6, esp8266")
    return [esptool, "--chip", chip, "--port", valid_port(port), "write_flash", address, str(image)]


# --------------------------------------------------------------------------- #
# Output parsing
# --------------------------------------------------------------------------- #

def parse_board_list(text: str) -> list[dict]:
    """arduino-cli board list --format json (0.x list or 1.x {"detected_ports": [...]})."""
    try:
        data = json.loads(text or "[]")
    except json.JSONDecodeError as exc:
        raise ElectronicsError(f"arduino-cli board list: unreadable output ({exc})") from exc
    items = data.get("detected_ports", []) if isinstance(data, dict) else data
    boards = []
    for item in items or []:
        port = item.get("port") or {}
        properties = port.get("properties") or {}
        matches = item.get("matching_boards") or item.get("boards") or []
        boards.append({"port": port.get("address", ""), "protocol": port.get("protocol", ""),
                       "label": port.get("label") or port.get("protocol_label", ""),
                       "vid": properties.get("vid", ""), "pid": properties.get("pid", ""),
                       "serial_number": properties.get("serialNumber", ""),
                       "boards": [{"name": m.get("name", ""), "fqbn": m.get("fqbn", "")} for m in matches]})
    return boards


def parse_compile(text: str) -> dict:
    """gcc diagnostics (file, line, level, text), the program / RAM size, the headers that were not found."""
    diagnostics = []
    for match in _DIAGNOSTIC.finditer(text or ""):
        diagnostics.append({"file": Path(match.group("file").strip()).name, "line": int(match.group("line")),
                            "level": "error" if "error" in match.group("level") else match.group("level"),
                            "text": match.group("text").strip()})
    result: dict = {"errors": [d for d in diagnostics if d["level"] == "error"][:40],
                    "warnings": [d for d in diagnostics if d["level"] == "warning"][:40]}
    size = _SIZE.search(text or "")
    if size:
        result["program_bytes"] = int(size.group(1))
        result["program_pct"] = int(size.group(2))
        result["program_max_bytes"] = int(size.group(3))
    ram = _RAM.search(text or "")
    if ram:
        result["ram_bytes"] = int(ram.group(1))
        result["ram_pct"] = int(ram.group(2))
        result["ram_free_bytes"] = int(ram.group(3))
        if int(ram.group(2)) >= 75:
            result["ram_warning"] = "less than a quarter of the RAM left: stability problems are likely (use F() " \
                                    "for constant strings, smaller buffers)"
    missing = sorted(set(_MISSING_HEADER.findall(text or "")))
    if missing:
        result["missing_headers"] = missing
        result["hint"] = "a library is not installed: search it (elx_packages search lib) and install it with " \
                         "the user's OK"
    if "Unknown FQBN" in (text or "") or "platform not installed" in (text or "").lower():
        result["hint"] = "the board's core is not installed: elx_packages install core (with the user's OK)"
    return result


def parse_search(text: str, what: str) -> list[dict]:
    """core / lib search --format json -> name, id / latest version, a short description."""
    try:
        data = json.loads(text or "{}")
    except json.JSONDecodeError as exc:
        raise ElectronicsError(f"arduino-cli search: unreadable output ({exc})") from exc
    rows = []
    if what == "lib":
        libraries = data.get("libraries", []) if isinstance(data, dict) else data
        for lib in libraries or []:
            latest = lib.get("latest") or (lib.get("releases") or {}).get(lib.get("latest_version", ""), {}) or {}
            rows.append({"name": lib.get("name", ""), "version": latest.get("version", lib.get("latest_version", "")),
                         "author": latest.get("author", ""), "sentence": latest.get("sentence", ""),
                         "architectures": latest.get("architectures", [])})
    else:
        platforms = data.get("platforms", []) if isinstance(data, dict) else data
        for platform in platforms or []:
            releases = platform.get("releases") or {}
            latest = platform.get("latest_version") or platform.get("latest") or (sorted(releases)[-1] if releases
                                                                                  else "")
            name = (releases.get(latest) or {}).get("name") or platform.get("name", "")
            rows.append({"id": platform.get("id", ""), "version": latest, "name": name,
                         "maintainer": platform.get("maintainer", "")})
    return rows[:40]
