---
name: anonymise-documents
description: "Removes personal data from documents before they are shared: names, addresses, tax codes, health data, hidden metadata; keeps the original and checks that nothing can be recovered. Use when the user wants a document made anonymous, redacted or safe to share."
when_to_use: "The user wants a document made anonymous, redacted or safe to share."
license: "Apache-2.0"
compatibility: "Written for CarlEgid's tools; the steps hold for any agent with files, a shell and a browser."
user-invocable: false
metadata:
  carlegid-trial: "true"
  carlegid-examples: |
    redact the personal data in this file
    make this document anonymous
    cancella nomi e indirizzi da questi file
    oscura i dati sensibili prima di condividere
    Prima di mandare fuori questo referto togli nomi, indirizzi e codici, ma lascia il resto com'è
    Replace every name, address and phone number in this file so I can share it with a consultant
    Togli i dati delle persone da questa lettera prima che la mandi a un collega
---

# Making a document anonymous

Everything happens on this computer: never send the text to an online service or an online model.

1. Ask only if unclear: who will receive it, and must people stay distinguishable (Person A, Person B) or just vanish?
   Default: consistent labels, the same person always the same label.
2. The original is never changed. Read the whole document, pictures, headers, footers, notes and comments included; a
   scan needs `ocr_document`.
3. Make the list of what goes, showing the user the categories and counts, not a copy of the data:
   - direct: names, addresses, phone, e-mail, tax code, plates, account and document numbers, signatures, faces;
   - indirect: birth date, job plus town, a rare illness, a file number: together they point to one person.
   Search by pattern (script) AND by reading: a script does not know that "the mayor's wife" is a person.
4. Replace:
   - PDF: `pdf_redaction_check` action clean with the terms or the boxes: a black rectangle drawn on top hides
     nothing;
   - Word: a new copy with the words replaced, tracked changes accepted, comments removed;
   - pictures: cover the area in the pixels and save again without metadata;
   - medical images: `anonymize_dicom`; recordings: `speakers` action anonymize for the transcript.
5. Remove the hidden part: author, title, history, attachments, thumbnails, the file's own NAME.
6. Try to break it: extract all the text of the result and search every term of the list, also without accents, split
   by a line end and in capitals. `pdf_redaction_check` action check. Look at the pages. One hit = back to step 4.
7. If you keep the table label -> name, it is a separate file that is never shared: say it.

Be honest: with few people or a known story, somebody who knows the facts may still recognise them. It is a technical
help, not a legal certificate.

Done when: the search on the result finds nothing, and the answer gives the counts by category and the remaining risk.

A tool named here that is not in your list: `find_tools` with its name.
