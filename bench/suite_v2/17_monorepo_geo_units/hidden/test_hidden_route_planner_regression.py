from route_planner.route import Stop, eta_minutes, leg_lengths_m
from route_planner.summary import summary

STOPS = [Stop("depot", (45.0703, 7.6869)), Stop("a", (45.0800, 7.7000)), Stop("b", (45.1000, 7.7200))]
LONG = [Stop("to", (45.0703, 7.6869)), Stop("mi", (45.4642, 9.19)), Stop("bo", (44.4949, 11.3426)),
        Stop("fi", (43.7696, 11.2558))]


def test_eta_unchanged():
    assert eta_minutes(STOPS) == 10
    assert eta_minutes(STOPS, "bike") == 21
    assert eta_minutes(LONG) == 619
    assert eta_minutes(STOPS[:1]) == 0


def test_summary_unchanged():
    assert summary(STOPS, "bike") == "3 stops, 4.2 km, longest leg 2722 m, ETA 21 min by bike"
    assert summary(LONG) == "4 stops, 407.2 km, longest leg 200696 m, ETA 619 min by van"


def test_leg_lengths_still_metres():
    assert round(leg_lengths_m(STOPS)[0]) == 1490
