"""
The Ruby language pack: Gemfile / gemspec projects (Rails, gems, scripts). The note says Rails, the test framework
(RSpec, minitest), RuboCop and the Ruby version; the pack's tools run RuboCop, ruby -wc and bundler-audit (its local
advisory database).
"""

from __future__ import annotations

import re
from pathlib import Path

from engine.coding.language_packs import SearchSpec
from engine.coding.language_packs.pack_kit import joined, make_pack, read_text

GEMS = (("rails", "Rails"), ("sinatra", "Sinatra"), ("hanami", "Hanami"), ("rspec", "RSpec"), ("minitest", "minitest"),
        ("rubocop", "RuboCop"), ("sorbet", "Sorbet"), ("rbs", "RBS"), ("capybara", "Capybara"), ("sidekiq", "Sidekiq"))


def facts(root: Path) -> list[str]:
    gemfile = read_text(root / "Gemfile") + "".join(read_text(path) for path in sorted(root.glob("*.gemspec")))
    gems = set(re.findall(r"""(?:gem|add_(?:development_|runtime_)?dependency)\s*\(?\s*['"]([\w-]+)['"]""", gemfile))
    parts = []
    version = read_text(root / ".ruby-version").strip()
    if version:
        parts.append(f"Ruby {version}")
    parts.append("Gemfile.lock present" if (root / "Gemfile.lock").exists() else "no Gemfile.lock")
    if (root / "config" / "application.rb").exists():
        parts.append("Rails application")
    if any(root.glob("*.gemspec")):
        parts.append("gem")
    found = ["; ".join(parts) + "."]
    used = [label for key, label in GEMS if key in gems]
    if used:
        found.append(f"uses: {joined(dict.fromkeys(used))}.")
    return found


RULES = (
    "bundle exec for the project's tools (rspec, rails, rubocop); migrations reviewed before db:migrate and never run "
    "on a real database without the user's OK; bundle add only with the user's OK.",
)

SEARCH = SearchSpec("ruby", "ruby", ("ruby-doc.org", "guides.rubyonrails.org"), "rubygems")

PACK = make_pack("ruby", "Ruby", facts, RULES, search=SEARCH)
