"""The WritingWordPressTool tool."""

from __future__ import annotations


from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.domains.arts.writing import tool_schemas as schemas
from engine.domains.framework.domain_tool import DomainTool

from engine.domains.arts.writing.tools.common import _agent, writing_settings
from engine.core.service_views import SettingsView


class WritingWordPressTool(DomainTool):
    name = "writing_wordpress"
    group = "web"
    outward = True
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False)
    description = schemas.WORDPRESS_DESCRIPTION
    input_schema = schemas.WORDPRESS

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return True                                             # publishing online: always the user's explicit OK

    def remote_destination(self, arguments: dict, context: ToolContext) -> str:
        return writing_settings(context).wordpress_url or "WordPress"

    def permission_summary(self, arguments: dict) -> str:
        return (f"WordPress post ({arguments.get('status') or 'draft'}): {arguments.get('title', '')}")

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.framework import online
        from engine.integrations.channels.base import SecretStore
        from engine.domains.arts.writing.publishing import markdown_to_xhtml_body
        from engine.domains.arts.writing.wordpress import (SECRET_ENV, SECRET_FILE, Post, WordPressError, create_post, endpoint,
                                              payload)

        settings = writing_settings(context)
        if not settings.wordpress_url or not settings.wordpress_user:
            return ToolResult.failure("WordPress is not configured: the user sets writing.wordpress_url and "
                                      "writing.wordpress_user in settings.yaml (Settings), then an application "
                                      "password (WordPress > Users > Profile > Application Passwords)")
        try:
            endpoint(settings.wordpress_url)
            post = Post(str(arguments.get("title") or ""), markdown_to_xhtml_body(str(arguments.get("markdown") or "")),
                        str(arguments.get("status") or "draft"), str(arguments.get("date") or ""),
                        str(arguments.get("excerpt") or ""))
            payload(post)
        except WordPressError as exc:
            return ToolResult.failure(str(exc))
        services: SettingsView = context.services
        store = SecretStore(services.settings.paths.data_dir / "secrets", SECRET_FILE, SECRET_ENV)
        password = store.token()
        if not password:
            return ToolResult.failure(f"No WordPress application password: the user saves it alone in {store.path} "
                                      f"(readable only by them) or sets {SECRET_ENV}. Never ask for it in the chat.")
        refusal = await online.ensure_online(context, _agent_service("wordpress"),
                                             f"create a {post.status} post \"{post.title[:60]}\"")
        if refusal:
            return ToolResult.failure(refusal)
        try:
            created = await create_post(settings.wordpress_url, settings.wordpress_user, password, post)
        except WordPressError as exc:
            return ToolResult.failure(str(exc))
        return ToolResult(f"WordPress post created: id {created['id']}, status {created['status']}, {created['link']}")


def _agent_service(key: str):
    return next(service for service in _agent().online if service.key == key)
