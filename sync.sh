#!/bin/sh
# Pull new Oura data: the last 7 days by default; extra arguments go to
# `python3 oura_sync.py pull` (e.g. --full). Logs to data/sync.log.
# oura_api retries network errors and Oura's 429/5xx answers itself.
cd "$(dirname "$0")" || exit 1
mkdir -p data
echo "== $(date '+%Y-%m-%d %H:%M') pull" >> data/sync.log
out=$(python3 oura_sync.py pull "$@" 2>&1); status=$?
printf '%s\n' "$out" | tee -a data/sync.log
exit $status
