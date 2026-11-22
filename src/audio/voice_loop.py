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

# Patch PyAV 14+ compatibility where metadata_errors was removed from av.open
try:
    import av
    _orig_av_open = av.open

    def _safe_av_open(*args, **kwargs):
        try:
            return _orig_av_open(*args, **kwargs)
        except TypeError as e:
            if "metadata_errors" in str(e):
                kwargs.pop("metadata_errors", None)
                return _orig_av_open(*args, **kwargs)
            raise

    av.open = _safe_av_open
except ImportError:
    pass

logger = logging.getLogger("voice_loop")


def generate_wake_chime(sample_rate: int = 16000) -> np.ndarray:
    """Crisp two-tone rising chime (F5 -> A5, 698Hz -> 880Hz) to signal wake-word detection."""
    dur1, dur2 = 0.08, 0.12
    t1 = np.linspace(0, dur1, int(sample_rate * dur1), endpoint=False)
    t2 = np.linspace(0, dur2, int(sample_rate * dur2), endpoint=False)
    s1 = np.sin(2 * np.pi * 698.46 * t1) * np.exp(-t1 * 12.0)
    s2 = np.sin(2 * np.pi * 880.00 * t2) * np.exp(-t2 * 10.0)
    chime = np.concatenate([s1, s2]) * 0.65
    return chime.astype(np.float32)


def generate_processing_chime(sample_rate: int = 16000) -> np.ndarray:
    """Subtle single-tone click/blip (587Hz, 45ms) to signal recording finished and processing started."""
    dur = 0.045
    t = np.linspace(0, dur, int(sample_rate * dur), endpoint=False)
    s = np.sin(2 * np.pi * 587.33 * t) * np.exp(-t * 40.0) * 0.40
    return s.astype(np.float32)


def generate_followup_start_chime(sample_rate: int = 16000) -> np.ndarray:
    """Soft high double-ping (G5 -> C6) indicating microphone is listening without wake word."""
    dur = 0.045
    t = np.linspace(0, dur, int(sample_rate * dur), endpoint=False)
    s1 = np.sin(2 * np.pi * 783.99 * t) * np.exp(-t * 25.0)
    s2 = np.sin(2 * np.pi * 1046.50 * t) * np.exp(-t * 20.0)
    return (np.concatenate([s1, s2]) * 0.35).astype(np.float32)


def generate_followup_end_chime(sample_rate: int = 16000) -> np.ndarray:
    """Soft descending tone (C6 -> G5) indicating microphone follow-up window closed."""
    dur = 0.05
    t = np.linspace(0, dur, int(sample_rate * dur), endpoint=False)
    s1 = np.sin(2 * np.pi * 1046.50 * t) * np.exp(-t * 25.0)
    s2 = np.sin(2 * np.pi * 783.99 * t) * np.exp(-t * 20.0)
    return (np.concatenate([s1, s2]) * 0.28).astype(np.float32)


def _is_self_echo_transcript(transcript: str, last_response: str) -> bool:
    """
    Guards against residual speaker/TV echo leaking into the follow-up window right after
    Jarvis finishes speaking. Returns True if most words in a short transcript match the
    just-spoken assistant reply.
    """
    import re
    if not transcript or not last_response:
        return False
    t_words = re.findall(r"[a-z0-9']+", transcript.lower())
    r_words = re.findall(r"[a-z0-9']+", last_response.lower())
    if not t_words or not r_words:
        return False
    if len(t_words) <= 10:
        r_tail = set(r_words[-24:])
        overlap = sum(1 for w in t_words if w in r_tail or any(w in rw for rw in r_tail if len(w) >= 3)) / len(t_words)
        if overlap >= 0.70 and len(t_words) >= 2:
            return True
    return False


def should_open_follow_up_window(ctx, router) -> bool:
    """
    Determines if J.A.R.V.I.S. should keep listening for a natural Gemini-Live-style
    follow-up turn without requiring the user to say 'Hey Jarvis' again.
    """
    if not ctx or not ctx.response_text:
        return False

    # 0a. Active confirmation prompt (e.g. Raspberry Pi shutdown/reboot) ALWAYS keeps live mic open
    if router is not None and hasattr(router, "has_pending_confirmation") and router.has_pending_confirmation():
        return True

    # 0. Explicit semantic conclusion signaled by the LLM ([END_CHAT])
    if getattr(ctx, "end_conversation", False):
        return False

    resp = ctx.response_text.strip().lower()
    user_q = (getattr(ctx, "transcription", "") or "").strip().lower()

    # 1. Closed discrete actions that should NEVER keep the mic open
    closed_actions = (
        "STOP_SPEECH", "MEDIA_STOP", "EMERGENCY_STOP", "LOCK_PC", "MEDIA_PAUSE",
        "SET_VOLUME", "VOLUME_UP", "VOLUME_DOWN", "SET_AUDIO_OUTPUT", "CALIBRATE_AUDIO_DELAY",
        "SET_LAN_REASONING", "SET_SERVO_ANGLE", "MOVE_CARTESIAN", "SET_GRIPPER",
        "SYSTEM_PING", "RING_DEVICE", "PLAY_PLAYLIST", "play_playlist",
        "MEDIA_PLAY", "play_music", "play_user_favorites", "SLEEP_MODE"
    )
    if getattr(ctx, "action_dispatched", None) in closed_actions or getattr(router, "is_sleeping", False):
        return False

    # 2. User explicitly wrapping up / telling Jarvis to idle, chill, or giving a terse closing dismissal
    clean_uq = user_q.strip(" .,!?;:\"'")
    terse_closers = {
        "sure", "ok", "okay", "alright", "fine", "cool", "whatever", "fair enough",
        "nice", "right", "got it", "understood", "noted", "yeah", "yep", "yup", "k",
        "you done", "we're done", "were done", "done"
    }
    if clean_uq in terse_closers and "?" not in resp:
        return False

    user_wrap_cues = (
        "just chill", "chill out", "go to sleep", "back to sleep", "stand down",
        "stand by", "that's all", "thats all", "that's it", "thats it",
        "we're good", "were good", "i'm good", "im good", "all good",
        "never mind", "nevermind", "nothing else", "leave it", "goodbye", "goodnight", "bye"
    )
    if any(cue in user_q for cue in user_wrap_cues) and "?" not in resp:
        return False

    # 3. Spoken completion or wind-down phrases from Jarvis
    termination_cues = (
        "goodbye", "goodnight", "bye", "silenced", "standing by",
        "volume set", "gripper", "playing", "started playback", "audio output switched",
        "idle quietly", "i'll idle", "until you need", "whenever you need",
        "call me if", "just call", "let you be", "take it easy", "catch you later",
        "stand by", "resting quietly", "here if you need"
    )
    if any(term in resp for term in termination_cues) and "?" not in resp:
        return False

    # 4. Conversational Tier 2 (LAN) and Tier 3 (CLOUD) replies stay in live chat mode automatically
    if getattr(ctx, "selected_tier", None) in ("CLOUD", "LAN") and getattr(ctx, "action_dispatched", None) in (None, "", "NONE"):
        return True

    # 5. Explicit questions or requests for clarification/confirmation ALWAYS open follow-up
    if "?" in resp:
        return True
    if any(cue in resp for cue in ("confirm", "ready to proceed", "what else", "anything else", "should i", "would you like", "let me know", "which one", "try again")):
        return True

    return False


def run_voice_loop(
    router,
    speak: bool = True,
    device: Optional[str] = None,
    rate: int = 16000,
    threshold: Optional[float] = None,
):
    """
    Runs the blocking, continuous voice assistant loop.
    """
    try:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(line_buffering=True)
    except Exception:
        pass
    try:
        import sounddevice as sd
    except ImportError:
        import os
        os.system(f"{sys.executable} -m pip install sounddevice")
        import sounddevice as sd

    from src.audio.wakeword import WakeWordDetector, SpeechRecorder
    from src.audio.stt import get_whisper_transcriber
    from src.audio.tts import get_tts_engine
    from src.services.tuning_config import get_tuning_config

    tuning = get_tuning_config()
    if threshold is None:
        threshold = float(tuning.get("wake_word", "threshold", 0.25))
    silence_timeout_s = float(tuning.get("vad_and_conversation", "silence_timeout_s", 1.10))
    max_speech_s = float(tuning.get("vad_and_conversation", "max_speech_s", 25.0))
    vad_speech_thr = float(tuning.get("vad_and_conversation", "vad_speech_threshold", 0.30))
    debounce_s = float(tuning.get("wake_word", "debounce_seconds", 1.5))

    print("\n" + "=" * 68)
    print("      🎙️  J.A.R.V.I.S. AUTONOMOUS CONTINUOUS VOICE LOOP")
    print("=" * 68)
    print("⚡ Initializing on-device audio stack...")
    print(f"  • Wake-Word Engine : openWakeWord ('Hey Jarvis', ONNX, threshold={threshold:.2f})")
    print(f"  • VAD Engine       : Silero VAD (ONNX, {silence_timeout_s:.2f}s silence timeout, max {max_speech_s:.0f}s speech, threshold={vad_speech_thr:.2f})")
    print(f"  • Speech-To-Text   : faster-whisper (local int8/float16)")
    if speak:
        print(f"  • Text-To-Speech   : Piper Neural Voice (en_US-ryan-medium)")

    detector = WakeWordDetector(threshold=threshold, debounce_seconds=debounce_s)
    recorder = SpeechRecorder(silence_timeout_s=silence_timeout_s, max_duration_s=max_speech_s, vad_speech_threshold=vad_speech_thr)
    stt = get_whisper_transcriber()
    tts = get_tts_engine() if speak else None

    audio_q: queue.Queue = queue.Queue(maxsize=64)
    raw_audio_q: queue.Queue = queue.Queue(maxsize=64)
    try:
        from src.audio.aec import register_raw_audio_queue
        register_raw_audio_queue(raw_audio_q)
    except Exception:
        pass
    wake_chime = generate_wake_chime(sample_rate=16000)
    processing_chime = generate_processing_chime(sample_rate=16000)
    followup_start_chime = generate_followup_start_chime(sample_rate=16000)
    followup_end_chime = generate_followup_end_chime(sample_rate=16000)
    if router is not None:
        router.voice_state = "IDLE"
        router.wake_detector = detector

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
        cleaner = AudioProcessor(auto_gain=20, noise_suppression=1)
        wake_aec_cleaner = AudioProcessor(auto_gain=20, noise_suppression=1)
        print("🛡️ Hardware Audio Processor: WebRTC Noise Suppression (Level 1) + Auto-Gain (+20 dB)")
    except Exception:
        cleaner = None
        wake_aec_cleaner = None

    # Initialize Smooth Sidechain Music Ducking & Continuous Music AEC (Pi HdmiMix bus)
    from src.audio.ducking import MusicDuckController
    from src.audio.aec import ContinuousMusicAEC

    music_duck = MusicDuckController(duck_level_pct=16, full_level_pct=100)
    if music_duck.is_available():
        music_duck.restore(duration_s=0.0, blocking=True)
        print("🎚️ Sidechain Music Ducking active (MusicDuck smooth fade 100% -> 5% -> 100%)")

    music_aec = ContinuousMusicAEC(tap_device="hdmi_tap")
    if music_aec.start():
        print("🎧 Continuous Music Echo Cancellation active (hdmi_tap -> SpeexDSP 256ms MDF)")
    else:
        music_aec = None

    latest_raw_rms = [0.0]
    wake_raw_q: queue.Queue = queue.Queue(maxsize=32)

    def _clean_for_wake(samples_16k: np.ndarray, proc) -> np.ndarray:
        out = samples_16k
        if proc is not None:
            pcm16 = (np.clip(out, -1.0, 1.0) * 32767).astype(np.int16)
            raw_b = pcm16.tobytes()
            clean_b = []
            for off in range(0, len(raw_b), 320):
                sl = raw_b[off : off + 320]
                if len(sl) == 320:
                    clean_b.append(proc.Process10ms(sl).audio)
            if clean_b:
                clean_i16 = np.frombuffer(b"".join(clean_b), dtype=np.int16)
                out = clean_i16.astype(np.float32) / 32768.0
        return np.clip(out * 1.35, -1.0, 1.0)

    def input_callback(indata, frames, time_info, status):
        # Extract channel 0 (Left / Mic) if multichannel
        if indata.ndim > 1:
            ch0 = indata[:, 0]
        else:
            ch0 = indata.flatten()

        if decimation > 1:
            # Keep crisp direct decimation for wake-word/STT consonants; use anti-aliased average for raw AEC
            ch0_16k = ch0[::decimation]
            trim = (len(ch0) // decimation) * decimation
            raw_frame = ch0[:trim].reshape(-1, decimation).mean(axis=1).astype(np.float32)
        else:
            ch0_16k = ch0
            raw_frame = ch0_16k.copy()

        # Capture true pre-AGC raw 16kHz frame for Real-Time SpeexDSP Acoustic Echo Cancellation
        latest_raw_rms[0] = float(np.sqrt(np.mean(np.square(raw_frame)))) if len(raw_frame) > 0 else 0.0
        for q_raw in (raw_audio_q, wake_raw_q):
            try:
                q_raw.put_nowait(raw_frame)
            except queue.Full:
                try:
                    q_raw.get_nowait()
                    q_raw.put_nowait(raw_frame)
                except Exception:
                    pass

        # Clean audio with WebRTC Noise Suppression + Auto Gain Control
        ch0_16k = _clean_for_wake(ch0_16k, cleaner)

        try:
            audio_q.put_nowait(ch0_16k.copy())
        except queue.Full:
            try:
                audio_q.get_nowait()
                audio_q.put_nowait(ch0_16k.copy())
            except Exception:
                pass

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
            pending_speech_barge_in = False
            pending_barge_pre_roll = None
            last_nearmiss_log = 0.0
            chunks_processed = 0
            recent_max_score = 0.0
            last_tel_update = time.time()

            while True:
                if not pending_barge_in:
                    chunk = audio_q.get()
                    raw_chunk = None
                    try:
                        while not wake_raw_q.empty():
                            raw_chunk = wake_raw_q.get_nowait()
                    except Exception:
                        pass
                    chunks_processed += 1

                    wake_chunk = chunk
                    if music_aec is not None and raw_chunk is not None:
                        try:
                            aec_raw = music_aec.process_mic_chunk(raw_chunk)
                            if aec_raw is not None:
                                wake_chunk = _clean_for_wake(aec_raw, wake_aec_cleaner)
                        except Exception as exc:
                            logger.debug(f"Continuous music AEC frame error: {exc}")

                    pre_roll_chunks.append(wake_chunk)
                    if len(pre_roll_chunks) > max_pre_roll:
                        pre_roll_chunks.pop(0)

                    is_detected, name, score = detector.is_detected(wake_chunk)
                    if score > recent_max_score:
                        recent_max_score = score

                    now_t = time.time()
                    if router is not None and (now_t - last_tel_update) >= 1.0:
                        # Hot-reload wake-word threshold from config/tuning.yaml if modified on disk
                        detector.threshold = float(tuning.get("wake_word", "threshold", detector.threshold))
                        clean_rms_now = float(np.sqrt(np.mean(np.square(wake_chunk)))) if len(wake_chunk) > 0 else 0.0
                        tel = {
                            "raw_rms": round(latest_raw_rms[0], 5),
                            "clean_rms": round(clean_rms_now, 5),
                            "recent_wake_score": round(recent_max_score, 4),
                            "threshold": round(detector.threshold, 2),
                            "sleep_wake_threshold": round(float(tuning.get("wake_word", "sleep_wake_threshold", 0.55)), 2),
                            "sleep_min_raw_rms": round(float(tuning.get("wake_word", "sleep_min_raw_rms", 0.0018)), 5),
                            "chunks_processed": chunks_processed,
                            "updated_at": round(now_t, 1),
                        }
                        if music_aec is not None:
                            tel.update(music_aec.get_telemetry())
                        router.mic_telemetry = tel
                        recent_max_score = 0.0
                        last_tel_update = now_t

                    # Live terminal indicator (TTY only to prevent flooding journal logs)
                    nearmiss_thr = float(tuning.get("wake_word", "nearmiss_log_threshold", 0.08))
                    if sys.stdout.isatty():
                        bar_len = int(min(1.0, score) * 16)
                        score_bar = "█" * bar_len + "░" * (16 - bar_len)
                        sys.stdout.write(f"\r  👂 Listening... [{score_bar}] {score:5.3f}   ")
                        sys.stdout.flush()
                    elif not is_detected and score >= nearmiss_thr and (now_t - last_nearmiss_log) >= 1.5:
                        last_nearmiss_log = now_t
                        extra = ""
                        if music_aec is not None and music_aec.get_telemetry().get("music_aec_active"):
                            mt = music_aec.get_telemetry()
                            extra = f", music_erle: {mt['music_erle_db']:.1f}dB"
                        print(f"  🔎 Wake-word near-miss (score: {score:.3f}, threshold: {detector.threshold:.2f}, raw_rms: {latest_raw_rms[0]:.4f}{extra})")

                    if not is_detected:
                        continue

                    # While in deep Sleep Mode, require confident wake-word score and real acoustic
                    # voice energy from config/tuning.yaml so faint ambient noise spikes never wake the TV at night.
                    if router is not None and getattr(router, "is_sleeping", False):
                        sleep_thr = float(tuning.get("wake_word", "sleep_wake_threshold", 0.55))
                        sleep_rms = float(tuning.get("wake_word", "sleep_min_raw_rms", 0.0018))
                        if score < sleep_thr or latest_raw_rms[0] < sleep_rms:
                            print(
                                f"  💤 [Sleep Guard] Ignored weak wake-word spike while sleeping "
                                f"(score: {score:.3f} < {sleep_thr:.2f} or raw_rms: {latest_raw_rms[0]:.4f} < {sleep_rms:.4f})"
                            )
                            detector.reset(cooldown_seconds=0.5)
                            continue

                    print(f"\n\n🚨 >>> WAKE-WORD DETECTED ('Hey Jarvis', score: {score:.3f}) <<<")
                else:
                    pending_barge_in = False

                was_sleeping = bool(router is not None and getattr(router, "is_sleeping", False))
                if was_sleeping:
                    print("🌅 >>> WAKING J.A.R.V.I.S. FROM SLEEP MODE (spinning up Pi + Host PC services) <<<")
                    try:
                        router.wake_from_sleep_mode()
                    except Exception as wake_err:
                        logger.warning(f"Failed to wake from sleep mode: {wake_err}")

                is_live_speech_interrupt = pending_speech_barge_in
                captured_barge_pre_roll = pending_barge_pre_roll
                pending_speech_barge_in = False
                pending_barge_pre_roll = None

                # Smooth Sidechain Music Ducking:
                # On Pi with `MusicDuck` softvol bus, smoothly fade music 100% -> ~5% background bed
                # while J.A.R.V.I.S. listens & speaks at full 100% volume on `hdmi_tv` (zero hard cuts!).
                # Fallback when `MusicDuck` is unavailable: pause/resume active media service.
                was_music_playing = False
                if music_duck.is_available():
                    if not music_duck.is_ducked:
                        print("🎚️ Smoothly fading music down to 5% background bed...")
                        music_duck.duck(duration_s=0.42, blocking=False)
                elif router and hasattr(router, "services") and hasattr(router.services, "media"):
                    try:
                        m_stat = router.services.media.get_status()
                        if m_stat.get("status") in ("PLAYING", "playing"):
                            was_music_playing = True
                            print("🎵 Ducking music playback for voice interaction...")
                            router.services.media.pause()
                    except Exception as e:
                        logger.debug(f"Failed to duck music playback: {e}")

                # Immediately clear detector
                detector.reset(cooldown_seconds=0.0)

                # Update state to LISTENING
                if router is not None:
                    router.voice_state = "LISTENING"

                if not is_live_speech_interrupt:
                    # Play acknowledgment chime only on wake-word trigger (skip during live speech interruption!)
                    try:
                        from src.audio.tts import _universal_audio_play
                        _universal_audio_play(wake_chime, 16000, blocking=True, volume_scale=1.0)
                    except Exception:
                        pass

                    # Wait briefly for chime tail & smooth music fade-out to settle before VAD opens
                    time.sleep(0.12 if music_duck.is_available() else 0.05)
                    while not audio_q.empty():
                        try:
                            audio_q.get_nowait()
                        except Exception:
                            break
                    while not wake_raw_q.empty():
                        try:
                            wake_raw_q.get_nowait()
                        except Exception:
                            break
                    pre_roll_chunks.clear()
                    print("🎙️ Listening to command...")
                else:
                    print("🎙️ Capturing live interruption...")

                def stream_generator():
                    while True:
                        try:
                            yield audio_q.get(timeout=2.0)
                        except queue.Empty:
                            break

                recorded_speech = recorder.record_until_silence(
                    stream_generator(),
                    pre_roll_chunks=captured_barge_pre_roll if is_live_speech_interrupt else None,
                    speech_already_started=is_live_speech_interrupt,
                    on_chunk_recorded=(lambda el: sys.stdout.write(f"\r  🔴 Recording command: {el:4.1f}s ...   ")) if sys.stdout.isatty() else None,
                )

                # Purge any residual chunks recorded while VAD was finishing
                while not audio_q.empty():
                    try:
                        audio_q.get_nowait()
                    except Exception:
                        break

                print()

                # Play subtle processing blip to signal mic closed and reasoning started
                try:
                    from src.audio.tts import _universal_audio_play
                    _universal_audio_play(processing_chime, 16000, blocking=False, volume_scale=1.0)
                except Exception:
                    pass
                if router is not None:
                    router.voice_state = "PROCESSING"

                prev_response_text = getattr(router, "last_response_text", "") if router is not None else ""
                ctx = None

                if recorded_speech is None or len(recorded_speech) < int(16000 * 0.4):
                    if was_sleeping:
                        wake_reply = "I'm awake. Spinning up all Raspberry Pi and workstation services now."
                        print(f"🤖 Response:      \"{wake_reply}\"\n")
                        if router is not None:
                            router.last_query_text = "Hey Jarvis"
                            router.last_response_text = wake_reply
                            router.last_tier = "EDGE"
                        if speak and tts:
                            if router is not None:
                                router.voice_state = "SPEAKING"
                            try:
                                from src.audio.tts import speak_streaming_with_barge_in
                                from src.services.language_manager import get_language_manager
                                speak_streaming_with_barge_in(
                                    tts,
                                    wake_reply,
                                    detector=detector,
                                    audio_q=audio_q,
                                    raw_audio_q=raw_audio_q,
                                    vad=recorder.vad,
                                    wake_threshold=0.30,
                                    allow_keyboard_interrupt=True,
                                    enable_speech_barge_in=True,
                                    raw_rms_getter=lambda: latest_raw_rms[0],
                                    stt=stt,
                                    barge_in_keywords=get_language_manager().get_active_barge_in_keywords(),
                                )
                            except Exception as tts_err:
                                print(f"⚠️ TTS error: {tts_err}")
                    else:
                        print("⚠️ No command detected or speech was too brief.")
                    if router is not None:
                        router.voice_state = "IDLE"
                else:
                    duration = len(recorded_speech) / 16000
                    print(f"⚡ Transcribing ({duration:.2f}s audio)...")
                    t0 = time.perf_counter()
                    user_text = stt.transcribe(recorded_speech)
                    stt_latency = (time.perf_counter() - t0) * 1000.0

                    if not user_text or user_text.strip() in (".", "..", "...", "...."):
                        if was_sleeping:
                            wake_reply = "I'm awake. Spinning up all Raspberry Pi and workstation services now."
                            print(f"🤖 Response:      \"{wake_reply}\"\n")
                            if router is not None:
                                router.last_query_text = "Hey Jarvis"
                                router.last_response_text = wake_reply
                                router.last_tier = "EDGE"
                            if speak and tts:
                                if router is not None:
                                    router.voice_state = "SPEAKING"
                                try:
                                    from src.audio.tts import speak_streaming_with_barge_in
                                    from src.services.language_manager import get_language_manager
                                    speak_streaming_with_barge_in(
                                        tts,
                                        wake_reply,
                                        detector=detector,
                                        audio_q=audio_q,
                                        raw_audio_q=raw_audio_q,
                                        vad=recorder.vad,
                                        wake_threshold=0.30,
                                        allow_keyboard_interrupt=True,
                                        enable_speech_barge_in=True,
                                        raw_rms_getter=lambda: latest_raw_rms[0],
                                        stt=stt,
                                        barge_in_keywords=get_language_manager().get_active_barge_in_keywords(),
                                    )
                                except Exception as tts_err:
                                    print(f"⚠️ TTS error: {tts_err}")
                        else:
                            print("⚠️ Unintelligible speech captured.")
                        if router is not None:
                            router.voice_state = "IDLE"
                    elif is_live_speech_interrupt and _is_self_echo_transcript(user_text, prev_response_text):
                        print(f"🛡️ Discarded residual self-echo interruption: \"{user_text}\"")
                        if router is not None:
                            router.voice_state = "IDLE"
                    else:
                        print(f"\n🗣️  User Query: \"{user_text}\" (STT latency: {stt_latency:.0f}ms)")
                        if router is not None:
                            router.last_query_text = user_text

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
                                if router is not None:
                                    router.voice_state = "SPEAKING"
                                try:
                                    from src.audio.tts import speak_streaming_with_barge_in
                                    from src.services.language_manager import get_language_manager
                                    barge_res = speak_streaming_with_barge_in(
                                        tts,
                                        ctx.response_text,
                                        detector=detector,
                                        audio_q=audio_q,
                                        raw_audio_q=raw_audio_q,
                                        vad=recorder.vad,
                                        wake_threshold=0.30,
                                        allow_keyboard_interrupt=True,
                                        enable_speech_barge_in=True,
                                        raw_rms_getter=lambda: latest_raw_rms[0],
                                        stt=stt,
                                        barge_in_keywords=get_language_manager().get_active_barge_in_keywords(),
                                    )
                                    if barge_res.get("stop_only"):
                                        ctx = None
                                        continue
                                    if barge_res.get("barge_in"):
                                        if router is not None and hasattr(router, "run_post_speech_action"):
                                            router.run_post_speech_action(ctx, drain_delay_s=0.0)
                                        pending_barge_in = True
                                        pending_speech_barge_in = bool(barge_res.get("speech_barge_in"))
                                        pending_barge_pre_roll = barge_res.get("pre_roll")
                                        continue
                                except Exception as tts_err:
                                    print(f"⚠️ TTS error: {tts_err}")
                            if router is not None and hasattr(router, "run_post_speech_action"):
                                post_res = router.run_post_speech_action(ctx)
                                if post_res:
                                    print(f"⚡ Post-speech action executed: {post_res.get('message', post_res)}")
                        else:
                            if ctx.action_dispatched == "STOP_SPEECH":
                                print("🤫 J.A.R.V.I.S. silenced as requested.\n")

                        # If user commanded to stop or pause music, do not auto-resume
                        if ctx.action_dispatched in ("MEDIA_PAUSE", "MEDIA_STOP", "STOP_SPEECH") or (
                            hasattr(ctx, "selected_intent") and ctx.selected_intent in ("MEDIA_PAUSE", "MEDIA_STOP")
                        ):
                            was_music_playing = False

                if router is not None:
                    router.voice_state = "SLEEPING" if getattr(router, "is_sleeping", False) else "IDLE"

                # Continuous Live Voice Chat Mode (Gemini Live style: keeps listening seamlessly)
                follow_up_active = should_open_follow_up_window(ctx, router)
                live_chat_timeout_s = 6.5
                while follow_up_active:
                    # Wait for speaker/HDMI TV acoustic tail to decay before opening live mic
                    try:
                        from src.audio.tts import get_audio_output
                        tail_wait = 0.28 if get_audio_output() == "tv" else 0.16
                    except Exception:
                        tail_wait = 0.18
                    time.sleep(tail_wait)
                    while not audio_q.empty():
                        try:
                            audio_q.get_nowait()
                        except Exception:
                            break
                    pre_roll_chunks.clear()

                    print("💬 [Live Chat Active] Listening (no wake word needed)...")
                    if router is not None:
                        router.voice_state = "LISTENING"

                    def follow_up_stream():
                        while True:
                            try:
                                yield audio_q.get(timeout=2.0)
                            except queue.Empty:
                                break

                    recorded_follow_up = recorder.record_until_silence(
                        follow_up_stream(),
                        pre_roll_chunks=None,
                        initial_speech_timeout_s=live_chat_timeout_s,
                        on_chunk_recorded=(lambda el: sys.stdout.write(f"\r  🔴 Recording live turn: {el:4.1f}s ...   ")) if sys.stdout.isatty() else None,
                    )
                    print()

                    if recorded_follow_up is None or len(recorded_follow_up) < int(16000 * 0.4):
                        print("💤 Live chat window closed (returning to wake word).\n")
                        if router is not None and hasattr(router, "clear_pending_confirmation"):
                            router.clear_pending_confirmation()
                        try:
                            from src.audio.tts import _universal_audio_play
                            _universal_audio_play(followup_end_chime, 16000, blocking=False, volume_scale=1.0)
                        except Exception:
                            pass
                        if router is not None:
                            router.voice_state = "IDLE"
                        follow_up_active = False
                        break

                    if router is not None:
                        router.voice_state = "PROCESSING"

                    duration = len(recorded_follow_up) / 16000
                    print(f"⚡ Transcribing follow-up ({duration:.2f}s audio)...")
                    t0 = time.perf_counter()
                    follow_up_text = stt.transcribe(recorded_follow_up)
                    stt_lat = (time.perf_counter() - t0) * 1000.0

                    if not follow_up_text or follow_up_text.strip() in (".", "..", "...", "...."):
                        print("💤 Silence/noise captured. Live chat window closed.\n")
                        if router is not None:
                            router.voice_state = "IDLE"
                        follow_up_active = False
                        break

                    # Self-echo transcript guard: discard residual tail of Jarvis's own voice
                    if ctx and _is_self_echo_transcript(follow_up_text, getattr(ctx, "response_text", "")):
                        print(f"🛡️ Discarded residual self-echo: \"{follow_up_text}\"")
                        continue

                    print(f"\n🗣️  User Follow-up: \"{follow_up_text}\" (STT latency: {stt_lat:.0f}ms)")
                    if router is not None:
                        router.last_query_text = follow_up_text

                    # Check for explicit conversation termination words
                    lower_f = follow_up_text.strip().lower()
                    if any(w in lower_f for w in ("conversation", "chat mode", "keep talking", "let's chat", "lets chat")):
                        live_chat_timeout_s = 10.0

                    has_pending_confirm = bool(
                        router is not None and hasattr(router, "has_pending_confirmation") and router.has_pending_confirmation()
                    )
                    if not has_pending_confirm and lower_f in ("no", "nevermind", "nothing", "stop", "cancel", "that's all", "thats all", "thank you", "thanks", "i'm good", "im good", "goodbye", "bye", "stop listening", "end conversation"):
                        print("🤖 Response:      \"Understood.\"\n")
                        if speak and tts:
                            if router is not None:
                                router.voice_state = "SPEAKING"
                            try:
                                samples, sr = tts.synthesize("Understood.")
                                play_speech_with_barge_in(samples, sr, detector=detector, audio_q=audio_q, vad=recorder.vad, enable_speech_barge_in=False)
                            except Exception:
                                pass
                        try:
                            from src.audio.tts import _universal_audio_play
                            _universal_audio_play(followup_end_chime, 16000, blocking=False, volume_scale=1.0)
                        except Exception:
                            pass
                        if router is not None:
                            router.voice_state = "IDLE"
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
                            if router is not None:
                                router.voice_state = "SPEAKING"
                            try:
                                from src.audio.tts import speak_streaming_with_barge_in
                                from src.services.language_manager import get_language_manager
                                barge_res = speak_streaming_with_barge_in(
                                    tts,
                                    ctx.response_text,
                                    detector=detector,
                                    audio_q=audio_q,
                                    raw_audio_q=raw_audio_q,
                                    vad=recorder.vad,
                                    wake_threshold=0.30,
                                    allow_keyboard_interrupt=True,
                                    enable_speech_barge_in=True,
                                    raw_rms_getter=lambda: latest_raw_rms[0],
                                    stt=stt,
                                    barge_in_keywords=get_language_manager().get_active_barge_in_keywords(),
                                )
                                if barge_res.get("stop_only"):
                                    follow_up_active = False
                                    break
                                if barge_res.get("barge_in"):
                                    if router is not None and hasattr(router, "run_post_speech_action"):
                                        router.run_post_speech_action(ctx, drain_delay_s=0.0)
                                    pending_barge_in = True
                                    pending_speech_barge_in = bool(barge_res.get("speech_barge_in"))
                                    pending_barge_pre_roll = barge_res.get("pre_roll")
                                    follow_up_active = False
                                    break
                            except Exception as e:
                                print(f"⚠️ TTS error: {e}")
                        if router is not None and hasattr(router, "run_post_speech_action"):
                            post_res = router.run_post_speech_action(ctx)
                            if post_res:
                                print(f"⚡ Post-speech action executed: {post_res.get('message', post_res)}")

                    follow_up_active = should_open_follow_up_window(ctx, router)
                    if not follow_up_active:
                        try:
                            from src.audio.tts import _universal_audio_play
                            _universal_audio_play(followup_end_chime, 16000, blocking=False, volume_scale=1.0)
                        except Exception:
                            pass
                        if router is not None:
                            router.voice_state = "IDLE"

                # Smoothly fade music back up to 100% (or resume if paused on non-MusicDuck platforms)
                if music_duck.is_available() and music_duck.is_ducked:
                    print("🎚️ Smoothly fading music back up to 100%...")
                    music_duck.restore(duration_s=1.15, blocking=False)
                elif was_music_playing and router and hasattr(router, "services") and hasattr(router.services, "media"):
                    try:
                        print("🎵 Resuming music playback after interaction...")
                        router.services.media.resume()
                    except Exception as e:
                        logger.debug(f"Failed to resume music: {e}")
                was_music_playing = False

                # Purge buffer and cooldown to prevent hearing self
                time.sleep(0.1)
                while not audio_q.empty():
                    audio_q.get_nowait()
                while not wake_raw_q.empty():
                    try:
                        wake_raw_q.get_nowait()
                    except Exception:
                        break
                pre_roll_chunks.clear()
                detector.reset()
                if router is not None:
                    router.voice_state = "SLEEPING" if getattr(router, "is_sleeping", False) else "IDLE"
                print("-" * 50)
                print("👂 Listening for 'Hey Jarvis'...\n")

    except KeyboardInterrupt:
        print("\n\n👋 Voice loop stopped.")
    finally:
        try:
            if music_duck.is_available():
                music_duck.restore(duration_s=0.0, blocking=True)
        except Exception:
            pass
        try:
            if music_aec is not None:
                music_aec.stop()
        except Exception:
            pass
        try:
            from src.audio.aec import register_raw_audio_queue
            register_raw_audio_queue(None)
        except Exception:
            pass
        if router is not None:
            router.voice_state = "IDLE"
        try:
            signal.signal(signal.SIGTERM, original_sigterm)
        except (ValueError, AttributeError):
            pass
        try:
            from src.audio.tts import stop_speaking
            stop_speaking()
        except Exception:
            pass
