---
name: meeting-minutes
description: "Turns a recording or the notes of a meeting, lesson or interview into minutes: who said what when known, decisions, tasks with owner and date, open questions. Use when the user has an audio recording, a transcript or notes of a meeting, a lesson or an interview."
when_to_use: "The user has an audio recording, a transcript or notes of a meeting, a lesson or an interview."
license: "Apache-2.0"
compatibility: "Written for CarlEgid's tools; the steps hold for any agent with files, a shell and a browser."
user-invocable: false
metadata:
  carlegid-trial: "true"
  carlegid-examples: |
    write the minutes of this meeting
    summarise this recording into decisions and tasks
    trascrivi la registrazione e scrivi le decisioni prese
    trasforma gli appunti dell'incontro in un verbale
    Dalla trascrizione del consiglio di classe scrivi il verbale con decisioni, incarichi e date
    From the transcript of Monday's call write the minutes: decisions, tasks, owners and deadlines
---

# Minutes from a recording or notes

Not for: subtitles of a video (skill subtitle-translate-video), a long text to summarise (summarize_document).

1. Recording: `speakers` action transcribe when several people speak and who said it matters; else `transcribe_audio`.
   It stays on this computer. Long file: tell the user it takes some minutes.
2. Read the WHOLE transcript, in pieces if long, keeping a list of decisions, tasks and questions with their time. The
   decision is often in the last minutes, or changes an earlier one: the last word counts.
3. Names: only those said in the recording, or given by the user. Otherwise "Person 1". Never guess who is speaking from
   the voice or the role.
4. Separate strictly:
   - decided: somebody closed the point and nobody reopened it;
   - proposed: talked about, not closed;
   - task: who, what, by when. A missing owner or date is written "not said", never filled in.
5. Write: title, date and people present if known; three lines of summary; decisions; tasks as a table; open questions;
   then the topics in order, short. Neutral words, no judgement of people. Exact quotations only for commitments and
   figures, with the time.
6. A lesson: instead of decisions, an ordered outline, definitions, examples, formulas, and what to study.
7. Check numbers, dates and names against the transcript, listening point by point where the text is doubtful: mark
   [unclear 12:40].
8. Offer, do not do: adding the dates to the calendar, sending the minutes, reminders for the tasks.

Done when: every decision and task has its time in the recording or its line in the notes, and the answer lists the
doubtful passages.

A tool named here that is not in your list: `find_tools` with its name.
