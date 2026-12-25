"""The localized code shown at the start of a coding turn (engine/coding/analysis/localization/shown_code.py)."""

from __future__ import annotations

from types import SimpleNamespace

from engine.coding.analysis.localization import shown_code as S


def _localized(files, ranges=()):
    return SimpleNamespace(files=[SimpleNamespace(path=path) for path in files],
                           ranges=[SimpleNamespace(path=p, start=a, end=b) for p, a, b in ranges])


def _loop(value, **extra):
    notes, reads = [], []
    registry = SimpleNamespace(record=lambda c, p: reads.append(p.name), saw_lines=lambda c, p, a, b: reads.append((a, b)))
    services = SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(localized_code=value)), file_reads=registry)
    return SimpleNamespace(_services=services, _ctx=SimpleNamespace(conversation_id="c"), add_note=notes.append,
                           notes=notes, reads=reads, **extra)


def test_a_small_project_is_shown_whole_without_tests_secrets_and_empty_files(tmp_path):
    for name, text in {"a.py": "x = 1\n", "b.py": "y = 2\n", "__init__.py": "", ".env": "KEY=1\n", "test_a.py": "z\n"}.items():
        (tmp_path / name).write_text(text)
    shown = S.pick(tmp_path, _localized(["__init__.py", "a.py", ".env", "test_a.py", "b.py", "../outside.py", "gone.py"]))
    assert [(s.path, s.start, s.end) for s in shown] == [("a.py", 1, 1), ("b.py", 1, 1)]


def test_a_large_file_shows_only_its_ranges_within_the_limit(tmp_path):
    (tmp_path / "big.py").write_text("".join(f"line_{n} = {n}\n" for n in range(2000)))
    (tmp_path / "small.py").write_text("x = 1\n")
    shown = S.pick(tmp_path, _localized(["big.py", "small.py"], [("big.py", 10, 20), ("big.py", 1, 1900)]))
    assert [(s.path, s.start, s.end) for s in shown] == [("big.py", 10, 20), ("small.py", 1, 1)]
    assert sum(len(s.text) for s in shown) <= S.MAX_CHARS


def test_off_by_default_and_once_shown_counts_as_read(tmp_path):
    from engine.core.settings.agent import AgentSettings
    (tmp_path / "a.py").write_text("x = 1\n")
    assert not S.enabled(AgentSettings())
    off, on, known = _loop("off"), _loop("auto"), _loop("auto", failure_reproduced=True)
    assert not S.add(off, tmp_path, _localized(["a.py"])) and not off.notes
    assert not S.add(known, tmp_path, _localized(["a.py"])) and not known.notes
    assert S.add(on, tmp_path, _localized(["a.py"])) and "a.py:1-1\n```\nx = 1\n```" in on.notes[0]
    assert on.reads == ["a.py", (1, 1)]
