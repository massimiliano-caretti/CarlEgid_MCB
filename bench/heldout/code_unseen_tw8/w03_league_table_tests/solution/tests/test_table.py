import pytest

from league import MalformedResult, parse_result, standings


def by_team(lines):
    return {row.team: row for row in standings(lines)}


def test_parse_result():
    assert parse_result("ROV 3-1 FAL") == ("ROV", 3, 1, "FAL")
    assert parse_result("  rov 0-2 fal ") == ("ROV", 0, 2, "FAL")
    assert parse_result("ROV w/o FAL") == ("ROV", 3, 0, "FAL")
    for bad in ("ROV 3:1 FAL", "ROV 3-1", "R 1-0 FAL", "ROV -1-0 FAL", "ROV 1-1 rov"):
        with pytest.raises(MalformedResult):
            parse_result(bad)


def test_points_and_counts():
    rows = by_team(["ROV 2-1 FAL", "FAL 1-1 GRA", "GRA 0-3 ROV"])
    rov, fal, gra = rows["ROV"], rows["FAL"], rows["GRA"]
    assert (rov.played, rov.won, rov.drawn, rov.lost, rov.points) == (2, 2, 0, 0, 6)
    assert (fal.played, fal.won, fal.drawn, fal.lost, fal.points) == (2, 0, 1, 1, 1)
    assert (gra.goals_for, gra.goals_against, gra.goal_difference, gra.points) == (1, 4, -3, 1)


def test_forfeit_counts_as_three_nil():
    rows = by_team(["ROV w/o FAL"])
    assert (rows["ROV"].goals_for, rows["FAL"].goals_against, rows["FAL"].lost) == (3, 3, 1)


def test_comments_and_blank_lines_are_skipped():
    assert [row.team for row in standings(["# matchday 1", "", "ROV 1-0 FAL"])] == ["ROV", "FAL"]


def test_tie_breakers():
    # goal difference: ROV +2, FAL +1, both 3 points
    assert [r.team for r in standings(["ROV 2-0 GRA", "FAL 1-0 HAR"])][:2] == ["ROV", "FAL"]
    # goal difference equal (+1): more goals scored first
    assert [r.team for r in standings(["FAL 1-0 GRA", "ROV 3-2 HAR"])][:2] == ["ROV", "FAL"]
    # all equal: by team code
    assert [r.team for r in standings(["ROV 1-1 FAL"])] == ["FAL", "ROV"]
    # same points, fewer goals but a better difference wins (FAL +1 with 1 goal, ROV 0 with 5)
    assert [r.team for r in standings(["FAL 1-0 GRA", "ROV 5-4 HAR", "HAR 1-0 ROV"])][0] == "FAL"


def test_form_is_the_last_five_results():
    lines = ["ROV 1-0 FAL", "ROV 0-1 FAL", "ROV 1-1 FAL", "ROV 2-0 FAL", "ROV 2-0 FAL", "ROV 0-3 FAL"]
    rows = by_team(lines)
    assert rows["ROV"].form == "LDWWL"
    assert rows["FAL"].form == "WDLLW"
