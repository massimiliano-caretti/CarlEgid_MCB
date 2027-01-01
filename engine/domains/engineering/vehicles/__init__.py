"""
Cars and motorcycles: OBD-II diagnosis and upkeep. Every number the "vehicles" domain agent gives is computed here
(or by a free library the user installed), never written by the model.

  dtc.py        trouble codes: the two-byte SAE J1979 encoding, the structure of a code (system, generic or
                manufacturer, subsystem), the generic SAE J2012 descriptions kept offline (dtc_table.py) and the
                manufacturer codes ONLY from a table the user declared (vehicles.manufacturer_code_files)
  pids.py       mode 01 / 02 parameters decoded from their bytes (SAE J1979 formulas), their typical ranges on a warm
                engine, the readiness monitors of PID 01 (spark and compression engines)
  elm327.py     an ELM327 / STN adapter session over USB / Bluetooth serial (pyserial), Wi-Fi (TCP, standard
                library) or Bluetooth LE (bleak): only a whitelist of READ requests is ever sent; mode 04 (clear the
                codes) exists only as clear_codes(confirmed=True), called by the tool after the user's confirmation
  logs.py       OBD logs (Torque, Car Scanner, OBD Fusion exports, the agent's own logs) and GPX trips: channels
                recognised, statistics, time outside the typical range, fuel-trim / thermostat / charging checks
  garage.py     the user's vehicles on this computer: maintenance plan (km / months) and what is due, service
                records, fuel / energy log and consumption trends, the Italian deadlines (revisione, bollo,
                insurance) as dates and an .ics calendar
  calc.py       tyre sizes and equivalences, load index and speed symbol, speedometer error, trip cost, a repair quote
                compared with the standard labour times the user entered, consumption from two numbers

Vehicle dynamics and engine maths (speed per gear, road load, braking distance, displacement, BMEP) are the
Mechanics package's (engine/domains/engineering/mechanics/practice.py), reused through mech_compute.
"""


class VehicleError(ValueError):
    """A value or a request the vehicle code cannot work with; the message is shown to the model."""
