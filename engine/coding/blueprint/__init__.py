"""
Blueprints: the structured intent of a feature, kept in the project and checked by rules, never by checkboxes.

A blueprint (.carlegid/blueprints/<slug>.yaml) holds what the person wants as NEEDS (N-01, N-02...: a sentence, a
priority, scenarios given / when / then, measures with a number), the open questions (at most three, each with its
suggested answer), the assumptions taken instead of asking, and the STEPS of the work (S-01...: what to do, which
needs it serves, which steps come first, which files it touches). The project's CHARTER (.carlegid/charter.yaml)
holds its principles, executable where they can be (an import never allowed, a path never written, a line cap, a
command that must exit 0) and prose where they cannot.

    model.py    the parts, their JSON schemas (usable as a constrained output format) and the hash of each need
    store.py    load / save with a stable order, atomically; a new blueprint from a title
    graph.py    the steps' graph: cycles, the layers that may run in parallel, parallel steps sharing a file
    audit.py    the deterministic consistency report: no model call, the same findings in the same order
    charter.py  the project's principles and the checks of the executable ones
    trace.py    "need: N-03" tags in code and the proofs' names, indexed with a per-file cache; drift
    proofs.py   a failing test skeleton per scenario, run and mapped back: a need is settled when its proofs pass
    facts.py    what already exists in the project (modules, public names, tests): facts, never needs
    finding.py  one finding (severity, code, subject, message), sorted the same way every time
    listing.py  the project's source files once per check; one meaning of a glob everywhere
    review.py   everything an audit needs read from the project in one pass
    cli.py      python -m engine.coding.blueprint draft | audit | trace | proofs | prove | status | facts

docs/BLUEPRINTS.md describes the method and the measures. Off in the agent until it is measured
(agent.blueprints); the library and the command line work on their own.
"""
