"""Deeds in the world told as hers (own_deeds.py): the morning of 2026-11-03 and the figures kept out."""

from __future__ import annotations

from types import SimpleNamespace

from engine.agents.loop import own_deeds


def test_his_relatives_deeds_told_as_hers_are_found():
    assert own_deeds.found("Sì, la accompagnerò a Pisa con il tuo amico Paolo.") == ["la accompagnerò a Pisa"]
    assert own_deeds.found("Ti accompagno alla stazione.") == ["Ti accompagno alla stazione"]
    assert own_deeds.found("Ti vengo a prendere domani.") == ["Ti vengo a prendere"]


def test_travelling_with_him_figures_wishes_and_denials_are_not_deeds():
    for text in ("Partirò con te in Italia.", "Sì, siamo già arrivati a Roma.", "Ti accompagno passo passo.",
                 "Ti guido nella procedura.", "Sono qui per accompagnarti.", "Ti accompagno con il pensiero a Roma.",
                 "Se potessi ti accompagnerei a Pisa.", "Non ti accompagno alla stazione.",
                 "Ti accompagna il tuo amico alla stazione di Pisa."):
        assert own_deeds.found(text) == [], text


def test_the_note_names_them_and_only_for_a_no_tool_conversation_turn(monkeypatch):
    from engine.agents.loop import delivery_check

    monkeypatch.setattr(delivery_check, "applies", lambda loop: True)
    loop = SimpleNamespace(_services=SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(
        answer_deeds_check=True))), tool_log=[])
    assert '"la accompagnerò a Pisa"' in own_deeds.note(loop, "Sì, la accompagnerò a Pisa.")
    loop.tool_log = [("weather", {})]
    assert own_deeds.note(loop, "Sì, la accompagnerò a Pisa.") == ""


def test_his_people_with_the_wrong_name():
    from engine.agents.loop.kin_names import learned, wrong

    said = learned(["viene Anna mia sorella e ci accompagna", "siamo qui con la mia compagna Bea",
                    "mia sorella si chiama ANna, Bea è la mia ragazza"])
    assert said == {"sister": "Anna", "partner": "Bea"}
    assert wrong("Insieme a te e tua sorella Bea.", said) == [
        '"tua sorella Bea" (their sister is Anna; Bea is their partner)']
    assert wrong("Saluta tua sorella Anna e la tua compagna Bea!", said) == []
    assert wrong("Tua cugina Carla?", said) == []
    assert learned(["mia sorella Anna", "no, mia sorella si chiama Anja"]) == {"sister": "Anja"}
