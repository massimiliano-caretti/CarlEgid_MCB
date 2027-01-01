# prenotazioni

Prenotazione delle sale riunioni dell'ufficio.

```python
agenda = Agenda()
agenda.prenota("Sala Blu", datetime(2026, 3, 2, 10), datetime(2026, 3, 2, 11), "ufficio acquisti")
agenda.libera("Sala Blu", datetime(2026, 3, 2, 11), datetime(2026, 3, 2, 12))   # True
```
