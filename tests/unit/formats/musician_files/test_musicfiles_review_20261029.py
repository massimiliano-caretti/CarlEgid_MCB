"""Regression tests of the musician-file defects found by the review of 2026-10-29."""

from __future__ import annotations

import sqlite3

import pytest

from engine.formats.musician_files.daw import DawError, read_project


@pytest.mark.parametrize("label, doc", [("int", 300_000_000), ("text", "abc")])
def test_audacity_document_that_is_not_binary_is_refused(tmp_path, label, doc):
    path = tmp_path / f"evil_{label}.aup3"
    connection = sqlite3.connect(path)
    connection.execute("create table project(id integer, dict blob, doc blob)")
    connection.execute("insert into project values(1, ?, ?)", (b"", doc))
    connection.commit()
    connection.close()
    with pytest.raises(DawError, match="binary"):
        read_project(path)
