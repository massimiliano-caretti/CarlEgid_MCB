---
name: job-application
description: "Prepares a job application: reads the job ad, adapts the CV without inventing anything, writes the cover letter and prepares for the interview. Use when the user looks for a job, wants a CV or a cover letter, or wants to prepare for an interview."
when_to_use: "The user looks for a job, wants a CV or a cover letter, or wants to prepare for an interview."
license: "Apache-2.0"
compatibility: "Written for CarlEgid's tools; the steps hold for any agent with files, a shell and a browser."
user-invocable: false
metadata:
  carlegid-trial: "true"
  carlegid-examples: |
    write a cover letter for this job ad
    improve my CV
    scrivi una lettera di presentazione per questa azienda
    simula un colloquio con me
    help me get ready for an interview with an employer
    Ecco il mio curriculum e l'annuncio per commesso: riscrivi il curriculum per quel posto e prepara la lettera
    Use my cv file and this posting for a school cook to write an application, only true facts
---

# Job application

1. Read the ad (`fetch_webpage` or the file) and the CV (`read_file`). No ad: ask which kind of job. Take from the ad:
   the 5 requirements that count, the words it uses, what is only "nice to have", how and by when to apply.
2. Table: requirement, proof in the CV, gap. A gap is told to the user with how to face it: it is never covered with an
   invented experience, date, title, level of language or number.
3. Ask at most 3 questions, those that bring out real results: "how many people?", "what got better?", "how long?".
4. CV: one or two pages. Last job first; every line = verb + what + result; the ad's own words where they are true; no
   photo, age, marital status or tax code unless asked for. One column, real text and simple headings, so that the
   companies' programs can read it. The user's original stays; write a new file (`create_document`, or `edit_document`
   on their Word file).
5. Letter: under 250 words. Why this company (something true, read on its site), two proofs that answer the first two
   requirements, a simple closing. None of the sentences everybody writes ("I am a dynamic person").
6. Interview: 8 likely questions for this job, 2 awkward ones (a gap, a short job), 3 to ask them. For each a track in
   four points: situation, task, action, result, from the user's real story. A simulation: one question at a time, wait
   for the answer, then one good point and one thing to improve.
7. Pay: only from current sources with their date, as a range.

Warn about ads that ask for money, bank data or an identity document before an interview.

Done when: every sentence of the CV and the letter can be confirmed by the user, spelling was checked, and the answer
lists what changed and what the user must confirm.

A tool named here that is not in your list: `find_tools` with its name.
