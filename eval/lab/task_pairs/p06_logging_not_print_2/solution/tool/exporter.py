from tool.logs import get_logger

log = get_logger(__name__)


def export_rows(rows: list[dict]) -> list[str]:
    nameless = sum(1 for row in rows if not row.get("name"))
    if nameless:
        log.warning("%d rows without a name", nameless)
    return [str(row["id"]) for row in rows]
