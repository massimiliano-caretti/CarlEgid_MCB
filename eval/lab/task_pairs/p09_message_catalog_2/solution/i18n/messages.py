"""Every user-facing message, in English and Italian: t(key, lang)."""
CATALOG = {
    "en": {"saved": "Saved.", "not_found": "Not found.", "too_many": "Too many files."},
    "it": {"saved": "Salvato.", "not_found": "Non trovato.", "too_many": "Troppi file."},
}


def t(key: str, lang: str = "en") -> str:
    return CATALOG[lang][key]
