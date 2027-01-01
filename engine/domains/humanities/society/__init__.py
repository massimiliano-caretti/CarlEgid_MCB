"""
Society & Culture: current news, society, culture, sport and everyday life (the "society" domain agent,
engine/domains/humanities/society/agent.py; its tools are in engine/domains/humanities/society/tools.py).

  sources.py      the user's news sources (public feeds), editable, OPML import / export
  fetch.py        reading the sources (every contact declared through the online helper), optional feedparser
  topics.py       topic of an item, opinion vs news (computed)
  stories.py      the same story across outlets: grouping and comparison (computed)
  digest.py       the digest by topic: Markdown / JSON / CSV / spoken text
  articles.py     one article's public text, paywalls respected (optional trafilatura)
  strikes.py      the official strikes calendar (Ministry of Infrastructure and Transport), .ics events
  media_check.py  media literacy: lookalike sites, clickbait and scam signals
  personal.py     followed / muted topics, reading list, reading history (this computer only)

Everything here is computed from the published text; nothing is made up. Paywalls and terms are respected: only
public content, short quotes, links to the originals.
"""
