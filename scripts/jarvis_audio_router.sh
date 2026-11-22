#!/usr/bin/env bash
# Smart Raspberry Pi audio forwarder for the shared `hdmi_tv` (HdmiMix) ALSA dmix loopback.
# Routes Spotify Web Player, Bluetooth A2DP, AirPlay, and TV TTS seamlessly to:
#   - HDMI TV (`sysdefault:CARD=vc4hdmi0` / `vc4hdmi1`) when target is `tv` AND HDMI is connected
#   - Built-in I2S speaker (`default` / MAX98357A dmix) when target is `speaker` OR no HDMI is connected
set -euo pipefail

STATE_FILE="${JARVIS_AUDIO_OUTPUT_FILE:-/etc/jarvis-audio-output}"
TARGET="tv"
if [[ -f "$STATE_FILE" ]]; then
    RAW_TARGET="$(tr -d '[:space:]' < "$STATE_FILE" | tr '[:upper:]' '[:lower:]')"
    if [[ "$RAW_TARGET" == "speaker" || "$RAW_TARGET" == "tv" ]]; then
        TARGET="$RAW_TARGET"
    fi
fi

detect_connected_hdmi() {
    local status_file
    for status_file in /sys/class/drm/card*-HDMI-A-1/status; do
        if [[ -r "$status_file" ]] && [[ "$(cat "$status_file")" == "connected" ]]; then
            echo "sysdefault:CARD=vc4hdmi0"
            return 0
        fi
    done
    for status_file in /sys/class/drm/card*-HDMI-A-2/status; do
        if [[ -r "$status_file" ]] && [[ "$(cat "$status_file")" == "connected" ]]; then
            echo "sysdefault:CARD=vc4hdmi1"
            return 0
        fi
    done
    return 1
}

OUT_DEV="default"
if [[ "$TARGET" == "tv" ]]; then
    if HDMI_DEV="$(detect_connected_hdmi)"; then
        OUT_DEV="$HDMI_DEV"
    else
        echo "[jarvis-audio-router] No connected HDMI display detected; falling back to I2S speaker ('default')." >&2
        OUT_DEV="default"
    fi
fi

echo "[jarvis-audio-router] Routing HdmiMix -> ${OUT_DEV} (requested target=${TARGET})" >&2
exec /usr/bin/alsaloop -C hw:CARD=HdmiMix,DEV=1 -P "$OUT_DEV" -r 48000 -c 2 -f S16_LE -t 30000 -S 2
