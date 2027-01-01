def import_rows(rows: list[dict]) -> list[dict]:
    return [row for row in rows if row.get("id")]
