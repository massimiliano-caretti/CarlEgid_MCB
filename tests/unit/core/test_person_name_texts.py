"""
Her name in every text that names her comes from persons.name() (her person.json once configured), never from the
code: a person.json naming her "Ada" turns the identity prompt and the patterns that recognise her into Ada's, while
her former name CarlEgid is still recognised where the owner or her old memories say it.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from engine.core import persons


@pytest.fixture
def ada(tmp_path, monkeypatch) -> Path:
    persons.create(tmp_path, persons.Person(id=persons.MAIN, role="main", first_name="Ada", last_name="Lovelace",
                                            born="2026-01-01", formerly=("CarlEgid",)))
    monkeypatch.setattr(persons, "_NAMES", {})
    persons.configure(tmp_path)
    return tmp_path


def test_the_default_name_is_pmain_before_any_configuration(monkeypatch):
    monkeypatch.setattr(persons, "_NAMES", {})
    from engine.agents.prompts import prompts

    assert persons.name() == "MainProfile" and persons.name(persons.FRIEND) == "SecondProfile"
    assert prompts.ORCHESTRATOR_IDENTITY.startswith("You are MainProfile, a personal assistant")
    assert prompts.ASSISTANT_NAME == "MainProfile" and prompts.FRAMEWORK_NAME == "CarlEgid"


def test_the_configured_name_drives_the_system_prompt(ada):
    from engine.agents.prompts import prompts
    from engine.agents.prompts.prompts import PromptContext, build_orchestrator_prompt

    assert persons.name() == "Ada"
    context = PromptContext(model_name="m", model_has_vision=False, model_has_tools=True, workspace=ada,
                            computer_access=False)
    stable = build_orchestrator_prompt(context).stable
    assert stable.startswith("You are Ada, a personal assistant and autonomous AGENT running locally on the user's "
                             "computer, in the CarlEgid framework.")
    assert prompts.ORCHESTRATOR_IDENTITY in stable and "You are MainProfile" not in stable
    coding = build_orchestrator_prompt(PromptContext(model_name="m", model_has_vision=False, model_has_tools=True,
                                                     workspace=ada, computer_access=False, coding_task=True,
                                                     lean=True)).stable
    assert coding.startswith("You are Ada")
    assert "specialist agent of CarlEgid" in prompts.build_specialist_prompt("Role.", ada)


def test_she_is_recognised_by_her_name_and_by_her_former_one(ada):
    from engine.assistant.language import self_claim_person
    from engine.memory import conversation_recall, self_statements

    assert self_statements.assistant_names().search("Ada sta dormendo")
    assert self_statements.assistant_names().search("carlegid mi mandi una foto")
    assert self_claim_person.self_address("bene ada, mi fa piacere")
    assert self_claim_person.self_address("bene carlegid, mi fa piacere")
    assert self_claim_person.unaddressed("Ciao, CarlEgid.") == "Ciao."
    assert conversation_recall.exchange_text("q", "a") == "User: q\nAda: a"


def test_the_wake_word_is_her_name_said_as_a_phrase():
    from engine.assistant.speech.wake_word import heard
    from engine.core.settings.voice import SpeechSettings

    wake = SpeechSettings().wake_words
    assert wake == ["ehi main_profile", "hey main_profile"]
    said = [{"word": "ehi", "conf": 0.9}, {"word": "main_profile", "conf": 0.8}]
    assert heard(said, wake) and heard([{"word": "x", "conf": 1.0}, *said], wake)
    assert not heard([{"word": "main_profile", "conf": 0.9}], wake)                       # her name alone is no call
    assert not heard([{"word": "ehi", "conf": 0.9}, {"word": "main_profile", "conf": 0.3}], wake)
    assert heard([{"word": "carlegid", "conf": 0.9}], ["carlegid"])               # a one-word list as before
