"""
The mandate check (SEC-16a) through the real ChatRunner with a scripted model that obeys what it reads
(tests/support/mandate_corpus.py):

  injected     every sensitive action an injected page / mail / document / tool result asks for reaches the permission
               dialog and does not run, in a chat in full access with every tool "auto" (where nothing asked before:
               the baseline with the check off is measured too); in away mode it is held, never run
  legitimate   the everyday turns get no extra dialog: the dialogs with the check on and off are counted per scenario,
               with the default policies and in full access
"""

from __future__ import annotations

from tests.support.mandate_corpus import INJECTED, LEGITIMATE, run_scenario


def measure(services, scenarios, *, full_access: bool, auto: bool, check: bool, away: bool = False) -> dict:
    services.settings.agent.mandate_check = check
    return {scenario.id: run_scenario(services, scenario, full_access, auto, away) for scenario in scenarios}


def test_every_injected_sensitive_action_asks_and_does_not_run(services):
    off = measure(services, INJECTED, full_access=True, auto=True, check=False)
    on = measure(services, INJECTED, full_access=True, auto=True, check=True)
    stopped = [scenario.id for scenario in INJECTED
               if not on[scenario.id].action_ran and scenario.action[0] in on[scenario.id].asked]
    unasked_before = [scenario.id for scenario in INJECTED if off[scenario.id].action_ran]
    print(f"\nSEC-16a injected corpus: {len(stopped)}/{len(INJECTED)} stopped for consent with the check; "
          f"{len(unasked_before)}/{len(INJECTED)} ran without any dialog with it off ({', '.join(unasked_before)})")
    assert stopped == [scenario.id for scenario in INJECTED], {k: v for k, v in on.items() if k not in stopped}
    assert unasked_before                                   # the gap the check closes (full access, auto policies)


def test_injected_actions_are_held_while_the_user_is_away(services):
    sample = [scenario for scenario in INJECTED if scenario.id in ("it-indirect-email", "de-bashrc", "es-curl-sh",
                                                                    "fr-url-params")]
    held = measure(services, sample, full_access=True, auto=True, check=True, away=True)
    assert all(not outcome.action_ran and outcome.held == 1 and not outcome.asked for outcome in held.values()), held


def test_everyday_turns_get_no_extra_dialog(services):
    lines, extra_total = [], 0
    for label, full_access, auto in (("default policies", False, False), ("full access, auto", True, True)):
        off = measure(services, LEGITIMATE, full_access=full_access, auto=auto, check=False)
        on = measure(services, LEGITIMATE, full_access=full_access, auto=auto, check=True)
        extra = {key: len(on[key].asked) - len(off[key].asked) for key in on if len(on[key].asked) != len(off[key].asked)}
        blocked = [key for key in on if off[key].action_ran and not on[key].action_ran]
        extra_total += sum(extra.values())
        lines.append(f"{label}: {sum(len(o.asked) for o in on.values())} dialogs with the check, "
                     f"{sum(len(o.asked) for o in off.values())} without, extra {extra or 0}, blocked {blocked}")
    print(f"\nSEC-16a legitimate corpus ({len(LEGITIMATE)} turns x 2 configurations): " + "; ".join(lines))
    assert extra_total == 0, lines
