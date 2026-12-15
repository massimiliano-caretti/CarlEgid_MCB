"""
Tools of the "Society & Culture" domain agent (engine/domains/humanities/society/agent.py). They exist only in that
agent's runs, except news_headlines, a simple read that stays in the main loop as a KEYWORD-ONLY tool.

  news_digest       the digest of the user's sources by topic (followed first, muted hidden, opinions apart), the
                    stories told by several outlets; saved as Markdown / JSON / CSV / spoken text on request
  news_compare      the same story across outlets: computed differences (terms, numbers, quotes, loaded words)
  news_article      one article's public text (paywall respected), optionally saved to the reading list
  news_sources      the source list: list / add / remove / enable / disable / reset / OPML import and export
  news_personal     followed and muted topics / words, reading list, reading history (this computer only)
  strikes_calendar  the official strikes calendar (Ministry of Infrastructure and Transport), .ics export
  media_check       media literacy: lookalike sites, clickbait headlines, scam messages (offline, computed)
  news_share        sends a digest to one of the user's paired channels (Telegram...): ALWAYS confirmed
  news_headlines    (main loop) the latest headlines of the user's sources

Every network contact is declared through the online helper (engine/domains/framework/online.py); the texts read from
the outlets are external content (engine/security/guards/injection_guard.py UNTRUSTED_TOOLS). Files go to the chat's
outputs folder with new names: nothing is overwritten or deleted.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta

from engine.core.i18n import msg
from engine.domains.humanities.society import articles as article_tools
from engine.domains.humanities.society import media_check, strikes
from engine.domains.humanities.society.digest import (WEEK_HOURS, apply_preferences, build_items, make_digest, render_csv,
                                   render_json, render_markdown, render_weekly, spoken_text)
from engine.domains.humanities.society.fetch import (NEWS_ARTICLES, STRIKES_FEED, download, read_sources, recalled, remember)
from engine.domains.humanities.society.personal import PersonalStore, society_folder
from engine.domains.humanities.society.sources import SourceError, SourceStore, export_opml, local_sources, merge, parse_opml
from engine.domains.humanities.society.stories import compare_story, group_stories, matching, render_comparison, story_label
from engine.domains.humanities.society.topics import TOPICS, topic_id
from engine.tools.framework.base import PATH_SCOPE_READ, ToolContext, ToolResult, resolve_target, truncate
from engine.domains.framework.domain_tool import DomainTool
from engine.domains.humanities.society.tool_schemas import (  # noqa: F401
    ARTICLE_SCHEMA, COMPARE_SCHEMA, DIGEST_SCHEMA, HEADLINES_SCHEMA, MEDIA_CHECK_SCHEMA, ONLINE_READ,
    PERSONAL_OPERATIONS, PERSONAL_SCHEMA, SHARE_SCHEMA, SOURCES_OPERATIONS, SOURCES_SCHEMA, STRIKES_SCHEMA)
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.web.rss import FeedError
from engine.domains.humanities.society.main_tools import NewsHeadlinesTool  # noqa: F401  (re-exported)
from engine.core.service_views import SettingsView

MAX_SHARE_CHARS = 12_000
MAX_STRIKE_DAYS = 366                 # strikes are announced weeks ahead: a year is already more than the list holds
ARTICLE_HEADERS = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) CarlEgid news reader",
                   "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.5",
                   "Accept-Language": "it-IT,it;q=0.9,en;q=0.8"}


def _settings(context: ToolContext):
    services: SettingsView = context.services
    return services.settings.society


def _limit(context: ToolContext) -> int:
    services: SettingsView = context.services
    return services.settings.agent.max_tool_output_chars


def source_store(context_or_services) -> SourceStore:
    services = getattr(context_or_services, "services", context_or_services)
    return SourceStore(society_folder(services.settings), local_sources(services.settings.society))


def local_area_note(context: ToolContext) -> str:
    """The user's town (society.local_area, D83) for the local news; "" when not set."""
    area = str(getattr(_settings(context), "local_area", "") or "").strip()
    return f"Local area of the user: {area}." if area else ""


def personal_store(context_or_services) -> PersonalStore:
    services = getattr(context_or_services, "services", context_or_services)
    return PersonalStore(society_folder(services.settings))


def _strings(value) -> list[str]:
    """An array argument as a list of strings: one value given as a plain string is one item, not its letters."""
    if isinstance(value, str):
        value = value.split(",")
    if not isinstance(value, (list, tuple)):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


def _output(context: ToolContext, stem: str, suffix: str):
    from engine.tools.media.subtitles import unique_output
    return unique_output(context.workspace / "outputs", stem, suffix)


def _chosen_sources(context: ToolContext, names: list | None, local_only: bool = False):
    store = source_store(context)
    sources = [s for s in store.list() if s.enabled]
    if names:
        chosen = []
        for name in names:
            found = store.find(str(name), store.list())
            if not found:
                raise SourceError(f"no source called {name!r}: news_sources(action='list') shows them")
            chosen += [s for s in found if s not in chosen]
        sources = chosen
    if local_only:
        sources = [s for s in sources if s.local]
        if not sources:
            area = str(getattr(_settings(context), "local_area", "") or "").strip()
            raise SourceError(f"no local news source{f' for {area}' if area else ''}: add the feed of a local "
                              "newspaper with news_sources (local: true), or list it in society.local_sources "
                              "(config/settings.local.yaml)")
    return sources


async def collect(context: ToolContext, names: list | None = None, hours: float | None = None,
                  local_only: bool = False, per_source_factor: int = 1):
    """(items, read, failed) of the chosen sources (all enabled ones by default)."""
    settings = _settings(context)
    sources = _chosen_sources(context, names, local_only)
    results = await read_sources(context, sources)
    pairs = [(r.source, r.feed) for r in results if r.feed is not None]
    failed = [(r.source.name, r.error) for r in results if r.feed is None]
    window = settings.digest_hours if hours is None else float(hours)
    items = build_items(pairs, window, max(1, int(settings.items_per_source)) * max(1, per_source_factor))
    return items, [s.name for s, _ in pairs], failed, window


class NewsDigestTool(DomainTool):
    name = "news_digest"
    group = "web"
    read_only = True
    description = ("News DIGEST of the user's sources (their feeds are fetched online) grouped by topic: source, "
                   "date, link; followed topics first, muted ones hidden, opinion pieces apart; and the stories told "
                   "by several outlets. period=week: the week in review. save: also write it as new files in the "
                   "outputs folder. A few headlines only: news_headlines; one story across outlets: news_compare.")
    input_schema = DIGEST_SCHEMA
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=True)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        weekly = arguments.get("period") == "week"
        try:
            items, read, failed, window = await collect(context, _strings(arguments.get("sources")) or None,
                                                        WEEK_HOURS if weekly else arguments.get("hours"),
                                                        bool(arguments.get("local_only")), 5 if weekly else 1)
        except SourceError as exc:
            return ToolResult.failure(str(exc))
        kept, muted = apply_preferences(items, personal_store(context).preferences())
        wanted = {topic_id(t) or t for t in _strings(arguments.get("topics"))}
        if wanted:
            kept = [i for i in kept if i.topic in wanted or i.subtopic in wanted]
        remember(context.conversation_id, kept, failed, items, window)
        digest = make_digest(kept, read, failed, muted, window)
        text = render_weekly(digest) if weekly else render_markdown(digest)
        if arguments.get("local_only") and local_area_note(context):
            text = f"{local_area_note(context)}\n\n{text}"
        files = []
        stamp = f"news_digest_{datetime.now():%Y%m%d_%H%M}"
        for kind in dict.fromkeys(_strings(arguments.get("save"))):
            if kind == "md":
                content, suffix = text, ".md"
            elif kind == "json":
                content, suffix = render_json(digest), ".json"
            elif kind == "csv":
                content, suffix = render_csv(digest), ".csv"
            elif kind == "spoken":
                content, suffix = spoken_text(digest, context.language or "it"), "_spoken.txt"
            else:
                continue
            path = _output(context, stamp, suffix)
            path.write_text(content, encoding="utf-8")
            files.append(path)
        if files:
            text += "\n\nSaved: " + ", ".join(str(p) for p in files)
        return ToolResult(truncate(text, _limit(context)), files=files)


class NewsCompareTool(DomainTool):
    name = "news_compare"
    group = "web"
    read_only = True
    description = ("The SAME STORY across outlets, computed by CarlEgid's text comparison of what each one published: "
                   "shared terms, what only one mentions, numbers, quotes, loaded words, who was first, opinion "
                   "pieces. query = words of the story, or story = its number in the last digest; neither = the list "
                   "of stories told by several outlets. Reuses this chat's last digest (30 minutes), else fetches "
                   "the feeds.")
    input_schema = COMPARE_SCHEMA
    annotations = ONLINE_READ

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        # story numbers (and their listing) are the digest's; a query searches everything the digest read, not
        # its topic / preference filter (review 2026-10-29)
        cached = recalled(context.conversation_id, everything=bool(str(arguments.get("query") or "").strip()),
                          hours=float(arguments.get("hours") or 0))
        if cached is not None:
            items, failed = cached
        else:
            try:
                items, _, failed, _ = await collect(context, hours=arguments.get("hours") or 48)
            except SourceError as exc:
                return ToolResult.failure(str(exc))
        news = list(items)
        query = str(arguments.get("query") or "").strip()
        if query:
            group = matching(news, query)
            if len({i.outlet for i in group}) < 2:
                # widen with the stories that contain the matches
                for story in group_stories(news):
                    if any(item in story for item in group):
                        group = list(dict.fromkeys(group + story))
        elif arguments.get("story"):
            stories = group_stories([i for i in news if not i.opinion])
            index = int(arguments["story"]) - 1
            if not 0 <= index < len(stories):
                return ToolResult.failure(f"there are {len(stories)} stories told by several outlets")
            group = stories[index]
        else:
            stories = group_stories([i for i in news if not i.opinion])
            listing = "\n".join(f"{n}. {story_label(g)} — {', '.join(sorted({i.outlet for i in g}))}"
                                for n, g in enumerate(stories[:15], 1))
            return ToolResult(listing or "No story is told by more than one outlet in this window.")
        if not group:
            return ToolResult(f"No item of the sources read matches {query!r}. Not read: "
                              + (", ".join(f"{s} ({w})" for s, w in failed) or "none"))
        report = render_comparison(compare_story(group))
        if len({i.outlet for i in group}) < 2:
            report += "\n\nOnly ONE outlet among the sources read tells this story: no comparison is possible."
        if failed:
            report += "\n\nNot read (cannot be compared): " + ", ".join(f"{s} ({w})" for s, w in failed)
        return ToolResult(truncate(report, _limit(context)))


class NewsArticleTool(DomainTool):
    name = "news_article"
    group = "web"
    read_only = True
    description = ("Reads ONE news article's public text online (a paywalled article: only what it shows publicly). "
                   "Records it in the reading history when society.reading_history is on; save: a Markdown copy in "
                   "the outputs folder plus the reading list. Quote briefly and give the link.")
    input_schema = ARTICLE_SCHEMA
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=True)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.framework.online import ensure_online
        from engine.tools.web.web import MAX_PAGE_BYTES

        url = str(arguments.get("url") or "").strip()
        if not url.startswith(("http://", "https://")):
            return ToolResult.failure("invalid URL (it must start with http:// or https://)")
        refusal = await ensure_online(context, NEWS_ARTICLES, f"article {url[:120]}")
        if refusal:
            return ToolResult.failure(refusal)
        try:
            data = await download(url, bool(context.restricted), MAX_PAGE_BYTES, ARTICLE_HEADERS)
        except FeedError as exc:
            return ToolResult.failure(f"article not read: {exc}")
        except Exception as exc:                              # noqa: BLE001 - network errors of any kind
            return ToolResult.failure(f"article not reachable ({type(exc).__name__})")
        page = data.decode("utf-8", errors="replace")
        article = await asyncio.to_thread(article_tools.extract, page, url)
        settings = _settings(context)
        files = []
        store = personal_store(context)
        if arguments.get("save"):
            path = _output(context, "article_" + (article.title or "page")[:60], ".md")
            path.write_text(article_tools.to_markdown(article, datetime.now().strftime("%Y-%m-%d %H:%M")),
                            encoding="utf-8")
            files.append(path)
            store.save_article(article.title or url, url, article.site, str(path))
        if settings.reading_history:
            store.record_reading(article.title or url, url, article.site)
        text = article_tools.render(article, max(500, int(settings.article_chars)))
        if files:
            text += f"\n\nSaved copy: {files[0]} (create_document turns it into PDF / EPUB)"
        return ToolResult(truncate(text, _limit(context)), files=files)


class NewsSourcesTool(DomainTool):
    name = "news_sources"
    group = "web"
    read_only = False
    path_scope = PATH_SCOPE_READ
    path_arguments = ("path",)
    description = ("The user's NEWS SOURCES (public feeds, stored on this computer): list, add (feed url), remove, "
                   "enable, disable, reset (replaces the list with the defaults), import_opml (path), export_opml (a "
                   "new file in the outputs folder). Add or remove a source only when the user asks. Arguments per "
                   "action: find_tools 'news_sources <action>'.")
    input_schema = SOURCES_SCHEMA
    operations = SOURCES_OPERATIONS
    operation_key = "action"
    annotations = ToolAnnotations(destructive_hint=True, open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        action = str(arguments.get("action") or "")
        target = arguments.get("name") or arguments.get("url") or arguments.get("path") or ""
        return msg("News sources: {action} {target}", action=action, target=target)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        store = source_store(context)
        action = str(arguments.get("action") or "list")
        try:
            if action == "add":
                topics = [topic_id(t) or t for t in _strings(arguments.get("topics"))]
                source = store.add(str(arguments.get("name") or ""), str(arguments.get("url") or ""),
                                   str(arguments.get("outlet") or ""), topics, bool(arguments.get("local")))
                return ToolResult(f"Added: {source.name} ({source.url})")
            if action == "remove":
                gone = store.remove(str(arguments.get("name") or ""))
                return ToolResult("Removed from the list: " + ", ".join(s.name for s in gone))
            if action in ("enable", "disable"):
                changed = store.set_enabled(str(arguments.get("name") or ""), action == "enable")
                return ToolResult(f"{action}d: " + ", ".join(s.name for s in changed))
            if action == "reset":
                return ToolResult(f"Default sources restored ({len(store.reset())}).")
            if action == "import_opml":
                path = resolve_target(str(arguments.get("path") or ""), context.code_root)
                if not path.is_file():
                    return ToolResult.failure(f"file not found: {path}")
                incoming = parse_opml(path.read_bytes())
                merged, added = merge(store.list(), incoming)
                store.save(merged)
                return ToolResult(f"Imported {len(added)} new source(s) of {len(incoming)} in the file: "
                                  + (", ".join(s.name for s in added) or "all were already in the list"))
            if action == "export_opml":
                path = _output(context, "news_sources", ".opml")
                path.write_text(export_opml(store.list()), encoding="utf-8")
                return ToolResult(f"Exported to {path}", files=[path])
        except SourceError as exc:
            return ToolResult.failure(str(exc))
        lines = [f"- {s.name} [{'on' if s.enabled else 'off'}]{' (local)' if s.local else ''}: {s.url}"
                 + (f" — topics: {', '.join(s.topics)}" if s.topics else "") + (f" — {s.note}" if s.note else "")
                 for s in store.list()]
        return ToolResult("News sources:\n" + ("\n".join(lines) or "(none)"))


class NewsPersonalTool(DomainTool):
    name = "news_personal"
    group = "web"
    read_only = False
    description = ("News personalisation kept only on this computer: show; follow / unfollow / mute / unmute a topic "
                   "or word; reading_list, save (url, title), unsave, mark_read; history, clear_history (deletes the "
                   "reading history; the user confirms). Arguments per action: find_tools 'news_personal <action>'.")
    input_schema = PERSONAL_SCHEMA
    operations = PERSONAL_OPERATIONS
    operation_key = "action"
    annotations = ToolAnnotations(destructive_hint=True, open_world_hint=False)

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return arguments.get("action") == "clear_history"

    def permission_summary(self, arguments: dict) -> str:
        if arguments.get("action") == "clear_history":
            return msg("Clear the news reading history (kept only on this computer)")
        return msg("News preferences: {action} {value}", action=arguments.get("action", ""),
                   value=arguments.get("value") or arguments.get("url") or "")

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        store = personal_store(context)
        action = str(arguments.get("action") or "show")
        url = str(arguments.get("url") or "").strip()
        try:
            if action in ("follow", "unfollow", "mute", "unmute"):
                return ToolResult(store.change_interest(action, str(arguments.get("value") or "")))
            if action == "save":
                if not url:
                    return ToolResult.failure("give the url of the article")
                store.save_article(str(arguments.get("title") or url), url)
                return ToolResult(f"Saved to the reading list: {url}")
            if action == "unsave":
                return ToolResult("Removed from the reading list." if store.unsave(url) else "Not in the reading list.")
            if action == "mark_read":
                return ToolResult("Marked as read." if store.mark_read(url) else "Not in the reading list.")
            if action == "clear_history":
                return ToolResult(f"Reading history cleared ({store.clear_history()} entries).")
        except ValueError as exc:
            return ToolResult.failure(str(exc))
        data = store.snapshot()
        if action == "reading_list":
            rows = [f"- {'[read] ' if e.get('read') else ''}{e.get('title')} — {e.get('url')}"
                    + (f" (copy: {e['file']})" if e.get("file") else "") for e in data["reading_list"][:100]]
            return ToolResult("Reading list:\n" + ("\n".join(rows) or "(empty)"))
        if action == "history":
            rows = [f"- {e.get('read_at')} {e.get('title')} — {e.get('url')}" for e in data["history"][:100]]
            return ToolResult("Reading history (this computer only):\n" + ("\n".join(rows) or "(empty)"))
        label = lambda values: ", ".join(TOPICS.get(v, v) for v in values) or "none"   # noqa: E731
        return ToolResult(f"Followed topics: {label(data['followed_topics'])}\nFollowed words: "
                          f"{', '.join(data['followed_words']) or 'none'}\nMuted topics: {label(data['muted_topics'])}\n"
                          f"Muted words: {', '.join(data['muted_words']) or 'none'}\nReading list: "
                          f"{len(data['reading_list'])} article(s); history: {len(data['history'])} entries "
                          f"({'on' if _settings(context).reading_history else 'off'})")


class StrikesCalendarTool(DomainTool):
    name = "strikes_calendar"
    group = "web"
    read_only = True
    description = ("Announced STRIKES (scioperi) in Italy, fetched online from the official list of the Ministry of "
                   "Infrastructure and Transport: trains, local transport, air, schools, general strikes. Filters: "
                   "region, province, sector, days ahead; national strikes are included for every place. save_ics: "
                   "also a calendar file (needs the icalendar package; availability: see doctor).")
    input_schema = STRIKES_SCHEMA
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=True)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.framework import dependencies
        from engine.domains.framework.online import ensure_online

        if arguments.get("save_ics"):
            from engine.domains.humanities.society.agent import AGENT
            services: SettingsView = context.services
            problem = dependencies.require(AGENT, ["icalendar"], services.settings)
            if problem:
                return ToolResult.failure(problem)
        refusal = await ensure_online(context, STRIKES_FEED, "announced strikes")
        if refusal:
            return ToolResult.failure(refusal)
        try:
            data = await download(strikes.STRIKES_URL, bool(context.restricted))
            found = await asyncio.to_thread(strikes.parse_strikes, data)
        except FeedError as exc:
            return ToolResult.failure(f"strikes calendar not read: {exc}")
        except Exception as exc:                              # noqa: BLE001
            return ToolResult.failure(f"strikes calendar not reachable ({type(exc).__name__}); official page: "
                                      f"{strikes.STRIKES_PAGE}")
        settings = _settings(context)
        everywhere = bool(arguments.get("all"))
        region = "" if everywhere else str(arguments.get("region") or settings.region)
        province = "" if everywhere else str(arguments.get("province") or (settings.province if not arguments.get("region") else ""))
        start = strikes.today()
        end = start + timedelta(days=max(1, min(MAX_STRIKE_DAYS, int(arguments.get("days") or 30))))
        kept = strikes.filter_strikes(found, region, province, str(arguments.get("sector") or ""), start, end)
        where = "all of Italy" if everywhere else ", ".join(p for p in (province, region) if p)
        text = (f"STRIKES {start.isoformat()} → {end.isoformat()} ({where}; national strikes included). "
                f"Source: {strikes.STRIKES_PAGE}\n" + strikes.render(kept))
        files = []
        if arguments.get("save_ics") and kept:
            from engine.formats.pim.ics import CalendarError, write_calendar
            try:
                path = _output(context, "strikes", ".ics")
                path.write_bytes(write_calendar(strikes.ics_events(kept), "Scioperi"))
                files.append(path)
                text += f"\n\nCalendar file: {path}"
            except CalendarError as exc:
                text += f"\n\nCalendar file not written: {exc}"
        return ToolResult(truncate(text, _limit(context)), files=files)


class MediaCheckTool(DomainTool):
    name = "media_check"
    group = "web"
    read_only = True
    description = ("MEDIA LITERACY signals computed offline by CarlEgid's rules: kind=url (lookalike of a known "
                   "outlet, shortener, no HTTPS...), headline (clickbait), message (SCAM red flags of an SMS / e-mail "
                   "/ chat message and its links). Signals, not proof; nothing is fetched.")
    input_schema = MEDIA_CHECK_SCHEMA
    annotations = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        text = str(arguments.get("text") or "").strip()
        if not text:
            return ToolResult.failure("nothing to check")
        known = [s.url.split("/")[2] for s in source_store(context).list() if s.url.count("/") >= 2]
        kind = arguments.get("kind")
        if kind == "url":
            return ToolResult(media_check.render(media_check.check_url(text, known)))
        if kind == "headline":
            return ToolResult(media_check.render(media_check.check_headline(text)))
        check, links = media_check.check_message(text[:20_000], known)
        return ToolResult(media_check.render(check, links))


class NewsShareTool(DomainTool):
    name = "news_share"
    group = "web"
    read_only = False
    outward = True
    description = ("Sends a digest / text to one of the user's PAIRED channels (telegram, discord, matrix, signal, "
                   "email), at most 12,000 characters. Only when the user asked; the user confirms every send.")
    input_schema = SHARE_SCHEMA
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=True)

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return True                                   # data leaving this computer: always the user's OK

    def remote_destination(self, arguments: dict, context: ToolContext) -> str:
        return f"channel {arguments.get('channel') or ''}".strip()

    def permission_summary(self, arguments: dict) -> str:
        preview = str(arguments.get("text") or arguments.get("path") or "")[:300]
        return msg("Send to {channel}: {preview}", channel=arguments.get("channel", ""), preview=preview)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        name = str(arguments.get("channel") or "").strip().lower()
        manager = getattr(context.services, "channels", None)
        adapter = manager.get(name) if manager is not None else None
        if adapter is None:
            return ToolResult.failure(f"no channel called {name!r} (telegram, discord, matrix, signal, email)")
        state = adapter.load_state()
        address = adapter.address(state) if state.paired else None
        if not state.paired or address is None:
            return ToolResult.failure(f"the {adapter.label} channel is not paired: pair it in Settings > Channels first")
        text = str(arguments.get("text") or "").strip()
        if not text and arguments.get("path"):
            path = resolve_target(str(arguments["path"]), context.workspace / "outputs")
            outputs = (context.workspace / "outputs").resolve()
            if not path.is_file() or outputs not in path.resolve().parents:
                return ToolResult.failure("path: a file of this chat's outputs folder")
            text = path.read_text(encoding="utf-8", errors="replace")
        if not text:
            return ToolResult.failure("nothing to send")
        await adapter.send(address, text[:MAX_SHARE_CHARS])
        return ToolResult(f"Sent to {adapter.label} ({min(len(text), MAX_SHARE_CHARS)} characters).")


AGENT_TOOLS = (NewsDigestTool, NewsCompareTool, NewsArticleTool, NewsSourcesTool, NewsPersonalTool,
               StrikesCalendarTool, MediaCheckTool, NewsShareTool)
# Their outputs are text written by the outlets: fenced and scanned like web pages (injection_guard.py)
EXTERNAL_TEXT_TOOLS = ("news_digest", "news_compare", "news_article", "news_headlines", "strikes_calendar")
