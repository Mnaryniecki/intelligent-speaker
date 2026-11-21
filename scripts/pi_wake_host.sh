#!/usr/bin/env bash
# Triggered by jarvis.service (ExecStartPost) on Raspberry Pi 5 boot/start.
# Waits briefly for Wi-Fi/LAN to associate, then starts the workstation host services.

HOST="192.168.50.210"
USER_NAME="melgvor"

for _ in $(seq 1 15); do
    if ip route get "$HOST" >/dev/null 2>&1; then
        if ssh -o BatchMode=yes -o ConnectTimeout=3 "${USER_NAME}@${HOST}" "/home/melgvor/.local/bin/start-jarvis" >/dev/null 2>&1; then
            exit 0
        fi
    fi
    sleep 2
done
exit 0
