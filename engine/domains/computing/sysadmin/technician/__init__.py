"""
The Linux technician in the chat (DI26, behind sysadmin.technician, OFF by default): a CASE built from real,
read-only checks of the computer the engine runs on, the likely causes ranked with the evidence that tells them
apart, and the fix as a TYPED action (a closed set of kinds, each with its exact command and its undo) that runs only
after the owner's explicit confirmation in the existing sys_fix dialog. Anything that needs root is never run by
CarlEgid: it is shown as the command for the owner, with why.

  evidence.py   the case: target host, access limits, checks (confirmed / absent / denied / tool missing /
                inconclusive), ranked hypotheses, the proposal, the verification; rendered outcome and next step first
  host.py       which machine: distribution and release (/etc/os-release), architecture, kernel, desktop or server,
                container / VM / remote session / confined CarlEgid
  probes.py     the read-only probes (fixed argv, time limit, capped output, never a program that goes online)
  webcam.py     the first complete case: "the webcam is connected but the app does not see it"
  actions.py    the closed catalogue of typed actions (which run through sys_fix, which are commands for the owner)
  store.py      the case kept per chat (resume the verification after a reboot without re-running the fix)
  routing.py    the requests that are a case (the triggers the sysadmin agent gains while the switch is on)
  entry.py      the case run by sys_hardware (no new tool, no schema change) and the hooks sys_fix asks
  kit.py        the offline kit: host profile, package lists per profile, manifest, verification, atomic import

Nothing here is imported at start-up: sys_hardware and sys_fix import entry.py only when the switch is on.
"""
