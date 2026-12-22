"""
The Linux technician in the chat (DI26, behind sysadmin.technician, OFF by default): a CASE built from real,
read-only checks of the computer the engine runs on, the likely causes ranked with the evidence that tells them
apart, and the fix as a TYPED action (a closed set of kinds, each with its exact command and its undo) that runs only
after the owner's explicit confirmation in the existing sys_fix dialog. A fix that needs root runs only when it is
the open case's own proposal of a kind the owner allowed (2026-12-22: the disk cleanups, rfkill, the systemd fixes),
with root from the system's own administrator dialog; any other root fix is shown as the command for the owner.

  evidence.py   the case: target host, access limits, checks (confirmed / absent / denied / tool missing /
                inconclusive), ranked hypotheses, the proposal, the verification; rendered outcome and next step first
  host.py       which machine: distribution and release (/etc/os-release), architecture, kernel, desktop or server,
                container / VM / remote session / confined CarlEgid
  probes.py     the read-only probes (fixed argv, time limit, capped output, never a program that goes online)
  webcam.py     the first complete case: "the webcam is connected but the app does not see it" (rules:
                webcam_rules.py)
  audio.py      the sound: cards, driver, firmware, PipeWire / PulseAudio / WirePlumber, outputs, mute, volume,
                the wrong output, a busy card (rules: audio_rules.py)
  disk.py       the disk space: a full file system, what takes the space, the safe typed cleanups (apt cache,
                journal vacuum, autoremove, old snap revisions); user files are never deleted (rules: disk_rules.py)
  service.py    a systemd unit that fails: its state, last exit, journal, the port it needs, its program and
                package (rules: service_rules.py)
  radio.py      Wi-Fi and Bluetooth: adapter and driver, firmware, rfkill, NetworkManager, the bluetooth service,
                the adapter powered (rules: radio_rules.py)
  common.py     what the cases share: the next step, the verification, apt candidates, the kernel log, systemctl
  actions.py    the closed catalogue of typed actions (which run through sys_fix, which are commands for the owner)
  fix_plans.py  the sys_fix actions of the technician (default output, ALSA switch, rfkill, radio on, reset-failed,
                unmask, daemon-reload: names checked against the probes) and the space a disk cleanup frees
  store.py      the case kept per chat (resume the verification after a reboot without re-running the fix)
  routing.py    the requests that are a case (the triggers the sysadmin agent gains while the switch is on)
  entry.py      the case run by the diagnosis tool of its area (sys_hardware, sys_disks, sys_services, sys_network:
                no new tool), sys_overview's hint, and the hooks sys_fix asks
  kit.py        the offline kit: host profile, package lists per profile, manifest, verification, atomic import

Nothing here is imported at start-up: the sysadmin tools import entry.py only when the switch is on.
"""
