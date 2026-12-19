from tool.logs import get_logger

log = get_logger(__name__)


def import_rows(rows: list[dict]) -> list[dict]:
    kept = [row for row in rows if row.get("id")]
    if len(kept) < len(rows):
        log.warning("skipped %d rows without an id", len(rows) - len(kept))
    return kept
