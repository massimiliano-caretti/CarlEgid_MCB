def slugify(title: str) -> str:
    return "-".join(title.lower().split())


def truncate_slug(slug: str, limit: int) -> str:
    if len(slug) <= limit:
        return slug
    cut = slug[:limit + 1].rsplit("-", 1)[0]
    return cut if len(cut) <= limit else ""
