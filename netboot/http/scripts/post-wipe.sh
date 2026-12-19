#!/bin/sh
# ShredOS post-wipe hook. ShredOS downloads and runs this after nwipe exits when the kernel
# command line contains  shredos_post_wipe="http://SERVER:8088/scripts/post-wipe.sh http://SERVER:8000 [token]"
# It uploads every nwipe log and PDF certificate to the inventory API, tagged with this machine's
# system serial so the server can match drives to the right device, then moves them to /exported
# so ShredOS reports "all PDFs and logs have been saved".
#
# ShredOS runs the launcher from / (logs and PDFs land there) and ships GNU wget, no curl.

API="${1:-http://192.168.1.10:8000}"
TOKEN="${2:-}"
SERIAL="$(cat /sys/class/dmi/id/product_serial 2>/dev/null | tr -d '\n\r')"
LOG=/tmp/post-wipe.log
URL="$API/api/ingest/wipe-file"

say() { echo "[post-wipe] $*" | tee -a "$LOG"; }

upload() {
  f="$1"; name="$(basename "$f")"
  if command -v curl >/dev/null 2>&1; then
    curl -fsS -X PUT --data-binary "@$f" -H "X-Filename: $name" -H "X-System-Serial: $SERIAL" \
      ${TOKEN:+-H "X-Agent-Token: $TOKEN"} "$URL" >>"$LOG" 2>&1 && return 0
  fi
  # GNU wget (ShredOS): real PUT
  wget -q -O - --method=PUT --body-file="$f" --header="X-Filename: $name" --header="X-System-Serial: $SERIAL" \
    ${TOKEN:+--header="X-Agent-Token: $TOKEN"} "$URL" >>"$LOG" 2>&1 && return 0
  # busybox wget: POST (the server accepts both)
  wget -q -O - --post-file="$f" --header="X-Filename: $name" --header="X-System-Serial: $SERIAL" \
    ${TOKEN:+--header="X-Agent-Token: $TOKEN"} "$URL" >>"$LOG" 2>&1
}

say "uploading wipe results for system serial '$SERIAL' to $URL"
mkdir -p /exported
count=0; fail=0
for dir in / /exported /tmp /root; do
  [ -d "$dir" ] || continue
  for f in "$dir"/nwipe_*.txt "$dir"/nwipe*.log "$dir"/*.pdf; do
    [ -f "$f" ] || continue
    if upload "$f"; then
      say "uploaded $f"; count=$((count+1))
      [ "$dir" = "/exported" ] || mv "$f" /exported/ 2>/dev/null
    else
      say "FAILED to upload $f (see $LOG)"; fail=$((fail+1))
    fi
  done
done
say "done: $count uploaded, $fail failed"
ok=1; [ "$fail" -eq 0 ] && [ "$count" -gt 0 ] || ok=0

# Pipeline: tell the server the wipe stage finished. If more stages follow it answers "reboot".
if [ "$ok" = 1 ]; then body="{\"serial\":\"$SERIAL\",\"stage\":\"wipe\",\"ok\":true}"
else body="{\"serial\":\"$SERIAL\",\"stage\":\"wipe\",\"ok\":false,\"reason\":\"$count uploaded, $fail failed\"}"; fi
resp="$(wget -q -O - --post-data="$body" --header="Content-Type: application/json" \
  ${TOKEN:+--header="X-Agent-Token: $TOKEN"} "$API/api/plan/advance" 2>>"$LOG")"
say "pipeline: ${resp:-no answer}"
case "$resp" in
  *'"next":"reboot"'*|*'"next": "reboot"'*) say "pipeline continues: rebooting"; sync; sleep 2; reboot -f ;;
esac
[ "$ok" = 1 ]
