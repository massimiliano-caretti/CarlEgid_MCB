"""
Tools of the "Football slip" domain agent (engine/domains/everyday/football/agent.py). Every number is computed by
code; the model brings the team news it found with web_search and explains the result.

  football_data    the archive: status, update (online, declared: football-data.co.uk), the next fixtures
  football_slip    analizza_e_compila_schedina: the matches' probabilities, value and the slip, with the report
  football_pools   Totocalcio: the coupon of the week (read from the site), the optional events chosen, the column
                   or system with the highest chance of a win, every formula's chance; with `results`, the results
                   of a played contest (the latest by default)
  football_study   measures again what the variables add and how often the forecasts came true (long)
"""

from __future__ import annotations

import asyncio
import time
from datetime import date, timedelta
from pathlib import Path

from engine.domains.everyday.football import FootballError, archive_folder, data_folder, learned
from engine.domains.everyday.football import tool_schemas as ts
from engine.domains.framework.domain_tool import DomainTool, finish, to_json
from engine.core.service_views import SettingsView
from engine.domains.framework.spec import OnlineService
from engine.tools.framework.base import ToolContext, ToolResult

FOOTBALL_DATA = OnlineService(
    "football_data", "football-data.co.uk (free match archive)",
    "the Serie A / B results of the current season and the next fixtures with the bookmakers' prices", consent=False,
    note="Public CSV files, no account and nothing about the user is sent.")
TOTOCALCIO_SITE = OnlineService(
    "totocalcio_site", "calcioetotocalcio.it (Totocalcio coupons and results)",
    "the coupon of the week and the results of past contests", consent=False,
    note="Public pages; nothing about the user is sent.")
FIXTURES_STALE_HOURS = 24
_CACHE: dict = {}                                       # (folder, mtimes, day) -> (archive, ratings, matches)


def _settings(context: ToolContext):
    services: SettingsView = context.services                # the narrowest view: only the settings
    return services.settings


def _date(value, name: str) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        raise FootballError(f"{name}: a date as YYYY-MM-DD, not {value!r}") from None


class _FootballTool(DomainTool):
    group = "football"
    owner_only = False

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        try:
            return await self.act(arguments, context)
        except (FootballError, ValueError, TypeError, KeyError) as exc:
            return ToolResult.failure(f"{self.name}: {exc}")
        except OSError as exc:
            return ToolResult.failure(f"{self.name}: {type(exc).__name__}: {str(exc)[:300]}")

    async def act(self, arguments: dict, context: ToolContext) -> ToolResult:   # pragma: no cover
        raise NotImplementedError


def prepared(settings, today: date):
    """The archive, the fitted ratings and the matches (cached until a file changes or the day does)."""
    from engine.domains.everyday.football import matches as mm, model
    from engine.domains.everyday.football.features import Archive

    folder = archive_folder(settings)
    stamp = tuple(sorted((p.name, p.stat().st_mtime_ns) for p in folder.glob("I[12]_*.csv"))) if folder.is_dir() else ()
    key = (str(folder), stamp, today)
    if key not in _CACHE:
        found = mm.load(folder)
        _CACHE.clear()
        _CACHE[key] = (Archive(found), model.fit(found, today, ridge=0.5), found)
    return _CACHE[key]


# Live 2026-11-08: the model swapped the slip's picks for its own and dropped the help line. The report is also a
# file in the chat (the person always sees the computed one) and the model is told to keep it as it is
FAITHFUL = ("Present THIS slip as it is: the same picks, probabilities and the slip's chance (do not choose other "
            "picks or recompute any number), the pillars as reasons, and the DISCLAIMER with the help line, in the "
            "user's language. The full report is attached to the chat as a file.")


RESULTS_FAITHFUL = ("Tell THESE results as they are (the contest's number and days, the events, results and signs "
                    "you are asked about): never another contest's, never a result that is not here.")


def _save_report(context: ToolContext, stem: str, text: str):
    from engine.storage.output_names import unique_output

    folder = Path(context.workspace) / "outputs"
    folder.mkdir(parents=True, exist_ok=True)
    target = unique_output(folder, f"{stem}-{date.today():%Y%m%d}", ".md", fallback=stem)
    target.write_text(text + "\n", encoding="utf-8")
    return target


class FootballDataTool(_FootballTool):
    name = "football_data"
    description = ts.DATA_DESCRIPTION
    input_schema = {"type": "object", "properties": ts.DATA_PROPERTIES, "required": ["action"]}
    operation_key = "action"
    operations = ts.DATA_OPERATIONS
    annotations = ts.DATA_ANNOTATIONS

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return False

    async def act(self, a: dict, context: ToolContext) -> ToolResult:
        from engine.domains.everyday.football import archive

        folder = archive_folder(_settings(context))
        action = str(a.get("action") or "status")
        if action == "status":                      # the archive's load (~0.2 s cold): off the event loop
            return finish(context, to_json(await asyncio.to_thread(archive.status, folder)))
        if action == "update":
            refusal = await self.ensure_online(context, FOOTBALL_DATA)
            if refusal:
                return ToolResult.failure(refusal)
            result = await archive.update(folder)
            _CACHE.clear()
            ok = not result["failed"]
            text = to_json(result)
            return finish(context, text) if ok else ToolResult(text, ok=bool(result["written"]))
        if action == "fixtures":
            leagues = (a["league"],) if a.get("league") else ("I1", "I2")
            since = _date(a.get("since"), "since") or date.today()
            until = _date(a.get("until"), "until")
            found, status = await asyncio.to_thread(_fixtures_and_status, folder, leagues, since)
            rows = [{"league": f.league, "date": f.day.isoformat(), "time": f.kickoff, "home": f.home, "away": f.away,
                     "prices": f.books} for f in found if until is None or f.day <= until]
            return finish(context, to_json({"fixtures": rows, "status": status}))
        raise FootballError("action: status, update or fixtures")


def _fixtures_and_status(folder: Path, leagues: tuple[str, ...], since: date):
    from engine.domains.everyday.football import archive

    return archive.fixtures(folder, leagues, since), archive.status(folder)


class FootballSlipTool(_FootballTool):
    name = "football_slip"
    read_only = True
    description = ts.SLIP_DESCRIPTION
    input_schema = {"type": "object", "properties": ts.SLIP_PROPERTIES}
    annotations = ts.SLIP_ANNOTATIONS

    async def act(self, a: dict, context: ToolContext) -> ToolResult:
        return await asyncio.to_thread(self._compute, a, context)

    def _compute(self, a: dict, context: ToolContext) -> ToolResult:
        from engine.domains.everyday.football import archive as ar, slip
        from engine.domains.everyday.football.matches import teams

        settings = _settings(context)
        today = date.today()
        arch, ratings, found = prepared(settings, today)
        knowledge = learned.load(data_folder(settings))
        folder = archive_folder(settings)
        upcoming = ar.fixtures(folder, since=today - timedelta(days=1))
        notes = []
        status = ar.status(folder, today)
        if status.get("fixtures_age_hours", 999) > FIXTURES_STALE_HOURS:
            notes.append(f"Prices of the fixtures file are {status.get('fixtures_age_hours', '?')} h old: run "
                         "football_data update for fresh ones.")
        requested = a.get("matches") or []
        analyses = []
        if not requested:
            leagues = (a["league"],) if a.get("league") else ("I1", "I2")
            since = _date(a.get("since"), "since") or today
            until = _date(a.get("until"), "until")
            for f in upcoming:
                if f.league in leagues and f.day >= since and (until is None or f.day <= until):
                    analyses.append(slip.analyse(arch, ratings, knowledge, f.league, f.day, f.home, f.away, f.books))
            if not analyses:
                raise FootballError("no fixture in that range: run football_data update, or pass the matches")
        for item in requested:
            league = item.get("league")
            known = teams(found, league) if league else teams(found)
            home, away = slip.resolve(item.get("home", ""), known), slip.resolve(item.get("away", ""), known)
            fixture = next((f for f in upcoming if f.home == home and f.away == away), None)
            league = league or (fixture.league if fixture else arch.by_team[home][-1].league)
            day = _date(item.get("date"), "date") or (fixture.day if fixture else today)
            books = dict(fixture.books) if fixture else {}
            books.update({str(k): {str(o): float(p) for o, p in (v or {}).items() if p} for k, v in
                          (item.get("odds") or {}).items()})
            if not fixture:
                notes.append(f"{home} - {away}: not in the fixtures file (only the prices given are used)")
            analyses.append(slip.analyse(arch, ratings, knowledge, league, day, home, away, books, item.get("news")))
        markets = tuple(a.get("markets") or slip.PROBABILITY_MARKETS)
        unknown = [m for m in markets if m not in slip.PROBABILITY_MARKETS]
        if unknown:
            raise FootballError(f"markets not known: {unknown} (known: {', '.join(slip.PROBABILITY_MARKETS)})")
        composed = slip.compose(analyses, str(a.get("mode") or "probability"), a.get("size"), markets,
                                float(a.get("min_edge") if a.get("min_edge") is not None else 0.05))
        text = slip.report(analyses, composed, knowledge, " ".join(notes))
        return finish(context, FAITHFUL + "\n\n" + text, [_save_report(context, "schedina", text)])


class FootballPoolsTool(_FootballTool):
    name = "football_pools"
    read_only = True
    description = ts.POOLS_DESCRIPTION
    input_schema = {"type": "object", "properties": ts.POOLS_PROPERTIES}
    annotations = ts.SLIP_ANNOTATIONS

    async def act(self, a: dict, context: ToolContext) -> ToolResult:
        from engine.domains.everyday.football import totocalcio

        if a.get("results"):                            # a played contest's results, read from the site
            refusal = await self.ensure_online(context, TOTOCALCIO_SITE)
            if refusal:
                return ToolResult.failure(refusal)
            try:
                played = await totocalcio.fetch_latest_result()
            except FootballError:
                raise
            except Exception as exc:                    # the site down or changed: said, never results guessed
                raise FootballError(f"the results could not be read ({exc}): say so, never give results from memory")
            return finish(context, RESULTS_FAITHFUL + "\n\n" + totocalcio.result_text(played))
        contest = None
        if not a.get("fixed"):                          # the coupon of the week, read from the site
            refusal = await self.ensure_online(context, TOTOCALCIO_SITE)
            if refusal:
                return ToolResult.failure(refusal)
            try:
                contest = await totocalcio.fetch_next()
            except Exception as exc:                    # the site down or changed: the model passes the events
                raise FootballError(f"the coupon of the week could not be read ({exc}): find it on the web and pass "
                                    "`fixed` (the 8 compulsory events) and `optional` (the optional ones) in order")
        return await asyncio.to_thread(self._compute, a, context, contest)

    def _compute(self, a: dict, context: ToolContext, contest) -> ToolResult:
        from engine.domains.everyday.football import archive as ar, pools, pools_report

        settings = _settings(context)
        today = date.today()
        arch, ratings, found = prepared(settings, today)
        knowledge = learned.load(data_folder(settings))
        upcoming = ar.fixtures(archive_folder(settings), None, today - timedelta(days=3))
        if contest is not None:
            fixed_in = [{"home": e.home, "away": e.away, "site": e.site_percent, "number": e.number}
                        for e in contest.compulsory]
            optional_in = [{"home": e.home, "away": e.away, "site": e.site_percent, "number": e.number}
                           for e in contest.optional]
        else:
            fixed_in = [dict(x, number=n) for n, x in enumerate(a.get("fixed") or [], 1)]
            optional_in = [dict(x, number=n) for n, x in enumerate(a.get("optional") or [], len(fixed_in) + 1)]
        missing: list[str] = []
        fixed = [_coupon_match(x, arch, ratings, knowledge, found, upcoming, today, missing) for x in fixed_in]
        optional = [_coupon_match(x, arch, ratings, knowledge, found, upcoming, today, missing) for x in optional_in]
        if missing:
            raise FootballError("no probability for: " + "; ".join(missing) + ". Find the 1X2 prices of these events "
                                "with web_search and pass the coupon in `fixed` / `optional` with `odds`")
        formula = str(a.get("formula") or "13")
        play = pools.choose([m.probabilities for m in fixed], [m.probabilities for m in optional], formula,
                            int(a.get("columns") or 1))
        info = None
        if contest is not None:
            info = {"number": contest.number, "days": contest.days, "closing": contest.closing, "state": contest.state}
        text = pools_report.report(fixed, optional, play, info)
        return finish(context, FAITHFUL.replace("slip", "play") + "\n\n" + text,
                      [_save_report(context, "totocalcio", text)])


def _coupon_match(item: dict, arch, ratings, knowledge, found, upcoming, today, missing: list[str]):
    """One coupon event's probabilities: the engine (Serie A / B), else the fixtures' prices, else the prices given,
    else the coupon site's own estimate (the weakest, named as such)."""
    from engine.domains.everyday.football import pools_report, slip, totocalcio
    from engine.domains.everyday.football.matches import teams

    home, away, number = str(item.get("home") or ""), str(item.get("away") or ""), int(item.get("number") or 0)
    given = pools_report.from_prices(item.get("odds") or {})
    if given is not None:
        return pools_report.CouponMatch(home, away, str(item.get("league") or "-"), given, "prices given", number)
    italian = teams(found)
    h, w = totocalcio.archive_name(home, italian), totocalcio.archive_name(away, italian)
    fixture = None
    if h and w:
        fixture = next((f for f in upcoming if f.home == h and f.away == w), None)
        recent = arch.by_team[h][-1].league if arch.by_team.get(h) else "I1"
        if fixture is not None or recent == (arch.by_team[w][-1].league if arch.by_team.get(w) else recent):
            league = fixture.league if fixture else recent
            if league in ("I1", "I2"):
                one = slip.analyse(arch, ratings, knowledge, league, fixture.day if fixture else today, h, w,
                                   fixture.books if fixture else {}, item.get("news"))
                p = one.probabilities
                return pools_report.CouponMatch(home, away, league, [p["1"], p["X"], p["2"]], one.base, number)
    names = sorted({t for f in upcoming for t in (f.home, f.away)})
    h, w = totocalcio.archive_name(home, names), totocalcio.archive_name(away, names)
    fixture = next((f for f in upcoming if f.home == h and f.away == w), None) if h and w else None
    if fixture is not None:
        for book in ("pinnacle", "average", "bet365", "best"):
            base = pools_report.from_prices(fixture.books.get(book) or {})
            if base is not None:
                return pools_report.CouponMatch(home, away, fixture.league, base, f"prices without margin ({book})",
                                                number)
    site = pools_report.from_site(item.get("site"))
    if site is not None:
        return pools_report.CouponMatch(home, away, "-", site, "coupon site's estimate (weakest)", number)
    missing.append(f"{number} {home} - {away}")
    return pools_report.CouponMatch(home, away, "-", [1 / 3, 1 / 3, 1 / 3], "none", number)


class FootballStudyTool(_FootballTool):
    name = "football_study"
    description = ts.STUDY_DESCRIPTION
    input_schema = {"type": "object", "properties": {}}
    annotations = ts.STUDY_ANNOTATIONS

    async def act(self, a: dict, context: ToolContext) -> ToolResult:
        from engine.domains.everyday.football import matches as mm, study

        settings = _settings(context)
        started = time.monotonic()
        folder = archive_folder(settings)
        result = await asyncio.to_thread(lambda: study.measure(mm.load(folder)))
        target = learned.save(data_folder(settings), result)
        result["seconds"] = round(time.monotonic() - started)
        result["saved"] = str(target)
        return finish(context, to_json(result))


AGENT_TOOLS = (FootballDataTool, FootballSlipTool, FootballPoolsTool, FootballStudyTool)

__all__ = ["AGENT_TOOLS", "FOOTBALL_DATA", "FootballDataTool", "FootballPoolsTool", "FootballSlipTool",
           "FootballStudyTool", "prepared"]
