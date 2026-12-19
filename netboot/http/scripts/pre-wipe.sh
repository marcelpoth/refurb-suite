#!/bin/sh
# ShredOS pre-wipe hook: runs before nwipe starts when the kernel command line contains
#   shredos_pre_wipe="http://SERVER:8088/scripts/pre-wipe.sh http://SERVER:8000"
# 1. sets the clock from the server and installs the local time zone (ShredOS runs in UTC with no tzdata),
# 2. writes /etc/nwipe/nwipe.conf with the organisation and customer printed on the PDF certificate,
# 3. records nwipe's help, launcher and default config in /tmp/pre-wipe.log, which post-wipe.sh uploads.
API="${1:-http://192.168.1.10:8000}"
LOG=/tmp/pre-wipe.log
say() { echo "[pre-wipe] $*" | tee -a "$LOG"; }

if wget -q -O /tmp/wipe-config.sh "$API/api/wipe/config.sh"; then
  . /tmp/wipe-config.sh
else
  say "cannot fetch $API/api/wipe/config.sh; certificate keeps defaults"
fi
if [ -n "$UTC_NOW" ] && date -u -s "$UTC_NOW" >/dev/null 2>&1; then say "clock set to $UTC_NOW UTC"; fi
if wget -q -O /tmp/localtime "$API/api/wipe/localtime" && [ -s /tmp/localtime ]; then
  cp /tmp/localtime /etc/localtime && say "time zone ${TIMEZONE_NAME:-?}: local time is now $(date)"
fi

mkdir -p /etc/nwipe
{
  echo "== /proc/cmdline"; cat /proc/cmdline
  echo "== existing /etc/nwipe/nwipe.conf"; cat /etc/nwipe/nwipe.conf 2>/dev/null
  echo "== nwipe --help"; nwipe --help 2>&1
  echo "== launcher"; cat /usr/bin/nwipe_launcher 2>/dev/null
} >>"$LOG" 2>&1

SERIAL="$(cat /sys/class/dmi/id/product_serial 2>/dev/null | tr -d '\n\r')"
cat >/etc/nwipe/nwipe.conf <<EOF
PDF_Certificate:
{
  PDF_Enable = "ENABLED";
  PDF_Preview = "DISABLED";
};
Organisation_Details:
{
  Business_Name = "${BUSINESS_NAME:-Not Applicable (BN)}";
  Business_Address = "${BUSINESS_ADDRESS:-Not Applicable (BA)}";
  Contact_Name = "${BUSINESS_CONTACT:-Not Applicable (BCN)}";
  Contact_Phone = "${BUSINESS_PHONE:-Not Applicable (BCP)}";
  Op_Tech_Name = "${OPERATOR_NAME:-Not Applicable (OTN)}";
};
Selected_Customer:
{
  Customer_Name = "${CUSTOMER_NAME:-Not Applicable (CN)}";
  Customer_Address = "${CUSTOMER_ADDRESS:-Not Applicable (CA)}";
  Contact_Name = "${CUSTOMER_CONTACT:-Not Applicable (CCN)}";
  Contact_Phone = "${CUSTOMER_PHONE:-Not Applicable (CP)}";
};
EOF
say "nwipe.conf written for ${BUSINESS_NAME:-?} (system serial $SERIAL)"
exit 0
