"""
Firmware files inspected, never run or written to a board here:

  Intel HEX (.hex / .ihx)  records checked (checksums, types), segments and address range, data size, start address
  UF2 (.uf2)               blocks, target address range, family (RP2040, ESP32-S2 / S3 / C3, SAMD21 / 51, nRF52840,
                           STM32...), missing / duplicated blocks
  ELF (.elf)               class, machine (AVR, ARM, Xtensa, RISC-V), entry point, section sizes (text / data / bss),
                           the flash / RAM estimate
  raw .bin                 size; an ESP image header (chip, segments, flash mode / size) or an ARM Cortex-M vector
                           table (initial stack pointer, reset handler)
"""

from __future__ import annotations

import struct
from pathlib import Path

from engine.domains.engineering.electronics import ElectronicsError
from engine.formats.common.budget import check_size

MAX_FIRMWARE_BYTES = 64 * 1024 * 1024
UF2_MAGIC = (0x0A324655, 0x9E5D5157, 0x0AB16F30)
UF2_FAMILIES = {0xE48BFF56: "RP2040", 0xE48BFF59: "RP2350 (ARM secure)", 0xE48BFF5A: "RP2350 (RISC-V)",
                0xE48BFF5B: "RP2350 (ARM non-secure)", 0x1C5F21B0: "ESP32", 0xBFDD4EEE: "ESP32-S2",
                0xC47E5767: "ESP32-S3", 0xD42BA06C: "ESP32-C3", 0x2B88D29C: "ESP32-C2", 0x540DDF62: "ESP32-C6",
                0x68ED2B88: "SAMD21", 0x55114460: "SAMD51", 0xADA52840: "nRF52840", 0x1B57745F: "nRF52",
                0x5EE21072: "STM32F1", 0x57755A57: "STM32F4", 0x6B846188: "STM32F3", 0x53B80F00: "STM32F7",
                0x4FB2D5BD: "i.MX RT10xx", 0x16573617: "ATmega32", 0x00FF6919: "STM32L4"}
ELF_MACHINES = {83: "AVR", 40: "ARM", 94: "Xtensa (ESP32 / ESP8266)", 243: "RISC-V", 3: "x86", 62: "x86-64",
                183: "AArch64", 8: "MIPS"}
FLASH_SECTIONS = (".text", ".rodata", ".data", ".isr_vector", ".vectors", ".flash.text", ".flash.rodata",
                  ".iram0.text", ".dram0.data", ".init", ".fini", ".ARM.exidx", ".boot2")
RAM_SECTIONS = (".data", ".bss", ".noinit", ".dram0.data", ".dram0.bss", ".heap", ".stack")
ESP_CHIPS = {0: "ESP32", 2: "ESP32-S2", 5: "ESP32-C3", 9: "ESP32-S3", 12: "ESP32-C2", 13: "ESP32-C6", 16: "ESP32-H2"}
ESP32_FLASH_SIZES = {0: "1MB", 1: "2MB", 2: "4MB", 3: "8MB", 4: "16MB", 5: "32MB", 6: "64MB", 7: "128MB"}
ESP8266_FLASH_SIZES = {0: "512KB", 1: "256KB", 2: "1MB", 3: "2MB", 4: "4MB", 5: "2MB-c1", 6: "4MB-c1", 8: "8MB",
                       9: "16MB"}


def _read(path: Path) -> bytes:
    check_size(path, MAX_FIRMWARE_BYTES, ElectronicsError, "firmware file too large (over 64 MB)")
    return path.read_bytes()


def read_hex(path: Path) -> dict:
    """Intel HEX: every record checked; segments merged when contiguous."""
    text = _read(path).decode("ascii", "replace")
    base, data_bytes, records = 0, 0, 0
    segments: list[list[int]] = []
    problems: list[str] = []
    start = None
    ended = False
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        if not line.startswith(":") or len(line) < 11:
            problems.append(f"line {number}: not a HEX record")
            continue
        try:
            payload = bytes.fromhex(line[1:])
        except ValueError:
            problems.append(f"line {number}: not hexadecimal")
            continue
        count, address, kind = payload[0], (payload[1] << 8) | payload[2], payload[3]
        if len(payload) != count + 5:
            problems.append(f"line {number}: length does not match the byte count")
            continue
        if sum(payload) & 0xFF:
            problems.append(f"line {number}: wrong checksum")
        records += 1
        data = payload[4:4 + count]
        if kind == 0:
            absolute = base + address
            data_bytes += count
            if segments and segments[-1][1] == absolute:
                segments[-1][1] += count
            else:
                segments.append([absolute, absolute + count])
        elif kind == 1:
            ended = True
            break
        elif kind == 2:
            base = int.from_bytes(data, "big") << 4
        elif kind == 4:
            base = int.from_bytes(data, "big") << 16
        elif kind in (3, 5):
            start = int.from_bytes(data, "big")
        else:
            problems.append(f"line {number}: unknown record type {kind}")
        if len(problems) > 20:
            problems.append("... (stopped after 20 problems)")
            break
    if not ended:
        problems.append("no end-of-file record: the file is truncated")
    if not segments:
        raise ElectronicsError(f"{path.name}: no data records")
    return {"format": "Intel HEX", "records": records, "data_bytes": data_bytes,
            "address_range": [hex(segments[0][0]), hex(max(end for _s, end in segments) - 1)],
            "segments": [{"start": hex(s), "end": hex(e - 1), "bytes": e - s} for s, e in segments[:20]],
            "start_address": hex(start) if start is not None else None, "problems": problems,
            "valid": not problems}


def read_uf2(path: Path) -> dict:
    blob = _read(path)
    if len(blob) % 512 or not blob:
        raise ElectronicsError(f"{path.name}: a UF2 file is made of 512-byte blocks")
    families: dict[str, int] = {}
    addresses = []
    seen: set[int] = set()
    total = None
    problems: list[str] = []
    for index in range(len(blob) // 512):
        block = blob[index * 512:(index + 1) * 512]
        magic0, magic1, flags, target, size, number, count, family = struct.unpack_from("<8I", block)
        (magic_end,) = struct.unpack_from("<I", block, 508)
        if (magic0, magic1, magic_end) != UF2_MAGIC:
            problems.append(f"block {index}: bad magic numbers")
            continue
        if flags & 0x1:                               # "not main flash": comments / extra data
            continue
        total = count if total is None else total
        if number in seen:
            problems.append(f"block number {number} appears twice")
        seen.add(number)
        addresses.append((target, size))
        if flags & 0x2000:
            name = UF2_FAMILIES.get(family, f"unknown family 0x{family:08x}")
            families[name] = families.get(name, 0) + 1
    if total is not None:
        missing = total - len(seen)
        if missing > 0:
            problems.append(f"{missing} blocks missing of {total}")
    if not addresses:
        raise ElectronicsError(f"{path.name}: no valid UF2 blocks")
    low = min(a for a, _ in addresses)
    high = max(a + s for a, s in addresses)
    return {"format": "UF2", "blocks": len(addresses), "payload_bytes": sum(s for _a, s in addresses),
            "address_range": [hex(low), hex(high - 1)], "families": families, "problems": problems,
            "valid": not problems,
            "how_to_flash": "copy it onto the board's USB drive in bootloader mode (RP2040: hold BOOTSEL while "
                            "plugging in) - only when the user decides to"}


def read_elf(path: Path) -> dict:
    blob = _read(path)
    if blob[:4] != b"\x7fELF":
        raise ElectronicsError(f"{path.name} is not an ELF file")
    bits = {1: 32, 2: 64}.get(blob[4])
    endian = {1: "<", 2: ">"}.get(blob[5])
    if bits is None or endian is None:
        raise ElectronicsError("unknown ELF class / byte order")
    if bits == 32:
        header = struct.unpack_from(endian + "HHIIIIIHHHHHH", blob, 16)
        machine, entry, shoff = header[1], header[3], header[5]
        shentsize, shnum, shstrndx = header[10], header[11], header[12]
        section_format = endian + "IIIIIIIIII"
    else:
        header = struct.unpack_from(endian + "HHIQQQIHHHHHH", blob, 16)
        machine, entry, shoff = header[1], header[3], header[5]
        shentsize, shnum, shstrndx = header[10], header[11], header[12]
        section_format = endian + "IIQQQQIIQQ"
    sections = []
    if shoff and shnum and shoff + shnum * shentsize <= len(blob):
        raw = [struct.unpack_from(section_format, blob, shoff + i * shentsize) for i in range(shnum)]
        names_offset = raw[shstrndx][4] if shstrndx < len(raw) else 0

        def name_at(offset: int) -> str:
            start = names_offset + offset
            end = blob.find(b"\0", start)
            return blob[start:end].decode("ascii", "replace") if end > start else ""

        for entry_raw in raw:
            name, kind, flags, address, _offset, size = (entry_raw[0], entry_raw[1], entry_raw[2], entry_raw[3],
                                                         entry_raw[4], entry_raw[5])
            if flags & 0x2 and size:                  # SHF_ALLOC: in the program image
                sections.append({"name": name_at(name), "address": hex(address), "size": size,
                                 "type": "nobits" if kind == 8 else "progbits"})
    flash = sum(s["size"] for s in sections if s["type"] == "progbits" and
                (s["name"] in FLASH_SECTIONS or s["name"].startswith((".text", ".rodata"))))
    ram = sum(s["size"] for s in sections if s["name"] in RAM_SECTIONS or s["name"].startswith((".bss", ".data")))
    return {"format": f"ELF{bits}", "machine": ELF_MACHINES.get(machine, f"machine {machine}"),
            "entry": hex(entry), "sections": sections[:40], "flash_estimate_bytes": flash,
            "ram_static_bytes": ram, "has_debug_info": b".debug_info" in blob,
            "note": "sizes from the section headers; the compiler's size report (elx_build compile) is the "
                    "reference"}


def read_bin(path: Path) -> dict:
    blob = _read(path)
    result: dict = {"format": "raw binary", "bytes": len(blob)}
    if blob[:1] == b"\xe9" and len(blob) >= 24:
        segments, mode, size_freq = blob[1], blob[2], blob[3]
        chip = struct.unpack_from("<H", blob, 12)[0] if len(blob) >= 14 else None
        # the ESP8266 has no extended header (no chip id) and its own flash-size codes (esptool's targets/esp8266.py
        # FLASH_SIZES), not the ESP32 family's (review 2026-10-29)
        sizes = ESP32_FLASH_SIZES if chip in ESP_CHIPS else ESP8266_FLASH_SIZES
        result.update({"format": "ESP application image", "segments": segments,
                       "flash_mode": {0: "QIO", 1: "QOUT", 2: "DIO", 3: "DOUT"}.get(mode, str(mode)),
                       "flash_size": sizes.get(size_freq >> 4, "?"),
                       "chip": ESP_CHIPS.get(chip, "ESP8266 / unknown") if chip is not None else "?"})
    elif len(blob) >= 8:
        stack, reset = struct.unpack_from("<II", blob, 0)
        if 0x20000000 <= stack <= 0x20100000 and reset & 1 and reset < 0x20000000:
            result.update({"format": "ARM Cortex-M image", "initial_stack_pointer": hex(stack),
                           "reset_handler": hex(reset & ~1)})
    return result


def inspect(path: Path) -> dict:
    suffix = path.suffix.lower()
    if suffix in (".hex", ".ihx", ".ihex"):
        return read_hex(path)
    if suffix == ".uf2":
        return read_uf2(path)
    if suffix in (".elf", ".axf", ".out"):
        return read_elf(path)
    if suffix == ".bin":
        return read_bin(path)
    raise ElectronicsError("firmware: .hex, .uf2, .elf or .bin")
