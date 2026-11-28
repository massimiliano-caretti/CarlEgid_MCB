"""
Live 2026-11-02: she opened his webcam unasked (he had said he was going to take a shower), and the small models wrote
forms that do not exist ("dicimelo", "leggivo", "si spega", "la mia interfatta").
"""

from types import SimpleNamespace

from engine.agents.loop import sense_consent
from engine.assistant.style import misforms


def _loop(request, previous=""):
    return SimpleNamespace(echo_request=request, _request_text="", _previous_answer=previous)


def test_the_camera_is_never_opened_unasked():
    said = "ora mi faccio una doccia e poi mi metto il pigiama e vado a dormire e tu ?"
    assert "did not ask" in sense_consent.refusal(_loop(said), "look_through_camera")
    assert "microphone" in sense_consent.refusal(_loop("buonanotte"), "listen_here")
    assert "say plainly why" in sense_consent.refusal(_loop(said), "look_through_camera")   # owner, 2026-11-03


def test_a_yes_to_her_own_reason_to_look_opens_it():
    asked = "Posso guardare dalla webcam? Vorrei vedere se la luce che dici è davvero così calda."
    assert sense_consent.refusal(_loop("sì, guarda pure", asked), "look_through_camera") == ""
    assert sense_consent.refusal(_loop("ok", asked), "look_through_camera") == ""
    assert sense_consent.refusal(_loop("ok", "Buonanotte!"), "look_through_camera") != ""
    assert sense_consent.refusal(_loop("no grazie", asked), "look_through_camera") != ""


def test_the_camera_and_the_microphone_when_he_asks():
    for said in ("Mi mandi un immagine della webcam", "guardami", "cosa vedi?", "senti che rumore c'è a casa?",
                 "[Message sent from Telegram: of the computer you can use only your senses]\n\nfammi una foto"):
        assert sense_consent.refusal(_loop(said), "look_through_camera") == ""
    assert sense_consent.refusal(_loop("ciao"), "web_search") == ""


def test_the_misforms_get_their_only_right_form():
    assert misforms.fix("Se vuoi vederlo, dicimelo! Dicemi pure.") == "Se vuoi vederlo, dimmelo! Dimmi pure."
    assert misforms.fix("mentre leggivo le notizie, che il forno si spega") == "mentre leggevo le notizie, che il forno si spenga"
    assert misforms.fix("la mia interfatta e un'autoritratto") == "la mia interfaccia e un autoritratto"
    assert misforms.fix("il codice `dicimelo = 1` resta") == "il codice `dicimelo = 1` resta"
    assert misforms.fix("una frase giusta") == "una frase giusta"


def test_the_morning_forms_and_the_unasked_thanks():
    from engine.assistant.style.misforms import fix, unasked_thanks

    assert fix("Dormi bene finalmente? Sono sveglia e funzionante.") == ("Hai dormito bene finalmente? Sono sveglia e "
                                                                        "in forma.")
    assert unasked_thanks("Grazie per la correzione. Bel viaggio!", "stamani andiamo a Pisa") == "Bel viaggio!"
    assert unasked_thanks("Grazie per la correzione. Hai ragione.", "no, hai sbagliato, è martedì",
                          "Oggi è lunedì.").startswith("Grazie")
