#!/usr/bin/env python3
"""
Acoustic Microphone Loopback Test for J.A.R.V.I.S.
Records from I2S MEMS mic (hw:0,0), isolates Channel 0 (filtering out
the floating Right channel static), normalizes audio, and plays it back
through the MAX98357A speaker.
"""
import sys
import os
import subprocess
import time
import numpy as np

def run_cmd(cmd):
    return subprocess.run(cmd, shell=True, capture_output=True, text=True)

duration = int(sys.argv[1]) if len(sys.argv) > 1 else 5

print("=" * 60)
print("  🎙️  J.A.R.V.I.S. Clean Mic -> Speaker Acoustic Test")
print("=" * 60)
print("[1/4] Releasing I2S audio hardware (pausing jarvis)...")
run_cmd("systemctl --user stop jarvis")

try:
    print(f"\n>>> [2/4] RECORDING FOR {duration} SECONDS... SPEAK INTO MIC NOW! <<<")
    raw_wav = "/tmp/raw_mic_test.wav"
    clean_wav = "/tmp/clean_mic_test.wav"
    
    rec_res = run_cmd(f"arecord -D hw:0,0 -f S32_LE -r 48000 -c 2 -d {duration} {raw_wav}")
    if rec_res.returncode != 0:
        print(f"Recording error: {rec_res.stderr}")
        sys.exit(1)

    print("\n[3/4] Processing audio: stripping floating I2S channel noise...")
    import soundfile as sf
    data, sr = sf.read(raw_wav)
    
    # Extract ONLY Channel 0 (Left channel: INMP441 MEMS microphone)
    # Channel 1 is an unconnected floating pin that causes loud static!
    if data.ndim > 1:
        mic_audio = data[:, 0]
    else:
        mic_audio = data.flatten()

    # Apply digital gain & normalization
    peak = float(np.max(np.abs(mic_audio)))
    rms = float(np.sqrt(np.mean(mic_audio**2)))
    print(f"      Mic Signal - Peak: {peak:.4f}, RMS: {rms:.4f}")
    
    if peak > 0.005:
        target_peak = 0.85
        gain = min(12.0, target_peak / peak)
        mic_audio = np.clip(mic_audio * gain, -1.0, 1.0)
        print(f"      Applied +{20*np.log10(gain):.1f} dB gain for clear playback")
    else:
        print("      ⚠️ Warning: Microphone input level was very low. Speak closer to the mic.")

    # Duplicate to stereo so MAX98357A speaker plays clean mic on both channels
    stereo_clean = np.column_stack([mic_audio, mic_audio])
    sf.write(clean_wav, stereo_clean, sr, subtype="PCM_16")

    print("\n>>> [4/4] PLAYING BACK YOUR VOICE THROUGH SPEAKER NOW... <<<")
    run_cmd(f"aplay -D plughw:0,0 {clean_wav}")

finally:
    print("\nRestoring jarvis.service...")
    run_cmd("systemctl --user start jarvis")
    print("Done! Voice assistant is back online.")
