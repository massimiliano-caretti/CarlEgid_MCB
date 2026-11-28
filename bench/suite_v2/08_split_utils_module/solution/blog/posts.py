from __future__ import annotations

from dataclasses import dataclass

from textkit import parse_bool, slugify, truncate


@dataclass
class Post:
    title: str
    body: str
    published: bool = True

    @property
    def slug(self) -> str:
        return slugify(self.title)

    def excerpt(self, length: int = 40) -> str:
        return truncate(self.body, length)


def post_from_front_matter(meta: dict[str, str], body: str) -> Post:
    return Post(meta["title"], body, parse_bool(meta.get("published", "yes")))
