"""
The sound case ("no sound", "the headphones do not work", "it plays on the wrong output", "device busy"), part 1:
the observations. Every fact comes from a read-only probe of the engine's machine and becomes a check whose
CONFIRMED state is the healthy one (the verification after a fix wants it CONFIRMED again).

  cards      /proc/asound/cards: the ALSA cards and their drivers; lspci -nnk: the audio controllers and the driver
             bound (a controller without one, a SOF DSP); USB audio interfaces (class 01) in /sys/bus/usb/devices
  access     /dev/snd: may this user open the card's control and playback nodes (the seat's ACL or the audio group)
  kernel     this boot's kernel lines about sound: SOF / HDA firmware not loaded, codec errors, module signatures
  server     the sound server: pipewire, wireplumber, pipewire-pulse (user services), pulseaudio
  outputs    the outputs (sinks), the default one, its mute, volume and active port: pactl (pulseaudio-utils), else
             wpctl (wireplumber)
  mixer      ALSA's own mixer switches (amixer scontents) of the default output's card: Master / Speaker /
             Headphone off below the sound server
  holders    a program other than the sound server holding a playback node; the server's journal saying "busy"

Nothing here plays a sound or changes a setting: pactl / wpctl / amixer / aplay only in their read forms
(probes.READ_FORMS). The rules are in audio_rules.py.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from engine.domains.computing.sysadmin.redact import redact_text
from engine.domains.computing.sysadmin.technician import common, probes
from engine.domains.computing.sysadmin.technician.evidence import (
    ABSENT, CONFIRMED, DENIED, INCONCLUSIVE, TOOL_MISSING, Case)

CARD_LINE = re.compile(r"^\s*(\d+)\s+\[(\S+)\s*\]:\s+(\S+)\s+-\s+(.*)$")
AUDIO_PCI = re.compile(r"^(?:Audio device|Multimedia audio controller)\b", re.I)
SERVER_UNITS = ("pipewire", "wireplumber", "pipewire-pulse", "pulseaudio")
SERVER_PROCESSES = frozenset({"pipewire", "wireplumber", "pipewire-pulse", "pulseaudio"})
KERNEL_GREP = "snd|sof|hda|audio|sound|codec|firmware|module verification|key was rejected|unsigned module"
KERNEL_LINES = {
    "firmware": re.compile(r"sof.*(?:firmware|fw|topology).*(?:fail|error|missing|not found)|Direct firmware load "
                           r"for \S*(?:sof|intel/|hda|dsp|cs35l|tas2)\S* failed", re.I),
    "codec": re.compile(r"(?:snd_hda|hda[-_ ]intel|sof-audio|snd_sof).*(?:error|fail|timeout)|azx_get_response "
                        r"timeout|codec_read: no response|no codecs found", re.I),
    "signature": re.compile(r"module verification failed|Key was rejected by service|Loading of unsigned module",
                            re.I),
}
# what the owner names -> the kind of output (sink_kind)
WANTED = (("bluetooth", re.compile(r"\bbluetooth\b|\bairpods?\b|\bbuds\b|\bbt\b", re.I)),
          ("usb", re.compile(r"\busb\b|\bdac\b", re.I)),
          ("hdmi", re.compile(r"\bhdmi\b|\bdisplay ?port\b|\b(?:tv|televisore|televisione|monitor|schermo)\b", re.I)),
          ("analog", re.compile(r"\bcuffi[ae]\b|\bheadphones?\b|\bjack\b|\baltoparlant[ei]\b|\bspeakers?\b|"
                                r"\bcasse\b|\bauricolar[ei]\b|\bearphones?\b", re.I)))
MAX_SINKS = 12


@dataclass
class Observations:
    cards: list[dict] = field(default_factory=list)          # index, id, driver, name
    controllers: list[dict] = field(default_factory=list)    # lspci rows: slot, name, driver, modules
    usb: list[dict] = field(default_factory=list)            # USB audio interfaces
    nodes: list[str] = field(default_factory=list)           # /dev/snd/pcmC*D*p
    access: bool | None = None
    kernel: dict[str, list[str]] = field(default_factory=dict)
    units: dict[str, str] = field(default_factory=dict)      # pipewire -> active...
    server_reached: bool | None = None                      # pactl / wpctl could talk to a sound server
    backend: str = ""                                        # pactl | wpctl | ""
    sinks: list[dict] = field(default_factory=list)          # id, name, description, muted, volume, default, kind...
    mixer: dict[str, dict] = field(default_factory=dict)     # ALSA control -> muted / volume (default's card)
    mixer_card: int | None = None
    holders: list = field(default_factory=list)              # probes.Holder (not the sound server)
    holders_hidden: bool = False
    server_busy: list[str] = field(default_factory=list)     # the server's journal lines saying busy
    user: dict = field(default_factory=dict)
    loaded: dict[str, bool] = field(default_factory=dict)    # the modules lspci offers for an unbound controller
    wanted: str = ""                                         # the kind of output the owner named

    @property
    def default(self) -> dict:
        return next((sink for sink in self.sinks if sink.get("default")), {})

    @property
    def real_sinks(self) -> list[dict]:
        return [sink for sink in self.sinks if sink.get("kind") != "dummy"]


# --------------------------------------------------------------------------- #
# Parsers (pure: tested on recorded outputs)
# --------------------------------------------------------------------------- #

def parse_cards(text: str) -> list[dict]:
    """/proc/asound/cards: index, id, driver, name ("--- no soundcards ---" = [])."""
    cards = []
    for line in text.splitlines():
        match = CARD_LINE.match(line)
        if match:
            cards.append({"index": int(match.group(1)), "id": match.group(2), "driver": match.group(3),
                          "name": match.group(4).strip()})
    return cards


def parse_pactl_info(text: str) -> dict[str, str]:
    values = {}
    for line in text.splitlines():
        key, sep, value = line.partition(":")
        if sep and key.strip() in ("Server Name", "Default Sink", "Default Source"):
            values[key.strip()] = value.strip()
    return values


def parse_pactl_sinks(text: str, default: str = "") -> list[dict]:
    """`pactl list sinks` (C locale): name, description, mute, volume %, card, active port and its availability."""
    sinks: list[dict] = []
    current: dict | None = None
    section = ""
    for line in text.splitlines():
        match = re.match(r"^Sink #(\d+)", line)
        if match:
            current = {"id": match.group(1), "ports": {}}
            sinks.append(current)
            section = ""
            continue
        if current is None:
            continue
        stripped = line.strip()
        if line.startswith("\t") and not line.startswith("\t\t"):
            key, _, value = stripped.partition(":")
            section = key
            value = value.strip()
            if key == "Name":
                current["name"] = value
            elif key == "Description":
                current["description"] = value
            elif key == "Mute":
                current["muted"] = value.lower() == "yes"
            elif key == "Volume":
                percents = [int(p) for p in re.findall(r"(\d+)%", value)]
                current["volume"] = round(sum(percents) / len(percents)) if percents else None
            elif key == "Active Port":
                current["active_port"] = value
            elif key == "State":
                current["state"] = value
        elif line.startswith("\t\t") and section == "Properties":
            key, _, value = stripped.partition(" = ")
            if key == "alsa.card":
                current["card"] = value.strip('"')
        elif line.startswith("\t\t") and section == "Ports":
            port, _, rest = stripped.partition(": ")
            current["ports"][port] = "no" if "not available" in rest else "yes" if "available)" in rest \
                and "availability unknown" not in rest else "unknown"
    for sink in sinks:
        sink["default"] = bool(default) and sink.get("name") == default
        port = sink.get("active_port", "")
        sink["port_available"] = sink["ports"].get(port, "unknown") if port else "unknown"
        sink["kind"] = sink_kind(sink.get("name", ""), sink.get("description", ""))
    return sinks


def parse_wpctl_status(text: str) -> list[dict]:
    """`wpctl status`: the Audio section's sinks: id, description, volume %, muted, default (*)."""
    sinks, in_audio, in_sinks = [], False, False
    for line in text.splitlines():
        if line.strip() and not line.startswith((" ", "\t", "│", "├", "└")):
            in_audio, in_sinks = line.strip() == "Audio", False
            continue
        if not in_audio:
            continue
        bare = line.strip(" │├└─\t")
        if bare.endswith(":"):
            in_sinks = bare == "Sinks:"
            continue
        match = re.match(r"^(\*)?\s*(\d+)\.\s+(.+?)\s*\[vol:\s*([\d.]+)(\s+MUTED)?\]", bare)
        if in_sinks and match:
            description = match.group(3).strip()
            sinks.append({"id": match.group(2), "name": "", "description": description,
                          "volume": round(float(match.group(4)) * 100), "muted": bool(match.group(5)),
                          "default": bool(match.group(1)), "kind": sink_kind("", description),
                          "port_available": "unknown"})
    return sinks


def parse_wpctl_volume(text: str) -> tuple[int | None, bool]:
    match = re.search(r"Volume:\s*([\d.]+)", text)
    return (round(float(match.group(1)) * 100) if match else None), "MUTED" in text


def parse_wpctl_inspect(text: str) -> dict[str, str]:
    values = {}
    for line in text.splitlines():
        key, sep, value = line.strip().lstrip("* ").partition(" = ")
        if sep:
            values[key.strip()] = value.strip().strip('"')
    return values


def parse_amixer(text: str) -> dict[str, dict]:
    """`amixer -c N scontents`: control -> muted (every playback channel [off]), volume % (first channel)."""
    controls: dict[str, dict] = {}
    current = ""
    for line in text.splitlines():
        match = re.match(r"^Simple mixer control '([^']+)',(\d+)", line)
        if match:
            current = match.group(1)
            controls[current] = {"switches": [], "volume": None, "playback": False}
            continue
        if not current or "Playback" not in line or ":" not in line:
            continue
        item = controls[current]
        if "Capabilities" in line:
            continue
        switches = re.findall(r"\[(on|off)\]", line)
        if switches:
            item["switches"] += switches
            item["playback"] = True
        percent = re.search(r"\[(\d+)%\]", line)
        if percent and item["volume"] is None:
            item["volume"] = int(percent.group(1))
    return {name: {"muted": bool(item["switches"]) and all(s == "off" for s in item["switches"]),
                   "volume": item["volume"]} for name, item in controls.items() if item["playback"]}


def sink_kind(name: str, description: str) -> str:
    text = f"{name} {description}".lower()
    if name == "auto_null" or "dummy output" in text or "uscita fittizia" in text:
        return "dummy"
    if name.startswith("bluez") or "bluetooth" in text or "bluez" in text:
        return "bluetooth"
    if "hdmi" in text or "displayport" in text:
        return "hdmi"
    if ".usb-" in name or name.startswith("alsa_output.usb") or " usb" in f" {text}":
        return "usb"
    return "analog"


INSTEAD = re.compile(r"\binstead of (?:the |my )?([\w-]+(?: [\w-]+)?)|\binvece (?:che )?(?:dalle|dagli|dai|dal|nelle|"
                     r"negli|nel|sulle|sul|con le|con gli|con il) ([\w-]+)", re.I)


def wanted_kind(request: str) -> str:
    """The kind of output the owner wants: the one after "instead of" / "invece che", else the first one named."""
    text = request or ""
    instead = INSTEAD.search(text)
    if instead:
        named = instead.group(1) or instead.group(2) or ""
        kind = next((kind for kind, pattern in WANTED if pattern.search(named)), "")
        if kind:
            return kind
    found = [(match.start(), kind) for kind, pattern in WANTED for match in [pattern.search(text)] if match]
    return min(found)[1] if found else ""


# --------------------------------------------------------------------------- #
# Collection
# --------------------------------------------------------------------------- #

def collect(case: Case, fs: probes.Fs, request: str = "", arguments: dict | None = None,
            earlier: dict | None = None) -> Observations:
    """Every read-only probe of the sound case (nothing plays, nothing changes)."""
    from concurrent.futures import ThreadPoolExecutor

    seen = Observations(wanted=wanted_kind(request))
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="technician-kernel-log") as pool:
        kernel_log = pool.submit(common.kernel_log, KERNEL_GREP)
        _cards(case, fs, seen)
        _server(case, seen)
        _outputs(case, seen)
        _mixer(case, seen)
        _holders(case, fs, seen)
        seen.kernel = common.kernel_check(case, *kernel_log.result(), KERNEL_LINES)
    return seen


def _cards(case: Case, fs: probes.Fs, seen: Observations) -> None:
    seen.cards = parse_cards(fs.read("/proc/asound/cards"))
    seen.controllers = common.pci_devices(case, AUDIO_PCI, "controllers", "audio controllers (PCI)")
    seen.usb = common.usb_interfaces(fs, ("01",))
    seen.loaded = {name: fs.exists(f"/sys/module/{name}") for c in seen.controllers if not c["driver"]
                   for name in c.get("modules", [])[:2]}
    detail = "; ".join(f"card {c['index']} {c['id']} ({c['driver']}): {c['name']}" for c in seen.cards)
    if seen.usb:
        detail += ("; " if detail else "") + "USB audio: " + ", ".join(
            f"{u['name']} [{u['id']}] driver {u['driver'] or 'NONE'}" for u in seen.usb)
    case.check("cards", "sound card present (ALSA)", CONFIRMED if seen.cards else ABSENT,
               detail or "no sound card (/proc/asound/cards: no soundcards)", "/proc/asound/cards")
    seen.nodes = [f"/dev/snd/{name}" for name in fs.listdir("/dev/snd") if re.fullmatch(r"pcmC\d+D\d+p", name)]
    controls = [f"/dev/snd/{name}" for name in fs.listdir("/dev/snd") if re.fullmatch(r"controlC\d+", name)]
    if controls or seen.nodes:
        rights = [fs.node(path) for path in (controls[:1] + seen.nodes[:1])]
        seen.access = all(item.get("access") for item in rights if item.get("exists"))
        first = rights[0]
        case.check("access", "this user may open the sound card's nodes", CONFIRMED if seen.access else DENIED,
                   f"{(controls[:1] or seen.nodes[:1])[0]} {first.get('mode', '?')} group {first.get('group', '?')}",
                   "stat / access(/dev/snd/*)")
    seen.user = fs.user()


def _server(case: Case, seen: Observations) -> None:
    result = probes.run(["systemctl", "--user", "is-active", *SERVER_UNITS], timeout=5)
    states = result.stdout.split()
    if len(states) == len(SERVER_UNITS):
        seen.units = dict(zip(SERVER_UNITS, states))
    detail = ", ".join(f"{unit} {state}" for unit, state in seen.units.items() if state != "inactive" or
                       unit != "pulseaudio") or (result.stderr.strip() or result.problem())[:200]
    if not seen.units:
        case.check("server", "sound server running (PipeWire / PulseAudio)", TOOL_MISSING if result.missing else
                   INCONCLUSIVE, detail or "the user's service manager could not be asked", result.display)
        case.limit("the user's services could not be read (no user session bus: SSH or a service account?)")
        return
    up = seen.units.get("pipewire") == "active" or seen.units.get("pulseaudio") == "active"
    case.check("server", "sound server running (PipeWire / PulseAudio)", CONFIRMED if up else ABSENT, detail,
               result.display)


def _outputs(case: Case, seen: Observations) -> None:
    info = probes.run(["pactl", "info"], timeout=5)
    if not info.missing:
        seen.backend = "pactl"
        reached = info.ok and "Server Name" in info.stdout
        seen.server_reached = reached
        values = parse_pactl_info(info.stdout)
        if reached:
            listed = probes.run(["pactl", "list", "sinks"], timeout=8)
            seen.sinks = parse_pactl_sinks(listed.stdout, values.get("Default Sink", ""))[:MAX_SINKS]
            source = f"{info.display}; {listed.display}"
        else:
            source = info.display
            case.check("outputs", "sound outputs (sinks) of the sound server", ABSENT,
                       redact_text((info.stderr or info.stdout).strip())[:200] or "no sound server answered", source)
            return
    else:
        status = probes.run(["wpctl", "status"], timeout=5)
        if status.missing:
            case.check("outputs", "sound outputs (sinks) of the sound server", TOOL_MISSING,
                       "neither pactl (pulseaudio-utils) nor wpctl (wireplumber) is installed", "pactl; wpctl")
            return
        seen.backend = "wpctl"
        seen.server_reached = status.ok
        seen.sinks = parse_wpctl_status(status.stdout)[:MAX_SINKS]
        source = status.display
        default = seen.default
        if default:
            volume = probes.run(["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"], timeout=5)
            percent, muted = parse_wpctl_volume(volume.stdout)
            if percent is not None:
                default.update(volume=percent, muted=muted)
            values = parse_wpctl_inspect(probes.run(["wpctl", "inspect", "@DEFAULT_AUDIO_SINK@"], timeout=5).stdout)
            default.update(name=values.get("node.name", ""), card=values.get("alsa.card", "")
                           or values.get("api.alsa.pcm.card", ""))
            default["kind"] = sink_kind(default["name"], default["description"])
            source += f"; {volume.display}; wpctl inspect @DEFAULT_AUDIO_SINK@"
    default = seen.default
    lines = [f"{'*' if s.get('default') else ''}{s.get('description') or s.get('name')} [{s['kind']}]"
             for s in seen.sinks]
    case.check("outputs", "sound outputs (sinks) of the sound server", CONFIRMED if seen.real_sinks else ABSENT,
               "; ".join(lines) or "no output at all", source)
    if not default:
        return
    label = default.get("description") or default.get("name") or default.get("id")
    case.data["default_output"] = label
    case.check("mute", "default output not muted", ABSENT if default.get("muted") else CONFIRMED,
               f"{label}: {'MUTED' if default.get('muted') else 'not muted'}", source)
    if default.get("volume") is not None:
        case.check("volume", "default output volume above 0", CONFIRMED if default["volume"] > 2 else ABSENT,
                   f"{label}: {default['volume']}%", source)
    if default.get("port_available") == "no":
        case.check("port", "the default output's port is available (plugged in)", ABSENT,
                   f"{label}: active port {default.get('active_port')} not available (unplugged)", source)
    if seen.wanted:
        case.check("output_choice", f"the default output is of the kind asked for ({seen.wanted})",
                   CONFIRMED if default.get("kind") == seen.wanted else ABSENT, f"{label} is {default.get('kind')}",
                   source)


def _mixer(case: Case, seen: Observations) -> None:
    card = str(seen.default.get("card") or "")
    if not card.isdigit() and len(seen.cards) == 1:
        card = str(seen.cards[0]["index"])
    if not card.isdigit():
        return
    result = probes.run(["amixer", "-c", card, "scontents"], timeout=5)
    if result.missing or not result.ok:
        if result.missing:
            case.limit("amixer is not installed (package alsa-utils): the card's own mixer was not read")
        return
    seen.mixer_card = int(card)
    controls = parse_amixer(result.stdout)
    seen.mixer = {name: item for name, item in controls.items()
                  if re.match(r"^(?:Master|Speaker|Headphone|PCM|Front)$", name)}
    off = [name for name, item in seen.mixer.items() if item["muted"]]
    case.check("alsa_mixer", f"ALSA mixer switches on (card {card})", ABSENT if off else CONFIRMED,
               ("off: " + ", ".join(off)) if off else ", ".join(seen.mixer) or "no playback switch",
               result.display)


def _holders(case: Case, fs: probes.Fs, seen: Observations) -> None:
    from engine.domains.computing.sysadmin.fixes import carlegid_pids

    if seen.nodes:
        holders, seen.holders_hidden = fs.holders(seen.nodes)
        ours = carlegid_pids()
        seen.holders = [h for h in holders if h.name not in SERVER_PROCESSES and h.pid not in ours]
    journal = probes.run(["journalctl", "--user", "-b", "0", "-u", "pipewire", "-u", "wireplumber", "-u",
                          "pipewire-pulse", "-n", "300", "-q", "--no-pager", "-o", "cat"], timeout=10)
    if journal.ok:
        seen.server_busy = [redact_text(" ".join(line.split()))[:240] for line in journal.stdout.splitlines()
                            if re.search(r"Device or resource busy|\bEBUSY\b", line)][-5:]
    if not seen.nodes:
        return
    detail = "; ".join(f"{h.name} (pid {h.pid}) has {h.node} open" for h in seen.holders)
    if seen.server_busy:
        detail += ("; " if detail else "") + f"the sound server's journal: {seen.server_busy[-1]}"
    if seen.holders_hidden:
        case.limit("other users' processes are not visible without administrator rights")
    state = ABSENT if seen.holders or seen.server_busy else INCONCLUSIVE if seen.holders_hidden else CONFIRMED
    case.check("audio_free", "playback device free (no program outside the sound server holds it)", state,
               detail or "no other program holds it", "/proc/*/fd; journalctl --user -u pipewire -u wireplumber")
