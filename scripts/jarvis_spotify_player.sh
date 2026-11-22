#!/usr/bin/env bash
# Runs the official Spotify Web Player in Chromium with Widevine DRM inside Xvfb,
# outputting audio to the shared multi-user `hdmi_tv` ALSA mixer on Raspberry Pi 5.
# Once logged in once (persistent profile), it appears as a standalone Spotify Connect
# target ("Web Player (Chrome)") directly from the Pi 5 even when the workstation PC is off.
set -euo pipefail

PROFILE_DIR="${JARVIS_SPOTIFY_PROFILE:-${HOME}/.config/jarvis-spotify-chromium}"
ALSA_DEV="${JARVIS_SPOTIFY_ALSA_DEV:-music_tv}"
CDP_PORT="${JARVIS_SPOTIFY_CDP_PORT:-9222}"

mkdir -p "$PROFILE_DIR"

# Clean stale Chromium lock files left by an unclean power-off
rm -f "$PROFILE_DIR/SingletonLock" "$PROFILE_DIR/SingletonCookie" "$PROFILE_DIR/SingletonSocket"

exec /usr/bin/xvfb-run -a -s "-screen 0 1280x800x24" /usr/bin/chromium \
    --user-data-dir="$PROFILE_DIR" \
    --alsa-output-device="$ALSA_DEV" \
    --autoplay-policy=no-user-gesture-required \
    --no-first-run \
    --no-default-browser-check \
    --disable-infobars \
    --disable-session-crashed-bubble \
    --disable-restore-session-state \
    --disable-gpu \
    --disable-dev-shm-usage \
    --password-store=basic \
    --remote-debugging-address=127.0.0.1 \
    --remote-debugging-port="$CDP_PORT" \
    "https://open.spotify.com/"
