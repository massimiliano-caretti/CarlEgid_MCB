"""The engine probe of the temporary-chat cleanup (engine/maintenance/temporary_cleanup.py): HTTPS is asked first."""

from __future__ import annotations

from engine.maintenance import temporary_cleanup


def test_engine_answers_sees_an_engine_on_https_too(monkeypatch):
    import urllib.request

    seen = []

    class Answer:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def urlopen(url, timeout=0, context=None):
        seen.append(url)
        if url.startswith("http://"):
            raise OSError("connection reset: an HTTPS port")
        return Answer()

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    assert temporary_cleanup.engine_answers(8780) and seen[0].startswith("https://")


def test_engine_answers_is_false_when_nothing_listens(monkeypatch):
    import urllib.request

    def urlopen(url, timeout=0, context=None):
        raise OSError("connection refused")

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    assert not temporary_cleanup.engine_answers(8780)
