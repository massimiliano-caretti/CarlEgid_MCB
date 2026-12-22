from __future__ import annotations

from worklog.report import ProjectTotal


def table(rows: list[ProjectTotal]) -> str:
    if not rows:
        return "no entries\n"
    width = max(len("project"), *(len(row.project) for row in rows))
    lines = [f"{'project':<{width}}  {'hours':>7}  {'entries':>7}"]
    for row in rows:
        lines.append(f"{row.project:<{width}}  {row.hours:>7.2f}  {row.entries:>7}")
    total = sum(row.minutes for row in rows) / 60
    lines.append(f"{'total':<{width}}  {total:>7.2f}")
    return "\n".join(lines) + "\n"
