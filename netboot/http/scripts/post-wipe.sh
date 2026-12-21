#!/bin/sh
# ShredOS post-wipe hook. ShredOS downloads and runs this after nwipe exits when the kernel
# command line contains  shredos_post_wipe="http://SERVER:8088/scripts/post-wipe.sh http://SERVER:8000 [token]"
# It uploads every nwipe log and PDF certificate to the inventory API, tagged with this machine's
# system serial so the server can match drives to the right device, then moves them to /exported
# so ShredOS reports "all PDFs and logs have been saved".
#
# ShredOS runs the launcher from / (logs and PDFs land there). Its wget is busybox, whose --post-file
# treats the body as a C string and stops at the first NUL byte, which truncates every PDF. So files
# are base64-encoded first and the server decodes them (Content-Transfer-Encoding: base64).

API="${1:-http://192.168.1.10:8000}"
TOKEN="${2:-}"
SERIAL="$(cat /sys/class/dmi/id/product_serial 2>/dev/null | tr -d '\n\r')"
LOG=/tmp/post-wipe.log
URL="$API/api/ingest/wipe-file"
B64=/tmp/upload.b64

say() { echo "[post-wipe] $*" | tee -a "$LOG"; }

encode() {  # $1 file -> $B64, one line, no NUL bytes
  if base64 "$1" >"$B64" 2>/dev/null; then :
  elif uuencode -m "$1" x | sed '1d;$d' >"$B64" 2>/dev/null; then :
  else return 1; fi
  tr -d '\n\r' <"$B64" >"$B64.1" && mv "$B64.1" "$B64"
}

upload() {
  f="$1"; name="$(basename "$f")"
  if command -v curl >/dev/null 2>&1; then
    curl -fsS -X PUT --data-binary "@$f" -H "X-Filename: $name" -H "X-System-Serial: $SERIAL" \
      ${TOKEN:+-H "X-Agent-Token: $TOKEN"} "$URL" >>"$LOG" 2>&1 && return 0
  fi
  encode "$f" || { say "cannot base64-encode $f"; return 1; }
  wget -q -O - --post-file="$B64" --header="Content-Type: application/octet-stream" \
    --header="Content-Transfer-Encoding: base64" --header="X-Filename: $name" --header="X-System-Serial: $SERIAL" \
    ${TOKEN:+--header="X-Agent-Token: $TOKEN"} "$URL" >>"$LOG" 2>&1
}

arm_network_boot() {  # UEFI one-shot network boot (BootNext), so the next start cannot land on a disk that still boots
  [ -d /sys/firmware/efi ] || return 0
  command -v efibootmgr >/dev/null 2>&1 || { say "no efibootmgr in this image; relying on the wiped disk no longer booting"; return 0; }
  grep -q efivarfs /proc/mounts || mount -t efivarfs efivarfs /sys/firmware/efi/efivars 2>/dev/null
  n="$(efibootmgr -v 2>/dev/null | grep -E '^Boot[0-9A-Fa-f]{4}' | grep -E 'IPv4\(|PXE|Network|NIC|IP4' | grep -viE 'IPv6|IP6' \
       | head -1 | sed -E 's/^Boot([0-9A-Fa-f]{4}).*/\1/')"
  if [ -n "$n" ] && efibootmgr -n "$n" >/dev/null 2>&1; then say "next boot armed to Boot$n"; else say "no UEFI network boot entry found"; fi
}

say "uploading wipe results for system serial '$SERIAL' to $URL"
mkdir -p /exported
# Collect first, upload second, move third: scanning /exported after moving files would upload them twice.
files=""
for dir in / /tmp /root; do
  for f in "$dir"/nwipe_*.txt "$dir"/nwipe*.log "$dir"/nwipe*.pdf "$dir"/*.pdf "$dir"/pre-wipe.log; do
    [ -f "$f" ] || continue
    case " $files " in *" $f "*) continue ;; esac
    files="$files $f"
  done
done
count=0; fail=0
for f in $files; do
  if upload "$f"; then
    say "uploaded $f ($(wc -c <"$f") bytes)"; count=$((count+1))
    mv "$f" /exported/ 2>/dev/null
  else
    say "FAILED to upload $f (see $LOG)"; fail=$((fail+1))
  fi
done
rm -f "$B64"
# How many drives did nwipe actually erase? Its log ends with one "| Erased |" status line per finished drive. With
# no drive visible (RAID/VMD mode, missing driver) nwipe exits at once, still leaves a log, and without this check
# the stage would count as done.
wiped=0
for f in /exported/nwipe*.txt /exported/nwipe*.log; do
  [ -f "$f" ] && wiped=$((wiped + $(grep -c '| Erased |' "$f" 2>/dev/null || echo 0)))
done
say "done: $count uploaded, $fail failed, $wiped drive(s) erased"
ok=1; [ "$fail" -eq 0 ] && [ "$count" -gt 0 ] && [ "$wiped" -gt 0 ] || ok=0
why="$count uploaded, $fail failed"
[ "$wiped" -eq 0 ] && why="nwipe erased no drive (found none? RAID/VMD mode) - $why"

# Pipeline: tell the server the wipe stage finished. If more stages follow it answers "reboot".
if [ "$ok" = 1 ]; then body="{\"serial\":\"$SERIAL\",\"stage\":\"wipe\",\"ok\":true}"
else body="{\"serial\":\"$SERIAL\",\"stage\":\"wipe\",\"ok\":false,\"reason\":\"$why\"}"; fi
resp="$(wget -q -O - --post-data="$body" --header="Content-Type: application/json" \
  ${TOKEN:+--header="X-Agent-Token: $TOKEN"} "$API/api/plan/advance" 2>>"$LOG")"
say "pipeline: ${resp:-no answer}"
case "$resp" in
  *'"next":"reboot"'*|*'"next": "reboot"'*) say "pipeline continues: rebooting"; arm_network_boot; sync; sleep 2; reboot -f ;;
esac
[ "$ok" = 1 ]
