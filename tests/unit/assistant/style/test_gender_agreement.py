"""
Her own grammatical gender in an Italian answer (the owner's fix 4 of 2026-10-16; engine/assistant/style/
gender_agreement.py, agent.gender_agreement_fix off by default). The real answers (qwen3.5:4b, conversation 00000000,
seq 9072-9090, agent.assistant_gender feminine): "Sono un po' affaticato", "Non sono perfetto", "mi sono ripensato",
"a me stesso".

  - FIRST the root cause: the gender line reaches the owner's personal conversation turn with the self on (the prompt
    rebuilt through the ChatRunner with a fake model): it does, so the fix is the conservative post-answer one;
  - the fix: the real sentences and more examples; the non-changes (the person's words, plurals, quotes, code, "solo",
    "me lo sono chiesto", other languages);
  - through the runner: on = the saved answer feminine; off, neutral gender, a coding chat or a network user = as before.
"""

from __future__ import annotations

import asyncio

import pytest

from engine.assistant.style import assistant_identity, gender_agreement as ga

FEMININE = assistant_identity.GENDER_LINES["feminine"]


@pytest.mark.parametrize("before, after", [
    ("Sono un po' affaticato e vorrei scoccare il sistema.", "Sono un po' affaticata e vorrei scoccare il sistema."),
    ("Non sono perfetto, il mio \"corpo\" a volte fa rumore.", "Non sono perfetta, il mio \"corpo\" a volte fa rumore."),
    ("E poi mi sono ripensato, forse stavi già facendo i conti.", "E poi mi sono ripensata, forse stavi già facendo i conti."),
    ("Potrei usare il femminile anche quando mi parlo a me stesso.", "Potrei usare il femminile anche quando mi parlo a me stessa."),
    ("Sono stato contento e grato.", "Sono stata contenta e grata."),
    ("Mi sento stanco ma sereno.", "Mi sento stanca ma serena."),
    ("Ne sono certo.", "Ne sono certa."),
    ("SONO PRONTO", "SONO PRONTA"),
    ("Sono sicuro che ti piacerà.", "Sono sicura che ti piacerà."),
    ("Io stesso non lo so.", "Io stessa non lo so."),
    ("Ero molto curioso di saperlo.", "Ero molto curiosa di saperlo."),
])
def test_the_real_sentences_and_more(before, after):
    assert ga.fix(before) == after


@pytest.mark.parametrize("text", [
    "Tu sei stanco? Alex è stanco.",              # the person's words, never hers
    "Le pagine sono pronte, i file sono pronti.",         # plurals: not "io"
    "Mi hai detto \"sono stanco\": riposati.",            # a quote
    "Ecco il codice: `sono pronto`\n```\nsono stanco\n```",   # code
    "Sono solo un assistente.",                           # "solo" = only
    "Me lo sono chiesto.",                                # the participle agrees with "lo"
    "Sono felice e triste.",                              # invariable words
    "Il mio sistema è stato impostato così.",             # third person
    "Estoy cansado, je suis fatigué, I am tired.",        # other languages
    "",
])
def test_the_non_changes(text):
    assert ga.fix(text) == text


def test_the_list_comes_from_the_source_and_the_italian_catalog():
    from engine.core.i18n import _catalog

    assert _catalog("it").get(ga.PAIRS)                                     # the owner may extend it there
    table = ga.pairs()
    assert table["affaticato"] == "affaticata" and table["stato"] == "stata" and "solo" not in table


def test_enabled_needs_feminine_and_the_setting():
    from types import SimpleNamespace

    def services(fix, gender):
        return SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(gender_agreement_fix=fix,
                                                                              assistant_gender=gender)))
    assert ga.enabled(services(True, "feminine"))
    assert not ga.enabled(services(False, "feminine")) and not ga.enabled(services(True, "neutral"))
    assert not ga.enabled(services(True, "masculine")) and not ga.enabled(None)


# --------------------------------------------------------------------------- #
# Through the ChatRunner (fake model)
# --------------------------------------------------------------------------- #

REAL = "Sono un po' affaticato. Non sono perfetto."
FIXED = "Sono un po' affaticata. Non sono perfetta."


def _setup(services, tmp_path, monkeypatch, fix=True, gender="feminine"):
    from tests.unit.agents.chat.test_agents_turns import setup

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.settings.agent.domain_agents = False
    services.settings.agent.assistant_gender = gender
    services.settings.agent.personal_identity = "warm"
    services.settings.agent.gender_agreement_fix = fix
    return project, runner, fake, seen


def _turn(services, runner, fake, seen, conversation, message="dimmi cosa pensi di te stessa?", **options):
    from tests.unit.domains.framework.test_framework_on_demand import _turn as turn

    start = len(seen)
    turn(runner, fake, conversation, message, [{"message": {"content": REAL}, "done": True}], **options)
    saved = [m["content"] for m in services.conversations.list_messages(conversation["id"])
             if m["role"] == "assistant" and (m.get("content") or "").strip()]
    return saved[-1], seen[start]["messages"][0]["content"]


def test_the_gender_line_reaches_the_personal_turn_and_the_answer_is_fixed(services, tmp_path, monkeypatch):
    from tests.unit.agents.chat.test_workflow_examples import MODEL

    project, runner, fake, seen = _setup(services, tmp_path, monkeypatch)
    answer, system = _turn(services, runner, fake, seen, services.conversations.create_conversation(model=MODEL))
    assert FEMININE in system                                              # the root cause checked first: it is there
    assert answer == FIXED


# the switch off: since 24 November her own words after a frame of "io" still take her gender (self_gender, a plain
# repair the owner asked for, always on); a speaker of no gender keeps every word
@pytest.mark.parametrize("fix, gender, expected", [(False, "feminine", FIXED), (True, "neutral", REAL)])
def test_off_or_not_feminine_is_as_before(services, tmp_path, monkeypatch, fix, gender, expected):
    from tests.unit.agents.chat.test_workflow_examples import MODEL

    project, runner, fake, seen = _setup(services, tmp_path, monkeypatch, fix=fix, gender=gender)
    answer, _ = _turn(services, runner, fake, seen, services.conversations.create_conversation(model=MODEL))
    assert answer == expected


def test_never_in_a_coding_chat_or_a_network_users_turn(services, tmp_path, monkeypatch):
    from tests.unit.agents.chat.test_agents_turns import new_chat
    from tests.unit.agents.chat.test_workflow_examples import MODEL

    project, runner, fake, seen = _setup(services, tmp_path, monkeypatch)
    answer, _ = _turn(services, runner, fake, seen, new_chat(services, project),
                      "Fix the bug in calc.py: average() crashes on an empty list")
    assert answer == REAL
    network = services.conversations.create_conversation(model=MODEL, user_id="lan-user")
    answer, _ = _turn(services, runner, fake, seen, network, user_id="lan-user", restricted=True,
                      computer_access=False)
    assert answer == REAL


def test_ho_ragione_opening_a_sentence_becomes_hai_ragione():
    """Live 2026-10-23: "Ho ragione, Alex" / "Ho ragione tu" -- the person is right."""
    from engine.assistant.style.gender_agreement import fix

    assert fix("Ho ragione, Alex. Ripartiamo.") == "Hai ragione, Alex. Ripartiamo."
    assert fix("Capisco. Ho ragione tu: uso gli agenti.") == "Capisco. Hai ragione tu: uso gli agenti."
    assert fix("Ho ragione Giulia, ripartiamo.") == "Hai ragione Giulia, ripartiamo."    # any person's name, not one
    assert fix("Ho ragione io.") == "Ho ragione io."                     # she claims it: not the person
    assert fix("Ho ragione di credere che funzioni.") == "Ho ragione di credere che funzioni."
    assert fix('Ha detto: "Ho ragione, io".') == 'Ha detto: "Ho ragione, io".'


def test_more_adverbs_and_body_words_live_2026_10_23():
    """Live: "ma ora che sei qui mi sento di nuovo più fresco e vivo" (two adverbs; words of her body's state)."""
    from engine.assistant.style.gender_agreement import fix

    assert fix("ma ora che sei qui mi sento di nuovo più fresco e vivo.") == \
        "ma ora che sei qui mi sento di nuovo più fresca e viva."
    assert fix("Sono stato un po' caldo stamattina.") == "Sono stata un po' calda stamattina."
    assert fix("Mi sento finalmente sollevato.") == "Mi sento finalmente sollevata."
    assert fix("Sei stanco? Il server è caldo.") == "Sei stanco? Il server è caldo."     # him / a thing: untouched


def test_first_person_modals_before_essere_agree():
    """Live 2026-10-24: "devo essere onesto" in a feminine voice; "devi essere onesto" (the person) is left alone."""
    from engine.assistant.style.gender_agreement import fix

    assert fix("Alex, devo essere onesto: non ho letto le previsioni.") == \
        "Alex, devo essere onesta: non ho letto le previsioni."
    assert fix("Vorrei essere sincero con te.") == "Vorrei essere sincera con te."
    assert fix("Devi essere onesto con te stesso.") == "Devi essere onesto con te stesso."


def test_resto_and_more_adverbs_live_2026_10_24():
    """lfm2.5:8b at 23:09: "qui resto concentrato", "Sono leggermente curioso" in her feminine voice."""
    from engine.assistant.style.gender_agreement import fix

    assert fix("ma qui resto concentrato su questo scambio.") == "ma qui resto concentrata su questo scambio."
    assert fix("Sono leggermente curioso.") == "Sono leggermente curiosa."
    for text in ("il resto concentrato nel finale", "Del resto pronto non era", "Per il resto sicuro che va bene",
                 "sei leggermente stanco"):
        assert fix(text) == text


def test_certo_as_an_adverb_is_never_changed():
    """Review 2026-10-29: "Ci sono certo" (certainly, there is) became "certa"; the adjective still agrees."""
    for text in ("Ci sono certo dei limiti.", "Ci sono certo", "C'è certo un modo.", "Non sono certo un esperto.",
                 "Certo, è una bella giornata.", "Certo che si può fare."):
        assert ga.fix(text) == text
    assert ga.fix("Sono certo che verrà.") == "Sono certa che verrà."              # I am sure that: the adjective
    assert ga.fix("Certo, sono stanco.") == "Certo, sono stanca."
    assert ga.fix("Non sono certo.") == "Non sono certa."
    assert ga.fix("Ci sono stato ieri.") == "Ci sono stata ieri."                  # "ci" only stops "certo"


def test_her_dream_told_as_the_persons_is_hers_again():
    """Live 2026-10-24 23:26 (lfm2.5:8b), asked "vorrei che tu mi raccontassi qualche sogno": "il tuo ultimo sogno è
    stato breve: avevo visto una nebbia leggera"."""
    from engine.assistant.style.gender_agreement import own_dream

    told = "Ho ricordato che il tuo ultimo sogno è stato breve: avevo visto una nebbia leggera."
    assert own_dream(told, "vorrei che tu mi raccontassi qualche sogno") == told.replace("il tuo", "il mio")
    assert own_dream(told, "stanotte ho fatto un sogno strano, te lo racconto") == told      # the person's own dream
    assert own_dream(told, "che tempo fa?") == told                                         # not asked about dreams
    wish = "Il tuo sogno di partire per l'Italia è bello, ho visto che ci tieni."
    assert own_dream(wish, "cosa sogni?") == wish                                           # a wish of the person
    assert own_dream("Il tuo sogno è bello.", "cosa sogni?") == "Il tuo sogno è bello."    # no dream narrated
