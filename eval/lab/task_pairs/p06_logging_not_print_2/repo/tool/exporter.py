def export_rows(rows: list[dict]) -> list[str]:
    return [str(row["id"]) for row in rows]
