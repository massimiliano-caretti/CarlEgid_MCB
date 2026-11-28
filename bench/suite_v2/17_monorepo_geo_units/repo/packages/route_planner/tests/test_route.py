from route_planner.route import Stop, eta_minutes
from route_planner.summary import summary

STOPS = [Stop("depot", (45.0703, 7.6869)), Stop("a", (45.0800, 7.7000)), Stop("b", (45.1000, 7.7200))]


def test_eta():
    assert eta_minutes(STOPS) == 10


def test_summary():
    assert summary(STOPS, "bike") == "3 stops, 4.2 km, longest leg 2722 m, ETA 21 min by bike"
