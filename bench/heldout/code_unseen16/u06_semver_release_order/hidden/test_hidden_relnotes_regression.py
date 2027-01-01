import pytest

from relnotes import changelog, tags
from relnotes.versions import parse_version


def test_parse_and_str():
    assert str(parse_version("V3.0.1+sha.abc")) == "3.0.1+sha.abc"
    with pytest.raises(ValueError):
        parse_version("v1.2")


def test_release_tags_filter():
    found = tags.release_tags(["v1.0.0", "v1.1.0-rc.1", "nightly", "latest"])
    assert found == ["v1.0.0"]
    assert tags.release_tags(["v1.1.0-rc.1", "x"], include_pre=True) == ["v1.1.0-rc.1"]
    assert tags.latest([]) is None


def test_render_notes(tmp_path):
    (tmp_path / "v0.2.0.md").write_text("first notes\n")
    assert changelog.render(["v0.1.0", "v0.2.0"], tmp_path) == (
        "# Changelog\n\n## 0.2.0\nfirst notes\n\n## 0.1.0\nNo notes.\n")
    assert changelog.render([]) == "# Changelog\n"
