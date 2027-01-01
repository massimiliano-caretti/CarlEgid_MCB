"""
The user's Garmin data on this computer (the "garmin" domain agent, engine/domains/everyday/garmin/agent.py).

Three channels fill ONE local store (store.py, a SQLite file under the data folder, owner only):
  usb.py           the watch over USB (mass storage, or MTP mounted by the desktop): its FIT files (activities,
                   monitoring, sleep, HRV status, metrics) are copied into CarlEgid's data folder and read OFFLINE
                   with CarlEgid's own FIT reader (engine/formats/geodata/fit.py, extended for the health messages); nothing on
                   the watch is ever changed except a workout file the user confirmed (GARMIN/NewFiles);
  connect.py       Garmin Connect ONLINE through the unofficial `garminconnect` library (only when installed and only
                   after the user's OK: engine/domains/framework/online.py), plus the offline readers of the Garmin
                   Connect data export (JSON / CSV);
  live.py          real time OFFLINE: heart rate (and speed / cadence / power) broadcast over Bluetooth LE (`bleak`)
                   or ANT+ (`openant`), parsed by CarlEgid, with zone cues for listeners (the Presence agent);
  gadgetbridge.py  the Gadgetbridge database (the open-source Android companion app), read-only.

health_fit.py reads the health FIT messages, analysis.py computes everything the agent reports (trends, period
comparisons, alerts, correlations, heart-rate zones, TRIMP load, records, strength volume), workouts.py builds
structured workouts and plans, fit_writer.py writes FIT workout files, report.py writes CSV / charts / the monthly
HTML report. Results are computed here, never by the model; CarlEgid gives observations, never a diagnosis.
"""
