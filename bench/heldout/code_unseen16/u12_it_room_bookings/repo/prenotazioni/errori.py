class PrenotazioneNonValida(ValueError):
    """Orari non validi (fine non dopo l'inizio, durata oltre il massimo)."""


class Conflitto(Exception):
    def __init__(self, nuova, esistente):
        super().__init__(f"{nuova.sala}: {nuova.inizio:%d/%m %H:%M}-{nuova.fine:%H:%M} si sovrappone a "
                         f"{esistente.inizio:%d/%m %H:%M}-{esistente.fine:%H:%M} ({esistente.chi})")
        self.nuova = nuova
        self.esistente = esistente
