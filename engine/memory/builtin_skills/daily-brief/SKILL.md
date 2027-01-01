---
name: daily-brief
description: "Prepares the brief of the day or the week: appointments, deadlines, tasks, weather, news of interest, in one short page or read aloud. Use when the user asks what is on today or wants a morning or weekly summary of commitments."
when_to_use: "The user asks what is on today or wants a morning or weekly summary of commitments."
license: "Apache-2.0"
compatibility: "Written for CarlEgid's tools; the steps hold for any agent with files, a shell and a browser."
user-invocable: false
metadata:
  carlegid-trial: "true"
  carlegid-examples: |
    what's on my schedule today
    give me my morning briefing
    quali impegni ho domani
    fammi il punto della giornata
    Guarda l'agenda nel file e dimmi com'è la giornata di domani, cosa viene prima e cosa devo portare
    From my calendar and my task list tell me what I have today and what to start with
---

# The brief of the day

Not for: working through the mail (skill inbox-triage), a brief every morning by itself (skill create-automation, after
one that the user liked).

1. Period: today unless said otherwise; after 18:00 also tomorrow morning. A week: Monday to Sunday, or the next seven
   days.
2. Collect together, only from what is connected: `calendar_list_events`; `list_scheduled_tasks`; `list_user_actions`;
   `weather` for the place of the day; `read_email` only if the user wants the mail in it; `read_feed` or `web_search`
   for the subjects they follow (`recall` tells which). A source that is missing or fails is named in one line, never
   filled with invented content.
3. Think, do not only list: two appointments at the same time; no time to get from one to the next; something to prepare
   or to take; a deadline in the next three days; rain at the hour of an appointment outside; a birthday.
4. Write, in this order, under 200 words:
   - the one thing that matters most today;
   - hours and appointments, with place, and the free gaps longer than an hour;
   - to do today, at most three; then what can wait;
   - weather in one line, with what it changes;
   - news, at most three, one line each with its link, only if wanted.
5. An empty day is said in one sentence. No filler and no encouragement.
6. Aloud: short sentences, hours in words, no links; `text_to_audio` for a file, `speak_replies` for the chat.
7. Change nothing: moving, cancelling or answering only when the user asks.

Done when: every line comes from a source read now, and times are in the user's own time zone.

A tool named here that is not in your list: `find_tools` with its name.
