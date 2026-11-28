"""The football engine (engine/domains/everyday/football): archive, goal model, markets, value, news, slip."""

from __future__ import annotations

import asyncio
import math
import random
from datetime import date, timedelta

import httpx
import pytest

from engine.domains.everyday.football import FootballError, archive, context, market, metrics, model, scores, slip
from engine.domains.everyday.football import learned, value
from engine.domains.everyday.football.features import Archive, derby
from engine.domains.everyday.football.matches import Match, load, read_season

HEADER = "Div,Date,Time,HomeTeam,AwayTeam,FTHG,FTAG,FTR,HST,AST,AvgH,AvgD,AvgA,Avg>2.5,Avg<2.5,MaxH,MaxD,MaxA,B365H,B365D,B365A"
TEAMS = {"Inter": (0.45, -0.35), "Milan": (0.25, -0.15), "Roma": (0.1, 0.0), "Lazio": (0.05, 0.05),
         "Empoli": (-0.3, 0.25), "Lecce": (-0.35, 0.3)}


def _season(league: str, start: date, seed: int) -> list[str]:
    """A double round robin drawn from known strengths (attack, defence: log goals) and home advantage 0.25."""
    rng = random.Random(seed)
    names, rows, day = list(TEAMS), [], start
    for leg in range(2):
        for i, home in enumerate(names):
            for away in names[i + 1:]:
                h, a = (home, away) if leg == 0 else (away, home)
                lam = math.exp(0.15 + 0.25 + TEAMS[h][0] + TEAMS[a][1])
                mu = math.exp(0.15 + TEAMS[a][0] + TEAMS[h][1])
                gh, ga = _poisson(rng, lam), _poisson(rng, mu)
                rows.append(f"{league},{day:%d/%m/%Y},15:00,{h},{a},{gh},{ga},X,{gh + 2},{ga + 2},2.1,3.3,3.6,1.9,1.95,"
                            "2.3,3.5,3.9,2.05,3.25,3.5")
                day += timedelta(days=1)
    return rows


def _poisson(rng: random.Random, lam: float) -> int:
    k, p, limit = 0, 1.0, math.exp(-lam)
    while True:
        p *= rng.random()
        if p <= limit:
            return k
        k += 1


@pytest.fixture()
def folder(tmp_path):
    for n, year in enumerate(range(2021, 2026)):
        code = f"{year % 100:02d}{(year + 1) % 100:02d}"
        (tmp_path / f"I1_{code}.csv").write_text("\n".join([HEADER, *_season("I1", date(year, 8, 20), n)]) + "\n")
    return tmp_path


def test_the_archive_reads_both_date_forms_and_skips_fixtures(tmp_path):
    (tmp_path / "I1_1819.csv").write_text(HEADER + "\nI1,18/08/18,15:00,Inter,Milan,2,1,H,5,3,2.1,3.3,3.6,1.9,1.95,"
                                          "2.3,3.5,3.9,2.05,3.25,3.5\nI1,25/08/2018,15:00,Roma,Lazio,,,,,,,,,,,,,,,,\n")
    found = read_season(tmp_path / "I1_1819.csv")
    assert len(found) == 1 and found[0].day == date(2018, 8, 18) and found[0].result == 0
    assert found[0].odds.home == 2.1 and found[0].books["best"]["1"] == 2.3 and found[0].books["bet365"]["2"] == 3.5
    with pytest.raises(FootballError):
        load(tmp_path / "empty")


def test_the_goal_model_recovers_the_strengths_it_was_drawn_from(folder):
    ratings = model.fit(load(folder), date(2026, 8, 1), decay=0.0005, ridge=0.5)
    order = sorted(TEAMS, key=lambda t: ratings.attack[t] + ratings.defence[t], reverse=True)
    assert order[:2] == ["Inter", "Milan"] and set(order[-2:]) == {"Empoli", "Lecce"}
    assert 0.1 < ratings.home["I1"] < 0.4
    lam, mu = ratings.expected_goals("Inter", "Lecce", "I1")
    assert lam > 2 * mu
    with pytest.raises(FootballError):
        model.fit(load(folder), date(2021, 8, 25))                # too few matches before that day


def test_every_market_comes_from_one_score_matrix():
    out = scores.markets(1.6, 1.1, -0.05)
    assert out["1"] + out["X"] + out["2"] == pytest.approx(1.0)
    assert out["over_2.5"] + out["under_2.5"] == pytest.approx(1.0)
    assert out["1X"] == pytest.approx(out["1"] + out["X"]) and out["goal"] + out["no_goal"] == pytest.approx(1.0)
    assert out["scores"][0][0] in ("1-1", "1-0") and out["1"] > out["2"]
    lam, mu = scores.goals_from_market(out["1"], out["2"], out["over_2.5"], -0.05)
    assert (lam, mu) == (pytest.approx(1.6, abs=0.01), pytest.approx(1.1, abs=0.01))


def test_the_margin_is_taken_out_of_the_prices():
    prices = [1.5, 4.2, 7.0]
    assert market.margin(prices) == pytest.approx(1 / 1.5 + 1 / 4.2 + 1 / 7.0 - 1)
    for method in market.METHODS:
        p = market.implied(prices, method)
        assert sum(p) == pytest.approx(1.0) and p[0] > p[1] > p[2]
    assert market.implied(prices, "shin")[2] < market.implied(prices, "proportional")[2]   # the longshot bias
    assert market.edge(0.5, 2.2) == pytest.approx(0.1) and market.fair_odds(0.25) == 4.0
    with pytest.raises(ValueError):
        market.implied([1.0, 3.0, 4.0])


def test_the_scores_of_a_forecast():
    assert metrics.rps([1.0, 0.0, 0.0], 0) == 0.0 and metrics.rps([0.0, 0.0, 1.0], 0) == 1.0
    assert metrics.rps([0.5, 0.3, 0.2], 1) < metrics.rps([0.5, 0.3, 0.2], 2)
    assert metrics.log_loss([0.5, 0.3, 0.2], 0) == pytest.approx(math.log(2))
    assert metrics.calibration([(0.81, True), (0.82, False)])[0][2] == 2


def test_the_news_factors_stay_within_their_caps():
    news = {"home": {"attack_missing": 1.0, "defence_missing": 1.0, "european_match_days_before": 3,
                     "coach_change": True}, "away": {"form": "great"}, "midweek": True, "news_after_prices": True}
    found = context.factors(news, market_base=True, home_advantage=0.2)
    assert found.home == pytest.approx(context.ATTACK_FLOOR * context.CONGESTION * math.exp(-0.1))
    assert found.away == pytest.approx(context.CONCEDE_CAP)
    assert any("coach" in n for n in found.ignored) and any("form" in n for n in found.ignored)
    older = context.factors({**news, "news_after_prices": False}, market_base=True, home_advantage=0.2)
    assert older.home == 1.0 and older.away == 1.0 and older.ignored         # already in the prices: shown, not applied
    assert context.factors(None, market_base=False, home_advantage=0.2).home == 1.0


def test_value_is_the_price_against_the_fair_probability():
    found = value.edges({"1": 0.5, "X": 0.3, "2": 0.2}, {"1": 2.2, "X": 3.0, "2": 4.0})
    by = {e["outcome"]: e for e in found}
    assert by["1"]["edge"] == pytest.approx(0.1) and by["X"]["edge"] == pytest.approx(-0.1)
    assert value.summary([value.Bet("1", 2.0, 0.1, True), value.Bet("2", 3.0, 0.1, False)])["roi"] == 0.0


def test_a_team_written_as_the_user_writes_it():
    known = ["Inter", "Juventus", "Milan", "Verona", "Virtus Entella"]
    assert slip.resolve("Juve", known) == "Juventus" and slip.resolve("l'Inter", known) == "Inter"
    assert slip.resolve("hellas", known) == "Verona" and slip.resolve("entella", known) == "Virtus Entella"
    with pytest.raises(FootballError):
        slip.resolve("Real Madrid", known)
    assert derby("Inter", "Milan") and not derby("Inter", "Juventus")


def test_the_slip_and_its_report(folder):
    found = load(folder)
    ratings, arch = model.fit(found, date(2026, 8, 1), ridge=0.5), Archive(found)
    books = {"average": {"1": 1.6, "X": 4.0, "2": 6.0, "over_2.5": 1.8, "under_2.5": 2.05},
             "bet365": {"1": 1.95, "X": 3.6, "2": 5.0}}
    one = slip.analyse(arch, ratings, learned.DEFAULT, "I1", date(2026, 8, 25), "Inter", "Lecce", books)
    two = slip.analyse(arch, ratings, learned.DEFAULT, "I1", date(2026, 8, 25), "Inter", "Milan",
                       news={"home": {"attack_missing": 0.4}})           # no prices: the goal model is the base
    assert one.base.startswith("prices") and two.base.startswith("goal model")
    assert any("derby" in x for x in two.pillars["psychological"])        # the measured derby variable
    assert set(one.pillars) == {"statistical", "physical", "psychological", "environmental", "tactical"}
    likely = slip.compose([one, two], "probability", 2)
    assert likely["slip_probability"] == pytest.approx(likely["picks"][0]["probability"] * likely["picks"][1]["probability"])
    worth = slip.compose([one, two], "value", min_edge=0.05)
    assert all(p["edge"] > 0.05 for p in worth["picks"]) and any(p["book"] == "bet365" for p in worth["picks"])
    text = slip.report([one, two], likely, learned.DEFAULT)
    assert "DISCLAIMER" in text and "800 558 822" in text and "Chance that the whole slip wins" in text
    with pytest.raises(FootballError):
        slip.analyse(arch, ratings, learned.DEFAULT, "E0", date(2026, 8, 25), "Inter", "Lecce")


def test_the_update_downloads_the_season_and_the_fixtures(tmp_path, monkeypatch):
    asked = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        if request.url.path.endswith("fixtures.csv"):
            return httpx.Response(200, text=HEADER.replace(",FTHG,FTAG,FTR,HST,AST", "") +
                                  "\nI1,30/11/2026,20:45,Inter,Milan,1.9,3.6,4.0,1.8,2.0,2.0,3.7,4.2,1.95,3.5,4.0\n")
        if "2627" in request.url.path:
            return httpx.Response(200, text=HEADER + "\n")
        return httpx.Response(404)

    monkeypatch.setattr(archive, "TRANSPORT", httpx.MockTransport(answer))
    result = asyncio.run(archive.update(tmp_path, date(2026, 11, 8), past=False))
    assert result["written"] == ["I1_2627.csv", "I2_2627.csv", "fixtures.csv"] and not result["failed"]
    upcoming = archive.fixtures(tmp_path, since=date(2026, 11, 8))
    assert [(f.home, f.away, f.books["average"]["1"]) for f in upcoming] == [("Inter", "Milan", 1.9)]
    assert archive.season_code(date(2027, 3, 1)) == "2627" and archive.season_code(date(2026, 7, 1)) == "2627"


def test_learned_falls_back_to_what_was_measured(tmp_path):
    assert learned.load(tmp_path) is learned.DEFAULT
    learned.save(tmp_path, {"coefficients": {"derby_goals": -0.2}})
    assert learned.load(tmp_path)["coefficients"] == {"derby_goals": -0.2}
    (tmp_path / learned.FILE_NAME).write_text("{broken")
    assert learned.load(tmp_path) is learned.DEFAULT


def test_the_totocalcio_system_is_the_best_one_within_the_budget():
    import itertools

    from engine.domains.everyday.football import pools

    rng = random.Random(3)
    probabilities = []
    for _ in range(8):
        h, d = rng.uniform(0.2, 0.7), rng.uniform(0.2, 0.32)
        a = max(0.05, 1 - h - d)
        probabilities.append([h / (h + d + a), d / (h + d + a), a / (h + d + a)])
    single = pools.optimise(probabilities, 1)
    assert single.columns == 1 and all(len(s) == 1 for s in single.signs)
    assert single.covered == [max(p) for p in probabilities]                  # the secca: the likeliest sign of each
    for budget in (12, 36):
        best = max((w for w in itertools.product((1, 2, 3), repeat=8) if math.prod(w) <= budget),
                   key=lambda w: pools.score(pools.build(probabilities, list(w)), "top_or_one"))
        found = pools.optimise(probabilities, budget)
        assert found.columns <= budget
        assert pools.score(found, "top_or_one") == pytest.approx(pools.score(pools.build(probabilities, list(best)), "top_or_one"))
    d = pools.distribution([0.5, 0.5])
    assert d == pytest.approx([0.25, 0.5, 0.25])


def test_the_totocalcio_play_chooses_the_most_predictable_optional_events():
    from engine.domains.everyday.football import pools

    fixed = [[0.5, 0.3, 0.2]] * 8
    optional = [[0.4, 0.3, 0.3], [0.8, 0.1, 0.1], [0.34, 0.33, 0.33], [0.7, 0.2, 0.1], [0.6, 0.2, 0.2],
                [0.2, 0.3, 0.5], [0.9, 0.05, 0.05], [0.35, 0.3, 0.35]]
    play = pools.choose(fixed, optional, "13", 1)
    assert sorted(play.optional) == [1, 3, 4, 5, 6] and play.system.probability_all == pytest.approx(
        0.5 ** 8 * 0.8 * 0.7 * 0.6 * 0.5 * 0.9)
    assert pools.choose(fixed, optional, "F3", 1).optional == [6]
    with pytest.raises(ValueError):
        pools.choose(fixed, optional, "F7", 12)                       # systems only for F11 and Il 13
    assert pools.choose(fixed, optional, "13", 12).system.columns <= 12


def test_the_coupon_page_and_a_result_page_are_read():
    from engine.domains.everyday.football import totocalcio

    rows = "".join(f"<td>{n}</td><td>Casa{n}</td><td>Fuori{n}</td><td>50</td><td>30</td><td>20</td>" for n in range(1, 9))
    rows += "<p>Eventi Opzionali</p>" + "".join(f"<td>{n}</td><td>Casa{n}</td><td>Fuori{n}</td><td>40</td><td>30</td>"
                                                 f"<td>30</td>" for n in range(9, 21))
    page = ("<h2>Prossima schedina</h2><p>Concorso Totocalcio n. 37 del 07/11/2026 - 08/11/2026 (Stato:</p><b>APERTO"
            "</b><p>Data di chiusura:</p><p>07/11/2026 alle 17:45</p><p>Eventi obbligatori</p>" + rows +
            "<p>Scegli la formula</p>")
    contest = totocalcio.parse_next(page)
    assert contest.number == 37 and contest.state == "APERTO" and len(contest.compulsory) == 8
    assert len(contest.optional) == 12 and contest.optional[0].site_percent == [40.0, 30.0, 30.0]
    result = ("<p>Concorso Totocalcio n. 36 del 31/10/2026 - 02/11/2026</p><p>Eventi obbligatori</p>"
              + "".join(f"<td>{n}</td><td>A{n}</td><td>B{n}</td><td>2 - 1</td><td>1</td>" for n in range(1, 21))
              + "<p>Formula</p><p>IL TREDICI (IL 13)</p><p>Stato:</p><p>Attiva</p><p>Colonne valide:</p><p>126.144</p>"
              "<p>Montepremi:</p><p>€ 216.954,75</p><p>Unità vincenti (con 13 punti):</p><p>0</p>")
    past = totocalcio.parse_result(result)
    assert past.number == 36 and [e.sign for e in past.events] == ["1"] * 20
    assert past.formulas["13"]["columns"] == 126144 and past.formulas["13"]["pool"] == 216954.75
    assert totocalcio.archive_name("Barcellona", ["Barcelona", "Inter"]) == "Barcelona"
    assert totocalcio.archive_name("Colonia", ["FC Koln"]) == "FC Koln"
    assert totocalcio.archive_name("Pro Vercelli", ["Inter"]) is None
    with pytest.raises(FootballError):
        totocalcio.parse_next("<p>nothing here</p>")


def test_the_totocalcio_report(folder):
    from engine.domains.everyday.football import pools, pools_report

    fixed = [pools_report.CouponMatch(f"H{i}", f"A{i}", "I1", [0.5, 0.3, 0.2], "prices", i + 1) for i in range(8)]
    optional = [pools_report.CouponMatch(f"O{i}", f"P{i}", "E0", [0.6, 0.2, 0.2], "prices", i + 9) for i in range(7)]
    play = pools.choose([m.probabilities for m in fixed], [m.probabilities for m in optional], "13", 1)
    text = pools_report.report(fixed, optional, play)
    assert "13 of 13 right" in text and "Formula Tre" in text and "DISCLAIMER" in text and "Left out" in text
    assert pools_report.from_prices({"1": 2.0, "X": 3.4, "2": 4.0})[0] > 0.45


def test_the_report_must_carry_the_whole_computed_play():
    from engine.domains.everyday.football import pools, pools_report
    from engine.domains.everyday.football.report_check import problems

    fixed = [pools_report.CouponMatch(f"Casa{i}", f"Fuori{i}", "I1", [0.5, 0.3, 0.2], "prices", i + 1) for i in range(8)]
    optional = [pools_report.CouponMatch(f"Ospite{i}", f"Altra{i}", "E0", [0.6, 0.2, 0.2], "prices", i + 9)
                for i in range(7)]
    play = pools.choose([m.probabilities for m in fixed], [m.probabilities for m in optional], "13", 1)
    output = "Present THIS play as it is.\n\n" + pools_report.report(fixed, optional, play)
    chance = f"{100 * play.system.probability_all:.3f}%"
    whole = " ".join(f"{m.home} - {m.away}: 1" for m in fixed + optional[:5]) + f" chance {chance} - 800 558 822"
    assert problems(whole, [output]) == []
    half = " ".join(f"{m.home} - {m.away}" for m in fixed) + f" {chance}"
    found = problems(half, [output])
    assert "leaves out 5 played event(s)" in found[0] and any("800 558 822" in p for p in found)
    assert problems("anything", ["another tool's output"]) == []
    italian = " ".join(f"{m.home} vs {m.away}" for m in fixed + optional[:5]) + " 800 558 822 probabilità "
    assert problems(italian + chance.replace(".", ","), [output]) == []                   # "0,018%"
    one_in = f"1 su {round(1 / play.system.probability_all):,}".replace(",", ".")
    assert problems(italian + one_in, [output]) == []                                       # "1 su 5.415"


def test_a_coupon_team_may_be_named_as_in_the_archive():
    from engine.domains.everyday.football.report_check import _named, _plain

    assert _named("Barcellona", _plain("Atletico Madrid - Barcelona: 2"))
    assert _named("Atletico Madrid", _plain("Atlético Madrid - Barcellona"))
    assert not _named("Roma", _plain("Romagna"))


def test_the_weather_of_a_match_day_is_read_from_the_saved_record(tmp_path):
    import json as json_module

    from engine.domains.everyday.football import venues

    assert set(venues.CITY.values()) <= set(venues.COORDINATES)          # every city has fixed coordinates
    (tmp_path / "weather").mkdir()
    (tmp_path / "weather" / "Milano.json").write_text(json_module.dumps({"daily": {
        "time": ["2025-11-09"], "temperature_2m_max": [12.5], "temperature_2m_min": [4.0],
        "precipitation_sum": [3.2], "wind_speed_10m_max": [18.0]}}))
    venues._LOADED.clear()
    assert venues.weather(tmp_path, "Milano", date(2025, 11, 9)) == {"temp_max": 12.5, "temp_min": 4.0,
                                                                      "rain_mm": 3.2, "wind_max_kmh": 18.0}
    assert venues.weather(tmp_path, "Roma", date(2025, 11, 9)) is None


def test_the_network_starts_as_the_market_and_is_used_only_when_switched_on(folder):
    import numpy as np

    from engine.domains.everyday.football import beyond_market, neural

    row = beyond_market.Row(Match("I1", "2526", date(2026, 1, 1), "Inter", "Lecce", 2, 0), 1.8, 0.9, -0.05,
                            {k: 0.0 for k in beyond_market.NAMES}, {k: 0.0 for k in beyond_market.NAMES})
    n_in = len(neural.features(row, 0))
    flat = neural.Network(np.zeros(n_in), np.ones(n_in), np.zeros((n_in, 4)), np.zeros(4), np.zeros(4), 0.0)
    assert neural.correction(flat, row) == (1.0, 1.0)                     # untrained: exactly the market
    again = neural.Network.from_dict(flat.to_dict())
    assert again is not None and neural.correction(again, row) == (1.0, 1.0)
    assert neural.Network.from_dict({**flat.to_dict(), "inputs": ["other"]}) is None
    boosted = neural.Network(np.zeros(n_in), np.ones(n_in), np.zeros((n_in, 4)), np.zeros(4), np.zeros(4), 0.2)
    found = load(folder)
    ratings, arch = model.fit(found, date(2026, 8, 1), ridge=0.5), Archive(found)
    books = {"average": {"1": 1.6, "X": 4.0, "2": 6.0}}
    off = slip.analyse(arch, ratings, learned.DEFAULT, "I1", date(2026, 8, 25), "Inter", "Lecce", books)
    on_state = {**learned.DEFAULT, "neural": {"enabled": True, "network": boosted.to_dict()}}
    on = slip.analyse(arch, ratings, on_state, "I1", date(2026, 8, 25), "Inter", "Lecce", books)
    assert on.lam == pytest.approx(off.market_goals[0] * math.exp(0.2))   # ON: the network's correction
    assert "Residual neural network: OFF" in slip.report([off], slip.compose([off]), learned.DEFAULT)
