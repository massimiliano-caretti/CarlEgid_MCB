from prenotazioni.agenda import Agenda


def stampa_giorno(agenda: Agenda, sala: str, giorno) -> str:
    righe = [f"{sala} - {giorno:%d/%m/%Y}"]
    for p in agenda.di_sala(sala, giorno):
        righe.append(f"  {p.inizio:%H:%M}-{p.fine:%H:%M}  {p.chi or '-'}")
    if len(righe) == 1:
        righe.append("  libera tutto il giorno")
    return "\n".join(righe)
