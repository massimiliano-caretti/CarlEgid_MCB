---
name: fill-form
description: "Fills in a PDF, Word or paper form: finds the fields, asks only for the missing data, writes them in place and checks the result page by page. Use when the user wants a form or a module filled in or completed."
when_to_use: "The user wants a form or a module filled in or completed."
license: "Apache-2.0"
compatibility: "Written for CarlEgid's tools; the steps hold for any agent with files, a shell and a browser."
user-invocable: false
metadata:
  carlegid-trial: "true"
  carlegid-examples: |
    fill in this PDF form
    complete this application form for me
    aiutami a compilare la domanda allegata
    inserisci i miei dati nel modulo
    Riempi il modulo di iscrizione alla palestra con questi dati: nome, data di nascita, indirizzo e telefono
    Fill in the visa form in this file with my name, birth date and passport number, leave the rest empty
---

# Filling in a form

Not for: which form is needed and where to send it (skill official-paperwork).

1. Open it. PDF: `pdf_info` lists the real fields with names, kinds and options. Word: `read_file`. A scan or a photo:
   `analyze_image`, page by page.
2. Make the list: field, value, where the value comes from. Sources, in this order: this chat and its files, then what
   the user told you to remember (`recall`). Never invent a value; never put a likely one.
3. Ask for everything missing in ONE question (`ask_user`), with the exact words of the form. Leave out what is optional
   and say it.
4. Health, criminal, religious or political data, bank details, declarations "under one's own responsibility": repeat
   the value to the user before writing it. A choice with legal effect (consent, waiver) is always the user's.
5. Write:
   - PDF with fields: `pdf_ops` action fill_form, `values` = {field name: value}; a box takes one of its own options;
   - Word: `edit_document`, only the blanks, the text of the form stays as it is;
   - scan without fields: a text layer placed over the page with `run_python`, saved as a new PDF.
   Respect the form: capital letters, one letter per box, date format, "write in black".
6. Look at every page of the result as an image: text inside its box, not cut, not over the lines, right box ticked,
   accents right.
7. Signature, date and place of signing stay empty unless the user says otherwise: never draw a signature. Do not
   flatten the PDF until the user agrees.

Done when: every page was looked at after the last change, and the answer gives the file, the fields left empty and
why, and where to sign.

A tool named here that is not in your list: `find_tools` with its name.
