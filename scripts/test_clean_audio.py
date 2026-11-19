#!/usr/bin/env python3
"""
Clean Audio Test for INMP441 + MAX98357A.
Solves the 3 major reasons I2S audio sounds poor out-of-the-box:
1. Extracts ONLY Left Channel (removes floating Right-channel digital bus hiss).
2. Applies High-Pass Filter (removes INMP441 DC offset and 50Hz rumble).
3. Normalizes gain cleanly without clipping the MAX98357A amplifier.
"""

import sys
import wave
import subprocess
import numpy as np

RECORD_SECS = 4
RAW_FILE = "/tmp/raw_capture.wav"
CLEAN_FILE = "/tmp/clean_playback.wav"


def main():
    print("=" * 60)
    print(" 🎙️ Recording 4 seconds of speech... Speak into the mic!")
    print("=" * 60)

    # 1. Record raw 48kHz stereo from I2S
    subprocess.run([
        "arecord", "-D", "hw:0,0", "-c", "2", "-r", "48000",
        "-f", "S32_LE", "-d", str(RECORD_SECS), RAW_FILE
    ], check=True)

    print("🔧 Processing audio: stripping right-channel noise & normalizing...")

    # 2. Read raw audio
    with wave.open(RAW_FILE, "rb") as wf:
        n_frames = wf.getnframes()
        raw_bytes = wf.readframes(n_frames)
        samples = np.frombuffer(raw_bytes, dtype=np.int32)
        # Separate channels: Left is INMP441, Right is floating noise
        left = samples[0::2].astype(np.float64)

    # 3. Remove DC bias (INMP441 baseline offset)
    left -= np.mean(left)

    # 4. Simple High-Pass Filter (~100Hz single-pole) to remove low rumble
    alpha = 0.985
    filtered = np.zeros_like(left)
    for i in range(1, len(left)):
        filtered[i] = alpha * (filtered[i-1] + left[i] - left[i-1])

    # 5. Clean peak normalization (target -3 dBFS to prevent MAX98357A clipping)
    peak = np.max(np.abs(filtered)) + 1e-9
    target_peak = 0.70 * 2147483647.0  # 70% of 32-bit max to prevent distortion
    normalized = (filtered / peak * target_peak).astype(np.int32)

    # 6. Duplicate clean mono into both channels so Amp plays pure signal
    stereo_clean = np.empty((normalized.size * 2,), dtype=np.int32)
    stereo_clean[0::2] = normalized
    stereo_clean[1::2] = normalized

    with wave.open(CLEAN_FILE, "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(4)
        wf.setframerate(48000)
        wf.writeframes(stereo_clean.tobytes())

    print("🔊 Playing back clean, filtered, normalized audio...")
    subprocess.run([
        "aplay", "-D", "hw:0,0", "-c", "2", "-r", "48000",
        "-f", "S32_LE", CLEAN_FILE
    ])

    print("\n✅ Playback complete!")


if __name__ == "__main__":
    main()
