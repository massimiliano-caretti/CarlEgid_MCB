from i18n.messages import t


def save(store: dict, name: str, body: str, lang: str = "en") -> str:
    store[name] = body
    return t("saved", lang)
