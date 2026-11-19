#!/usr/bin/env python3
"""
Terminal ASCII VU Meter & Microphone Visualizer for INMP441 I2S on Raspberry Pi 5.
Reads audio chunks in real-time and prints an interactive bouncing volume bar in terminal.
"""

import sys
import os
import time
import math
import numpy as np

try:
    import sounddevice as sd
except ImportError:
    print("Installing sounddevice package...")
    os.system(f"{sys.executable} -m pip install sounddevice numpy")
    import sounddevice as sd


SAMPLE_RATE = 16000
BLOCK_SIZE = 1024
CHANNELS = 1  # INMP441 L/R tied to GND is Left Channel (mono)
BAR_WIDTH = 40


def print_audio_devices():
    print("\n📋 Detected Audio Input Devices:")
    devices = sd.query_devices()
    input_devs = []
    for idx, d in enumerate(devices):
        if d['max_input_channels'] > 0:
            input_devs.append((idx, d['name']))
            print(f"   [{idx}] {d['name']} (Inputs: {d['max_input_channels']})")
    if not input_devs:
        print("   ❌ No input recording devices found by ALSA/PortAudio!")
        print("   👉 Check 'arecord -l' and make sure the I2S overlay is enabled in /boot/firmware/config.txt\n")
    return input_devs


def main():
    print("=" * 65)
    print("      🎙️  J.A.R.V.I.S. INMP441 I2S MICROPHONE REAL-TIME VU METER")
    print("=" * 65)

    input_devs = print_audio_devices()

    # Determine input device
    device_index = None
    # Look for i2s, voicehat, simple-card, or default
    for idx, name in input_devs:
        lower = name.lower()
        if any(k in lower for k in ("i2s", "voicehat", "mic", "inmp", "simple-card", "snd_rpi")):
            device_index = idx
            print(f"\n🎯 Auto-selected I2S capture device: [{idx}] {name}")
            break

    print("\nStarting live microphone monitor. Speak or tap the mic!")
    print("Press Ctrl+C to exit.\n")
    time.sleep(1.0)

    peak_db = -90.0

    def audio_callback(indata, frames, time_info, status):
        nonlocal peak_db
        if status:
            pass

        # Compute RMS
        audio_data = indata[:, 0]
        rms = np.sqrt(np.mean(np.square(audio_data))) + 1e-9
        db = 20 * math.log10(rms)
        db = max(-60.0, min(0.0, db))

        if db > peak_db:
            peak_db = db
        else:
            peak_db = max(-60.0, peak_db - 0.4)  # Slow peak decay

        # Scale to bar width (from -60 dB to 0 dB)
        norm = (db + 60.0) / 60.0  # 0.0 to 1.0
        filled = int(norm * BAR_WIDTH)
        bar = "█" * filled + "░" * (BAR_WIDTH - filled)

        # Status badge
        badge = "🔴 SILENT"
        if db > -40.0:
            badge = "🟢 VOICE DETECTED"
        elif db > -52.0:
            badge = "🟡 AMBIENT NOISE"

        # Print live carriage-return bar
        sys.stdout.write(f"\r[{bar}] {db:6.1f} dB | Peak: {peak_db:6.1f} dB | {badge:<18}")
        sys.stdout.flush()

    # Try opening stream with auto-rate & auto-channel adaptation
    stream_opened = False
    for rate in (48000, 44100, 16000):
        for ch in (2, 1):
            for dev in (device_index, "default", None):
                try:
                    with sd.InputStream(
                        device=dev,
                        channels=ch,
                        samplerate=rate,
                        blocksize=int(rate * 0.05),
                        dtype='float32',
                        callback=audio_callback
                    ):
                        stream_opened = True
                        print(f"✅ Stream active: Rate={rate}Hz | Channels={ch} | Dev={dev}\n")
                        while True:
                            time.sleep(0.05)
                except KeyboardInterrupt:
                    print("\n\n👋 Stopped microphone visualizer.")
                    return
                except Exception:
                    continue
                if stream_opened:
                    return

    if not stream_opened:
        print("\n❌ Could not open PortAudio stream automatically.")
        print("\n💡 Direct ALSA hardware recording test:")
        print("   arecord -D hw:0,0 -c 2 -r 48000 -f S32_LE -d 5 /tmp/test.wav")


if __name__ == "__main__":
    main()
