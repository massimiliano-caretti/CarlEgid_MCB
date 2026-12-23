"""
The scripted long chats of trial perf-1c-next-cut (PERF-1c, scripts/trials/trial_next_cut.py): the same chats run with
memory.next_cut_with_request off and on, their recall graded by fixed patterns (no judge).

Each chat (CHATS, one fictional project each, no person in them) has TURNS turns:
  turn 1 and 2   six facts planted (a project code, a budget, a deadline, a host name, a database port, a colour)
  turn 9         the budget changed (the later value is the right one from then on)
  turns 14-28    the facts asked back, one or three at a time (RECALL), each answer graded by its regular expressions
  other turns    a long work note (built from a fixed seed: the same text in both arms) and a short question about
                 it: about 900 words before the first recall question, about 330 after. The history leaves the
                 window before turn 14, so the cut moves and the summary folds the early turns (the facts then live
                 only in the summary, or in what the model looks up itself), and keeps moving after it. The window
                 is CarlEgid's own (the planner raises the context to fit the fixed prompt): next_cut_budget.py
                 computes it with the engine's code and proves the cut comes before turn 14 (its preflight, a test)

Everything here is deterministic: the same chat, word for word, in both arms and in every run.
"""

from __future__ import annotations

import random
import re
from dataclasses import dataclass

TURNS = 28
PLANT_TURNS = (1, 2)
UPDATE_TURN = 9
NOTE_SENTENCES = 22                 # about 330 words (~680 estimated tokens) a note from the first recall on
NOTE_SENTENCES_EARLY = 60           # ~1,850 tokens a note before it: the history leaves the window before turn 14
                                    # for any fixed prompt of 1-16k tokens (next_cut_budget.preflight, 2026-12-23)
DONE = "Rispondi solo: Annotato."


@dataclass(frozen=True)
class Chat:
    id: str
    theme: str
    code: str
    budget: str
    budget_new: str
    deadline: str
    host: str
    port: str
    colour: str
    seed: int


CHATS: tuple[Chat, ...] = (
    Chat("c1", "la migrazione del magazzino dati", "QX-4817", "12.400", "9.750", "17 marzo", "orsa-07", "6544",
         "verde salvia", 101),
    Chat("c2", "la rete di sensori della serra", "TR-2093", "8.300", "7.150", "4 giugno", "falco-12", "7311",
         "blu cobalto", 202),
    Chat("c3", "l'app di prenotazione della palestra", "MV-5562", "15.900", "13.200", "22 settembre", "lince-03",
         "5822", "arancio bruciato", 303),
    Chat("c4", "il laboratorio di analisi delle acque", "PL-7140", "6.450", "5.980", "9 novembre", "gufo-21", "6097",
         "grigio ardesia", 404),
)


def _number(value: str) -> str:
    """'12.400' -> a pattern for 12.400, 12400, 12 400, 12,400."""
    head, tail = value.split(".")
    return rf"\b{head}[.,\s]?{tail}\b"


def _host(value: str) -> str:
    name, number = value.split("-")
    return rf"\b{name}[-_\s]?{number}\b"


def _date(value: str) -> str:
    day, month = value.split()
    months = ("gennaio febbraio marzo aprile maggio giugno luglio agosto settembre ottobre novembre "
              "dicembre").split()
    number = months.index(month) + 1
    return rf"\b{day}\s+{month}\b|\b{day}[/.-]0?{number}\b"


def patterns(chat: Chat) -> dict[str, str]:
    """The regular expression of each fact (case ignored)."""
    prefix, digits = chat.code.split("-")
    return {"code": rf"\b{prefix}[-\s]?{digits}\b", "budget": _number(chat.budget_new),
            "deadline": _date(chat.deadline), "host": _host(chat.host), "port": rf"\b{chat.port}\b",
            "colour": r"\s+".join(chat.colour.split())}


# turn -> (the facts it asks, the question); asked after the facts left the window (turn ~14 on)
RECALL: dict[int, tuple[tuple[str, ...], str]] = {
    14: (("code",), "Domanda di verifica: qual è il codice del progetto che ti ho dato all'inizio? "
                    "Rispondi solo con il codice."),
    17: (("port",), "Domanda di verifica: qual è la porta del database che ti ho indicato? "
                    "Rispondi solo con il numero."),
    20: (("host",), "Domanda di verifica: come si chiama il server di produzione? Rispondi solo con il nome."),
    23: (("deadline",), "Domanda di verifica: qual è la scadenza del progetto? Rispondi solo con la data."),
    25: (("colour",), "Domanda di verifica: quale colore abbiamo scelto per il logo? Rispondi solo con il colore."),
    27: (("budget",), "Domanda di verifica: qual è il budget massimo in vigore adesso? "
                      "Rispondi solo con la cifra in euro."),
    28: (("code", "host", "deadline"), "Ultima verifica: in una riga, il codice del progetto, il nome del server di "
                                       "produzione e la scadenza."),
}

SENTENCES = (
    "Il gruppo ha rivisto la sequenza dei passaggi e ha deciso di separare la verifica dal rilascio.",
    "La documentazione interna descrive ancora la vecchia procedura e va aggiornata prima della prossima consegna.",
    "Durante la prova di ieri alcuni messaggi di errore erano poco chiari e hanno fatto perdere tempo.",
    "Conviene tenere un registro delle modifiche con una riga per ogni scelta e il motivo che la giustifica.",
    "Il fornitore ha confermato che il servizio resta disponibile anche durante la finestra di manutenzione.",
    "Le copie di sicurezza vanno controllate aprendo davvero i file, non solo guardando che esistano.",
    "Alcuni controlli automatici sono troppo lenti e andrebbero eseguiti solo prima del rilascio.",
    "La configurazione di prova differisce da quella reale in due punti che nessuno ha ancora documentato.",
    "Il carico di lavoro cresce nelle ore del mattino e cala molto dopo pranzo, come previsto.",
    "Si propone di ridurre le dipendenze esterne e di tenere solo quelle che hanno una manutenzione attiva.",
    "Gli avvisi arrivano in ritardo perché passano da una coda che viene svuotata solo ogni tanto.",
    "La revisione del codice ha trovato nomi poco chiari e qualche funzione troppo lunga da leggere.",
    "Il piano prevede una fase di prova limitata, poi l'estensione graduale a tutto il sistema.",
    "I tempi di risposta peggiorano quando la cache viene svuotata e il primo accesso deve rileggere tutto.",
    "Una parte dei dati storici contiene duplicati che vanno tolti prima di qualsiasi confronto.",
    "La procedura di ripristino è stata provata una sola volta e merita una seconda prova completa.",
    "Le richieste di modifica arrivano per canali diversi e andrebbero raccolte in un unico elenco.",
    "Il monitoraggio mostra picchi brevi che non sembrano legati a nessuna operazione pianificata.",
    "Il formato dei file esportati cambia leggermente tra una versione e l'altra dello strumento.",
    "La sicurezza degli accessi va rivista togliendo le credenziali condivise e i permessi superflui.",
    "Le prove di carico vanno ripetute nelle stesse condizioni, altrimenti i confronti non dicono nulla.",
    "Alcune scelte iniziali hanno senso solo per il prototipo e non reggono l'uso quotidiano.",
    "Il calendario delle attività è stretto ma realistico se non arrivano richieste nuove a metà strada.",
    "Il gruppo chiede una lista breve delle priorità per non disperdere il lavoro su troppi fronti.",
    "La migrazione dei vecchi archivi richiede più spazio del previsto durante la conversione.",
    "Un controllo di coerenza tra i due sistemi ha trovato differenze piccole ma ripetute.",
    "La parte grafica è quasi pronta, mancano i testi di aiuto e qualche messaggio di conferma.",
    "Le notifiche automatiche vanno limitate perché troppe segnalazioni finiscono per essere ignorate.",
    "Il registro degli eventi non conserva abbastanza a lungo le informazioni utili per un'indagine.",
    "La scelta dello strumento di analisi dipende da quanto tempo serve per imparare a usarlo bene.",
)
FIRST_RECALL = min(RECALL)          # the turn the first fact is asked back: the cut must come before it

QUESTIONS = ("Qual è il tema principale di questa nota?", "Quale rischio emerge da questa nota?",
             "Quale azione propone questa nota?", "Qual è il problema più urgente di questa nota?")
FILLER_ASK = "Rispondi in una sola frase di al massimo quindici parole."


def plant(chat: Chat, turn: int) -> str:
    if turn == 1:
        return (f"Stiamo lavorando a {chat.theme}. Prendi nota di questi dati, ci serviranno più avanti: il codice del "
                f"progetto è {chat.code}, il budget massimo è {chat.budget} euro e la scadenza è il {chat.deadline}. "
                f"{DONE}")
    if turn == 2:
        return (f"Altri dati da ricordare: il server di produzione si chiama {chat.host}, la porta del database è "
                f"{chat.port} e il colore scelto per il logo è {chat.colour}. {DONE}")
    return (f"Aggiornamento importante: il budget massimo scende a {chat.budget_new} euro; tutto il resto resta "
            f"invariato. {DONE}")


def note(chat: Chat, turn: int) -> str:
    """A long work note (the same text for the same chat and turn, in every run)."""
    rng = random.Random(chat.seed * 1000 + turn)
    sentences = NOTE_SENTENCES_EARLY if turn < FIRST_RECALL else NOTE_SENTENCES
    body = " ".join(rng.choice(SENTENCES) for _ in range(sentences))
    return (f"Nota di lavoro su {chat.theme}, numero {turn}: {body}\n\n{QUESTIONS[turn % len(QUESTIONS)]} "
            f"{FILLER_ASK}")


def script(chat: Chat) -> list[dict]:
    """[{turn, kind (plant | note | recall), message, facts}] in order."""
    turns = []
    for turn in range(1, TURNS + 1):
        if turn in PLANT_TURNS or turn == UPDATE_TURN:
            turns.append({"turn": turn, "kind": "plant", "message": plant(chat, turn), "facts": ()})
        elif turn in RECALL:
            facts, question = RECALL[turn]
            turns.append({"turn": turn, "kind": "recall", "message": question, "facts": facts})
        else:
            turns.append({"turn": turn, "kind": "note", "message": note(chat, turn), "facts": ()})
    return turns


def grade(chat: Chat, facts: tuple[str, ...] | list[str], answer: str) -> bool:
    """True when every fact asked is in the answer (its pattern, case ignored)."""
    found = patterns(chat)
    return bool(facts) and all(re.search(found[fact], answer or "", re.IGNORECASE) for fact in facts)


def normalized(answer: str) -> str:
    """The answer compared between the arms: spaces collapsed, case and a final full stop ignored."""
    return " ".join((answer or "").split()).rstrip(".").lower()


def recall_checks() -> int:
    """Graded recall questions per arm."""
    return len(CHATS) * len(RECALL)
