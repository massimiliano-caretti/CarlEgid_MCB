from __future__ import annotations

from typing import Iterable

import utils
from blog.posts import Post


def pages(posts: Iterable[Post], per_page: int = 2) -> list[list[str]]:
    visible = [p for p in posts if p.published]
    return [[p.slug for p in chunk] for chunk in utils.chunked(visible, per_page)]
