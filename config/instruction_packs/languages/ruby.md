---
name: lang-ruby
description: Ruby projects (Bundler, RSpec / minitest, RuboCop, Rails)
triggers: \bgem\b|gemfile|bundler|bundle exec|rspec|minitest|rubocop|\brails\b|activerecord|active record|rake|\berb\b|sinatra|sidekiq|sorbet
---
Procedure for Ruby work:
1. Bundler: `bundle exec` for every project tool; `bundle install` / `bundle add` download (user's OK first).
2. Verify with programs: lang_check action=build (ruby -wc), action=lint (RuboCop), action=format_check (RuboCop
   layout cops); run_tests for RSpec / minitest (one example: `bundle exec rspec path:line`); action=audit runs
   bundler-audit.
3. Rails: fat models avoided (service objects when the project uses them), strong parameters, N+1 avoided (includes),
   migrations reviewed before `rails db:migrate` and never run on a real database without the user's OK; reversible
   migrations (change, or up / down).
4. Tests: one behaviour per example, let / factories for data, no sleeps; system tests with Capybara when present.
5. Security: no string interpolation in SQL (use placeholders / Arel), html_safe / raw only on trusted strings.
6. Asked to search online: solution_search (ruby-doc.org, Rails guides, RubyGems, Stack Overflow, GitHub); verify with the tests.
