"""Categoria di un movimento dalla descrizione (parole chiave)."""

REGOLE = {
    "spesa": ("coop", "esselunga", "conad", "mercato"),
    "casa": ("enel", "acea", "affitto", "condominio"),
    "trasporti": ("trenitalia", "atac", "benzina", "eni"),
}


def categoria(descrizione: str) -> str:
    testo = descrizione.casefold()
    for nome, parole in REGOLE.items():
        if any(parola in testo for parola in parole):
            return nome
    return "altro"
