#!/bin/bash
set -eu
cd "$(dirname "$0")/.."
temp=$(mktemp -d)
export RECALL_HOME="$temp/state" CLAUDE_CONFIG_DIR="$temp/claude" CODEX_HOME="$temp/codex"
label="local.total-recall.test.$$"
domain="gui/$(id -u)"
plist="$temp/$label.plist"
.venv/bin/python total_recall.py plist > "$plist"
plutil -replace Label -string "$label" "$plist"
plutil -lint "$plist"
launchctl bootstrap "$domain" "$plist"
trap 'launchctl bootout "$domain/$label"' EXIT
for i in {1..20}; do
    if test -s "$RECALL_HOME/memory.sqlite"; then
        launchctl print "$domain/$label" | grep 'state = running'
        exit 0
    fi
    sleep 1
done
exit 1
