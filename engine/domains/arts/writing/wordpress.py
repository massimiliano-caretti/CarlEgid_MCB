"""
Publishing a post to the user's own WordPress site through its REST API (POST <site>/wp-json/wp/v2/posts).

Only on the user's explicit confirmation (the tool asks every time) and after the online consent of the "wordpress"
service (engine/domains/framework/online.py). Authentication: a WordPress APPLICATION PASSWORD (Users > Profile >
Application Passwords; never the account password), kept in data/secrets/wordpress_app_password or the environment
variable CARLEGID_WORDPRESS_APP_PASSWORD, never in settings.yaml, a prompt or a log; the user name and the site URL
are settings (writing.wordpress_url / writing.wordpress_user). The post is created as a DRAFT unless the user asks
for "publish" (or "future" with a date): a draft can be checked on the site before anyone sees it.
The site must be https (plain http only for a site on this computer: localhost / 127.0.0.1).
"""

from __future__ import annotations

import base64
from dataclasses import dataclass
from urllib.parse import urlparse

SECRET_FILE = "wordpress_app_password"
SECRET_ENV = "CARLEGID_WORDPRESS_APP_PASSWORD"
STATUSES = ("draft", "publish", "future", "pending", "private")
TIMEOUT_S = 30.0


class WordPressError(ValueError):
    pass


@dataclass
class Post:
    title: str
    content_html: str
    status: str = "draft"
    date: str = ""                     # ISO local date-time, for "future"
    excerpt: str = ""


def endpoint(site: str) -> str:
    parsed = urlparse((site or "").strip())
    if parsed.scheme not in ("https", "http") or not parsed.hostname:
        raise WordPressError("writing.wordpress_url must be the site address, e.g. https://example.org")
    if parsed.scheme == "http" and parsed.hostname not in ("localhost", "127.0.0.1", "::1"):
        raise WordPressError("the WordPress site must use https (the application password would travel in clear)")
    return parsed._replace(path=parsed.path.rstrip("/") + "/wp-json/wp/v2/posts", query="", fragment="").geturl()


def payload(post: Post) -> dict:
    if post.status not in STATUSES:
        raise WordPressError(f"status must be one of {', '.join(STATUSES)}")
    if post.status == "future" and not post.date:
        raise WordPressError("a scheduled post (status future) needs a date")
    data = {"title": post.title, "content": post.content_html, "status": post.status}
    if post.date:
        data["date"] = post.date
    if post.excerpt:
        data["excerpt"] = post.excerpt
    return data


def auth_header(user: str, password: str) -> str:
    token = base64.b64encode(f"{user}:{password}".encode("utf-8")).decode("ascii")
    return f"Basic {token}"


async def create_post(site: str, user: str, password: str, post: Post, client=None) -> dict:
    """The created post's id, status and link (WordPressError with the site's message when refused)."""
    import httpx

    url = endpoint(site)
    headers = {"Authorization": auth_header(user, password), "Accept": "application/json"}
    owned = client is None
    client = client or httpx.AsyncClient(timeout=TIMEOUT_S, follow_redirects=False)
    try:
        response = await client.post(url, json=payload(post), headers=headers)
    except httpx.HTTPError as exc:
        raise WordPressError(f"the site could not be reached: {exc}") from exc
    finally:
        if owned:
            await client.aclose()
    try:
        data = response.json()
    except ValueError:
        data = {}
    if response.status_code not in (200, 201):
        message = data.get("message") if isinstance(data, dict) else ""
        raise WordPressError(f"WordPress refused the post (HTTP {response.status_code}): {message or 'no details'}")
    return {"id": data.get("id"), "status": data.get("status"), "link": data.get("link")}
