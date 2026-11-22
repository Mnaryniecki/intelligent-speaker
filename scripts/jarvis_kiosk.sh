#!/usr/bin/env bash
# Launch the J.A.R.V.I.S. 3D Web Companion HUD full-screen on HDMI TV via Cage + Chromium.
set -euo pipefail

export WLR_LIBINPUT_NO_DEVICES=1
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
mkdir -p "$XDG_RUNTIME_DIR"
chmod 700 "$XDG_RUNTIME_DIR"

HUD_URL="${JARVIS_HUD_URL:-http://127.0.0.1:8000/?kiosk=1}"
PROFILE_DIR="${HOME}/.config/jarvis-kiosk-chromium"
mkdir -p "$PROFILE_DIR"

# Wait up to 45s for the local Jarvis FastAPI HUD server to become reachable
for _ in $(seq 1 45); do
    if curl -fsS --max-time 1 "http://127.0.0.1:8000/api/state" >/dev/null 2>&1; then
        break
    fi
    sleep 1
done

# Automatically wake the connected HDMI-CEC TV on boot and switch input to J.A.R.V.I.S.
if [[ -e /dev/cec0 ]] && command -v cec-ctl >/dev/null 2>&1; then
    (
        sudo -n cec-ctl -d /dev/cec0 --playback -o "J.A.R.V.I.S." >/dev/null 2>&1 || true
        sudo -n cec-ctl -d /dev/cec0 --to 0 --image-view-on >/dev/null 2>&1 || true
        sleep 2.5
        PHYS="$(cec-ctl -d /dev/cec0 2>/dev/null | grep -oE 'Physical Address\s*:\s*[0-9a-f.]+' | awk '{print $NF}' | head -n1 || true)"
        if [[ -n "$PHYS" && "$PHYS" != "f.f.f.f" ]]; then
            sudo -n cec-ctl -d /dev/cec0 --active-source "phys-addr=${PHYS}" >/dev/null 2>&1 || true
        fi
    ) &
fi

exec /usr/bin/cage -s -- /usr/bin/chromium \
    --kiosk \
    --noerrdialogs \
    --disable-infobars \
    --disable-session-crashed-bubble \
    --disable-restore-session-state \
    --disable-features=TranslateUI \
    --check-for-update-interval=31536000 \
    --autoplay-policy=no-user-gesture-required \
    --password-store=basic \
    --ozone-platform=wayland \
    --enable-gpu-rasterization \
    --ignore-gpu-blocklist \
    --user-data-dir="$PROFILE_DIR" \
    "$HUD_URL"
