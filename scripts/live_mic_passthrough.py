#!/usr/bin/env python3
"""
Live Real-Time Microphone Passthrough (Mic -> Speaker).
Streams audio directly from the INMP441 microphone to the MAX98357A speaker with ~10ms latency.
- Extracts ONLY Channel 0 (INMP441 Left channel), eliminating floating digital bus noise.
- Applies gentle DC-blocking high-pass filter to eliminate sensor baseline offset.
- Attenuates output (default 20%) to keep MAX98357A amplifier within its clean linear range.
- Displays a real-time ASCII VU level meter in the console.
"""

import sys
import time
import argparse
import numpy as np

try:
    import sounddevice as sd
except ImportError:
    import os
    os.system(f"{sys.executable} -m pip install sounddevice numpy")
    import sounddevice as sd


def build_vu_bar(db: float, width: int = 24) -> str:
    # Map -60 dB .. 0 dB to [0, width]
    clamped = max(-60.0, min(0.0, db))
    ratio = (clamped + 60.0) / 60.0
    filled = int(round(ratio * width))
    bar = "█" * filled + "░" * (width - filled)
    return bar


def main():
    parser = argparse.ArgumentParser(description="Real-time Mic to Speaker Passthrough")
    parser.add_argument("--vol", type=float, default=0.20, help="Volume scale (0.05 to 1.0, default: 0.20 to prevent distortion)")
    parser.add_argument("--rate", type=int, default=48000, help="Sample rate in Hz (default: 48000 native I2S)")
    parser.add_argument("--blocksize", type=int, default=512, help="Buffer block size (default: 512, ~10ms latency)")
    args = parser.parse_args()

    vol = max(0.02, min(1.0, args.vol))
    rate = args.rate
    block_size = args.blocksize

    print("=" * 68)
    print("      🎙️  INMP441 ──> 🔊  MAX98357A DIRECT LIVE PASSTHROUGH")
    print("=" * 68)
    print(f"Sampling Rate : {rate} Hz (Hardware I2S)")
    print(f"Volume Scale  : {int(vol * 100)}% (clean gain, prevents amplifier clipping)")
    print(f"Buffer Size   : {block_size} frames (~{(block_size / rate) * 1000:.1f} ms latency)")
    print("-" * 68)
    print("👉 SPEAK INTO THE MICROPHONE NOW — you will hear yourself in real-time!")
    print("⚠️  Keep the microphone at least 15-20 cm away from the speaker to avoid feedback.")
    print("Press Ctrl+C to exit.\n")

    # State for 1-pole DC blocker filter: y[n] = x[n] - x[n-1] + R * y[n-1]
    R = 0.995
    prev_x = 0.0
    prev_y = 0.0
    latest_db = -60.0

    def audio_callback(indata, outdata, frames, time_info, status):
        nonlocal prev_x, prev_y, latest_db

        # indata has 2 channels:
        # Channel 0: INMP441 microphone (pure signal)
        # Channel 1: Unconnected / floating bus noise (discarded)
        ch0 = indata[:, 0]

        # Real-time DC blocking filter
        y = np.empty_like(ch0)
        px, py = prev_x, prev_y
        for i in range(len(ch0)):
            curr_x = ch0[i]
            curr_y = curr_x - px + R * py
            y[i] = curr_y
            px = curr_x
            py = curr_y
        prev_x, prev_y = px, py

        # Calculate RMS for VU meter
        rms = np.sqrt(np.mean(y ** 2)) + 1e-9
        db = 20.0 * np.log10(rms)
        latest_db = max(-60.0, db)

        # Scale volume to prevent amplifier saturation
        clean_out = y * vol

        # Send mono signal to both stereo output channels
        outdata[:, 0] = clean_out
        outdata[:, 1] = clean_out

    # Find candidate devices
    devices_to_try = []
    # 1. Look for snd_rpi_googlevoicehat
    for idx, dev in enumerate(sd.query_devices()):
        if "voicehat" in dev["name"].lower():
            devices_to_try.append((idx, idx))
            break
    devices_to_try.extend([(0, 0), (2, 2), "default", None])

    stream = None
    for dev in devices_to_try:
        try:
            stream = sd.Stream(
                device=dev,
                channels=2,
                samplerate=rate,
                blocksize=block_size,
                dtype="float32",
                callback=audio_callback,
            )
            stream.start()
            print(f"✅ Passthrough stream active on device: {dev}\n")
            break
        except Exception:
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass
            stream = None
            continue

    if stream is None:
        print("\n❌ Could not initialize PortAudio stream.")
        print("💡 Direct ALSA fallback command:")
        print("   arecord -D hw:0,0 -c 2 -r 48000 -f S32_LE | aplay -D hw:0,0 -c 2 -r 48000 -f S32_LE")
        return

    try:
        while True:
            vu = build_vu_bar(latest_db, width=28)
            sys.stdout.write(f"\r  🎤 MIC IN: [{vu}] {latest_db:5.1f} dB  🔊 SPK: {int(vol * 100)}%   ")
            sys.stdout.flush()
            time.sleep(0.05)
    except KeyboardInterrupt:
        print("\n\n👋 Stopped live passthrough.")
    finally:
        try:
            stream.stop()
            stream.close()
        except Exception:
            pass


if __name__ == "__main__":
    main()
