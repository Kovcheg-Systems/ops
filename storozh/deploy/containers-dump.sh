#!/bin/sh
set -eu
out=/run/storozh/containers.txt
mkdir -p /run/storozh
chmod 0755 /run/storozh
umask 077
tmp=$(mktemp /run/storozh/containers.XXXXXX)
trap 'rm -f "$tmp"' EXIT
/usr/bin/docker ps -a --format '{{.Names}} {{.State}}' > "$tmp"
chmod 0644 "$tmp"
mv -f "$tmp" "$out"
