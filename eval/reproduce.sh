#!/bin/sh
# PUB-NEG: how to reproduce one of CarlEgid's measurements, from its row in eval/REPRODUCE.md.
#
#   sh eval/reproduce.sh                 lists the plans that have a row
#   sh eval/reproduce.sh <plan>          prints what the plan measures, its command(s) and what it needs
#
# It runs nothing: the commands need a GPU, a staging copy or another tool, and some take hours (the owner's word for
# every long run). Copy the printed command, from a clean clone of the commit the result records.
set -eu

here=$(cd "$(dirname "$0")" && pwd)
table="$here/REPRODUCE.md"

if [ "$#" -eq 0 ]; then
    echo "Plans with a reproduction row (eval/REPRODUCE.md):"
    grep '^| [a-z0-9][a-z0-9-]* |' "$table" | awk -F' [|] ' '{ sub(/^[|] /, "", $1); print "  " $1 }'
    exit 0
fi

plan=$1
row=$(grep "^| $plan |" "$table" || true)
if [ -z "$row" ]; then
    echo "reproduce.sh: no row for plan '$plan' in eval/REPRODUCE.md (run it without arguments for the list)" >&2
    exit 2
fi

printf '%s\n' "$row" | awk -F' [|] ' '{
    sub(/^[|] /, "", $1); sub(/ [|]$/, "", $4)
    print "Plan:      " $1 "  (eval/plans/" $1 ".yaml)"
    print "Measures:  " $2
    print "Command:   " $3
    print "Needs:     " $4
}'
if [ -d "$here/results/$plan" ]; then
    echo "Recorded:  $(ls "$here/results/$plan" | tr '\n' ' ')(eval/results/$plan/)"
else
    echo "Recorded:  nothing published yet"
fi
