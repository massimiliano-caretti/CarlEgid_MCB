from worklog.cli import main


def test_add_then_report(tmp_path, capsys):
    log = tmp_path / "log.txt"
    assert main(["add", str(log), "2026-03-02", "website", "90", "home page"]) == 0
    assert main(["add", str(log), "2026-03-03", "api", "45"]) == 0
    assert main(["report", str(log)]) == 0
    assert capsys.readouterr().out == (
        "project    hours  entries\n"
        "website     1.50        1\n"
        "api         0.75        1\n"
        "total       2.25\n")
