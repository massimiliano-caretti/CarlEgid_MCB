"""Response contract of each user's look of the interface (engine/api/routes/system/appearance.py, UNS-20)."""

from __future__ import annotations

from engine.api.contracts import Contract


class AppearanceView(Contract):
    """The user's saved choices (engine/storage/user_appearance.py) and their own wallpaper."""

    appearance: dict[str, str] | None  # None: nothing saved yet (the browser's own choices apply and are sent)
    updated_at: str | None
    welcomed: bool                     # the short appearance step of the first start was seen (or skipped)
    picture: str | None                # the version of the user's own wallpaper (None: no picture)
    can_save: bool                     # false: a guest from the network (nothing is kept for them)
