from relnotes import changelog, tags


def test_latest_simple():
    assert tags.latest(["v1.0.0", "v1.2.0", "nightly", "v1.1.0"]) == "v1.2.0"
    assert tags.latest(["nightly"]) is None


def test_render(tmp_path):
    (tmp_path / "v1.1.0.md").write_text("- faster import\n")
    text = changelog.render(["v1.0.0", "v1.1.0"], tmp_path)
    assert text == "# Changelog\n\n## 1.1.0\n- faster import\n\n## 1.0.0\nNo notes.\n"
