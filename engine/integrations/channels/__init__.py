"""
Remote chat channels: talk to CarlEgid from the phone through a messaging service the owner already uses.

  base.py           the common layer (pairing code, owner-only, restricted turns, rate limit, commands,
                    one conversation shared with the PC, cards rendered per channel, life cycle)
  cards.py          answer cards (sources, suggestions, todos, images, files...) as text / files per channel
  telegram.py       Telegram bot (long polling); its opt-in parts in telegram_*.py (drafts, buttons, topics, rich
                    messages, widgets, voice replies, command menu, quick buttons, reactions, attentive notices)
  discord.py        Discord bot (Gateway websocket + REST), direct messages only
  matrix.py         Matrix client-server API (/sync long polling), one direct room
  signal.py         Signal through signal-cli (when installed), `receive` polling
  email_channel.py  email: IMAP polling of the owner's mails with a subject tag, answers by SMTP
  slack.py          Slack app: Socket Mode (slack_sdk, optional) or polling of conversations.history
  teams.py          Microsoft Teams: Graph polling of one channel or chat (msal, optional)
  linear.py         Linear: GraphQL polling of the issues assigned to CarlEgid's user and its mentions
  web_api.py        the HTTPS client of the workspace channels (Slack, Teams, Linear)
  agent_tasks.py    agent tasks started by allow-listed senders ("@carlegid <task>"), per-channel mode and project
  approval_relay.py the tasks' permission requests asked to the owner (approve / deny CODE), denied when unanswered
  task_report.py    a task's progress, its report shortened, the branch and pull-request link of its changes
  manager.py        every adapter of the engine, start / stop, PC <-> channel binding and mirroring

Every adapter only makes OUTGOING connections: nothing listens to the Internet.
"""
