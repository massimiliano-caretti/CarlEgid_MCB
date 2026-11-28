from config_loader import load_config


def test_default_timeout(tmp_path):
    ini = tmp_path / "a.ini"
    ini.write_text("[server]\nhost = x\n")
    assert load_config(ini).timeout == 30
    assert load_config(ini).host == "x"


def test_explicit_timeout(tmp_path):
    ini = tmp_path / "b.ini"
    ini.write_text("[server]\nhost = y\ntimeout = 5\n")
    assert load_config(ini).timeout == 5
