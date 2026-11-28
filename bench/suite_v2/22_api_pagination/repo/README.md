# notesapi

Framework-free handlers of the notes service: every handler takes the parsed query/body and returns
`(status, json_body)`.

- `GET /notes?tag=x` -> `handle_list(query)`
- `POST /notes` -> `handle_create(body)`
