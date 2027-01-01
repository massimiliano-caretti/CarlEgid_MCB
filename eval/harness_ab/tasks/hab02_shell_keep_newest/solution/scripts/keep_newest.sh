#!/usr/bin/env bash
# Keep only the N newest .log files of a folder (default 3); other files and subfolders are left alone.
set -euo pipefail
folder=${1:?usage: keep_newest.sh FOLDER [N]}
keep=${2:-3}
count=0
while IFS= read -r -d '' entry; do
    path=${entry#* }
    count=$((count + 1))
    if (( count > keep )); then
        rm -- "$path"
    fi
done < <(find "$folder" -maxdepth 1 -type f -name '*.log' -printf '%T@ %p\0' | sort -z -rn)
