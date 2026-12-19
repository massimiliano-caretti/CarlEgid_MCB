from i18n.messages import t


def save(store: dict, name: str, body: str, lang: str = "en") -> str:
    store[name] = body
    return t("saved", lang)


def load(store: dict, name: str, lang: str = "en") -> str:
    return store[name] if name in store else t("not_found", lang)
