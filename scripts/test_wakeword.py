#!/usr/bin/env python3
"""
Interactive Wake-Word & Voice Command Tester (openWakeWord + VAD + Whisper).
Monitors the microphone in real time for "Hey Jarvis", sounds an acknowledgment chime,
records the spoken query with Silero VAD, and transcribes it locally with Whisper.
"""

import sys
import time
import argparse
import queue
import numpy as np
from pathlib import Path

# Add project root to sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from src.audio.wakeword import WakeWordDetector, SpeechRecorder
from src.audio.stt import get_whisper_transcriber
from src.audio.tts import get_tts_engine
from src.router.engine import HybridRouter

try:
    import sounddevice as sd
except ImportError:
    import os
    os.system(f"{sys.executable} -m pip install sounddevice")
    import sounddevice as sd


def generate_chime(sample_rate: int = 16000, freq: float = 880.0, duration: float = 0.12) -> np.ndarray:
    """Generate a gentle acknowledgment sine beep with exponential decay."""
    t = np.linspace(0, duration, int(sample_rate * duration), endpoint=False)
    sine = np.sin(2 * np.pi * freq * t)
    envelope = np.exp(-t * 25.0)
    return (sine * envelope * 0.25).astype(np.float32)


def main():
    parser = argparse.ArgumentParser(description="Real-Time Wake-Word & VAD Tester")
    parser.add_argument("--threshold", type=float, default=0.50, help="Wake-word trigger threshold (default: 0.50)")
    parser.add_argument("--device", type=str, default=None, help="Input audio device name or index (default: system default)")
    parser.add_argument("--stt", action="store_true", default=True, help="Transcribe recorded speech with Whisper (default: True)")
    parser.add_argument("--rate", type=int, default=16000, help="Microphone sampling rate (default: 16000)")
    args = parser.parse_args()

    print("=" * 70)
    print("      🎙️  J.A.R.V.I.S. OPENWAKEWORD & VAD VOICE LOOP TESTER")
    print("=" * 70)
    print(f"Target Wake-Word : 'Hey Jarvis'")
    print(f"Trigger Threshold: {args.threshold:.2f}")
    print(f"Sampling Rate    : {args.rate} Hz")
    print(f"STT Engine       : faster-whisper (local int8/float16)")
    print("-" * 70)

    # 1. Initialize WakeWordDetector and SpeechRecorder
    print("⏳ Initializing openWakeWord ONNX engine and Silero VAD...")
    detector = WakeWordDetector(threshold=args.threshold, debounce_seconds=1.5)
    recorder = SpeechRecorder(silence_timeout_s=1.2, max_duration_s=8.0)

    if args.stt:
        print("⏳ Loading Whisper STT model...")
        stt = get_whisper_transcriber()
    else:
        stt = None

    print("⏳ Initializing HybridRouter & OmniRoute (Tier 3 Cloud)...")
    router = HybridRouter(tier_preference="cloud")
    tts = get_tts_engine()

    print("\n✅ Ready! Speak 'Hey Jarvis' into the microphone...")
    print("Press Ctrl+C to terminate.\n")

    audio_q: queue.Queue = queue.Queue()

    # Auto-detect I2S hardware device
    target_dev = None
    capture_rate = args.rate
    capture_channels = 1

    if args.device:
        try:
            target_dev = int(args.device)
        except ValueError:
            target_dev = args.device
    else:
        # Check if Google VoiceHAT I2S card is present
        try:
            devices = sd.query_devices()
            for idx, dev in enumerate(devices):
                if "voicehat" in dev["name"].lower():
                    target_dev = idx
                    capture_rate = 48000  # Hardware I2S native rate
                    capture_channels = 2
                    print(f"🎙️ Auto-detected I2S Hardware Audio Device: {dev['name']} (Index {idx})")
                    break
        except Exception:
            pass

    decimation = capture_rate // 16000 if capture_rate >= 16000 else 1
    block_size = 1280 * decimation

    # Initialize WebRTC Noise Suppression & Auto Gain Control
    try:
        from webrtc_noise_gain import AudioProcessor
        cleaner = AudioProcessor(auto_gain=15, noise_suppression=3)
        print("🛡️ Hardware Audio Processor: WebRTC Noise Suppression (Level 3) + Auto-Gain (+15 dB)")
    except Exception:
        cleaner = None

    def input_callback(indata, frames, time_info, status):
        # Extract channel 0 (Left / Mic) if multichannel
        if indata.ndim > 1:
            ch0 = indata[:, 0]
        else:
            ch0 = indata.flatten()
        
        # Decimate to 16kHz if captured at higher rate (e.g. 48kHz -> 16kHz)
        if decimation > 1:
            ch0_16k = ch0[::decimation]
        else:
            ch0_16k = ch0
            
        # Clean audio with WebRTC Noise Suppression + Auto Gain Control
        if cleaner is not None:
            pcm16 = (np.clip(ch0_16k, -1.0, 1.0) * 32767).astype(np.int16)
            raw_b = pcm16.tobytes()
            clean_b = []
            for off in range(0, len(raw_b), 320):
                sl = raw_b[off : off + 320]
                if len(sl) == 320:
                    clean_b.append(cleaner.Process10ms(sl).audio)
            clean_i16 = np.frombuffer(b"".join(clean_b), dtype=np.int16)
            ch0_16k = clean_i16.astype(np.float32) / 32768.0

        audio_q.put(ch0_16k.copy())

    chime_audio = generate_chime(sample_rate=16000)

    try:
        with sd.InputStream(
            samplerate=capture_rate,
            blocksize=block_size,
            device=target_dev,
            channels=capture_channels,
            dtype="float32",
            callback=input_callback,
        ):
            pre_roll_chunks = []
            max_pre_roll = 4  # keep ~320ms before wake word
            pending_barge_in = False

            while True:
                if not pending_barge_in:
                    chunk = audio_q.get()

                    # Maintain pre-roll buffer
                    pre_roll_chunks.append(chunk)
                    if len(pre_roll_chunks) > max_pre_roll:
                        pre_roll_chunks.pop(0)

                    # Check wake-word score
                    is_detected, name, score = detector.is_detected(chunk)

                    # Visual VU & score bar
                    bar_len = int(min(1.0, score) * 20)
                    score_bar = "█" * bar_len + "░" * (20 - bar_len)
                    sys.stdout.write(f"\r  👂 Listening... [{score_bar}] {score:5.3f}   ")
                    sys.stdout.flush()

                    if not is_detected:
                        continue

                    print(f"\n\n🚨 >>> WAKE-WORD TRIGGERED! ('{name}', confidence: {score:.3f}) <<<")
                else:
                    pending_barge_in = False

                # Immediately clear detector and purge queue
                detector.reset(cooldown_seconds=0.0)

                # Play acknowledgment chime
                try:
                    from src.audio.tts import _universal_audio_play
                    _universal_audio_play(chime_audio, 16000, blocking=True)
                except Exception:
                    pass

                # Purge any chime audio or residual wake-phrase from the queue
                time.sleep(0.05)
                while not audio_q.empty():
                    try:
                        audio_q.get_nowait()
                    except Exception:
                        break
                pre_roll_chunks.clear()

                print("🎙️ Listening to command (speak now)...")

                def stream_generator():
                    while True:
                        try:
                            yield audio_q.get(timeout=2.0)
                        except queue.Empty:
                            break

                # Record until user stops speaking
                recorded_speech = recorder.record_until_silence(
                    stream_generator(),
                    pre_roll_chunks=None,
                    on_chunk_recorded=lambda el: sys.stdout.write(f"\r  🔴 Recording: {el:4.1f}s ...   "),
                )

                # Purge any residual chunks recorded while VAD was finishing
                while not audio_q.empty():
                    try:
                        audio_q.get_nowait()
                    except Exception:
                        break

                print()
                if recorded_speech is not None:
                    duration = len(recorded_speech) / 16000
                    print(f"✅ Speech captured: {duration:.2f} seconds.")

                    if stt:
                        print("⚡ Transcribing locally with Whisper...")
                        t0 = time.perf_counter()
                        text = stt.transcribe(recorded_speech)
                        latency_ms = (time.perf_counter() - t0) * 1000.0
                        print(f"\n📝 TRANSCRIBED ({latency_ms:.0f}ms): \"{text}\"")
                        if text and text.strip() not in (".", "..", "...", "...."):
                            print("⚡ Querying OmniRoute (Tier 3 Cloud)...")
                            ctx = router.process_query(text)
                            print(f"⏱️ Total Latency: {ctx.total_latency_ms:.1f}ms [{ctx.selected_tier}]")
                            if ctx.action_dispatched and ctx.action_dispatched != "NONE":
                                print(f"⚙️ Action: {ctx.action_dispatched}")
                            if ctx.response_text:
                                print(f"🤖 Response: \"{ctx.response_text}\"\n")
                                from src.audio.tts import play_speech_with_barge_in
                                samples, sr = tts.synthesize(ctx.response_text)
                                barge_res = play_speech_with_barge_in(
                                    samples,
                                    sr,
                                    detector=detector,
                                    audio_q=audio_q,
                                    wake_threshold=0.75,
                                    allow_keyboard_interrupt=True,
                                )
                                if barge_res.get("barge_in"):
                                    # User spoke 'Hey Jarvis' during speech: immediately start next turn
                                    pending_barge_in = True
                                    continue
                            else:
                                if ctx.action_dispatched == "STOP_SPEECH":
                                    print("🤫 J.A.R.V.I.S. silenced as requested.\n")
                    else:
                        print("✅ Speech captured (STT disabled).")
                else:
                    print("⚠️ No command detected or speech was too brief.")

                # Clear queue & reset detector
                while not audio_q.empty():
                    audio_q.get_nowait()
                pre_roll_chunks.clear()
                detector.reset()
                print("-" * 50)
                print("👂 Listening for 'Hey Jarvis'...\n")

    except KeyboardInterrupt:
        print("\n\n👋 Wake-word tester stopped.")


if __name__ == "__main__":
    main()
