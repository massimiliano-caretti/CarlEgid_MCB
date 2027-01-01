# worklog

Hours spent per project, from a plain log file (`date,project,minutes,note` per line, `#` comments).

    python -m worklog add log.txt 2026-03-02 website 90 "home page"
    python -m worklog report log.txt --since 2026-03-01 --until 2026-03-31
