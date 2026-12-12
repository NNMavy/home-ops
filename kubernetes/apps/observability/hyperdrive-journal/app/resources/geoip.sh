#!/bin/sh
# Download the DB-IP Lite country and ASN databases into /geoip.
#   geoip.sh once   fetch what is missing or older than 25 days, then exit
#   geoip.sh loop   do that daily (sidecar; Vector reloads on file change)
# DB-IP publishes dbip-<kind>-lite-YYYY-MM.mmdb.gz at the start of a month, so
# early in the month the current file may not exist yet: fall back to the
# previous month. Files are replaced with mv, so Vector never reads a partial
# file.
set -eu

DIR=/geoip
BASE=https://download.db-ip.com/free

prev_month() { date -u -d "@$(( $(date -u +%s) - 31 * 86400 ))" +%Y-%m; }

fetch() {
  kind=$1
  for m in "$(date -u +%Y-%m)" "$(prev_month)"; do
    if curl -fsSL --retry 3 --max-time 180 -o "$DIR/$kind.gz.tmp" \
      "$BASE/dbip-$kind-lite-$m.mmdb.gz"; then
      gzip -dc "$DIR/$kind.gz.tmp" >"$DIR/$kind.tmp"
      rm -f "$DIR/$kind.gz.tmp"
      # A truncated download must not replace a good database.
      if [ "$(wc -c <"$DIR/$kind.tmp")" -gt 1000000 ]; then
        mv "$DIR/$kind.tmp" "$DIR/dbip-$kind.mmdb"
        echo "geoip: $kind $m installed"
        return 0
      fi
      rm -f "$DIR/$kind.tmp"
    fi
  done
  echo "geoip: $kind download failed" >&2
  return 1
}

# True when the file is missing or older than 25 days.
stale() { [ -z "$(find "$DIR/dbip-$1.mmdb" -mtime -25 2>/dev/null)" ]; }

refresh() {
  rc=0
  for kind in country asn; do
    if stale "$kind"; then fetch "$kind" || rc=1; fi
  done
  return $rc
}

case "${1:-once}" in
  once) refresh ;;
  loop)
    while true; do
      sleep 86400
      refresh || true
    done
    ;;
  *)
    echo "usage: $0 once|loop" >&2
    exit 2
    ;;
esac
