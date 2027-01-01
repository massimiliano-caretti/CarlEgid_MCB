"""Answers of the Media studio's routes (engine/api/routes/files/media_studio.py, UNS-11): the fields the page reads."""

from __future__ import annotations

from engine.api.contracts import Contract


class MediaStudioCatalog(Contract):
    """The page's chat, what each action needs and whether it is here, the voices, the chat's files, the jobs."""

    chat: dict
    owner: bool
    operations: list[dict]
    voices: dict
    files: list[dict]
    jobs: list[dict]
    limits: dict


class MediaStudioJob(Contract):
    """An action started: its job (state waiting or running)."""

    job: dict


class MediaStudioJobs(Contract):
    """The account's actions in progress and just finished, newest first."""

    jobs: list[dict]


class MediaStudioDone(Contract):
    """A stop or the end of the temporary studio chat."""

    ok: bool
