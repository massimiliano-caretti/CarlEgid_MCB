---
name: create-automation
description: "Creates a recurring automation: what starts it, what it does, what happens when the user is away, one supervised test run, then the schedule. Use when the user wants something done by itself every day, every week or when an event happens."
when_to_use: "The user wants something done by itself every day, every week or when an event happens."
license: "Apache-2.0"
compatibility: "Written for CarlEgid's tools; the steps hold for any agent with files, a shell and a browser."
user-invocable: false
metadata:
  carlegid-trial: "true"
  carlegid-examples: |
    do this automatically every day
    alert me when this page changes
    ogni sera alle otto mandami un riassunto
    vorrei che questa cosa si facesse da sola tutte le settimane
    Ogni sera alle nove controlla se nel file ci sono scadenze per il giorno dopo e avvisami solo in quel caso
    Each Friday at 5 pm make a copy of the project folder and tell me only if it fails
---

# An automation

Not for: a single reminder (`schedule_task` kind reminder, at once), a program that runs without CarlEgid (write a script
and a system timer).

1. Fill in five lines and show them: WHEN (time, days, or event), WHAT it does, with WHICH data, WHERE the result goes
   (notification, file, message to the phone), WHEN TO KEEP SILENT ("only if it changed").
2. Look at the existing ones (`list_scheduled_tasks`): change one rather than add its double.
3. Nobody is there to answer when it runs: every step that asks for permission will be refused. So it reads, computes,
   writes its own files, notifies. Sending to other people, paying, deleting or publishing stays out: it prepares the
   draft and tells the user.
4. Do the job ONCE NOW, by hand, with the same tools, and show the result. If it does not work now, it will not work at
   three in the morning. Correct until the user likes it.
5. Write the prompt of the task so that it stands alone: it will not see this chat. Exact paths and addresses, the form
   of the result, how to compare with the last time (a small state file with the last value and its date), what to do
   when a source does not answer: say it once, do not invent, try next time.
6. `schedule_task` kind agent_task with the right `schedule_type` and time. Not more often than needed: a web page at
   most every hour. The computer and CarlEgid must be on at that time: say it.
7. Read it back from `list_scheduled_tasks`: next run, right day, right time zone. Tell the user how to stop it.
8. Several steps with checks and branches: a workflow file instead (`run_workflow`, name "format" shows how), started by
   the schedule.

Done when: the trial run gave a result the user saw, the next run is in the list, and the answer says when it runs, what
arrives, and how to stop it.

A tool named here that is not in your list: `find_tools` with its name.
