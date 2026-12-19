#!/bin/sh
# Runs before nginx starts: substitutes SERVER_IP into the iPXE menu and creates a self-signed cert once.
set -e
: "${SERVER_IP:?SERVER_IP must be set}"
: "${ALPINE_VERSION:=3.21}"
: "${HTTP_PORT:=80}"
mkdir -p /srv/generated
sed -e "s/__SERVER_IP__/${SERVER_IP}/g" -e "s/__ALPINE_VERSION__/${ALPINE_VERSION}/g" -e "s/__HTTP_PORT__/${HTTP_PORT}/g" /srv/http/boot.ipxe.template > /srv/generated/boot.ipxe
CERT=/etc/nginx/certs/refurb.crt
KEY=/etc/nginx/certs/refurb.key
if [ ! -s "$CERT" ]; then
  echo "Generating self-signed certificate for ${SERVER_IP}"
  openssl req -x509 -newkey rsa:2048 -nodes -days 3650 -keyout "$KEY" -out "$CERT" \
    -subj "/CN=refurb/O=Refurb Suite" \
    -addext "subjectAltName=IP:${SERVER_IP},DNS:refurb,DNS:refurb.lan" >/dev/null 2>&1
fi
