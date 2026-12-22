from digest.gateway import Gateway
from digest.send import send_digests
from digest.templates import Renderer


def test_the_list_is_not_changed():
    people = [{"email": "a@x.it", "language": "it"}, {"email": "b@x.it", "language": "it"}]
    kept = [dict(p) for p in people]
    assert send_digests(Gateway(), Renderer(), people) == 2
    assert people == kept
