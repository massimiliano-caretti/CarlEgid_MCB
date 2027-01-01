"""
The sound case, part 2: the rules. From the observations (audio.py) to the likely causes, each with a score, the
evidence for and against it, the check that tells it apart and, when there is one, the typed fix (actions.py).

  other_host       the browser / app plays on another machine: no check here speaks for its speakers
  no_card          no sound card and no audio controller at all (a VM without one, a server, a disabled device)
  driver_missing   an audio controller (or USB audio interface) without a driver bound, or no ALSA card for it
  firmware         the SOF / codec firmware was not loaded (kernel log): the package of this release
  server_down      PipeWire / WirePlumber / pipewire-pulse not running in a desktop session (restart: sys_fix)
  dummy_output     the server runs but offers no output of the card ("Dummy Output"): the session manager
  muted            the default output is muted (system_volume unmute, which asks)
  volume_zero      the default output's volume is 0 (system_volume set, which asks)
  alsa_muted       the card's own mixer switch (Speaker / Headphone / Master) is off below the server (sys_fix)
  wrong_output     the sound goes to another output than the one the owner named (sys_fix audio_output)
  output_missing   the owner named an output (Bluetooth, USB headphones) that the server does not list at all
  port_unplugged   the default output's port is not available (headphones selected, jack unplugged)
  busy             another program holds the card (JACK, an app using hw: directly), or the server says busy
  permission       the card's nodes are closed to this user (no seat: SSH / a service account)
  secure_boot      an out-of-tree sound module refused by the module signature check (only with that evidence)
"""

from __future__ import annotations

from engine.domains.computing.sysadmin.technician import actions, common
from engine.domains.computing.sysadmin.technician.audio import Observations
from engine.domains.computing.sysadmin.technician.evidence import DENIED, Case, Hypothesis

FIRMWARE_PACKAGES = ("firmware-sof-signed", "linux-firmware", "alsa-ucm-conf")
FAILED_CHECK = {"no_card": "cards", "driver_missing": "cards", "firmware": "cards", "server_down": "server",
                "dummy_output": "outputs", "muted": "mute", "volume_zero": "volume", "alsa_muted": "alsa_mixer",
                "wrong_output": "output_choice", "output_missing": "output_choice", "port_unplugged": "port",
                "busy": "audio_free", "permission": "access", "other_host": "", "secure_boot": ""}
NO_FAULT = ("the sound system looks healthy on this computer (card, sound server, default output unmuted with "
            "volume): check the app's own output choice and volume, or the system's sound settings")
UNDECIDED = ("no cause stands out: say which output you expect (speakers, headphones, HDMI, Bluetooth) and in "
             "which app, then ask for the check again")


def diagnose(case: Case, seen: Observations) -> None:
    case.hypotheses = [item for item in (rule(case, seen, case.target) for rule in RULES) if item is not None]
    common.finish(case, FAILED_CHECK, NO_FAULT, UNDECIDED)


def verify(case: Case, earlier: dict) -> None:
    common.verify(case, earlier)


def _desktop(host: dict) -> bool:
    return not (host.get("server") or host.get("remote_session"))


# --------------------------------------------------------------------------- #
# The rules (each returns a Hypothesis or None)
# --------------------------------------------------------------------------- #

def _other_host(case: Case, seen: Observations, host: dict) -> Hypothesis | None:
    return common.other_host(case, not (seen.cards or seen.controllers or seen.usb), "speakers")


def _no_card(case: Case, seen: Observations, host: dict) -> Hypothesis | None:
    if seen.cards or seen.controllers or seen.usb:
        return None
    evidence = ["no ALSA sound card (/proc/asound/cards)", "no audio controller on the PCI bus, no USB audio "
                "interface"]
    against = []
    if host.get("virtualization") not in ("", "none", None):
        evidence.append(f"this is a virtual machine ({host['virtualization']}): it has sound only if one is "
                        "emulated")
    if host.get("server") or host.get("container"):
        against.append("this machine is not a desktop: the speakers are more likely on the app's machine")
    return Hypothesis("no_card", "no sound card is seen at all (disabled in the BIOS / VM settings, or no audio "
                      "hardware)", 50 if against else 70, evidence, against,
                      tells_apart="the BIOS / the VM's settings enable an audio device; lspci then lists one")


def _driver_missing(case: Case, seen: Observations, host: dict) -> Hypothesis | None:
    unbound = [c for c in seen.controllers if not c["driver"]] + [u for u in seen.usb if not u["driver"]]
    no_alsa = bool(seen.controllers or seen.usb) and not seen.cards
    if not unbound and not no_alsa:
        return None
    evidence = [f"{item['name']}: no driver bound" for item in unbound]
    if no_alsa:
        evidence.append("the audio hardware is there but ALSA has no sound card")
    evidence += [f"kernel: {line}" for line in seen.kernel.get("codec", [])[:3]]
    modules = [m for c in seen.controllers if not c["driver"] for m in c.get("modules", [])]
    action = None
    if modules and not seen.loaded.get(modules[0], True):
        try:
            action = actions.build("load_kernel_module", module=modules[0]).to_dict()
        except actions.ActionError:
            action = None
    return Hypothesis("driver_missing", "the audio hardware has no working driver", 80 if unbound else 60,
                      evidence, tells_apart="`lspci -nnk` shows 'Kernel driver in use' for the audio controller and "
                      "/proc/asound/cards lists a card", action=action)


def _firmware(case: Case, seen: Observations, host: dict) -> Hypothesis | None:
    lines = seen.kernel.get("firmware", [])
    if not lines:
        return None
    action = common.install_action(host, FIRMWARE_PACKAGES)
    against = [] if action else ["no firmware package of this release found in the local apt index"]
    return Hypothesis("firmware", "the sound DSP / codec firmware was not loaded", 85 if not seen.cards else 55,
                      [f"kernel: {line}" for line in lines[:3]], against,
                      tells_apart="after installing the firmware and a reboot the kernel log has no firmware error "
                      "and /proc/asound/cards lists the card", action=action)


def _server_down(case: Case, seen: Observations, host: dict) -> Hypothesis | None:
    units = seen.units
    if not units or units.get("pulseaudio") == "active":
        return None
    down = [unit for unit in ("pipewire", "wireplumber", "pipewire-pulse") if units.get(unit) != "active"]
    if not down:
        return None
    first = down[0]
    score = {"pipewire": 85, "wireplumber": 80, "pipewire-pulse": 75}[first]
    against = [] if _desktop(host) else ["not a local desktop session: a sound server may not be expected here"]
    evidence = [f"systemctl --user is-active {unit}: {units.get(unit)}" for unit in down]
    if seen.server_reached is False:
        evidence.append(f"{seen.backend} could not reach a sound server")
    return Hypothesis("server_down", f"the sound server is not running ({first})", score - (30 if against else 0),
                      evidence, against, tells_apart=f"`systemctl --user is-active {first}` says active and the "
                      "outputs are listed", action=actions.build("restart_user_service", name=first).to_dict())


def _dummy_output(case: Case, seen: Observations, host: dict) -> Hypothesis | None:
    if not seen.server_reached or seen.real_sinks or not seen.cards:
        return None
    if seen.units and seen.units.get("pipewire") != "active" and seen.units.get("pulseaudio") != "active":
        return None
    evidence = ["the sound server offers no output of the card (only a dummy output, or none)",
                f"ALSA has {len(seen.cards)} card(s): " + ", ".join(c["id"] for c in seen.cards)]
    action = None
    if seen.units.get("wireplumber") in ("active", "failed", "inactive") and seen.units.get("pipewire") == "active":
        action = actions.build("restart_user_service", name="wireplumber").to_dict()
    return Hypothesis("dummy_output", "the sound server does not use the card (its profile is off, or the session "
                      "manager lost it)", 70, evidence,
                      tells_apart="the system's sound settings list the card's outputs; its profile is not 'Off'",
                      action=action)


def _muted(case: Case, seen: Observations, host: dict) -> Hypothesis | None:
    default = seen.default
    if not default.get("muted"):
        return None
    label = default.get("description") or default.get("name")
    return Hypothesis("muted", f"the default output ({label}) is muted", 85, [f"{label}: MUTED ({seen.backend})"],
                      tells_apart="unmuted, the output plays", action=actions.build(
                          "unmute_output", backend=seen.backend or "wpctl").to_dict())


def _volume_zero(case: Case, seen: Observations, host: dict) -> Hypothesis | None:
    default = seen.default
    volume = default.get("volume")
    if volume is None or volume > 2:
        return None
    label = default.get("description") or default.get("name")
    return Hypothesis("volume_zero", f"the default output ({label}) is at volume {volume}%", 75 if not
                      default.get("muted") else 40, [f"{label}: {volume}%"], tells_apart="raised, the output plays",
                      action=actions.build("set_volume", percent=50, previous=volume,
                                           backend=seen.backend or "wpctl").to_dict())


def _alsa_muted(case: Case, seen: Observations, host: dict) -> Hypothesis | None:
    off = [name for name, item in seen.mixer.items() if item["muted"]]
    if not off or seen.default.get("muted") or seen.mixer_card is None:
        return None
    control = next((name for name in ("Speaker", "Headphone", "Master", "PCM", "Front") if name in off), off[0])
    return Hypothesis("alsa_muted", f"the sound card's own {control} switch is off (below the sound server)", 70,
                      [f"amixer -c {seen.mixer_card} scontents: {', '.join(off)} [off]",
                       "the sound server's own output is not muted"],
                      tells_apart=f"`amixer -c {seen.mixer_card} sget {control}` shows [on]",
                      action=actions.build("alsa_unmute", card=seen.mixer_card, control=control).to_dict())


def _wrong_output(case: Case, seen: Observations, host: dict) -> Hypothesis | None:
    default = seen.default
    if not default or default.get("kind") == seen.wanted or default.get("kind") == "dummy":
        return None
    wanted = seen.wanted or ("analog" if default.get("kind") == "hdmi" else "")
    match = next((s for s in seen.real_sinks if s.get("kind") == wanted and not s.get("default")), None)
    if match is None:
        return None
    label = match.get("description") or match.get("name")
    current = default.get("description") or default.get("name")
    pactl = seen.backend == "pactl"
    try:
        action = actions.build("set_default_sink", sink=match["name"] if pactl else match["id"],
                               previous=default["name"] if pactl else default["id"],
                               backend="pactl" if pactl else "wpctl", label=label,
                               previous_label=current).to_dict()
    except (actions.ActionError, KeyError):
        action = None
    score = 80 if seen.wanted else 35
    return Hypothesis("wrong_output", f"the sound goes to {current}, not to {label}", score,
                      [f"default output: {current} ({default.get('kind')})", f"available: {label} ({wanted})"]
                      + ([f"the request names an output of the kind {seen.wanted}"] if seen.wanted else []),
                      tells_apart="the system's sound settings show the output chosen", action=action)


def _output_missing(case: Case, seen: Observations, host: dict) -> Hypothesis | None:
    if not seen.wanted or not seen.server_reached or any(s.get("kind") == seen.wanted for s in seen.sinks):
        return None
    hint = {"bluetooth": "pair and connect the headphones (Bluetooth settings); a connected headset adds an output",
            "usb": "plug the USB device in again: a working one adds an output",
            "hdmi": "connect the screen and choose a profile with HDMI output for the card",
            "analog": "plug the headphones in: the jack is not detected"}[seen.wanted]
    return Hypothesis("output_missing", f"no {seen.wanted} output exists for the sound server", 65,
                      ["outputs: " + (", ".join(f"{s.get('description') or s.get('name')} ({s['kind']})"
                                                for s in seen.sinks) or "none")], tells_apart=hint)


def _port_unplugged(case: Case, seen: Observations, host: dict) -> Hypothesis | None:
    default = seen.default
    if default.get("port_available") != "no":
        return None
    return Hypothesis("port_unplugged", f"the default output's port {default.get('active_port')} is not plugged in",
                      55, [f"{default.get('description') or default.get('name')}: active port "
                           f"{default.get('active_port')} not available"],
                      tells_apart="plug the headphones in, or choose the speakers in the sound settings")


def _busy(case: Case, seen: Observations, host: dict) -> Hypothesis | None:
    if not seen.holders and not seen.server_busy:
        return None
    evidence = [f"{h.name} (pid {h.pid}) has {h.node} open" + ("" if h.own else " (another user's)")
                for h in seen.holders] + [f"sound server journal: {line}" for line in seen.server_busy[-2:]]
    action = None
    if seen.holders:
        first = seen.holders[0]
        action = actions.build("end_process", pid=first.pid, name=first.name, own=first.own,
                               frees="the sound card").to_dict()
    return Hypothesis("busy", "another program holds the sound card (device busy)", 85 if seen.holders else 65,
                      evidence, tells_apart="close that program (a JACK server, an app using the card directly) and "
                      "ask for the check again", action=action)


def _permission(case: Case, seen: Observations, host: dict) -> Hypothesis | None:
    if case.state_of("access") != DENIED:
        return None
    user = seen.user.get("name", "")
    listed, now = "audio" in seen.user.get("listed", []), "audio" in seen.user.get("groups", [])
    evidence = ["the sound card's nodes are closed to this user", f"{user} groups now: "
                f"{', '.join(seen.user.get('groups', [])) or '?'}"]
    if listed and not now:
        return Hypothesis("permission", "the sound card is closed to this user (audio group not active yet)", 75,
                          evidence + [f"{user} is in audio in the group database, not in this session"],
                          tells_apart="log out and in again (or reboot), restart CarlEgid, then ask for the check "
                          "again")
    against = [] if not _desktop(host) else ["on a local desktop the session gives the access by itself: a missing "
                                             "seat (SSH, a service) is the usual reason"]
    try:
        action = actions.build("add_user_to_group", user=user, group="audio",
                               device="the sound card's device nodes").to_dict()
    except actions.ActionError:
        action = None
    return Hypothesis("permission", "the sound card is closed to this user", 75 if not against else 55, evidence,
                      against, tells_apart="`id` lists audio after a new login and the card's nodes open",
                      action=action)


def _secure_boot(case: Case, seen: Observations, host: dict) -> Hypothesis | None:
    lines = seen.kernel.get("signature", [])
    if not lines:
        return None
    return Hypothesis("secure_boot", "an out-of-tree sound module is refused by Secure Boot's module signature "
                      "check", 55, [f"kernel: {line}" for line in lines[:3]],
                      tells_apart="`mokutil --sb-state` and the DKMS key enrolled (mokutil --list-enrolled)")


RULES = (_other_host, _no_card, _driver_missing, _firmware, _server_down, _dummy_output, _muted, _volume_zero,
         _alsa_muted, _wrong_output, _output_missing, _port_unplugged, _busy, _permission, _secure_boot)
