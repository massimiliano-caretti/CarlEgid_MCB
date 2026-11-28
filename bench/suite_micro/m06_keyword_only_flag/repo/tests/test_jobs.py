from notify.jobs import alarm, remind


def test_jobs():
    assert remind("ann", "milk") == "ann: remember milk"
    assert alarm("bob", "fire") == "!bob: ALARM fire"
