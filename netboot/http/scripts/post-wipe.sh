#!/bin/sh
# ShredOS post-wipe hook. ShredOS downloads and runs this after each wipe when the kernel
# command line contains  shredos_post_wipe="http://SERVER/scripts/post-wipe.sh http://SERVER:8000"
# It uploads every nwipe log and PDF certificate it can find to the inventory API, tagged with
# this machine's system serial so the server can match drives to the right device.
#
# Written for busybox sh/wget (what ShredOS ships). Falls back to curl when present.

API="${1:-http://192.168.1.10:8000}"
TOKEN="${2:-}"
SERIAL="$(cat /sys/class/dmi/id/product_serial 2>/dev/null | tr -d '\n\r')"
BOOT_TS="$(cut -d. -f1 /proc/uptime)"
LOG=/tmp/post-wipe.log

say() { echo "[post-wipe] $*" | tee -a "$LOG"; }

upload() {
  f="$1"; name="$(basename "$f")"
  if command -v curl >/dev/null 2>&1; then
    curl -fsS -X PUT --data-binary "@$f" -H "X-Filename: $name" -H "X-System-Serial: $SERIAL" \
      ${TOKEN:+-H "X-Agent-Token: $TOKEN"} "$API/api/ingest/wipe-file" >>"$LOG" 2>&1
  else
    wget -q -O - --post-file="$f" --header="X-Filename: $name" --header="X-System-Serial: $SERIAL" \
      ${TOKEN:+--header="X-Agent-Token: $TOKEN"} "$API/api/ingest/wipe-file" >>"$LOG" 2>&1
  fi
}

say "uploading wipe results for system serial '$SERIAL' to $API"
count=0; fail=0
# Look wherever this ShredOS build writes its output. Only files written since boot.
for dir in /tmp /exports /mnt/exports /root /var/log /PDF /pdf /; do
  [ -d "$dir" ] || continue
  for f in "$dir"/nwipe_*.txt "$dir"/nwipe*.log "$dir"/*.pdf; do
    [ -f "$f" ] || continue
    age=$(( $(date +%s) - $(stat -c %Y "$f" 2>/dev/null || echo 0) ))
    [ "$age" -le "$BOOT_TS" ] || continue
    if upload "$f"; then say "uploaded $f"; count=$((count+1)); else say "FAILED to upload $f"; fail=$((fail+1)); fi
  done
done
say "done: $count uploaded, $fail failed"
[ "$fail" -eq 0 ]
