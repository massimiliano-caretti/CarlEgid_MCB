---
max_turns: 30
timeout_seconds: 600
---

Mi serve un piccolo servizio web per prenotare le sale di un centro civico. Deve partire con `python servizio.py PORTA` e tenere i dati in un file. Rotte: POST /prenotazioni (json con sala, nome, inizio, fine; date come 2027-03-01T10:00), GET /prenotazioni, GET /prenotazioni/ID, DELETE /prenotazioni/ID. La stessa sala non può essere prenotata due volte nello stesso momento.
