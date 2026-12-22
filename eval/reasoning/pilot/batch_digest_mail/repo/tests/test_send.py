from digest.gateway import Gateway
from digest.send import send_digests
from digest.templates import Renderer


def test_everyone_gets_the_digest_in_their_language():
    gateway, renderer = Gateway(), Renderer()
    people = [{"email": "a@x.it", "language": "it"}, {"email": "b@x.com", "language": "en"}]
    assert send_digests(gateway, renderer, people) == 2
    assert sorted(gateway.outbox) == [("a@x.it", "[weekly/it] This week's news"),
                                      ("b@x.com", "[weekly/en] This week's news")]
