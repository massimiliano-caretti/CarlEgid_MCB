#!/usr/bin/env bash
# Keep only the N newest .log files of a folder (default 3).
folder=$1
keep=${2:-3}
cd $folder
count=0
for f in $(ls -t); do
    count=$((count + 1))
    if [ $count -gt $keep ]; then
        rm $f
    fi
done
