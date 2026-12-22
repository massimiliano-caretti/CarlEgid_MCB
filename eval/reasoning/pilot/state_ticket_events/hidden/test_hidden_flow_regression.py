from tickets.flow import events_to


def test_unreachable_is_none_and_same_state_is_empty():
    assert events_to("new", "nowhere") is None
    assert events_to("closed", "closed") == []
