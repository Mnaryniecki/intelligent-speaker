#!/usr/bin/env python3
"""
Full-Duplex I2S Audio Hardware Test for Raspberry Pi 5.
Verifies INMP441 Microphone (Input) and MAX98357A Amplifier (Output).
"""

import sys
import os
import time
import wave
import math
import subprocess
import numpy as np


def test_cards():
    print("=" * 60)
    print(" 🔍 STEP 1: ALSA Audio Hardware Detection")
    print("=" * 60)
    
    # Check capture
    print("\n[Capture Devices - arecord -l]:")
    res_cap = subprocess.run(["arecord", "-l"], capture_output=True, text=True)
    print(res_cap.stdout if res_cap.stdout else "❌ No capture hardware found!")

    # Check playback
    print("\n[Playback Devices - aplay -l]:")
    res_play = subprocess.run(["aplay", "-l"], capture_output=True, text=True)
    print(res_play.stdout if res_play.stdout else "❌ No playback hardware found!")

    if "voicehat" not in res_cap.stdout.lower() and "googlevoice" not in res_cap.stdout.lower():
        print("⚠️ Warning: Google VoiceHAT I2S overlay may not be loaded.")
        return False
    print("✅ ALSA sees the I2S sound card for both input and output!")
    return True


def test_speaker():
    print("\n" + "=" * 60)
    print(" 🔊 STEP 2: Speaker Output Test (MAX98357A)")
    print("=" * 60)
    print("Generating a 440 Hz test tone (1.5 seconds)... Listen to your speaker!")

    # Generate 1.5s 440Hz stereo sine wave WAV
    sample_rate = 48000
    duration = 1.5
    t = np.linspace(0, duration, int(sample_rate * duration), endpoint=False)
    # Sine wave scaled for 32-bit PCM
    tone = (np.sin(2 * np.pi * 440.0 * t) * 0.4 * 2147483647).astype(np.int32)
    # Interleave stereo
    stereo = np.empty((tone.size * 2,), dtype=np.int32)
    stereo[0::2] = tone
    stereo[1::2] = tone

    wav_path = "/tmp/test_tone.wav"
    with wave.open(wav_path, "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(4)  # 32-bit
        wf.setframerate(sample_rate)
        wf.writeframes(stereo.tobytes())

    # Play using aplay on hw:0,0
    ret = subprocess.run(["aplay", "-D", "hw:0,0", "-c", "2", "-r", "48000", "-f", "S32_LE", wav_path], capture_output=True, text=True)
    if ret.returncode == 0:
        print("✅ Speaker playback command finished successfully!")
        print("   Did you hear the 440Hz chime from your speaker?")
    else:
        print(f"❌ Playback error: {ret.stderr}")


def test_microphone():
    print("\n" + "=" * 60)
    print(" 🎙️ STEP 3: Microphone Input Test (INMP441)")
    print("=" * 60)
    print("Recording 4 seconds of audio from the microphone...")
    print("👉 Speak or tap the microphone NOW!")

    wav_path = "/tmp/test_mic_in.wav"
    cmd = ["arecord", "-D", "hw:0,0", "-c", "2", "-r", "48000", "-f", "S32_LE", "-d", "4", wav_path]
    ret = subprocess.run(cmd, capture_output=True, text=True)

    if ret.returncode != 0:
        print(f"❌ Recording error: {ret.stderr}")
        return False

    # Analyze audio file
    with wave.open(wav_path, "rb") as wf:
        raw = wf.readframes(wf.getnframes())
        samples = np.frombuffer(raw, dtype=np.int32)
        left = samples[0::2]
        right = samples[1::2]

    peak_left = int(np.max(np.abs(left)))
    rms_left = float(np.sqrt(np.mean(left.astype(np.float64)**2)))

    peak_right = int(np.max(np.abs(right)))
    rms_right = float(np.sqrt(np.mean(right.astype(np.float64)**2)))

    print(f"\n📊 Signal Analysis:")
    print(f"   • Left Channel  (Mic):  Peak = {peak_left:,} | RMS = {rms_left:,.1f}")
    print(f"   • Right Channel (Idle): Peak = {peak_right:,} | RMS = {rms_right:,.1f}")

    if peak_left > 5000:
        print("🎉 SUCCESS: Strong audio signal detected! Microphone is working perfectly.")
        return True
    elif peak_left > 1000:
        print("🟡 NOTICE: Weak audio signal detected. Microphone is working, speak closer.")
        return True
    else:
        print("❌ SILENCE: No sound detected. Check INMP441 wiring (VDD 3.3V, GND, SD to GPIO 20, SCK, WS).")
        return False


def test_loopback():
    print("\n" + "=" * 60)
    print(" 🔁 STEP 4: Live Loopback Test (Mic -> Speaker)")
    print("=" * 60)
    print("Recording 3 seconds from your mic, then immediately playing it through your speaker...")
    input("Press ENTER when ready to speak: ")

    wav_path = "/tmp/loopback.wav"
    subprocess.run(["arecord", "-D", "hw:0,0", "-c", "2", "-r", "48000", "-f", "S32_LE", "-d", "3", wav_path])
    print("Playing back what you just said...")
    subprocess.run(["aplay", "-D", "hw:0,0", "-c", "2", "-r", "48000", "-f", "S32_LE", wav_path])
    print("✅ Loopback test complete!")


def main():
    print("\n╔════════════════════════════════════════════════════════════╗")
    print("║     J.A.R.V.I.S. I2S HARDWARE DIAGNOSTIC SUITE (Pi 5)      ║")
    print("║          INMP441 (Mic) + MAX98357A (Speaker Amp)           ║")
    print("╚════════════════════════════════════════════════════════════╝\n")

    test_cards()
    test_speaker()
    test_microphone()
    test_loopback()


if __name__ == "__main__":
    main()
