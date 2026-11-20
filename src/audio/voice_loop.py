"""
Autonomous Voice Loop for Hands-Free Human-Robot Interaction.
Continuously runs:
  openWakeWord ("Hey Jarvis") -> Silero VAD Recording -> Whisper STT -> Hybrid Router -> Piper TTS
Includes echo/feedback self-trigger suppression during TTS playback.
"""

import sys
import time
import queue
import logging
import numpy as np
from pathlib import Path
from typing import Optional

logger = logging.getLogger("voice_loop")


def generate_chime(sample_rate: int = 16000, freq: float = 880.0, duration: float = 0.12) -> np.ndarray:
    """Generate subtle acknowledgment tone."""
    t = np.linspace(0, duration, int(sample_rate * duration), endpoint=False)
    sine = np.sin(2 * np.pi * freq * t)
    envelope = np.exp(-t * 25.0)
    return (sine * envelope * 0.20).astype(np.float32)


def should_open_follow_up_window(ctx, router) -> bool:
    """
    Determines if J.A.R.V.I.S. should keep listening for a follow-up command
    without requiring the user to say 'Hey Jarvis' again.
    """
    if not ctx or not ctx.response_text:
        return False
    resp = ctx.response_text.strip().lower()

    # 1. Negative termination: if user or assistant said goodbye, stopped, paused, or silenced
    if getattr(ctx, "action_dispatched", None) in ("STOP_SPEECH", "MEDIA_STOP", "EMERGENCY_STOP", "LOCK_PC", "MEDIA_PAUSE"):
        return False
    if any(term in resp for term in ("goodbye", "goodnight", "bye", "silenced", "stopped", "standing by")):
        return False

    # 2. Assistant asked a question or invited confirmation/response
    if "?" in resp:
        return True
    if any(cue in resp for cue in ("confirm", "ready to proceed", "what else", "anything else", "should i", "would you like", "let me know", "which one")):
        return True

    # 3. Conversational / reasoning turns (LAN or CLOUD)
    if getattr(ctx, "selected_tier", None) in ("LAN", "CLOUD"):
        return True

    # 4. If router's active conversation history has open context
    if router and hasattr(router, "get_recent_history") and router.get_recent_history():
        return True

    return False


def run_voice_loop(
    router,
    speak: bool = True,
    device: Optional[str] = None,
    rate: int = 16000,
    threshold: float = 0.50,
):
    """
    Runs the blocking, continuous voice assistant loop.
    """
    try:
        import sounddevice as sd
    except ImportError:
        import os
        os.system(f"{sys.executable} -m pip install sounddevice")
        import sounddevice as sd

    from src.audio.wakeword import WakeWordDetector, SpeechRecorder
    from src.audio.stt import get_whisper_transcriber
    from src.audio.tts import get_tts_engine

    print("\n" + "=" * 68)
    print("      🎙️  J.A.R.V.I.S. AUTONOMOUS CONTINUOUS VOICE LOOP")
    print("=" * 68)
    print("⚡ Initializing on-device audio stack...")
    print(f"  • Wake-Word Engine : openWakeWord ('Hey Jarvis', ONNX, threshold={threshold:.2f})")
    print(f"  • VAD Engine       : Silero VAD (ONNX, 1.2s silence timeout)")
    print(f"  • Speech-To-Text   : faster-whisper (local int8/float16)")
    if speak:
        print(f"  • Text-To-Speech   : Piper Neural Voice (en_US-ryan-medium)")

    detector = WakeWordDetector(threshold=threshold, debounce_seconds=1.5)
    recorder = SpeechRecorder(silence_timeout_s=1.2, max_duration_s=8.0)
    stt = get_whisper_transcriber()
    tts = get_tts_engine() if speak else None

    audio_q: queue.Queue = queue.Queue()
    chime_audio = generate_chime(sample_rate=16000)

    # Auto-detect I2S hardware device
    target_dev = None
    capture_rate = rate
    capture_channels = 1

    if device is not None:
        try:
            target_dev = int(device)
        except ValueError:
            target_dev = device
    else:
        try:
            devices = sd.query_devices()
            for idx, dev in enumerate(devices):
                if "voicehat" in dev["name"].lower():
                    target_dev = idx
                    capture_rate = 48000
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

    print("=" * 68)
    print("👂 Listening for 'Hey Jarvis' ... (Press Ctrl+C to stop)\n")

    pre_roll_chunks = []
    max_pre_roll = 4  # keep ~320ms before wake word

    import signal

    def _sigterm_handler(signum, frame):
        raise KeyboardInterrupt

    original_sigterm = signal.getsignal(signal.SIGTERM)
    try:
        signal.signal(signal.SIGTERM, _sigterm_handler)
    except (ValueError, AttributeError):
        pass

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

                    pre_roll_chunks.append(chunk)
                    if len(pre_roll_chunks) > max_pre_roll:
                        pre_roll_chunks.pop(0)

                    is_detected, name, score = detector.is_detected(chunk)

                    # Live terminal indicator
                    bar_len = int(min(1.0, score) * 16)
                    score_bar = "█" * bar_len + "░" * (16 - bar_len)
                    sys.stdout.write(f"\r  👂 Listening... [{score_bar}] {score:5.3f}   ")
                    sys.stdout.flush()

                    if not is_detected:
                        continue

                    print(f"\n\n🚨 >>> WAKE-WORD DETECTED ('Hey Jarvis', score: {score:.3f}) <<<")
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

                # Purge chime audio and wake-phrase from queue before recording command
                time.sleep(0.05)
                while not audio_q.empty():
                    try:
                        audio_q.get_nowait()
                    except Exception:
                        break
                pre_roll_chunks.clear()

                print("🎙️ Listening to command...")

                def stream_generator():
                    while True:
                        try:
                            yield audio_q.get(timeout=2.0)
                        except queue.Empty:
                            break

                recorded_speech = recorder.record_until_silence(
                    stream_generator(),
                    pre_roll_chunks=None,
                    on_chunk_recorded=lambda el: sys.stdout.write(f"\r  🔴 Recording command: {el:4.1f}s ...   "),
                )

                # Purge any residual chunks recorded while VAD was finishing
                while not audio_q.empty():
                    try:
                        audio_q.get_nowait()
                    except Exception:
                        break

                print()
                if recorded_speech is None or len(recorded_speech) < int(16000 * 0.4):
                    print("⚠️ No command detected or speech was too brief.")
                else:
                    duration = len(recorded_speech) / 16000
                    print(f"⚡ Transcribing ({duration:.2f}s audio)...")
                    t0 = time.perf_counter()
                    user_text = stt.transcribe(recorded_speech)
                    stt_latency = (time.perf_counter() - t0) * 1000.0

                    if not user_text or user_text.strip() in (".", "..", "...", "...."):
                        print("⚠️ Unintelligible speech captured.")
                    else:
                        print(f"\n🗣️  User Query: \"{user_text}\" (STT latency: {stt_latency:.0f}ms)")

                        # Route query through Cognitive Router
                        ctx = router.process_query(user_text)

                        tier_badge = f"[{ctx.selected_tier}]"
                        print(f"⚡ Router Tier:   {tier_badge:<8} (Reason: {ctx.routing_reason})")
                        print(f"⏱️  Latency:       Total: {ctx.total_latency_ms:.2f} ms | "
                              f"Decision: {ctx.routing_latency_ms:.3f} ms | "
                              f"Execution: {ctx.inference_latency_ms:.2f} ms")
                        if ctx.action_dispatched and ctx.action_dispatched != "NONE":
                            print(f"⚙️  Action Executed: {ctx.action_dispatched}")
                        if ctx.actuator_state:
                            print(f"🕹️  Actuator State:  {ctx.actuator_state}")
                        if ctx.response_text:
                            print(f"🤖 Response:      \"{ctx.response_text}\"\n")

                            # Synthesize and speak with full barge-in monitoring
                            if speak and tts:
                                try:
                                    from src.audio.tts import play_speech_with_barge_in
                                    samples, sr = tts.synthesize(ctx.response_text)
                                    barge_res = play_speech_with_barge_in(
                                        samples,
                                        sr,
                                        detector=detector,
                                        audio_q=audio_q,
                                        wake_threshold=0.45,
                                        allow_keyboard_interrupt=True,
                                    )
                                    if barge_res.get("barge_in"):
                                        pending_barge_in = True
                                        continue
                                except Exception as tts_err:
                                    print(f"⚠️ TTS error: {tts_err}")
                        else:
                            if ctx.action_dispatched == "STOP_SPEECH":
                                print("🤫 J.A.R.V.I.S. silenced as requested.\n")

                # Follow-Up Listening Mode (no wake word required if context expects continuation)
                follow_up_active = should_open_follow_up_window(ctx, router)
                while follow_up_active:
                    time.sleep(0.12)
                    while not audio_q.empty():
                        try:
                            audio_q.get_nowait()
                        except Exception:
                            break
                    pre_roll_chunks.clear()

                    print("💬 [Follow-Up Active] Listening (no wake word needed)...")

                    def follow_up_stream():
                        while True:
                            try:
                                yield audio_q.get(timeout=2.0)
                            except queue.Empty:
                                break

                    recorded_follow_up = recorder.record_until_silence(
                        follow_up_stream(),
                        pre_roll_chunks=None,
                        initial_speech_timeout_s=4.5,
                        on_chunk_recorded=lambda el: sys.stdout.write(f"\r  🔴 Recording follow-up: {el:4.1f}s ...   "),
                    )
                    print()

                    if recorded_follow_up is None or len(recorded_follow_up) < int(16000 * 0.4):
                        print("💤 Follow-up window closed (returning to wake word).\n")
                        follow_up_active = False
                        break

                    duration = len(recorded_follow_up) / 16000
                    print(f"⚡ Transcribing follow-up ({duration:.2f}s audio)...")
                    t0 = time.perf_counter()
                    follow_up_text = stt.transcribe(recorded_follow_up)
                    stt_lat = (time.perf_counter() - t0) * 1000.0

                    if not follow_up_text or follow_up_text.strip() in (".", "..", "...", "...."):
                        print("💤 Silence/noise captured. Follow-up window closed.\n")
                        follow_up_active = False
                        break

                    print(f"\n🗣️  User Follow-up: \"{follow_up_text}\" (STT latency: {stt_lat:.0f}ms)")

                    # Check for explicit conversation termination words
                    lower_f = follow_up_text.strip().lower()
                    if lower_f in ("no", "nevermind", "nothing", "stop", "cancel", "that's all", "thats all", "thank you", "thanks", "i'm good", "im good"):
                        print("🤖 Response:      \"Understood.\"\n")
                        if speak and tts:
                            try:
                                samples, sr = tts.synthesize("Understood.")
                                play_speech_with_barge_in(samples, sr, detector=detector, audio_q=audio_q)
                            except Exception:
                                pass
                        follow_up_active = False
                        break

                    # Process follow-up query in context!
                    ctx = router.process_query(follow_up_text)

                    tier_badge = f"[{ctx.selected_tier}]"
                    print(f"⚡ Router Tier:   {tier_badge:<8} (Reason: {ctx.routing_reason})")
                    print(f"⏱️  Latency:       Total: {ctx.total_latency_ms:.2f} ms | "
                          f"Decision: {ctx.routing_latency_ms:.3f} ms | "
                          f"Execution: {ctx.inference_latency_ms:.2f} ms")
                    if ctx.action_dispatched and ctx.action_dispatched != "NONE":
                        print(f"⚙️  Action Executed: {ctx.action_dispatched}")
                    if ctx.actuator_state:
                        print(f"🕹️  Actuator State:  {ctx.actuator_state}")
                    if ctx.response_text:
                        print(f"🤖 Response:      \"{ctx.response_text}\"\n")
                        if speak and tts:
                            try:
                                samples, sr = tts.synthesize(ctx.response_text)
                                barge_res = play_speech_with_barge_in(
                                    samples,
                                    sr,
                                    detector=detector,
                                    audio_q=audio_q,
                                    wake_threshold=0.45,
                                    allow_keyboard_interrupt=True,
                                )
                                if barge_res.get("barge_in"):
                                    pending_barge_in = True
                                    follow_up_active = False
                                    break
                            except Exception as e:
                                print(f"⚠️ TTS error: {e}")

                    follow_up_active = should_open_follow_up_window(ctx, router)

                # Purge buffer and cooldown to prevent hearing self
                time.sleep(0.1)
                while not audio_q.empty():
                    audio_q.get_nowait()
                pre_roll_chunks.clear()
                detector.reset()
                print("-" * 50)
                print("👂 Listening for 'Hey Jarvis'...\n")

    except KeyboardInterrupt:
        print("\n\n👋 Voice loop stopped.")
    finally:
        try:
            signal.signal(signal.SIGTERM, original_sigterm)
        except (ValueError, AttributeError):
            pass
        try:
            from src.audio.tts import stop_speaking
            stop_speaking()
        except Exception:
            pass
