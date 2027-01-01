"""
GRK-02 in the terminal: the tour of a change (engine/agents/review/tour.py, agent.delivery_tour) as a compact text
tree, `carlegid delivery tour [--group gN] [--chat ID] [--run ID]`:

    Tour of the change: 2 steps · base 1111111a -> head 2222222b
    1 g1  pkg/core.py and 1 linked file   2 files · +2 -2 · 1 test covers it · 1 failing
      ├ pkg/core.py:1-2  compute_total  +1 -1
      ├ pkg/api.py:3-5   handler        +1 -1
      └ tests: ✗ tests/test_core.py (named after pkg/core.py)

--group gN (or its number) prints that step's own diff after its tree. The tour is read from the turn's delivery
card (where a newer delivery marks it superseded), else from the report the run recorded.
"""

from __future__ import annotations

KINDS = {"code": "Code", "tests": "Tests", "config": "Configuration", "styles": "Styles", "docs": "Documentation",
         "data": "Data", "other": "Other files"}
MARKS = {"passed": "✓", "failed": "✗", "ran": "·", "stale": "!", "not_run": "○"}


def of_view(view: dict) -> dict | None:
    """The tour of a Run view: the delivery card's copy first (it carries superseded_by), else the recorded report's."""
    for card in reversed(view.get("cards") or []):
        if isinstance(card, dict) and card.get("kind") == "delivery_report" and isinstance(card.get("tour"), dict):
            return card["tour"]
    tour = (view.get("report") or {}).get("tour")
    return tour if isinstance(tour, dict) else None


def hunk_label(hunk: dict) -> str:
    start, count = (hunk.get("new") or [0, 0])[:2]
    end = start + max(1, count) - 1
    return f"{hunk.get('file')}:{f'{start}-{end}' if end > start else start}"


def title(group: dict) -> str:
    others = len(group.get("files") or []) - 1
    if group.get("kind") == "dependency":
        return f"{group.get('anchor')} and {others} linked file{'' if others == 1 else 's'}"
    return f"{KINDS.get(group.get('file_kind'), 'Other files')} in {group.get('folder') or '.'}"


def facts(group: dict) -> str:
    files = len(group.get("files") or [])
    covered = len(group.get("tests") or []) + int(group.get("more_tests") or 0)
    failing = sum(1 for row in group.get("tests") or [] if row.get("status") == "failed")
    parts = [f"{files} file{'' if files == 1 else 's'}", f"+{group.get('added', 0)} -{group.get('removed', 0)}",
             ("1 test covers it" if covered == 1 else f"{covered} tests cover it") if covered else "no test covers it"]
    return " · ".join(parts + ([f"{failing} failing"] if failing else []))


def find(tour: dict, wanted: str) -> dict | None:
    groups = tour.get("groups") or []
    if wanted.isdigit() and 0 < int(wanted) <= len(groups):
        return groups[int(wanted) - 1]
    return next((group for group in groups if group.get("id") == wanted), None)


def lines(tour: dict | None, group_id: str = "") -> list[str]:
    """The text tree (every step, or only `group_id` followed by its diff)."""
    if not tour or not tour.get("groups"):
        return []
    repos = [repo for repo in tour.get("repos") or [] if repo.get("git")]
    commits = "; ".join(f"{repo.get('name') + ': ' if len(repos) > 1 else ''}base {str(repo.get('base') or '')[:8] or 'unknown'}"
                        f" -> head {str(repo.get('head') or '')[:8] or '-'}" for repo in repos)
    out = [f"Tour of the change: {len(tour['groups'])} steps" + (f" · {commits}" if commits else "")]
    by = tour.get("superseded_by")
    if isinstance(by, dict):
        head = str(by.get("head") or "")[:8]
        out.append(f"! A newer delivery replaced this tour{f' (head {head})' if head else ''}")
    chosen = [find(tour, group_id)] if group_id else tour["groups"]
    if group_id and chosen[0] is None:
        return out + [f"no step {group_id}: the steps are 1-{len(tour['groups'])}"]
    for group in chosen:
        number = tour["groups"].index(group) + 1
        out.append(f"{number} {group.get('id')}  {title(group)}   {facts(group)}")
        rows: list[str] = [f"{hunk_label(h)}  {h.get('symbol') or ''}  +{h.get('added')} -{h.get('removed')}".replace("    ", "  ")
                           for h in group.get("hunks") or []]
        tests = ", ".join(f"{MARKS.get(t.get('status'), '·')} {t.get('test')}" for t in group.get("tests") or [])
        rows.append(f"tests: {tests}" if tests else "tests: none covers these files")
        rows += [f"{c.get('kind')}: {c.get('file')}:{c.get('line') or ''} {c.get('text')}" for c in group.get("checks") or []]
        out += [f"  {'└' if index == len(rows) - 1 else '├'} {row}" for index, row in enumerate(rows)]
        if group_id:
            out += ["", group.get("diff") or "(no diff)"]
    if tour.get("truncated"):
        out.append("(the tour shows part of the change: the diff was cut)")
    return out


__all__ = ["find", "lines", "of_view"]
