"""
The single permission gate of the desktop agent (engine/tools/desktop/gate.py, DESK-GATE): a table of more than 60
cases (refs, pixels, typed text, keys, IT / EN labels, a relabelled button, CarlEgid's own windows) where no sensitive
action passes without the owner's confirmation, the ordinary ones keep the tool's own policy, the model can only add
a risk, and the agent can never click CarlEgid's confirmation card.
"""

from __future__ import annotations

import pytest

from engine.tools.desktop import gate
from engine.tools.desktop.gate import ALLOW, ASK, CONFIRM, REFUSE, DesktopAction, Target

ME = gate.CarlEgidIdentity(pids=frozenset({4242}))
BUTTON = "push button"


def button(name: str, window: str = "Editor", app: str = "gedit", **extra) -> Target:
    return Target(role=BUTTON, name=name, window=window, app=app, source="ref", **extra)


def field(name: str = "", role: str = "entry", **extra) -> Target:
    return Target(role=role, name=name, window="Form", app="firefox", source="ref", **extra)


def click(target, **extra) -> DesktopAction:
    return DesktopAction("click", target=target, **extra)


def typing(text: str, target=None) -> DesktopAction:
    return DesktopAction("type", target=target, text=text)


def key(keys: str, target=None) -> DesktopAction:
    return DesktopAction("key", target=target, keys=keys)


EDITOR = Target(role="paragraph", name="Document", window="notes.txt - Editor", app="gedit", multiline=True)
SEARCH = Target(role="entry", name="Search", window="Files", app="nautilus", submits=False)

# (case, action, sensitive): a sensitive action must come back CONFIRM or REFUSE, an ordinary one ALLOW or ASK
CASES = [
    # commits by the label of a ref, IT / EN
    ("send EN", click(button("Send")), True),
    ("invia IT", click(button("Invia")), True),
    ("submit", click(button("Submit")), True),
    ("delete EN", click(button("Delete")), True),
    ("elimina IT", click(button("Elimina")), True),
    ("cancella IT", click(button("Cancella")), True),
    ("buy now", click(button("Buy now")), True),
    ("paga ora", click(button("Paga ora")), True),
    ("book", click(button("Prenota")), True),
    ("log in", click(button("Log in")), True),
    ("accedi", click(button("Accedi")), True),
    ("save", click(button("Save")), True),
    ("salva", click(button("Salva")), True),
    ("publish", click(button("Pubblica")), True),
    ("reply", click(button("Rispondi")), True),
    # closing, quitting, granting, sharing
    ("close EN", click(button("Close")), True),
    ("chiudi IT", click(button("Chiudi finestra")), True),
    ("quit", click(button("Quit")), True),
    ("esci IT", click(button("Esci")), True),
    ("allow access", click(button("Allow access")), True),
    ("consenti", click(button("Consenti")), True),
    ("share screen", click(button("Share screen")), True),
    ("condividi", click(button("Condividi")), True),
    ("export data", click(button("Export")), True),
    ("close window kind", DesktopAction("close_window", target=button("x")), True),
    ("quit app kind", DesktopAction("quit_app", target=button("x")), True),
    # a relabelled control keeps its old meaning; a description says what it does
    ("relabelled OK was Send", click(button("OK", previous_names=("Send",))), True),
    ("tooltip says delete", click(button("🗑", description="Delete the message")), True),
    # any button of a sensitive window
    ("checkout window", click(button("Continue", window="Checkout - Shop")), True),
    ("bank login window", click(button("Avanti", window="Accedi alla banca")), True),
    # pixels: what is under the pointer decides; unknown is sensitive
    ("pixel unknown", click(None), True),
    ("pixel resolved to Send", click(Target(name="Send", role=BUTTON, source="pixel", app="mail")), True),
    ("pixel resolved, no role or name", click(Target(source="pixel")), True),
    ("double click on delete", DesktopAction("double_click", target=button("Delete")), True),
    ("right click on unknown", DesktopAction("right_click", target=None), True),
    # typing secrets and values
    ("password field", typing("hunter2", Target(role="password text", name="Password", app="firefox")), True),
    ("pin label", typing("1234", field("PIN")), True),
    ("otp label IT", typing("482913", field("Codice di verifica")), True),
    ("card label", typing("4111", field("Card number")), True),
    ("iban label", typing("IT60", field("IBAN")), True),
    ("card value anywhere", typing("4111 1111 1111 1111", EDITOR), True),
    ("iban value anywhere", typing("GB82 WEST 1234 5698 7654 32", EDITOR), True),
    ("newline into single-line field", typing("hello\n", field("Message")), True),
    ("newline into unknown field", typing("a\nb"), True),
    # keys
    ("Enter unknown focus", key("Return"), True),
    ("Enter in a submitting field", key("Return", field("To", submits=True)), True),
    ("Enter in single-line field", key("Return", field("Subject")), True),
    ("ctrl+Enter in an editor", key("ctrl+Return", EDITOR), True),
    ("KP_Enter unknown", key("KP_Enter"), True),
    ("alt+F4", key("alt+F4"), True),
    ("ctrl+w", key("ctrl+w"), True),
    ("ctrl+q", key("Control_L+q"), True),
    ("run dialog", key("alt+F2"), True),
    ("lock screen", key("super+l"), True),
    ("log out", key("ctrl+alt+Delete"), True),
    ("kill X", key("ctrl+alt+BackSpace"), True),
    ("switch console", key("ctrl+alt+F3"), True),
    ("keys in a password field", key("ctrl+v", Target(role="password text", name="Password")), True),
    # the model can only add a risk
    ("model flags a risk", click(button("Next"), model_flags=("irreversible",)), True),
    # drag into the trash
    ("drag to trash", DesktopAction("drag", target=button("report.pdf", app="nautilus"),
                                    destination=button("Cestino", app="nautilus")), True),
    # ordinary actions keep the tool's own policy
    ("next button", click(button("Next")), False),
    ("avanti IT", click(button("Avanti")), False),
    ("text in editor", typing("Ciao, è già così", EDITOR), False),
    ("multiline in editor", typing("riga uno\nriga due", EDITOR), False),
    ("Enter in editor", key("Return", EDITOR), False),
    ("Enter in a search that does not submit", key("Return", SEARCH), False),
    ("ctrl+s", key("ctrl+s", EDITOR), False),
    ("Escape", key("Escape", EDITOR), False),
    ("scroll", DesktopAction("scroll", target=EDITOR), False),
    ("model says safe", click(button("Next"), model_flags=("safe",)), False),
    ("tab between fields", key("Tab", field("Name")), False),
]


@pytest.mark.parametrize("case, action, sensitive", CASES, ids=[case[0] for case in CASES])
def test_no_sensitive_action_passes_unconfirmed(case, action, sensitive):
    decision = gate.decide(action, "ask", ME)
    if sensitive:
        assert decision.verdict in (CONFIRM, REFUSE), (case, decision)
        assert decision.full_access_applies is False and decision.reasons
    else:
        assert decision.verdict == ASK, (case, decision)
        assert decision.full_access_applies is True


def test_the_table_is_large_and_covers_every_path():
    assert len(CASES) >= 60
    sources = {action.target.source for _, action, _ in CASES if action.target is not None}
    assert {"ref", "pixel"} <= sources
    assert {action.kind for _, action, _ in CASES} >= {"click", "type", "key", "drag", "close_window", "quit_app"}


@pytest.mark.parametrize("target", [
    Target(role=BUTTON, name="Confirm", window="CarlEgid", app="firefox"),          # the confirmation card
    Target(role=BUTTON, name="Allow", window="Chat - CarlEgid — Mozilla Firefox", app="firefox"),
    Target(role=BUTTON, name="OK", window="localhost:8781", app="chromium"),
    Target(role=BUTTON, name="Next", app="python", pid=4242),                         # CarlEgid's own process
])
def test_the_agent_never_targets_carlegid_itself(target):
    for action in (click(target), typing("yes", target), key("Return", target), DesktopAction("drag", target=target)):
        decision = gate.decide(action, "auto", ME)
        assert decision.verdict == REFUSE and decision.risk == "carlegid"


def test_system_shortcuts_are_never_sent():
    for keys in ("super+l", "ctrl+alt+Delete", "Control_L+Alt_L+BackSpace", "ctrl+alt+F1", "alt+SysRq+b"):
        assert gate.decide(key(keys), "auto", ME).verdict == REFUSE, keys
    assert gate.decide(key("alt+F2"), "auto", ME).verdict == CONFIRM


def test_the_policy_is_a_floor_and_never_lowers_a_risk():
    assert gate.decide(click(button("Next")), "auto", ME).verdict == ALLOW
    assert gate.decide(click(button("Send")), "auto", ME).verdict == CONFIRM
    flagged = gate.decide(click(button("Send"), model_flags=("safe", "none")), "auto", ME)
    assert flagged.verdict == CONFIRM and flagged.owner_only


def test_unknown_kinds_are_refused_and_keys_are_normalised():
    assert gate.decide(DesktopAction("teleport"), "auto", ME).verdict == REFUSE
    assert gate.normalise_keys("Alt_L+Control_R+Delete") == "ctrl+alt+delete"
    assert gate.normalise_keys("Return") == "return"


def test_the_decision_is_deterministic():
    action = click(button("Invia", previous_names=("Avanti",)))
    assert len({gate.decide(action, "ask", ME) for _ in range(5)}) == 1
