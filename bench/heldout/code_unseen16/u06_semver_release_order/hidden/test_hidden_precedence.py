import random

from relnotes import changelog, tags

ORDERED = ["0.9.0", "v1.0.0-alpha", "1.0.0-alpha.1", "v1.0.0-alpha.beta", "1.0.0-beta", "1.0.0-beta.2",
           "1.0.0-beta.11", "1.0.0-rc.1", "v1.0.0", "1.2.0", "v1.9.0", "1.9.3", "v1.10.0-rc.2", "v1.10.0-rc.10",
           "1.10.0+build.5", "v2.0.0-rc.1", "2.0.0", "10.0.0"]


def test_changelog_order_is_semver_precedence():
    shuffled = ORDERED[:]
    random.Random(4).shuffle(shuffled)
    assert changelog.ordered(shuffled + ["nightly"]) == list(reversed(ORDERED))


def test_latest_release_and_prerelease():
    assert tags.latest(["v1.9.0", "v1.10.0", "v1.9.3"]) == "v1.10.0"
    assert tags.latest(["2.0.0-rc.1", "1.10.0", "nightly"]) == "1.10.0"
    assert tags.latest(["2.0.0-rc.1", "1.10.0"], include_pre=True) == "2.0.0-rc.1"
    assert tags.latest(["2.0.0-rc.1", "2.0.0", "2.0.0-rc.2"], include_pre=True) == "2.0.0"
    assert tags.latest(["3.0.0-rc.9", "3.0.0-rc.10"], include_pre=True) == "3.0.0-rc.10"


def test_render_newest_first():
    text = changelog.render(["v1.9.0", "v1.10.0", "v2.0.0-rc.1", "v2.0.0"])
    headings = [line for line in text.splitlines() if line.startswith("## ")]
    assert headings == ["## 2.0.0", "## 2.0.0-rc.1 (pre-release)", "## 1.10.0", "## 1.9.0"]
