---
name: official-paperwork
description: "Guides a bureaucratic procedure, mainly in Italy: official source, requirements, documents, deadlines, costs, and drafts the request, complaint or cancellation letter. Use when the user must deal with a public office, a permit, a bonus, a complaint, a cancellation or a certified e-mail (PEC)."
when_to_use: "The user must deal with a public office, a permit, a bonus, a complaint, a cancellation or a certified e-mail (PEC)."
license: "Apache-2.0"
compatibility: "Written for CarlEgid's tools; the steps hold for any agent with files, a shell and a browser."
user-invocable: false
metadata:
  carlegid-trial: "true"
  carlegid-examples: |
    how do I apply for this permit
    write a formal complaint
    quali documenti servono per il passaporto
    devo fare ricorso contro una multa, aiutami con la lettera
    Scrivi la lettera per disdire il contratto internet per trasloco e dimmi come va spedita
    Write a formal letter to the airline asking for the refund of a cancelled flight and save it to a file
---

# Official paperwork

Not for: only filling in a form the user already has (skill fill-form), a court case (say that a lawyer is needed).

1. Fix the case in one line: what is wanted, who asks, which town or office, any date already on paper. Ask once for
   what changes the answer (residence, age, date of notice).
2. Rules change: never answer from memory. `web_search`, then open (`fetch_webpage`) the OFFICIAL page: the ministry,
   INPS, Agenzia delle Entrate, the municipality, the company's own terms. Blogs only to find the official page. Note
   the date of the page. Without internet: say that the information must be verified.
3. Give the practical answer in this order: can it be done and by whom; deadline, counted from which day; documents;
   cost and how to pay; where (online with SPID or CIE, at the counter, by PEC or registered letter); how long it takes;
   what to do if they do not answer.
4. A deadline: compute the date by program, write it in full, and say which day it was counted from. If it is close,
   put it first. Offer a reminder.
5. The letter: sender, recipient, subject with the reference numbers, facts in order of date, the request in one
   sentence, the rule ONLY if you read it in an official source, attachments, place, date, space for the signature. Firm
   and polite; no threats. Missing data stay as [blanks] in evidence.
6. Privacy: only the data that this request needs; an identity document only when it is required.
7. `create_document` (Word and PDF). PEC: it is legally valid from a PEC address to a PEC address: say to keep both
   receipts. Send nothing yourself.

It is practical help, not legal advice: for large amounts, appeals or criminal matters suggest a professional, a
patronato or a consumer association.

Done when: every rule has its official link and date, the letter has no invented fact, and the answer ends with the
next step and its deadline.

A tool named here that is not in your list: `find_tools` with its name.
