# logscan

Filters and counts application log lines of the form

    2026-01-02T10:00:00 WARNING [db] connection pool almost full

    python -m logscan app.log --min-level warning
    python -m logscan app.log --count
