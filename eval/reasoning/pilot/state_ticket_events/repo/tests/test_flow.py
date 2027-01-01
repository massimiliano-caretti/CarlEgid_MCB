from tickets.flow import events_to


def test_a_path_exists():
    events = events_to("new", "closed")
    assert events is not None


def test_same_state():
    assert events_to("resolved", "resolved") == []
