from conf import settings


def request_options() -> dict:
    return {"verify": True, "timeout": settings.get("net_timeout", 10),
            "retries": settings.get("net_retries", 2)}
