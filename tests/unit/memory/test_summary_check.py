"""The summary checked against its source (engine/memory/summary_check.py), from the real summaries of the live chats:
what never existed goes, what is true stays, and the text in the system prompt changes only when it is rewritten."""

from __future__ import annotations

import asyncio

from engine.llm.residency.side_calls import SideCalls
from engine.memory import short_term_memory
from engine.memory.short_term_memory import ShortTermMemory
from engine.memory.summary_check import checked_summary, failed_tokens, source_of

LIVE_FILES = ("- **File prodotti**: packing_list.pdf, proposta_settimana_pre_partizione.docx, climatizzatore_doc.pdf, "
              "vendita_climatizzatore.xlsx (nessun nuovo file).  ")
LIVE_SOURCE = "Ho salvato packing_checklist.md, categorization.md e annuncio_climatizzatore.md"


def check(summary: str, *source: str, days=()) -> str:
    return checked_summary(summary, source_of(source, days), exists=lambda path: False)


def test_files_that_never_existed_take_the_line_with_them():
    summary = f"- **Preferenze**: lingua italiana.\n{LIVE_FILES}\n- **Stato**: stanco."
    assert check(summary, LIVE_SOURCE, "lingua italiana") == "- **Preferenze**: lingua italiana.\n- **Stato**: stanco."


def test_one_false_file_of_a_list_goes_and_the_others_stay():
    assert check("- File: packing_checklist.md, packing_list.pdf, categorization.md.", LIVE_SOURCE) == \
        "- File: packing_checklist.md, categorization.md."


def test_a_mangled_path_is_cut_to_its_name_and_a_real_one_stays():
    real = "/data/workspace/6407b2cd815e45d78b89c574df1ffdab/outputs/spring.mid"
    mangled = "/data/workspace/6407b2cd815e45d78b9c574df1ffdab/outputs/spring.mid"
    assert check(f"- MIDI: `{mangled}` (8 tracce).", real, "8 tracce") == "- MIDI: `spring.mid` (8 tracce)."
    assert check(f"- MIDI: `{real}`.", real) == f"- MIDI: `{real}`."


def test_a_path_on_disk_is_known_even_when_no_message_names_it(tmp_path):
    path = tmp_path / "report.md"
    path.write_text("x")
    summary = f"- Scritto `{path}`."
    assert checked_summary(summary, source_of(["altro"])) == summary
    path.unlink()
    assert checked_summary(summary, source_of(["altro"])) == ""


def test_a_planned_file_loses_its_clause_not_the_line():
    summary = "- **Progresso**: struttura pronta; generare report in `outputs/competitive_report.md`."
    assert check(summary, "struttura pronta") == "- **Progresso**: struttura pronta."


def test_invented_hours_go_true_ones_stay():
    assert check("- Sonno: ho dormito 8 ore; sto bene.", "come stai? sto bene") == "- Sonno: sto bene."
    assert check("- Sonno: ho dormito 8 ore.", "stanotte 8 ore di fila") == "- Sonno: ho dormito 8 ore."
    assert check("- Sonno: ho dormito otto ore.", "dormito 8 ore") == "- Sonno: ho dormito otto ore."
    assert check("- Sonno: 8 ore.", "dormito otto ore") == "- Sonno: 8 ore."


def test_a_measure_of_a_table_and_a_rounded_price_pass():
    table = "2026-10-26  slight rain  6.5  15.8  5.2  98  27.5  49.2  SSW"
    summary = "- Lunedì: tra 6.5 °C e 15.8 °C, vento 49 km/h."
    assert check(summary, table) == summary
    assert check("- Treni: da £8 a £13.", "from £8 | from £12.60") == "- Treni: da £8 a £13."


def test_dates():
    assert check("- Volo 31/10.", "partiamo il 31 ottobre") == "- Volo 31/10."
    assert check("- Volo il 31 ottobre.", "volo: 2026-10-31") == "- Volo il 31 ottobre."
    assert check("- Partenza 18/10, ritorno 3/4.", "x", days=["2026-10-17T10:00:00+00:00"]) == \
        "- Partenza 18/10, ritorno 3/4."                 # the day after a message; 3/4 may be a fraction
    assert check("- Sorbonne 1-mar-2027.", "sorbonne") == ""
    assert check("- Cena; volo il 12 novembre.", "cena") == "- Cena."


def test_a_name_inside_a_sentence_must_be_known_labels_and_spelling_are_not_names():
    assert check("- Viaggio con Paola e con Roberto, poi Bologna.", "viaggio con Paola, poi Bologna") == \
        "- poi Bologna."
    assert check("- **Open Problems**: nessuno.", "nessuno") == "- **Open Problems**: nessuno."
    assert check("- Da sorella Luisa.", "mia sorella Luisa") == "- Da sorella Luisa."


def test_a_heading_whose_items_all_went_goes_too():
    summary = "**Files prodotti**:\n- `a.pdf`\n- `b.pdf`\n\n**Preferenze**:\n- brevi"
    assert check(summary, "brevi") == "**Preferenze**:\n- brevi"


def test_a_clean_summary_is_byte_identical():
    summary = "*   **Obiettivo**: viaggio a Bologna.  \n\n**Stato**: stanco, 96 °C  \n"
    assert check(summary, "viaggio a Bologna, stanco, 96 gradi") == summary


def test_messages_gone_nothing_to_check_against():
    assert check("- File: `billing/core.py`.") == "- File: `billing/core.py`."


def test_what_passes_token_by_token_is_a_limit_of_the_check():
    # Live 2026-10-30, wrong in meaning, every token in the chat: this is why the check is not called a fact check
    assert failed_tokens("Parigi rinviato; accompagnamento di Gabriele e Giulia",
                         source_of(["Parigi a marzo, Gabriele e Giulia restano a casa"])) == []


class Db:
    """The two queries of the read path."""

    def __init__(self, summary: str, messages: list[dict]):
        self.summary, self.messages, self.reads = summary, messages, 0

    def query(self, sql: str, params: tuple = ()) -> list[dict]:
        if "FROM messages" in sql:
            self.reads += 1
            return self.messages
        return [{"summary": self.summary, "covered_seq": 10}]


def message(content: str) -> dict:
    return {"content": content, "tool_calls": None, "attachments": None, "created_at": "2026-10-30T10:00:00+00:00"}


def test_a_stored_summary_is_cleaned_when_read_once_per_text(monkeypatch):
    db = Db(f"Riassumo.</think>\n- Lingua italiana.\n{LIVE_FILES}", [message("lingua italiana")])
    memory = ShortTermMemory(db, None, "x")
    assert memory.get_summary("c") == ("- Lingua italiana.", 10)
    # a second read, with the disk or the messages changed, is the same text: the system prompt does not move
    db.messages = []
    monkeypatch.setattr(short_term_memory, "checked_summary", lambda *a: "changed")
    assert memory.get_summary("c")[0] == "- Lingua italiana."
    assert db.reads == 1


def test_a_failed_check_never_loses_the_summary():
    class Broken(Db):
        def query(self, sql, params=()):
            if "FROM messages" in sql:
                raise RuntimeError("locked")
            return super().query(sql, params)

    assert ShortTermMemory(Broken("- Bologna", []), None, "x").get_summary("c")[0] == "- Bologna"


class Client:
    def __init__(self, reply: str):
        self.reply = reply

    async def chat(self, *args, **kwargs) -> dict:
        return {"content": self.reply}


def test_what_the_model_writes_is_checked_against_previous_and_new_messages():
    reply = "<think>x</think>- Da prima a Bologna.\n- Nuovo: note.md\n- Inventato: a.pdf"
    memory = ShortTermMemory(None, Client(reply), "m")
    messages = [{"role": "user", "content": "ho scritto note.md", "created_at": "2026-10-30T10:00:00"}]
    text = asyncio.run(memory._summary_reply("- Da prima a Bologna.", messages))
    assert text == "- Da prima a Bologna.\n- Nuovo: note.md"


def test_a_turn_that_comes_during_the_check_does_not_throw_the_summary_away(monkeypatch):
    """
    Regression (L2.2): with the check in a thread, a turn that started while it ran stopped the side call, and the
    model's finished summary was written again after the turn. The check runs in the step that gets the reply.
    """
    import time

    real = short_term_memory.checked_summary
    monkeypatch.setattr(short_term_memory, "checked_summary", lambda *args: time.sleep(0.05) or real(*args))
    calls = SideCalls()

    class TurnSoonAfter(Client):
        async def chat(self, *args, **kwargs) -> dict:
            asyncio.get_running_loop().call_later(0.01, calls.give_way, "m")   # a turn on the model, during the check
            return {"content": self.reply}

    memory = ShortTermMemory(None, TurnSoonAfter("- Da prima a Bologna."), "m")

    async def run() -> str:
        return await calls.run("m", lambda: memory._summary_reply("- Da prima a Bologna.", []))

    assert asyncio.run(run()) == "- Da prima a Bologna." and calls.yielded == 0
