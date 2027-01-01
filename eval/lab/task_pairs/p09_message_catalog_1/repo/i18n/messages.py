"""Every user-facing message, in English and Italian: t(key, lang)."""
CATALOG = {
    "en": {"saved": "Saved."},
    "it": {"saved": "Salvato."},
}


def t(key: str, lang: str = "en") -> str:
    return CATALOG[lang][key]
