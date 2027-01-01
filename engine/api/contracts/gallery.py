"""Answer of the Gallery's route (engine/api/routes/files/gallery.py, UNS-12): the fields the page reads."""

from __future__ import annotations

from engine.api.contracts import Contract


class GalleryItem(Contract):
    """A chat, a file of a chat (image, video, audio, file), an artifact or an indexed document."""

    kind: str
    id: str
    name: str
    at: str                            # the date it is sorted by (a chat's last activity, a file's creation...)
    url: str                           # the file's address ("" for a chat or an artifact: the page opens those)
    thumb: str                         # a lazy image preview ("" = the kind's icon)


class GalleryPage(Contract):
    """One page, newest first; next = the cursor of the following page (None at the end); counts per kind on the
    first page only (None after)."""

    items: list[GalleryItem]
    next: str | None
    counts: dict[str, int] | None
