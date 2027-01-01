"""
The action-risk classifier of auto mode (agent.action_risk, off by default): one verdict per permission request that is
about to reach the dialog in a chat whose permission guardian runs at level auto.

  allow   the guardian approves the call by itself, for this call only (never a grant)
  ask     the dialog, exactly as without the classifier
  refuse  the call is refused without a dialog, the model told which rule refused it

Deterministic rules decide first (rules.py, over the signals of signals.py): refusals (administrator rights, the wipe
of a system or home folder, credentials sent off the computer, a download piped into an interpreter), then the asks
(irreversible, outward-facing, credentials, mass actions, the person not at the window, a policy that requires a
person...), then the allows (a reversible change inside the project). What no rule decides is "undecided": the
separate, read-only reviewer (reviewer.py: a small local model named by agent.action_risk_reviewer, given only the
action, its target, its resolved arguments, the policy and the recorded approval scope) may decide it; with no
reviewer available, a timeout, an ambiguous answer or changed arguments it is "ask". The reviewer can never expand a
grant, waive a required confirmation or approve an action of its own model.

Every verdict goes into the audit log (decided_by: model.Verdict.label). Pure: no I/O, no engine services; the agent
loop's side is engine/agents/loop/risk_check.py.
"""
