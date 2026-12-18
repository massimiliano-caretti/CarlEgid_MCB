"""
LAB-2, one measured selector for the strategies and the extra agents of a coding turn (docs/LAB.md "The strategy
selector"). It generalises harness auto (engine/agents/strategy/harness_choice.py) to every strategy, scored on LAB-1's
metric, verified solutions per hour, per model x kind of coding task x machine:

  arms.py         the strategies (dimensions), their arms, and the arms a finished coding turn ran with (measured
                  on every coding turn, switch on or off: the outcomes land in data/solution_costs.json)
  scoring.py      pure: the buckets of the measured turns, the per-hour score, the tests that decide an arm
  ledger_feed.py  LAB-1's ledger read for the selector: an arm whose A/B was rejected is never chosen; a lost case
                  at the last release gate stops every exploration
  gate.py         the turn's plan in a context variable, and the gate an extra agent (delegation, arena) asks
  plan.py         the plan of a coding turn: what is measured better, the bounded exploration, the route applied

Behind lab.strategy_selector (off by default): off, no module here is imported by a turn except arms.py, which only
records what the turn ran with.
"""
