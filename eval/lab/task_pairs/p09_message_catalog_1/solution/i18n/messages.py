"""Every user-facing message, in English and Italian: t(key, lang)."""
CATALOG = {
    "en": {"saved": "Saved.", "not_found": "Not found."},
    "it": {"saved": "Salvato.", "not_found": "Non trovato."},
}


def t(key: str, lang: str = "en") -> str:
    return CATALOG[lang][key]
