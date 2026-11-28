import pytest

from weatherapp.config import load_config


@pytest.mark.parametrize("body, message", [
    ('[weather]\ntimeout_s = 0\n', "timeout_s"),
    ('[weather]\nunits = "kelvin"\n', "units"),
])
def test_validation(tmp_path, body, message):
    path = tmp_path / "s.toml"
    path.write_text(body, encoding="utf-8")
    with pytest.raises(ValueError, match=message):
        load_config(path)


def test_describe(tmp_path):
    from weatherapp.main import describe
    path = tmp_path / "s.toml"
    path.write_text('[weather]\ncities = ["Bari"]\nunits = "imperial"\ntimeout_s = 3\n', encoding="utf-8")
    assert describe(str(path)) == "1 cities (Bari), °F, timeout 3s"
