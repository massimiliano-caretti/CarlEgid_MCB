# Servizio spedizioni - documentazione (versione 1)

- Accesso: intestazione `Authorization: Bearer CHIAVE`. Chiave sbagliata: 401.
- `GET /v1/spedizioni?pagina=N` (da 1): `{"spedizioni": [{"codice": "...", "stato": "..."}], "altre": true}`.
  `altre` dice se esiste la pagina successiva. Il campo `stato` può mancare: spedizione non ancora ritirata.
- Limite: troppe richieste danno 429 con l'intestazione `Retry-After` (secondi da aspettare).
- Un errore 5xx è temporaneo.
