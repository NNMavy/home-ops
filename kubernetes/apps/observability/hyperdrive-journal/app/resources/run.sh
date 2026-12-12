#!/bin/sh
# Entrypoint: install the tools, write the curl credential file, keep the
# journal trimmed, and keep systemd-journal-remote running against the getter.
set -eu

JOURNAL_DIR=/journal
RETENTION_TIME="${RETENTION_TIME:-14d}"
RETENTION_SIZE="${RETENTION_SIZE:-3G}"

export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq --no-install-recommends \
  ca-certificates curl systemd systemd-journal-remote >/dev/null
rm -rf /var/lib/apt/lists/*

# Basic Auth for curl goes through a config file on a memory-backed emptyDir,
# so the credential never appears in argv or in the URL.
umask 077
esc() { sed -e 's/\\/\\\\/g' -e 's/"/\\"/g'; }
printf 'user = "%s:%s"\n' "$(esc </secrets/username)" "$(esc </secrets/password)" >/run/curl/auth.cfg
umask 022

# Trim archived journal files hourly (size cap sits well under the 5Gi PVC).
(
  while sleep 3600; do
    journalctl --directory="$JOURNAL_DIR" \
      --vacuum-time="$RETENTION_TIME" --vacuum-size="$RETENTION_SIZE" \
      >&2 || true
  done
) &

child=
term() { [ -n "$child" ] && kill "$child" 2>/dev/null; exit 0; }
trap term TERM INT

# journal-remote exits when the getter ends (connection dropped, 401, ...).
# Restart it after a pause; the getter resumes from the stored cursor.
# Debian installs the binary outside PATH.
while true; do
  /usr/lib/systemd/systemd-journal-remote \
    --split-mode=none \
    --output="$JOURNAL_DIR/hyperdrive.journal" \
    --getter='sh /scripts/getter.sh' &
  child=$!
  wait "$child" || echo "systemd-journal-remote exited, restarting in 10s" >&2
  sleep 10
done
