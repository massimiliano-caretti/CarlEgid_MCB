#!/usr/bin/env bash
# Count the ERROR lines of a log file per day: "YYYY-MM-DD COUNT", oldest day first.
set -euo pipefail
if [[ $# -lt 1 || ! -f "$1" ]]; then
    echo "usage: errors_by_day.sh LOGFILE" >&2
    exit 2
fi
awk '$2 == "ERROR" { day = substr($1, 1, 10); count[day]++ } END { for (d in count) print d, count[d] }' "$1" | sort
