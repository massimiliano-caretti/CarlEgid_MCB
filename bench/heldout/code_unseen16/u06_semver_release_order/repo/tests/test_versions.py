import pytest

from relnotes.versions import is_version, parse_version


def test_parse():
    version = parse_version("v1.4.2-rc.1+build.9")
    assert str(version) == "1.4.2-rc.1+build.9" and version.is_prerelease
    assert not parse_version("1.4.2").is_prerelease


def test_not_a_version():
    assert not is_version("nightly")
    with pytest.raises(ValueError):
        parse_version("release-7")
