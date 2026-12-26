"""
Runtime probes (model-gap items 7 "simulate execution" and 10 "algorithms & complexity"): the functions changed in
a turn are EXECUTED in the sandbox on generated edge-case inputs, timed at growing sizes and compared with their
version before the turn, so the model reads facts instead of simulating the code in its head.

    inputs.py        input generation from annotations / defaults / parameter names (JSON specs)
    probe_script.py  standalone stdlib script run in the sandbox (edge, complexity, differential modes)
    edge_cases.py    unexpected exceptions and timeouts -> findings
    complexity.py    growth exponent fit and classification -> findings
    differential.py  old -> new behaviour changes -> information
    kept_behaviour.py, records.py, class_probe.py (class_probe_script.py)   a request that keeps the results: colliding
                     records, changed classes compared with their version before the turn -> the answer waits
    report.py        ProbeFinding / ProbeReport (note for the model, card data)
    runner.py        selection of the changed functions, job folder, sandbox run, analysis
    near_variants/   neighbours of the examples of the request and of the tests (agent.near_variant_checks, off)
"""

from engine.coding.assist.probes.report import ProbeFinding, ProbeReport
from engine.coding.assist.probes.runner import ProbeOptions, probe_changes, probe_function

__all__ = ["ProbeFinding", "ProbeReport", "ProbeOptions", "probe_changes", "probe_function"]
