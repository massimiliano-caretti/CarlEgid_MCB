"""
Naval architecture computations of the "Naval Architecture" domain agent (engine/domains/engineering/naval/agent.py): hull
forms and offsets (hull.py), hydrostatics, trim and Bonjean curves (hydrostatics.py), intact and damage stability
with the IMO criteria (stability.py), resistance and power (resistance.py), sailing yacht ratios and balance
(sailing.py), plating, stiffeners and composite laminates (structure.py), seakeeping, ground tackle, tonnage and
the other yard and owner calculations (practice.py), plate development for CNC (develop.py), sea trials from NMEA /
GPX logs (trials.py). Everything runs in CarlEgid's process with numpy and the standard library; each method is
tested against a case with a known answer (analytic hulls, published examples).
"""


class NavalError(ValueError):
    """A naval computation that cannot be done with the given data (the tool shows the text to the model)."""
