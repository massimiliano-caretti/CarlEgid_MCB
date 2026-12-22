"""
The Linux technician's sound case (DI26 extensions, engine/domains/computing/sysadmin/technician/audio*.py): the
observations from a recorded /proc + /dev tree and recorded program outputs (commands.run replaced: nothing of this
machine runs, nothing plays), the ranked causes and their typed fixes.

  - parsers: /proc/asound/cards, pactl info / list sinks (mute, volume, ports), wpctl status / get-volume /
    inspect, amixer scontents, the kind of an output, the output the owner names ("instead of" wins);
  - the causes told apart: a muted output (system_volume unmute, which asks), volume 0, the sound server down
    (restart through sys_fix, scope user), WirePlumber down with only the dummy output, the wrong output (sys_fix
    audio_output, with its pactl undo), the card's own Speaker switch off, the SOF firmware missing (the packages of this
    release not installed yet, root: the owner's command), a program holding the card (end_process through sys_fix),
    the card closed in an SSH session, the browser on another machine, a healthy system;
  - the verification: "resolved and verified" only when the cause is gone AND the check it rested on passes;
  - every program the case ran passes the offline guard (read forms only: nothing changed, nothing played).
"""

from __future__ import annotations

import pytest

from engine.domains.computing.sysadmin import commands
from engine.domains.computing.sysadmin.technician import audio, audio_rules, probes
from engine.domains.computing.sysadmin.technician.evidence import (
    ABSENT, CONFIRMED, DENIED, NO_FAULT, NOT_RESOLVED, RESOLVED, TOOL_MISSING, Case)
from tests.support.samples import technician_cases_samples as S
from tests.unit.domains.computing.sysadmin.test_sysadmin_engine import FakeRunner

UBUNTU = {"label": "Ubuntu 24.04 amd64", "distro": "ubuntu", "like": ["debian"], "session": "wayland",
          "virtualization": "none"}


@pytest.fixture()
def runner(monkeypatch):
    fake = FakeRunner([])
    monkeypatch.setattr(commands, "run", fake.run)
    monkeypatch.setattr(commands, "which", fake.which)
    return fake


def _table(sinks=None, info=None, server=S.SERVER_UP, amixer=S.AMIXER_ON, lspci=S.LSPCI_AUDIO,
           journal=S.JOURNAL_AUDIO_OK, user_journal=""):
    return [("lspci", lspci, 0), ("systemctl --user is-active pipewire", server, 0),
            ("pactl info", info if info is not None else S.pactl_info(), 0),
            ("pactl list sinks", sinks if sinks is not None else S.pactl_sinks(), 0),
            ("amixer -c 1 scontents", amixer, 0), ("journalctl --user", user_journal, 0),
            ("journalctl -k", journal, 0), ("apt-cache policy", S.APT_POLICY_SOF, 0)]


def _run(root, request="non sento nessun suono dalle casse del pc", target=None, earlier=None, **fs):
    S.sound_tree(root, fs.pop("cards", S.ASOUND_CARDS))
    case = Case("audio", target={**UBUNTU, **(target or {})}, data={"request": request})
    seen = audio.collect(case, S.case_fs(root, **fs), request, {}, earlier or {})
    audio_rules.diagnose(case, seen)
    if earlier:
        audio_rules.verify(case, earlier)
    return case, seen


# --------------------------------------------------------------------------- #
# Parsers
# --------------------------------------------------------------------------- #

def test_parsers_on_recorded_outputs():
    cards = audio.parse_cards(S.ASOUND_CARDS)
    assert [(c["index"], c["id"], c["driver"]) for c in cards] == [(0, "NVidia", "HDA-Intel"),
                                                                    (1, "sofhdadsp", "sof-hda-dsp")]
    assert audio.parse_cards(S.ASOUND_NONE) == []
    assert audio.parse_pactl_info(S.pactl_info())["Default Sink"] == S.ANALOG
    hdmi, analog = audio.parse_pactl_sinks(S.pactl_sinks(analog_muted=True, analog_volume=0), S.ANALOG)
    assert (hdmi["kind"], hdmi["default"], hdmi["muted"], hdmi["volume"], hdmi["card"]) == ("hdmi", False, False,
                                                                                            100, "0")
    assert (analog["kind"], analog["default"], analog["muted"], analog["volume"]) == ("analog", True, True, 0)
    assert analog["ports"] == {"analog-output-speaker": "unknown", "analog-output-headphones": "no"}
    assert analog["port_available"] == "unknown" and hdmi["port_available"] == "yes"
    status = audio.parse_wpctl_status(S.WPCTL_STATUS)
    assert [(s["id"], s["default"], s["muted"], s["volume"]) for s in status] == [("62", False, False, 100),
                                                                                    ("65", True, True, 78)]
    assert [s["kind"] for s in status] == ["hdmi", "analog"]               # the Video section's sinks are not read
    assert audio.parse_wpctl_volume(S.WPCTL_VOLUME_MUTED) == (78, True)
    assert audio.parse_wpctl_inspect(S.WPCTL_INSPECT)["alsa.card"] == "1"
    mixer = audio.parse_amixer(S.AMIXER_SPEAKER_OFF)
    assert mixer["Speaker"]["muted"] and not mixer["Master"]["muted"] and "Capture" not in mixer
    assert audio.sink_kind("bluez_output.00_11_22_33_44_55.1", "Headphones") == "bluetooth"
    assert audio.sink_kind("auto_null", "Dummy Output") == "dummy"
    assert audio.wanted_kind("le cuffie non funzionano, sento l'audio solo dal monitor") == "analog"
    assert audio.wanted_kind("it plays on HDMI instead of my headphones") == "analog"
    assert audio.wanted_kind("no sound from my bluetooth earphones") == "bluetooth"
    assert audio.wanted_kind("no sound at all") == ""


# --------------------------------------------------------------------------- #
# The causes
# --------------------------------------------------------------------------- #

def test_muted_output_is_unmuted_through_system_volume_and_verified(tmp_path, runner):
    runner.table = _table(sinks=S.pactl_sinks(analog_muted=True))
    case, seen = _run(tmp_path / "a")
    assert case.state_of("cards") == CONFIRMED and case.state_of("server") == CONFIRMED
    assert case.state_of("mute") == ABSENT and case.state_of("audio_free") == CONFIRMED
    top = case.top
    assert top.cause == "muted" and top.score == 85 and case.data["failed_check"] == "mute"
    assert top.action["via_args"] == {"action": "unmute"} and not top.action["needs_root"]
    assert top.action["command"] == "pactl set-sink-mute @DEFAULT_SINK@ 0" and top.action["undo"] == \
        "system_volume mute"
    assert 'call system_volume {"action": "unmute"}' in case.next_step
    earlier = {"cause": "muted", "failed_check": "mute"}
    runner.table = _table()                                             # after the owner confirmed the unmute
    after, _ = _run(tmp_path / "b", earlier=earlier)
    assert after.outcome == RESOLVED and after.state_of("mute") == CONFIRMED
    assert "the cause found first (muted) is gone" in after.verification[0]
    runner.table = _table(sinks=S.pactl_sinks(analog_muted=True))       # refused: still muted
    still, _ = _run(tmp_path / "c", earlier=earlier)
    assert still.outcome == NOT_RESOLVED and "STILL present" in still.verification[0]


def test_volume_zero_is_raised_with_its_undo(tmp_path, runner):
    runner.table = _table(sinks=S.pactl_sinks(analog_volume=0))
    case, _ = _run(tmp_path)
    assert case.top.cause == "volume_zero" and case.top.action["via_args"] == {"action": "set", "value": "50"}
    assert case.top.action["undo"] == 'system_volume {"action": "set", "value": "0"}'


def test_sound_server_down_is_restarted_through_sys_fix(tmp_path, runner):
    runner.table = _table(server=S.PIPEWIRE_DOWN, info=S.PACTL_REFUSED)
    runner.table = [row if row[0] != "pactl info" else ("pactl info", S.PACTL_REFUSED, 1) for row in runner.table]
    case, seen = _run(tmp_path)
    assert case.state_of("server") == ABSENT and case.state_of("outputs") == ABSENT and seen.server_reached is False
    top = case.top
    assert top.cause == "server_down" and top.score == 85 and "pipewire" in top.title
    assert top.action["via_args"] == {"action": "restart_service", "name": "pipewire", "scope": "user"}
    assert "pactl could not reach a sound server" in top.evidence


def test_wireplumber_down_and_only_the_dummy_output(tmp_path, runner):
    dummy = ("Sink #30\n\tState: SUSPENDED\n\tName: auto_null\n\tDescription: Dummy Output\n\tMute: no\n"
             "\tVolume: front-left: 65536 / 100% / 0.00 dB,   front-right: 65536 / 100% / 0.00 dB\n")
    runner.table = _table(server=S.WIREPLUMBER_DOWN, sinks=dummy, info=S.pactl_info("auto_null"))
    case, _ = _run(tmp_path)
    causes = {h.cause: h for h in case.hypotheses}
    assert case.top.cause == "server_down" and "wireplumber" in case.top.title
    assert case.top.action["via_args"]["name"] == "wireplumber"
    assert causes["dummy_output"].score == 70 and "muted" not in causes


def test_wrong_output_gives_the_owner_the_exact_pactl_command_and_undo(tmp_path, runner):
    runner.table = _table(info=S.pactl_info(S.HDMI), sinks=S.pactl_sinks(headphones="available"))
    case, seen = _run(tmp_path, "le cuffie non funzionano, sento l'audio solo dal monitor")
    assert seen.wanted == "analog" and case.state_of("output_choice") == ABSENT
    top = case.top
    assert top.cause == "wrong_output" and top.score == 80
    assert top.action["command"] == f"pactl set-default-sink {S.ANALOG}"
    assert top.action["undo"] == f"pactl set-default-sink {S.HDMI}" and not top.action["needs_root"]
    assert f'call sys_fix {{"action": "audio_output", "name": "{S.ANALOG}"}}' in case.next_step
    assert "sudo" not in case.next_step and "polkit" not in case.next_step


def test_wpctl_alone_is_enough(tmp_path, runner):
    runner.table = [row for row in _table() if not row[0].startswith("pactl")] + [
        ("wpctl status", S.WPCTL_STATUS, 0), ("wpctl get-volume", S.WPCTL_VOLUME_MUTED, 0),
        ("wpctl inspect", S.WPCTL_INSPECT, 0)]
    case, seen = _run(tmp_path)
    assert seen.backend == "wpctl" and seen.default["card"] == "1"
    assert case.top.cause == "muted" and case.top.action["command"] == "wpctl set-mute @DEFAULT_AUDIO_SINK@ 0"


def test_no_pactl_and_no_wpctl_is_a_named_missing_tool(tmp_path, runner):
    runner.table = [row for row in _table() if not row[0].startswith("pactl")]
    case, _ = _run(tmp_path)
    assert case.state_of("outputs") == TOOL_MISSING
    assert "pulseaudio-utils" in next(c.detail for c in case.checks if c.id == "outputs")


def test_the_cards_own_speaker_switch(tmp_path, runner):
    runner.table = _table(amixer=S.AMIXER_SPEAKER_OFF)
    case, _ = _run(tmp_path)
    assert case.state_of("alsa_mixer") == ABSENT and case.top.cause == "alsa_muted"
    assert case.top.action["command"] == "amixer -c 1 -q sset Speaker unmute"
    assert case.top.action["undo"] == "amixer -c 1 -q sset Speaker mute"
    assert case.top.action["via_args"] == {"action": "alsa_unmute", "name": "Speaker"}


def test_missing_sof_firmware_names_the_packages_of_this_release(tmp_path, runner):
    runner.table = _table(lspci=S.LSPCI_AUDIO_UNBOUND, journal=S.JOURNAL_SOF_FIRMWARE, sinks="",
                          info=S.pactl_info("auto_null"))
    case, _ = _run(tmp_path, cards=S.ASOUND_NONE)
    causes = {h.cause: h for h in case.hypotheses}
    assert case.state_of("cards") == ABSENT and case.top.cause == "firmware" and case.top.score == 85
    action = case.top.action
    assert action["kind"] == "install_packages" and action["params"]["packages"] == ["firmware-sof-signed"]
    assert action["needs_root"] and action["command"] == "sudo apt-get install firmware-sof-signed"
    assert causes["driver_missing"].action["command"] == "sudo modprobe snd_hda_intel"
    assert "CarlEgid does not run it" in case.next_step


def test_a_program_holding_the_card_is_ended_through_sys_fix(tmp_path, runner):
    runner.table = _table(user_journal=S.PIPEWIRE_BUSY)
    holders = [probes.Holder(5150, "jackd", "/dev/snd/pcmC1D0p", own=True),
               probes.Holder(3924, "pipewire", "/dev/snd/pcmC1D0p", own=True)]          # the server: not a holder
    case, seen = _run(tmp_path, holders=holders)
    assert [h.name for h in seen.holders] == ["jackd"] and case.state_of("audio_free") == ABSENT
    top = case.top
    assert top.cause == "busy" and top.action["via_args"] == {"action": "end_process", "pid": 5150}
    assert "frees the sound card" in top.action["effect"]


def test_card_closed_in_an_ssh_session(tmp_path, runner):
    runner.table = _table()
    user = {"name": "owner", "groups": ["owner"], "listed": ["owner"]}
    case, _ = _run(tmp_path, target={"remote_session": True}, user=user, closed=["/dev/snd/controlC0"])
    assert case.state_of("access") == DENIED
    top = next(h for h in case.hypotheses if h.cause == "permission")
    assert top.score == 75 and top.action["command"] == "sudo usermod -aG audio owner"
    assert "sound card's device nodes" in top.action["effect"]


def test_browser_on_another_machine(tmp_path, runner):
    runner.table = _table()
    case, _ = _run(tmp_path, target={"remote_client": True})
    assert case.top.cause == "other_host" and case.top.score == 80


def test_a_healthy_system_is_no_fault_and_the_reads_pass_the_offline_guard(tmp_path, runner):
    runner.table = _table()
    case, _ = _run(tmp_path, "no sound from my laptop speakers")
    assert case.outcome == NO_FAULT and "app's own output" in case.next_step
    started = [line.split() for line in runner.calls]
    assert started and all(probes.refusal(argv) == "" for argv in started)
    assert not any(word in line for line in runner.calls for word in ("set-sink", "set-mute", "sset", "aplay -D"))
