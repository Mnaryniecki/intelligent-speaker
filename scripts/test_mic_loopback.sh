#!/usr/bin/env bash
set -e

DURATION=${1:-5}

echo "=================================================="
echo "  J.A.R.V.I.S. Mic -> Speaker Acoustic Test"
echo "=================================================="
echo "[1/3] Releasing I2S audio device (stopping jarvis)..."
systemctl --user stop jarvis 2>/dev/null || true

cleanup() {
    echo "[3/3] Restoring jarvis service..."
    systemctl --user start jarvis
    echo "Service active. Mic loopback test complete!"
}
trap cleanup EXIT

echo ""
echo ">>> [2/3] RECORDING FOR ${DURATION} SECONDS... SPEAK NOW! <<<"
arecord -D hw:0,0 -f S32_LE -r 48000 -c 2 -d "${DURATION}" /tmp/mic_test.wav

echo ""
echo ">>> PLAYING BACK YOUR RECORDED VOICE THROUGH SPEAKER... <<<"
aplay -D plughw:0,0 /tmp/mic_test.wav

echo ""
