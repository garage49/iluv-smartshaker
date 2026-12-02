#!/usr/bin/env bash
# Capture an iPhone's Bluetooth HCI traffic to a pcap with libimobiledevice.
#
#   tools/capture_ios.sh <name>            capture to captures/<name>.pcap until Ctrl-C
#   tools/capture_ios.sh <name> <seconds>  capture for at most that long, then stop
#
# To stop a capture from another terminal, at any time:
#   pkill -INT idevicebtlogger
#
# Once, on the iPhone (cannot be scripted):
#   1. In Safari ON THE iPhone open
#      https://developer.apple.com/bug-reporting/profiles-and-logs/
#      install the "Bluetooth" profile and reboot.
#   2. Connect the iPhone to this Mac by cable, unlock it, tap "Trust".
#
# The file holds ALL Bluetooth traffic of the phone for that time, other
# devices included. captures/ is not tracked by git; delete files after use.
set -euo pipefail

cd "$(dirname "$0")/.."

name="${1:?usage: tools/capture_ios.sh <name> [seconds]}"
seconds="${2:-}"
out="captures/${name}.pcap"
mkdir -p captures

if ! command -v idevicebtlogger >/dev/null 2>&1; then
  echo "idevicebtlogger not found. Install it:  brew install libimobiledevice" >&2
  exit 1
fi

if [ -z "$(idevice_id -l 2>/dev/null)" ]; then
  if [ -n "$(idevice_id -n 2>/dev/null)" ]; then
    echo "An iPhone is visible over the network only. Connect it by cable, unlock it and tap Trust." >&2
  else
    echo "No iPhone found. Connect it by cable, unlock it and tap Trust." >&2
  fi
  exit 1
fi

echo "iPhone: $(ideviceinfo -k ProductType 2>/dev/null) iOS $(ideviceinfo -k ProductVersion 2>/dev/null)"
echo "Capturing to $out"

if [ -n "$seconds" ]; then
  idevicebtlogger -f pcap "$out" &
  pid=$!
  deadline=$((SECONDS + seconds))
  while kill -0 "$pid" 2>/dev/null && [ "$SECONDS" -lt "$deadline" ]; do
    sleep 1
  done
  kill -INT "$pid" 2>/dev/null || true   # SIGINT lets it close the file
  wait "$pid" 2>/dev/null || true
else
  echo "Drive the app now. Press Ctrl-C here when done."
  idevicebtlogger -f pcap "$out" || true
fi

# A pcap without packets is its 24-byte header alone.
if [ "$(wc -c < "$out" | tr -d ' ')" -le 24 ]; then
  echo "The capture holds no packets. Is the Bluetooth logging profile installed and the iPhone rebooted since?" >&2
  exit 1
fi
echo "Captured $(wc -c < "$out" | tr -d ' ') bytes. Check it without printing its contents:"
echo "  .venv/bin/python tools/parse_bt_capture.py $out --summary"
