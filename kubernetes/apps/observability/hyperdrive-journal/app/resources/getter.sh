#!/bin/sh
# Getter for systemd-journal-remote: streams the hyperdrive journal in Journal
# Export Format on stdout; diagnostics go to stderr.
# Resumes after the newest entry already stored in the local journal.
set -eu

URL="${JOURNAL_URL:-https://hyperdrive-metrics.codewalker.dev/journal/entries?follow}"
JOURNAL_DIR="${JOURNAL_DIR:-/journal}"
CURL_CONFIG="${CURL_CONFIG:--K /run/curl/auth.cfg}"
# First start only: how many of the newest entries to fetch before following.
FIRST_BACKLOG="${FIRST_BACKLOG:-2000}"
# gatewayd needs an explicit entry count in the Range header; with ?follow it
# keeps streaming after the backlog.
MAX_ENTRIES=4294967295

# The stored cursor has journal-remote's own seqnum id (s=) and sequence (i=),
# which don't exist on hyperdrive and make gatewayd fail with "Failed to seek".
# Only boot id, monotonic and realtime (b=;m=;t=) identify the entry there.
cursor=$(journalctl --directory="$JOURNAL_DIR" -n1 -o export 2>/dev/null |
  grep -a -m1 '^__CURSOR=' | tr ';' '\n' | grep -E '^(b|m|t)=' | paste -sd';' - || true)

if [ -n "$cursor" ]; then
  # Skip one entry: the stored one is returned again.
  range="entries=${cursor}:1:${MAX_ENTRIES}"
  echo "getter: resuming after ${cursor}" >&2
else
  # Empty cursor with a negative skip: gatewayd seeks to the tail, steps back.
  range="entries=:-${FIRST_BACKLOG}:${MAX_ENTRIES}"
  echo "getter: no stored entry, starting ${FIRST_BACKLOG} entries back" >&2
fi

# shellcheck disable=SC2086
exec curl -sS --fail --no-buffer \
  --connect-timeout 20 --keepalive-time 60 \
  $CURL_CONFIG \
  -H 'Accept: application/vnd.fdo.journal' \
  -H "Range: ${range}" \
  "$URL"
