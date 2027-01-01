"""Channel limits that follow the vendors' current documentation (CN-8 review, 2026-10-29).

Discord raised the default upload limit of bots from 10 to 20 MiB on 2026-09-03
(https://docs.discord.com/developers/change-log, "Default file upload limit increased"): a 15 MiB answer file is
now sent as a file, not replaced by "open CarlEgid to see it".
"""

from __future__ import annotations

import os

from engine.integrations.channels.cards import render_cards
from engine.integrations.channels.discord import MAX_FILE_BYTES, DiscordChannel

MIB = 1024 * 1024


def test_discord_sends_files_up_to_twenty_mebibytes(tmp_path):
    assert MAX_FILE_BYTES == 20 * MIB and DiscordChannel.max_file_bytes == MAX_FILE_BYTES
    report = tmp_path / "report.pdf"
    with report.open("wb") as handle:                       # a sparse 15 MiB file: nothing written to disk
        handle.truncate(15 * MIB)
    assert os.path.getsize(report) == 15 * MIB
    attachment = {"kind": "file", "name": "report.pdf", "path": str(report), "mime": "application/pdf"}
    texts, files = render_cards([attachment], files=True, max_file_bytes=DiscordChannel.max_file_bytes)
    assert texts == [] and [f.name for f in files] == ["report.pdf"]
    with report.open("r+b") as handle:
        handle.truncate(21 * MIB)                            # over the limit: still the text line
    texts, files = render_cards([attachment], files=True, max_file_bytes=DiscordChannel.max_file_bytes)
    assert files == [] and "open CarlEgid" in texts[0]


def test_signal_setup_names_the_java_signal_cli_needs_today():
    from engine.integrations.channels import signal

    assert "Java 25+" in signal.__doc__ and "Java 21" not in signal.__doc__   # signal-cli README: JRE 25
