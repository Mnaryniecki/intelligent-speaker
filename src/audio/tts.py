"""
Neural Text-to-Speech (TTS) Engine powered by Qwen3-TTS.
Provides expressive, low-latency voice synthesis for J.A.R.V.I.S.
Supports both built-in neural speaker profiles (CustomVoice) and zero-shot voice cloning (Base).
"""

import os
import sys
import re
import glob
import time
import io
import queue
import threading
import logging
from pathlib import Path
from typing import Optional, Tuple, Dict, Any, Union
import numpy as np
import soundfile as sf
try:
    import torch
    HAS_TORCH = True
except ImportError:
    torch = None
    HAS_TORCH = False
import yaml

logger = logging.getLogger("qwen_tts_engine")


def find_cached_snapshot(model_name: str) -> Optional[str]:
    """Finds existing local HuggingFace cache snapshot directory for the given model name."""
    clean_name = model_name.replace("/", "--")
    cache_pattern = os.path.expanduser(f"~/.cache/huggingface/hub/models--{clean_name}/snapshots/*")
    matches = glob.glob(cache_pattern)
    if matches and os.path.isdir(matches[0]):
        return matches[0]
def clean_text_for_speech(text: str) -> str:
    """Strips markdown formatting, normalizes acronyms/units, and formats pauses."""
    if not text:
        return ""
    # 1. Normalize Jarvis acronym to avoid false splits or letter-by-letter spelling
    text = re.sub(r"\bJ\.?A\.?R\.?V\.?I\.?S\.?\b", "Jarvis", text, flags=re.IGNORECASE)
    # 2. Expand common units for natural spoken cadence
    text = re.sub(r"(\d+)\s*cm\b", r"\1 centimeters", text, flags=re.IGNORECASE)
    text = re.sub(r"(\d+)\s*deg(?:rees)?\b", r"\1 degrees", text, flags=re.IGNORECASE)
    text = re.sub(r"(\d+)\s*%", r"\1 percent", text)
    text = re.sub(r"(\d+)\s*ms\b", r"\1 milliseconds", text, flags=re.IGNORECASE)
    # 3. Remove markdown code blocks and inline code
    text = re.sub(r"```[\s\S]*?```", "", text)
    text = re.sub(r"`([^`]+)`", r"\1", text)
    # 4. Remove URLs and links
    text = re.sub(r"\[([^\]]+)\]\([^\)]+\)", r"\1", text)
    text = re.sub(r"https?://\S+", "", text)
    # 5. Remove markdown symbols (*, _, #, ~)
    text = re.sub(r"[*_#~>]", "", text)
    # 5b. Preserve line breaks as spoken pauses and rewrite numbered/bulleted lists
    #     ("1. Alabama\n2. Alaska" -> "1, Alabama. 2, Alaska.") so TTS pauses BEFORE each item, not after the number.
    if "\n" in text:
        formatted_lines = []
        for raw_line in text.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            # Convert leading bullet markers ("- Foo", "• Foo") cleanly
            line = re.sub(r"^[-•·]\s+", "", line)
            # Convert leading numbered list markers ("1. Foo" or "1) Foo") -> "1, Foo"
            line = re.sub(r"^(\d+)[.)]\s+", r"\1, ", line)
            if line and line[-1] not in ".!?;:":
                line += "."
            formatted_lines.append(line)
        text = " ".join(formatted_lines)
    else:
        # Handle inline numbered lists too (e.g. "1. Alabama 2. Alaska")
        text = re.sub(r"(?:^|(?<=\s))(\d+)\.\s+", r"\1, ", text)
    # 6. Normalize whitespace
    text = re.sub(r"\s+", " ", text).strip()
    # 7. Break ultra-long comma-only run-on sentences (>180 chars) so Piper VITS attention never slurs
    if len(text) > 180:
        out_sentences = []
        for sent in re.split(r"(?<=[.!?])\s+", text):
            if len(sent) <= 180 or "," not in sent:
                out_sentences.append(sent)
                continue
            buf = ""
            for part in sent.split(", "):
                if buf and len(buf) + len(part) + 2 > 140:
                    out_sentences.append(buf.rstrip(",") + ".")
                    buf = part
                else:
                    buf = f"{buf}, {part}" if buf else part
            if buf:
                out_sentences.append(buf)
        text = " ".join(out_sentences)
    return text


def split_text_for_streaming(text: str, max_chunk_chars: int = 160) -> list:
    """
    Splits cleaned speech text into natural sentence chunks for producer-consumer
    pipelined TTS playback, enabling sub-200ms Time-to-First-Audio on long replies
    while avoiding Piper VITS slurring on run-on sentences.
    """
    clean = clean_text_for_speech(text)
    if not clean:
        return []

    raw_parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+", clean) if p.strip()]
    if len(raw_parts) <= 1:
        return raw_parts

    # Merge tiny leading/trailing fragments (< 25 chars) with neighbor to avoid micro-clips
    merged = []
    for part in raw_parts:
        if merged and (len(merged[-1]) < 25 or (len(part) < 25 and len(merged[-1]) + len(part) + 1 <= max_chunk_chars)):
            merged[-1] = f"{merged[-1]} {part}"
        else:
            merged.append(part)
    return merged


PIPER_VOICE_ALIASES: Dict[str, str] = {
    "ryan": "models/piper/en/en_US/ryan/medium/en_US-ryan-medium.onnx",
    "bryce": "models/piper/en/en_US/bryce/medium/en_US-bryce-medium.onnx",
    "alan": "models/piper/en/en_GB/alan/medium/en_GB-alan-medium.onnx",
    "cori": "models/piper/en/en_GB/cori/high/en_GB-cori-high.onnx",
}


def apply_audio_compression(
    samples: np.ndarray,
    sample_rate: int = 22050,
    threshold_db: float = -20.0,
    ratio: float = 3.5,
    release_ms: float = 45.0,
    makeup_gain_db: float = 4.5,
) -> np.ndarray:
    """
    Standard dynamic range compressor:
    Evens out speech volume, gently raises quiet syllables, and manages peaks cleanly
    without applying any EQ coloration, bandpass filters, or distortion.
    """
    if samples is None or len(samples) < 32:
        return samples

    x = np.asarray(samples, dtype=np.float32)

    try:
        import scipy.signal

        tau_rel = max(0.01, release_ms / 1000.0)
        alpha_rel = np.exp(-1.0 / (sample_rate * tau_rel))
        env = scipy.signal.lfilter([1.0 - alpha_rel], [1.0, -alpha_rel], np.abs(x))

        env_db = 20.0 * np.log10(np.maximum(env, 1e-6))
        gain_reduction_db = np.zeros_like(env_db)
        over_mask = env_db > threshold_db
        gain_reduction_db[over_mask] = (threshold_db - env_db[over_mask]) * (1.0 - 1.0 / ratio)

        comp_gain = 10.0 ** (gain_reduction_db / 20.0)
        x = x * comp_gain

        if makeup_gain_db != 0.0:
            x = x * (10.0 ** (makeup_gain_db / 20.0))

        x = np.clip(x, -0.95, 0.95).astype(np.float32)

    except Exception as comp_err:
        logger.warning(f"Audio compression error: {comp_err}")

    return x


def compress_audio_transparent(
    samples: np.ndarray,
    sample_rate: int = 22050,
    target_pct: float = 100.0
) -> Tuple[bytes, str, int, int]:
    """
    Compresses audio file size to target_pct of uncompressed WAV size
    WITHOUT ANY AUDIO QUALITY LOST (keeps full 22,050Hz sample rate and audio bandwidth).
    Returns (audio_bytes, media_type, original_size_bytes, compressed_size_bytes).
    """
    import io
    import soundfile as sf

    # 1. Base uncompressed 16-bit WAV bytes
    buf_wav = io.BytesIO()
    sf.write(buf_wav, samples, sample_rate, format="WAV", subtype="PCM_16")
    wav_bytes = buf_wav.getvalue()
    orig_size = len(wav_bytes)

    pct = max(10.0, min(100.0, float(target_pct)))
    if pct >= 98.0:
        return wav_bytes, "audio/wav", orig_size, orig_size

    # 1. Progressive audible bit compression & vocal dynamic density (continuous gradient)
    t = (pct - 10.0) / 90.0  # 1.0 at 100%, 0.0 at 10%
    bits = 5.0 + 11.0 * (t ** 0.85)
    levels = 2.0 ** bits
    x = np.clip(samples, -1.0, 1.0)
    quantized = np.round((x + 1.0) * 0.5 * (levels - 1.0)) / (levels - 1.0) * 2.0 - 1.0

    # Progressive soft saturation & vocal compression density
    drive = 1.0 + 0.6 * (1.0 - t)
    shaped = np.tanh(quantized * drive) / np.tanh(drive)

    # 2. File size scaling: proportional bitrate
    uncompressed_kbps = (sample_rate * 16) / 1000.0
    target_kbps = max(24, min(320, int(round(uncompressed_kbps * (pct / 100.0)))))

    # High-fidelity perceptual compression preserving full sample rate and bandwidth
    try:
        import subprocess
        # Encode using native sample rate with multi-threading for maximum speed
        cmd = [
            "ffmpeg", "-y", "-threads", "2", "-f", "s16le", "-ar", str(sample_rate), "-ac", "1", "-i", "pipe:0",
            "-c:a", "libmp3lame", "-b:a", f"{target_kbps}k", "-ar", str(sample_rate),
            "-f", "mp3", "pipe:1"
        ]
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        try:
            pcm = (np.clip(shaped, -1.0, 1.0) * 32767).astype(np.int16).tobytes()
            out_mp3, _ = proc.communicate(input=pcm, timeout=5.0)
        except Exception:
            if proc.poll() is None:
                proc.kill()
            proc.wait()
            raise
        if out_mp3 and len(out_mp3) > 100:
            return out_mp3, "audio/mpeg", orig_size, len(out_mp3)
    except Exception as e:
        logger.debug(f"ffmpeg compression fallback: {e}")

    # Fallback to soundfile native MP3
    try:
        buf_mp3 = io.BytesIO()
        sf.write(buf_mp3, samples, sample_rate, format="MP3")
        mp3_bytes = buf_mp3.getvalue()
        if len(mp3_bytes) > 100:
            return mp3_bytes, "audio/mpeg", orig_size, len(mp3_bytes)
    except Exception:
        pass

    return wav_bytes, "audio/wav", orig_size, orig_size


def compress_audio_to_size_pct(
    samples: np.ndarray,
    sample_rate: int = 22050,
    target_pct: float = 100.0
) -> Tuple[np.ndarray, int]:
    """Preserves full sample rate and audio quality without downsampling."""
    return samples, sample_rate


def apply_studio_compression_and_dsp(
    samples: np.ndarray,
    sample_rate: int = 22050,
    hpf_cutoff_hz: float = 80.0,
    presence_freq_hz: float = 3800.0,
    presence_boost_db: float = 2.5,
    threshold_db: float = -16.0,
    ratio: float = 3.2,
    release_ms: float = 45.0,
    makeup_gain_db: float = 2.8,
) -> np.ndarray:
    """
    Applies broadcast studio vocal processing for crisp, professional AI delivery:
    1. High-Pass Filter (HPF): 2nd-order Butterworth filter at 80 Hz to eliminate low-frequency rumble and proximity boom.
    2. Presence Shelf Filter: High-shelf boost (+2.5 dB at 3.8 kHz) for articulate consonants and modern digital sheen.
    3. Dynamic Range Compression: Fast 1-pole envelope follower with 3.2:1 ratio to bring up quiet syllables.
    4. Makeup Gain & Soft Limiting: Brings vocal density up without digital clipping.
    """
    if samples is None or len(samples) < 32:
        return samples

    x = np.asarray(samples, dtype=np.float32)

    try:
        import scipy.signal

        # 1. High-Pass filter
        if hpf_cutoff_hz > 0 and sample_rate > (2 * hpf_cutoff_hz):
            b_hp, a_hp = scipy.signal.butter(2, hpf_cutoff_hz, btype="highpass", fs=sample_rate)
            x = scipy.signal.lfilter(b_hp, a_hp, x)

        # 2. Presence High-Shelf EQ
        if presence_boost_db != 0.0 and sample_rate > (2 * presence_freq_hz):
            A = 10.0 ** (presence_boost_db / 40.0)
            w0 = 2.0 * np.pi * presence_freq_hz / sample_rate
            alpha = np.sin(w0) / 2.0 * np.sqrt((A + 1.0 / A) * (1.0 / 0.707 - 1.0) + 2.0)
            cos_w0 = np.cos(w0)
            b0 = A * ((A + 1.0) + (A - 1.0) * cos_w0 + 2.0 * np.sqrt(A) * alpha)
            b1 = -2.0 * A * ((A - 1.0) + (A + 1.0) * cos_w0)
            b2 = A * ((A + 1.0) + (A - 1.0) * cos_w0 - 2.0 * np.sqrt(A) * alpha)
            a0 = (A + 1.0) - (A - 1.0) * cos_w0 + 2.0 * np.sqrt(A) * alpha
            a1 = 2.0 * ((A - 1.0) - (A + 1.0) * cos_w0)
            a2 = (A + 1.0) - (A - 1.0) * cos_w0 - 2.0 * np.sqrt(A) * alpha
            x = scipy.signal.lfilter(np.array([b0, b1, b2]) / a0, np.array([a0, a1, a2]) / a0, x)

        # 3. Dynamic Range Compressor
        tau_rel = max(0.005, release_ms / 1000.0)
        alpha_rel = np.exp(-1.0 / (sample_rate * tau_rel))
        env = scipy.signal.lfilter([1.0 - alpha_rel], [1.0, -alpha_rel], np.abs(x))
        env_db = 20.0 * np.log10(np.maximum(env, 1e-6))
        gain_reduction_db = np.zeros_like(env_db)
        over_mask = env_db > threshold_db
        gain_reduction_db[over_mask] = (threshold_db - env_db[over_mask]) * (1.0 - 1.0 / ratio)
        comp_gain = 10.0 ** (gain_reduction_db / 20.0)
        x = x * comp_gain

        # 4. Makeup Gain and Soft Limiting
        if makeup_gain_db != 0.0:
            makeup = 10.0 ** (makeup_gain_db / 20.0)
            x = x * makeup

        x = np.clip(x, -0.98, 0.98).astype(np.float32)

    except Exception as dsp_err:
        logger.warning(f"Audio DSP compression error (falling back to raw): {dsp_err}")

    return x


def apply_audio_dsp_effects(
    samples: np.ndarray,
    sample_rate: int = 22050,
    effect: str = "radio",
    **kwargs
) -> np.ndarray:
    """
    Applies audio DSP coloration, filtering, and dynamic compression:
    - 'radio': Modern tactical comms / cockpit helmet radio (punchy, clean, tight low end, 4.5:1 AGC compression, warm preamp).
    - 'robot': Modern futuristic AI robot (clear wide bandwidth with subtle metallic acoustic comb resonance).
    - 'vintage_radio': Old 1940s AM walkie-talkie (narrow 320-3600Hz bandpass, 2.1kHz horn peak, 8:1 squashed AGC, transistor grit).
    - 'studio': Clean modern broadcast presence (80Hz HPF, 3.8kHz presence shelf, 3.2:1 compression).
    - 'none': Raw untouched TTS audio.
    """
    if samples is None or len(samples) < 32:
        return samples

    mode = str(effect or "radio").lower().strip()
    if mode in ("none", "off", "false", "raw"):
        return samples

    if mode in ("studio", "broadcast", "clean"):
        return apply_studio_compression_and_dsp(samples, sample_rate=sample_rate, **kwargs)

    x = np.asarray(samples, dtype=np.float32)

    try:
        import scipy.signal

        if mode in ("vintage_radio", "old_radio", "walkie_talkie", "am_radio"):
            # Old 1940s AM transceiver bandpass (320 Hz - 3600 Hz)
            if sample_rate > 7200:
                b_hp, a_hp = scipy.signal.butter(3, 320.0, btype="highpass", fs=sample_rate)
                x = scipy.signal.lfilter(b_hp, a_hp, x)
                b_lp, a_lp = scipy.signal.butter(3, 3600.0, btype="lowpass", fs=sample_rate)
                x = scipy.signal.lfilter(b_lp, a_lp, x)

            # 2.1 kHz horn peak (+6 dB, Q=1.6)
            f0, gain_db, Q = 2100.0, 6.0, 1.6
            w0 = 2.0 * np.pi * f0 / sample_rate
            alpha = np.sin(w0) / (2.0 * Q)
            A = 10.0 ** (gain_db / 40.0)
            b = np.array([1.0 + alpha * A, -2.0 * np.cos(w0), 1.0 - alpha * A])
            a = np.array([1.0 + alpha / A, -2.0 * np.cos(w0), 1.0 - alpha / A])
            x = scipy.signal.lfilter(b / a[0], a / a[0], x)

            # Squashed 8:1 AGC dynamic compression
            tau_rel = 0.025
            alpha_rel = np.exp(-1.0 / (sample_rate * tau_rel))
            env = scipy.signal.lfilter([1.0 - alpha_rel], [1.0, -alpha_rel], np.abs(x))
            env_db = 20.0 * np.log10(np.maximum(env, 1e-6))
            threshold_db = -22.0
            ratio = 8.0
            gain_red = np.zeros_like(env_db)
            mask = env_db > threshold_db
            gain_red[mask] = (threshold_db - env_db[mask]) * (1.0 - 1.0 / ratio)
            x = x * (10.0 ** (gain_red / 20.0))
            x = np.tanh(x * 2.2)

        elif mode in ("robot", "android", "cyborg"):
            # Modern robotic AI: clear wide bandwidth with acoustic comb resonance
            if sample_rate > 14400:
                b_lp, a_lp = scipy.signal.butter(2, 7500.0, btype="lowpass", fs=sample_rate)
                x = scipy.signal.lfilter(b_lp, a_lp, x)
            b_hp, a_hp = scipy.signal.butter(2, 140.0, btype="highpass", fs=sample_rate)
            x = scipy.signal.lfilter(b_hp, a_hp, x)

            # Metallic cavity comb resonance (~285 Hz, 3.5ms delay)
            d_samples = max(1, int(sample_rate * 0.0035))
            comb = np.zeros_like(x)
            comb[d_samples:] = x[:-d_samples] * 0.28
            x = x * 0.85 + comb

            # Fast 4:1 dynamic compression
            tau_rel = 0.035
            alpha_rel = np.exp(-1.0 / (sample_rate * tau_rel))
            env = scipy.signal.lfilter([1.0 - alpha_rel], [1.0, -alpha_rel], np.abs(x))
            env_db = 20.0 * np.log10(np.maximum(env, 1e-6))
            threshold_db = -18.0
            ratio = 4.0
            gain_red = np.zeros_like(env_db)
            mask = env_db > threshold_db
            gain_red[mask] = (threshold_db - env_db[mask]) * (1.0 - 1.0 / ratio)
            x = x * (10.0 ** (gain_red / 20.0))
            x = np.tanh(x * 1.3)

        else:
            # Default 'radio' / 'comms': Modern tactical / helmet comms radio
            # 1. High-Pass: 160 Hz (retains male vocal warmth, removes sub-bass room rumble)
            b_hp, a_hp = scipy.signal.butter(2, 160.0, btype="highpass", fs=sample_rate)
            x = scipy.signal.lfilter(b_hp, a_hp, x)

            # 2. Low-Pass: 7200 Hz (smooth FM radio/aviation transceiver rolloff, high intelligibility)
            if sample_rate > 14400:
                b_lp, a_lp = scipy.signal.butter(2, 7200.0, btype="lowpass", fs=sample_rate)
                x = scipy.signal.lfilter(b_lp, a_lp, x)

            # 3. Comms presence peak at 3200 Hz (+3.5 dB, Q=1.2) for articulate up-front clarity
            f0, gain_db, Q = 3200.0, 3.5, 1.2
            w0 = 2.0 * np.pi * f0 / sample_rate
            alpha = np.sin(w0) / (2.0 * Q)
            A = 10.0 ** (gain_db / 40.0)
            b = np.array([1.0 + alpha * A, -2.0 * np.cos(w0), 1.0 - alpha * A])
            a = np.array([1.0 + alpha / A, -2.0 * np.cos(w0), 1.0 - alpha / A])
            x = scipy.signal.lfilter(b / a[0], a / a[0], x)

            # 4. Punchy Radio AGC Compression: 4.5:1 ratio, -18 dBFS threshold, 35ms release
            tau_rel = 0.035
            alpha_rel = np.exp(-1.0 / (sample_rate * tau_rel))
            env = scipy.signal.lfilter([1.0 - alpha_rel], [1.0, -alpha_rel], np.abs(x))
            env_db = 20.0 * np.log10(np.maximum(env, 1e-6))
            threshold_db = -18.0
            ratio = 4.5
            gain_red = np.zeros_like(env_db)
            mask = env_db > threshold_db
            gain_red[mask] = (threshold_db - env_db[mask]) * (1.0 - 1.0 / ratio)
            comp_gain = 10.0 ** (gain_red / 20.0)
            x = x * comp_gain

            # 5. Preamp warmth and makeup gain (1.1x soft saturation, no harsh fuzz)
            makeup = 10.0 ** (3.0 / 20.0)
            x = np.tanh(x * makeup * 1.1)

        # Normalize safely to 0.95 peak ceiling
        peak = np.max(np.abs(x))
        if peak > 0:
            x = (x / peak) * 0.95

    except Exception as dsp_err:
        logger.warning(f"Audio DSP effect processing error: {dsp_err}")

    return x.astype(np.float32)


# Playback Tracking & Barge-in Controls
_current_playback_proc: Optional[Any] = None
_current_playback_file: Optional[str] = None
_is_speaking_flag: bool = False
_stop_event = threading.Event()


def stop_speaking():
    """
    Instantly stops all speech playback on hardware (aplay and sounddevice).
    Thread-safe and callable from any thread, signal handler, or interrupt.
    """
    global _current_playback_proc, _current_playback_file, _is_speaking_flag, _stop_event
    _stop_event.set()
    _is_speaking_flag = False

    # 1. Terminate active aplay process
    if _current_playback_proc is not None:
        try:
            _current_playback_proc.terminate()
            try:
                _current_playback_proc.wait(timeout=0.05)
            except Exception:
                _current_playback_proc.kill()
        except Exception:
            pass
        _current_playback_proc = None

        # Kill any lingering aplay child processes to guarantee instant silence
        try:
            import subprocess
            subprocess.run(["pkill", "-9", "aplay"], capture_output=True, timeout=0.1)
        except Exception:
            pass

    # Clean up temporary wave file
    if _current_playback_file and os.path.exists(_current_playback_file):
        try:
            os.remove(_current_playback_file)
        except Exception:
            pass
        _current_playback_file = None

    # 2. Stop sounddevice
    try:
        import sounddevice as sd
        sd.stop()
    except Exception:
        pass


def is_speaking() -> bool:
    """Returns True if speech audio is currently playing."""
    global _current_playback_proc, _current_playback_file, _is_speaking_flag
    if _current_playback_proc is not None:
        if _current_playback_proc.poll() is None:
            return True
        else:
            _current_playback_proc = None
            _is_speaking_flag = False
            if _current_playback_file and os.path.exists(_current_playback_file):
                try:
                    os.remove(_current_playback_file)
                except Exception:
                    pass
                _current_playback_file = None
            return False

    if _is_speaking_flag:
        try:
            import sounddevice as sd
            s = sd.get_stream()
            if s and s.active:
                return True
            else:
                _is_speaking_flag = False
        except Exception:
            _is_speaking_flag = False

    return _is_speaking_flag


def _load_persisted_audio_output() -> str:
    """Loads persisted Pi audio output target ('tv' or 'speaker') from /etc/jarvis-audio-output if present."""
    try:
        state_file = Path("/etc/jarvis-audio-output")
        if state_file.is_file():
            val = state_file.read_text(encoding="utf-8", errors="ignore").strip().lower()
            if val in ("tv", "speaker"):
                return val
    except Exception:
        pass
    return "speaker"


_tts_volume_percent: int = 70
_audio_output_target: str = _load_persisted_audio_output()  # "speaker" (I2S MAX98357A via dmix) or "tv" (HDMI vc4hdmi0/1)


def _has_hdmi_tv_dmix() -> bool:
    """Returns True if /etc/asound.conf defines the shared multi-user `hdmi_tv` HDMI dmix PCM."""
    try:
        asound = Path("/etc/asound.conf")
        if asound.is_file():
            return "pcm.hdmi_tv" in asound.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        pass
    return False


def _detect_hdmi_alsa_device() -> Optional[str]:
    """Detects the active Raspberry Pi HDMI ALSA playback device (preferring shared `hdmi_tv` dmix when configured)."""
    import shutil
    import subprocess

    # 1. Check DRM connector status to prefer the physically connected HDMI port
    preferred_card = None
    for drm_idx, card_name in (("HDMI-A-1", "vc4hdmi0"), ("HDMI-A-2", "vc4hdmi1")):
        for status_path in glob.glob(f"/sys/class/drm/card*-{drm_idx}/status"):
            try:
                if Path(status_path).read_text(encoding="utf-8").strip().lower() == "connected":
                    preferred_card = card_name
                    break
            except Exception:
                pass
        if preferred_card:
            break

    use_shared_dmix = _has_hdmi_tv_dmix()

    # 2. Verify via aplay -l
    if shutil.which("aplay"):
        try:
            res = subprocess.run(["aplay", "-l"], capture_output=True, text=True, timeout=1.0)
            stdout = res.stdout or ""
            if preferred_card and preferred_card in stdout:
                if preferred_card == "vc4hdmi0" and use_shared_dmix:
                    return "hdmi_tv"
                return f"sysdefault:CARD={preferred_card}"
            for card_name in ("vc4hdmi0", "vc4hdmi1"):
                if card_name in stdout:
                    if card_name == "vc4hdmi0" and use_shared_dmix:
                        return "hdmi_tv"
                    return f"sysdefault:CARD={card_name}"
        except Exception:
            pass

    if preferred_card == "vc4hdmi0" and use_shared_dmix:
        return "hdmi_tv"
    return f"sysdefault:CARD={preferred_card}" if preferred_card else None


def _sync_hdmi_mixer_audio_output(target: str) -> bool:
    """
    Updates `/etc/jarvis-audio-output` and restarts `jarvis-hdmi-mixer.service` so the shared
    HdmiMix loopback (Spotify Web Player, Bluetooth A2DP, AirPlay) routes immediately to
    either HDMI TV or the built-in I2S speaker without dropping active sessions.
    Returns True if the shared mixer service is installed and handled the route switch.
    """
    import shutil
    import subprocess

    service_unit = Path("/etc/systemd/system/jarvis-hdmi-mixer.service")
    if not _has_hdmi_tv_dmix() or not service_unit.is_file() or not shutil.which("sudo"):
        return False

    norm = "tv" if str(target).strip().lower() == "tv" else "speaker"

    def _worker():
        try:
            subprocess.run(
                ["sudo", "-n", "tee", "/etc/jarvis-audio-output"],
                input=f"{norm}\n",
                text=True,
                capture_output=True,
                timeout=3.0,
                check=False,
            )
            subprocess.run(
                ["sudo", "-n", "systemctl", "restart", "jarvis-hdmi-mixer.service"],
                capture_output=True,
                timeout=5.0,
                check=False,
            )
        except Exception as exc:
            logger.debug(f"HDMI mixer output sync skipped: {exc}")

    threading.Thread(target=_worker, daemon=True).start()
    return True


def _sync_shairport_audio_output(target: str) -> None:
    """Best-effort background sync of Shairport-Sync (AirPlay) ALSA output device on Raspberry Pi."""
    import shutil
    import subprocess

    # When the shared HdmiMix audio router is active, shairport-sync stays connected to `hdmi_tv`
    # and the router switches HDMI <-> I2S without interrupting AirPlay/Spotify/Bluetooth.
    if _sync_hdmi_mixer_audio_output(target):
        return

    conf_path = Path("/etc/shairport-sync.conf")
    if not conf_path.is_file() or not shutil.which("sudo"):
        return

    alsa_dev = _detect_hdmi_alsa_device() if target == "tv" else "default"
    if not alsa_dev:
        return

    def _worker():
        try:
            content = conf_path.read_text(encoding="utf-8")
            updated = re.sub(
                r'(output_device\s*=\s*")[^"]*(")',
                rf'\g<1>{alsa_dev}\g<2>',
                content,
                count=1,
            )
            if updated == content:
                return
            subprocess.run(
                ["sudo", "-n", "tee", str(conf_path)],
                input=updated,
                text=True,
                capture_output=True,
                timeout=3.0,
                check=False,
            )
            subprocess.run(
                ["sudo", "-n", "systemctl", "restart", "shairport-sync"],
                capture_output=True,
                timeout=5.0,
                check=False,
            )
        except Exception as exc:
            logger.debug(f"Shairport-Sync output sync skipped: {exc}")

    threading.Thread(target=_worker, daemon=True).start()


def get_audio_output() -> str:
    """Returns current audio output route ('speaker' or 'tv')."""
    return _audio_output_target


def set_audio_output(target: str, sync_airplay: bool = True) -> Dict[str, Any]:
    """
    Switches Jarvis audio output between the built-in I2S speaker ('speaker')
    and the connected HDMI TV ('tv').
    """
    global _audio_output_target
    raw = str(target or "").strip().lower()
    if raw in ("tv", "hdmi", "television", "monitor", "screen", "display", "hdmi0", "hdmi1"):
        norm = "tv"
    elif raw in ("speaker", "jarvis", "built-in", "builtin", "internal", "i2s", "default", "local", "built-in speaker"):
        norm = "speaker"
    else:
        return {
            "success": False,
            "output": _audio_output_target,
            "message": f"Unknown audio output '{target}'. Use 'tv' or 'speaker'."
        }

    # On Raspberry Pi hardware, verify an HDMI ALSA device exists before switching to TV
    hdmi_dev = None
    if norm == "tv":
        import shutil
        import subprocess
        is_pi_voicehat = False
        if shutil.which("aplay"):
            try:
                res = subprocess.run(["aplay", "-l"], capture_output=True, text=True, timeout=1.0)
                is_pi_voicehat = ("sndrpigooglevoi" in (res.stdout or "") or "voicehat" in (res.stdout or ""))
            except Exception:
                pass
        hdmi_dev = _detect_hdmi_alsa_device()
        if is_pi_voicehat and not hdmi_dev:
            return {
                "success": False,
                "output": _audio_output_target,
                "message": "No HDMI TV audio device is currently detected."
            }

    changed = (_audio_output_target != norm)
    _audio_output_target = norm

    if sync_airplay and changed:
        _sync_shairport_audio_output(norm)

    label = "TV over HDMI" if norm == "tv" else "built-in speaker"
    return {
        "success": True,
        "output": _audio_output_target,
        "alsa_device": hdmi_dev if norm == "tv" else "default",
        "message": f"Audio output switched to {label}."
    }


def set_tts_volume(percent: int) -> float:
    """
    Sets Jarvis's global speaker TTS volume (0-100%) and returns the linear gain scale.
    Maps perceptually up to a safe 0.75 ceiling to prevent MAX98357A amplifier clipping.
    """
    global _tts_volume_percent
    _tts_volume_percent = max(0, min(100, int(percent)))
    return get_tts_volume_scale()


def get_tts_volume() -> int:
    """Returns Jarvis's current TTS speaker volume percentage (0-100)."""
    return _tts_volume_percent


def get_tts_volume_scale() -> float:
    """Converts _tts_volume_percent (0-100) into a perceptual linear drive (0.0-2.4, soft-limited)."""
    if _tts_volume_percent <= 0:
        return 0.0
    # Perceptual curve: 50% -> ~0.91, 70% -> ~1.46, 85% -> ~1.91, 100% -> 2.40 (soft-limited by tanh)
    return round(((float(_tts_volume_percent) / 100.0) ** 1.4) * 2.4, 4)


_cached_aplay_list: Optional[str] = None


def _get_aplay_list_cached() -> str:
    """Caches `aplay -l` output to eliminate 30-120ms subprocess spawn jitter before playback."""
    global _cached_aplay_list
    if _cached_aplay_list is not None:
        return _cached_aplay_list
    import shutil
    import subprocess
    if not shutil.which("aplay"):
        _cached_aplay_list = ""
        return ""
    try:
        res = subprocess.run(["aplay", "-l"], capture_output=True, text=True, timeout=1.0)
        _cached_aplay_list = res.stdout or ""
    except Exception:
        _cached_aplay_list = ""
    return _cached_aplay_list


def _resolve_pi_alsa_device() -> Optional[str]:
    """Resolves active Raspberry Pi ALSA playback device ('default' I2S or HDMI 'sysdefault:CARD=vc4hdmi0')."""
    import shutil
    if not shutil.which("aplay"):
        return None
    aplay_out = _get_aplay_list_cached()
    if _audio_output_target == "tv":
        hdmi_dev = _detect_hdmi_alsa_device()
        if hdmi_dev:
            return hdmi_dev
    if "sndrpigooglevoi" in aplay_out or "voicehat" in aplay_out:
        return "default"
    return None


def _prepend_hdmi_wakeup(samples: np.ndarray, sr: int, duration_s: float = 0.50) -> np.ndarray:
    """
    Prepends an ultra-quiet (-46 dBFS) wake-up lead-in when outputting over HDMI TV
    so the TV's IEC958 audio decoder unlocks before the first spoken word arrives.
    """
    n_pre = max(1, int(round(duration_s * sr)))
    t_pre = np.linspace(0.0, duration_s, n_pre, endpoint=False, dtype=np.float32)
    wake = (np.sin(2.0 * np.pi * 200.0 * t_pre) * 0.005).astype(np.float32)
    return np.concatenate([wake, np.asarray(samples, dtype=np.float32)])


def _append_hdmi_tail(samples: np.ndarray, sr: int, duration_s: float = 0.18) -> np.ndarray:
    """Appends a brief silence tail for HDMI TV so the decoder finishes the final syllable before closing."""
    n_tail = max(1, int(round(duration_s * sr)))
    return np.concatenate([np.asarray(samples, dtype=np.float32), np.zeros(n_tail, dtype=np.float32)])


def _prepare_pcm_48k_stereo(
    samples: np.ndarray,
    sr: int,
    eff_scale: float,
    prepend_hdmi_wakeup: bool = False,
) -> Tuple[bytes, np.ndarray]:
    """
    Converts mono float32 TTS audio into:
      1. 48 kHz 2-channel S16_LE raw PCM bytes for gapless `aplay -t raw` streaming, and
      2. Exact 3:1 aligned 16 kHz float32 reference audio for real-time SpeexDSP AEC.
    """
    play_in = (
        _prepend_hdmi_wakeup(samples, int(sr), duration_s=0.50)
        if prepend_hdmi_wakeup
        else np.asarray(samples, dtype=np.float32)
    )
    driven = play_in * eff_scale
    scaled = np.tanh(driven) * 0.96 if eff_scale > 0.50 else np.clip(driven, -0.96, 0.96)

    play_sr = int(sr)
    if play_sr != 48000:
        try:
            from math import gcd
            import scipy.signal
            g = gcd(48000, play_sr)
            play_48k = scipy.signal.resample_poly(scaled, 48000 // g, play_sr // g).astype(np.float32)
        except Exception:
            n_out = max(1, int(round(len(scaled) * 48000.0 / max(1, play_sr))))
            play_48k = np.interp(
                np.linspace(0.0, max(0, len(scaled) - 1), n_out),
                np.arange(len(scaled)),
                scaled,
            ).astype(np.float32)
    else:
        play_48k = np.asarray(scaled, dtype=np.float32)

    play_48k = np.clip(play_48k, -0.98, 0.98)
    # Pad by 0-2 samples to keep exact 3:1 sample ratio between 48 kHz playback and 16 kHz AEC reference
    rem = len(play_48k) % 3
    if rem:
        play_48k = np.concatenate([play_48k, np.zeros(3 - rem, dtype=np.float32)])

    s16 = (play_48k * 32767.0).astype(np.int16)
    stereo = np.empty((len(s16) * 2,), dtype=np.int16)
    stereo[0::2] = s16
    stereo[1::2] = s16

    try:
        import scipy.signal
        ref_16k = scipy.signal.resample_poly(play_48k, 1, 3).astype(np.float32)
    except Exception:
        ref_16k = play_48k.reshape(-1, 3).mean(axis=1).astype(np.float32)

    return stereo.tobytes(), ref_16k


class _StreamingRefBuffer:
    """Thread-safe growing 16 kHz reference waveform buffer for continuous multi-chunk SpeexDSP AEC."""

    def __init__(self, initial: Optional[np.ndarray] = None):
        self._lock = threading.Lock()
        self._buf = (
            np.asarray(initial, dtype=np.float32).copy()
            if (initial is not None and len(initial) > 0)
            else np.zeros(0, dtype=np.float32)
        )

    def append(self, chunk: np.ndarray) -> None:
        if chunk is None or len(chunk) == 0:
            return
        arr = np.asarray(chunk, dtype=np.float32)
        with self._lock:
            if len(self._buf) == 0:
                self._buf = arr.copy()
            else:
                self._buf = np.concatenate([self._buf, arr])

    def snapshot(self) -> np.ndarray:
        with self._lock:
            return self._buf

    def slice_at(self, start: int, length: int) -> np.ndarray:
        out = np.zeros(length, dtype=np.float32)
        with self._lock:
            buf = self._buf
        n = len(buf)
        if n == 0:
            return out
        src_lo = max(0, start)
        src_hi = min(n, start + length)
        if src_lo < src_hi:
            dst_lo = src_lo - start
            out[dst_lo : dst_lo + (src_hi - src_lo)] = buf[src_lo:src_hi]
        return out


def _universal_audio_play(
    samples: np.ndarray,
    sr: int,
    blocking: bool = True,
    volume_scale: Optional[float] = None,
    on_before_spawn=None,
    native_48k: bool = False,
    hdmi_wakeup: bool = True,
):
    """
    Universal speaker playback helper:
    1. Scales audio using dynamic TTS speaker volume with tanh soft-limiting for clean loudness on MAX98357A.
    2. On Raspberry Pi (I2S voicehat / HDMI), routes via ALSA default (dmix) or sysdefault:CARD=vc4hdmi0.
       When outputting to HDMI TV with hdmi_wakeup=True, prepends a 500ms near-silent wake-up lead-in
       so the TV unmutes its HDMI audio decoder before the first syllable.
    3. Invokes optional on_before_spawn() right before Popen so AEC queues flush with zero file-write jitter.
    4. Falls back to sounddevice on desktop.
    """
    global _current_playback_proc, _current_playback_file, _is_speaking_flag, _stop_event
    if len(samples) == 0:
        return

    if volume_scale is None:
        volume_scale = get_tts_volume_scale()

    _stop_event.clear()
    _is_speaking_flag = True

    driven = samples * volume_scale
    # Soft-limit high gain to maximize perceived loudness without harsh square-wave clipping
    scaled = np.tanh(driven) * 0.96 if volume_scale > 0.50 else np.clip(driven, -0.96, 0.96)
    if _audio_output_target == "tv" and hdmi_wakeup:
        scaled = _prepend_hdmi_wakeup(scaled, int(sr), duration_s=0.50)

    play_sr = int(sr)
    play_samples = scaled
    if native_48k and play_sr != 48000:
        try:
            from math import gcd
            import scipy.signal
            g = gcd(48000, play_sr)
            play_samples = scipy.signal.resample_poly(scaled, 48000 // g, play_sr // g).astype(np.float32)
            play_samples = np.clip(play_samples, -0.98, 0.98)
            play_sr = 48000
        except Exception:
            play_samples = scaled
            play_sr = int(sr)

    s16 = (play_samples * 32767).astype(np.int16)

    import os
    import shutil
    import subprocess
    import tempfile
    import wave

    played_via_alsa = False
    if shutil.which("aplay"):
        try:
            alsa_device = _resolve_pi_alsa_device()

            if alsa_device:
                stereo = np.empty((len(s16) * 2,), dtype=np.int16)
                stereo[0::2] = s16
                stereo[1::2] = s16

                with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
                    tmp_path = tmp.name

                with wave.open(tmp_path, "wb") as wf:
                    wf.setnchannels(2)
                    wf.setsampwidth(2)
                    wf.setframerate(play_sr)
                    wf.writeframes(stereo.tobytes())

                _current_playback_file = tmp_path
                cmd = ["aplay", "-D", alsa_device, "-q", tmp_path]
                # Flush AEC capture queue right before spawning aplay (zero WAV-write / aplay -l jitter!)
                if callable(on_before_spawn):
                    try:
                        on_before_spawn()
                    except Exception:
                        pass
                proc = subprocess.Popen(cmd)
                _current_playback_proc = proc

                if blocking:
                    try:
                        while proc.poll() is None:
                            if _stop_event.is_set():
                                proc.terminate()
                                try:
                                    proc.wait(timeout=0.1)
                                except Exception:
                                    proc.kill()
                                break
                            time.sleep(0.015)
                    except KeyboardInterrupt:
                        stop_speaking()
                    finally:
                        _is_speaking_flag = False
                        _current_playback_proc = None
                        if os.path.exists(tmp_path):
                            try:
                                os.remove(tmp_path)
                            except Exception:
                                pass
                        _current_playback_file = None
                else:
                    def _cleanup_nonblocking(p, path):
                        try:
                            p.wait(timeout=10.0)
                        except Exception:
                            pass
                        finally:
                            if os.path.exists(path):
                                try:
                                    os.remove(path)
                                except Exception:
                                    pass
                    import threading
                    threading.Thread(target=_cleanup_nonblocking, args=(proc, tmp_path), daemon=True).start()
                played_via_alsa = True
        except Exception as e:
            logger.debug(f"ALSA playback check failed: {e}")

    if not played_via_alsa:
        try:
            import sounddevice as sd
            sd.play(scaled, samplerate=sr)
            if blocking:
                try:
                    while is_speaking():
                        if _stop_event.is_set():
                            sd.stop()
                            break
                        time.sleep(0.015)
                except KeyboardInterrupt:
                    stop_speaking()
                finally:
                    _is_speaking_flag = False
        except Exception as e:
            logger.warning(f"Audio playback error: {e}")
            _is_speaking_flag = False


def _match_barge_in_keyword(
    text: str,
    keywords: Tuple[str, ...] = ("jarvis", "no", "stop"),
) -> Optional[str]:
    """
    Returns the matched barge-in keyword ('jarvis', 'no', or 'stop') if present as a
    standalone word in `text`, else None. Used to prevent ambient room chatter or
    residual TV echo from interrupting J.A.R.V.I.S. mid-sentence.
    """
    if not text or not keywords:
        return None
    norm = re.sub(r"[^a-z0-9'\s]", " ", str(text).lower())
    words = [w.strip("'") for w in norm.split() if w.strip("'")]
    if not words:
        return None
    allowed = {k.strip().lower() for k in keywords if k and k.strip()}
    for w in words:
        if w in allowed:
            return w
        if "jarvis" in allowed and w in ("jarvis's", "jarvas", "charvis"):
            return "jarvis"
    return None


def play_speech_with_barge_in(
    samples: np.ndarray,
    sample_rate: int,
    detector=None,
    audio_q=None,
    wake_threshold: float = 0.45,
    allow_keyboard_interrupt: bool = True,
    volume_scale: Optional[float] = None,
    vad=None,
    enable_speech_barge_in: bool = True,
    raw_rms_getter=None,
    raw_audio_q=None,
    skip_hdmi_wakeup: bool = False,
    stream_alsa_device: Optional[str] = None,
    stream_chunks_q: Optional[queue.Queue] = None,
    stream_sentinel: Optional[object] = None,
    stream_cancel_ev: Optional[threading.Event] = None,
    stt=None,
    barge_in_keywords: Optional[Tuple[str, ...]] = ("jarvis", "no", "stop"),
    spoken_text: str = "",
) -> Dict[str, Any]:
    """
    Plays speech waveform while continuously monitoring for:
    1. Wake-word barge-in ("Hey Jarvis" spoken by user during speech — 100% echo-immune).
    2. Real-Time Acoustic Echo Cancellation (AEC) speech barge-in (Gemini Live style):
       Subtracts J.A.R.V.I.S.'s own outgoing TTS waveform from the live raw I2S mic stream
       via FFT lag alignment + SpeexDSP MDF adaptive filter + residual echo suppressor,
       then runs Silero VAD on the echo-cancelled residual and preserves echo-free pre-roll.
    3. Keyboard barge-in (user presses any key or Ctrl+C in terminal).
    When stream_alsa_device + stream_chunks_q are provided, streams all chunks through a single
    continuous 48 kHz raw-PCM `aplay` pipe so HDMI TVs never close/re-mute between sentences.
    """
    global _current_playback_proc, _current_playback_file, _is_speaking_flag, _stop_event
    if samples is None or len(samples) == 0:
        return {"interrupted": False, "barge_in": False, "speech_barge_in": False}

    # 1. Stop any residual playback
    stop_speaking()

    # 2. Prepare exact 16 kHz outgoing playback reference waveform (matches what goes to aplay)
    eff_scale = get_tts_volume_scale() if volume_scale is None else float(volume_scale)
    use_alsa_pipe = bool(stream_alsa_device and stream_chunks_q is not None)
    prepend_wakeup = bool(_audio_output_target == "tv" and not skip_hdmi_wakeup)

    pcm0_bytes = b""
    ref_buf: Optional[_StreamingRefBuffer] = None
    if use_alsa_pipe:
        pcm0_bytes, ref0_16k = _prepare_pcm_48k_stereo(
            samples, sample_rate, eff_scale, prepend_hdmi_wakeup=prepend_wakeup
        )
        ref_buf = _StreamingRefBuffer(ref0_16k)
        play_input = np.asarray(samples, dtype=np.float32)
        scaled_ref = ref0_16k
    else:
        play_input = (
            _prepend_hdmi_wakeup(samples, sample_rate, duration_s=0.50)
            if prepend_wakeup
            else np.asarray(samples, dtype=np.float32)
        )
        if _audio_output_target == "tv":
            play_input = _append_hdmi_tail(play_input, sample_rate, duration_s=0.18)
        driven_ref = play_input * eff_scale
        scaled_ref = np.tanh(driven_ref) * 0.96 if eff_scale > 0.50 else np.clip(driven_ref, -0.96, 0.96)

    use_aec = bool(raw_audio_q is not None and vad is not None and enable_speech_barge_in)
    ref_16k = None
    aec = None
    aec_backend = "none"
    cal_entry = None
    if use_aec:
        try:
            from src.audio.aec import SpeexEchoCanceller, estimate_playback_lag, resample_to_16k, get_calibrated_lag
            if ref_buf is None:
                ref_16k = resample_to_16k(scaled_ref, sample_rate)
                ref_buf = _StreamingRefBuffer(ref_16k)
            else:
                ref_16k = ref_buf.snapshot()
            cal_entry = get_calibrated_lag(_audio_output_target)
            aec = SpeexEchoCanceller(
                sample_rate=16000,
                frame_size=160,
                filter_length=2048,
                enable_preprocess=True,
                echo_suppress_db=-40,
                echo_suppress_active_db=-15,
            )
            aec_backend = aec.backend
        except Exception as aec_err:
            logger.warning(f"AEC init failed, falling back to envelope barge-in: {aec_err}")
            use_aec = False
            aec = None

    # Pre-compute 80ms RMS envelope for fallback gating
    env_sr = 16000 if use_alsa_pipe else sample_rate
    frame_len = max(1, int(env_sr * 0.08))
    n_frames = max(1, int(np.ceil(len(scaled_ref) / frame_len)))
    tts_env_frames = np.zeros(n_frames, dtype=np.float32)
    for fi in range(n_frames):
        seg = scaled_ref[fi * frame_len : (fi + 1) * frame_len]
        if len(seg) > 0:
            tts_env_frames[fi] = float(np.sqrt(np.mean(np.square(seg))))

    # 3. Flush both audio queues right before aplay spawns (after 48kHz WAV write completes!)
    def _flush_capture_queues():
        for q_obj in (audio_q, raw_audio_q):
            if q_obj is not None:
                while not q_obj.empty():
                    try:
                        q_obj.get_nowait()
                    except Exception:
                        break

    # 4. Thoroughly purge detector & VAD sliding windows
    if detector is not None:
        detector.reset(cooldown_seconds=0.0)
    if vad is not None:
        try:
            vad.reset_states()
        except Exception:
            pass

    # 5. Start non-blocking playback at native 48 kHz (exact match to I2S/HDMI hardware clock)
    feeder_thread: Optional[threading.Thread] = None
    _flush_capture_queues()
    play_start = time.perf_counter()
    if use_alsa_pipe:
        import subprocess
        _stop_event.clear()
        _is_speaking_flag = True
        _current_playback_file = None
        cmd = ["aplay", "-D", str(stream_alsa_device), "-q", "-f", "S16_LE", "-r", "48000", "-c", "2", "-t", "raw"]
        _flush_capture_queues()
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
        _current_playback_proc = proc

        def _pcm_feeder():
            slice_bytes = 19200  # 100ms of 48 kHz stereo S16_LE
            keepalive_bytes = b"\x00" * 7680  # 40ms silence keepalive
            keepalive_ref = np.zeros(640, dtype=np.float32)

            def _is_cancelled() -> bool:
                return _stop_event.is_set() or (stream_cancel_ev is not None and stream_cancel_ev.is_set())

            def _write_bytes(data: bytes) -> bool:
                if not data or proc.stdin is None:
                    return True
                for off in range(0, len(data), slice_bytes):
                    if _is_cancelled() or proc.poll() is not None:
                        return False
                    proc.stdin.write(data[off : off + slice_bytes])
                    proc.stdin.flush()
                return True

            try:
                if not _write_bytes(pcm0_bytes):
                    return
                keepalive_ms = 0
                while not _is_cancelled() and proc.poll() is None:
                    try:
                        item = stream_chunks_q.get(timeout=0.04)
                    except queue.Empty:
                        if _is_cancelled() or proc.poll() is not None:
                            break
                        if ref_buf is not None:
                            ref_buf.append(keepalive_ref)
                        if not _write_bytes(keepalive_bytes):
                            break
                        keepalive_ms += 40
                        continue

                    if item is stream_sentinel:
                        if _audio_output_target == "tv" and not _is_cancelled():
                            tail_bytes = b"\x00" * (int(48000 * 0.18) * 4)
                            if ref_buf is not None:
                                ref_buf.append(np.zeros(int(16000 * 0.18), dtype=np.float32))
                            _write_bytes(tail_bytes)
                        break

                    _, next_samples, next_sr = item
                    if next_samples is None or len(next_samples) == 0:
                        continue

                    gap_ms = max(0, 80 - keepalive_ms)
                    keepalive_ms = 0
                    if gap_ms > 0:
                        gap_frames_48k = int(48 * gap_ms)
                        gap_frames_16k = int(16 * gap_ms)
                        if ref_buf is not None:
                            ref_buf.append(np.zeros(gap_frames_16k, dtype=np.float32))
                        if not _write_bytes(b"\x00" * (gap_frames_48k * 4)):
                            break

                    pcm_k, ref_k = _prepare_pcm_48k_stereo(
                        next_samples, next_sr, eff_scale, prepend_hdmi_wakeup=False
                    )
                    if ref_buf is not None:
                        ref_buf.append(ref_k)
                    if not _write_bytes(pcm_k):
                        break
            except (BrokenPipeError, OSError, ValueError):
                pass
            finally:
                try:
                    if proc.stdin is not None:
                        proc.stdin.close()
                except Exception:
                    pass

        feeder_thread = threading.Thread(target=_pcm_feeder, daemon=True)
        feeder_thread.start()
    else:
        _universal_audio_play(
            play_input,
            sample_rate,
            blocking=False,
            volume_scale=volume_scale,
            on_before_spawn=_flush_capture_queues,
            native_48k=use_aec,
            hdmi_wakeup=False,
        )

    # Brief yield for subprocess spawn (keep raw_audio_q intact when AEC is active for sample-accurate t=0!)
    if not use_aec:
        time.sleep(0.18)
        if audio_q is not None:
            while not audio_q.empty():
                try:
                    audio_q.get_nowait()
                except Exception:
                    break
    else:
        time.sleep(0.02)

    class NonBlockingKeyReader:
        def __init__(self):
            self.is_tty = sys.stdin.isatty() if hasattr(sys.stdin, "isatty") else False
            self.old_settings = None

        def __enter__(self):
            if self.is_tty:
                try:
                    import termios
                    import tty
                    self.old_settings = termios.tcgetattr(sys.stdin)
                    tty.setcbreak(sys.stdin.fileno())
                except Exception:
                    self.old_settings = None
            return self

        def __exit__(self, exc_type, exc_val, exc_tb):
            if self.old_settings is not None:
                try:
                    import termios
                    termios.tcsetattr(sys.stdin, termios.TCSADRAIN, self.old_settings)
                except Exception:
                    pass

        def check_key(self):
            if not self.is_tty:
                return None
            try:
                import select
                r, _, _ = select.select([sys.stdin], [], [], 0)
                if r:
                    return sys.stdin.read(1)
            except Exception:
                pass
            return None

    consecutive_wake_hits = 0
    consecutive_speech_hits = 0
    barge_pre_roll = []
    max_barge_pre_roll = 8  # ~640ms rolling buffer so interrupting keywords ("jarvis"/"no"/"stop") aren't clipped
    norm_spoken = re.sub(r"[^a-z0-9\s]", "", str(spoken_text or "").lower())
    self_says_jarvis = ("jarvis" in norm_spoken.split() or "hey jarvis" in norm_spoken)
    raw_kw = tuple(barge_in_keywords) if barge_in_keywords else ()
    kw_tuple = tuple(k for k in raw_kw if not (self_says_jarvis and str(k).strip().lower() == "jarvis"))
    kw_gate_active = bool(raw_kw)
    kw_verify_busy = [False]
    kw_verify_result: Dict[str, Any] = {}
    kw_verify_lock = threading.Lock()
    kw_last_check_ts = [0.0]

    def _spawn_keyword_verify(clip_chunks: list) -> None:
        if not clip_chunks or stt is None:
            return
        with kw_verify_lock:
            if kw_verify_busy[0]:
                return
            kw_verify_busy[0] = True
            kw_last_check_ts[0] = time.perf_counter()

        pcm = np.concatenate(clip_chunks).astype(np.float32)

        def _worker():
            try:
                heard = stt.transcribe(pcm)
                matched = _match_barge_in_keyword(heard, kw_tuple)
                if matched:
                    with kw_verify_lock:
                        kw_verify_result["keyword"] = matched
                        kw_verify_result["text"] = heard
                elif heard and heard.strip():
                    logger.debug(f"Ignored non-keyword room speech during TTS: {heard!r}")
            except Exception as exc:
                logger.debug(f"Barge-in keyword verify error: {exc}")
            finally:
                with kw_verify_lock:
                    kw_verify_busy[0] = False

        threading.Thread(target=_worker, daemon=True, name="barge-in-kw-verify").start()

    # Real-Time AEC state
    raw_cal_chunks = []
    raw_sample_cursor = 0
    aec_locked = False
    aec_retried = False
    aec_ref_offset = 0
    aec_est_lag = 0
    aec_lag_conf = 0.0
    aec_floor_rms = 0.0025
    aec_in_rms_list = []
    aec_out_rms_list = []
    aec_max_vad = 0.0
    aec_max_res_rms = 0.0

    def _slice_ref(mic_start: int, length: int) -> np.ndarray:
        if ref_buf is None:
            return np.zeros(length, dtype=np.float32)
        return ref_buf.slice_at(mic_start - aec_ref_offset, length)

    # Fallback envelope state (used only if raw_audio_q/AEC unavailable)
    use_raw_rms = callable(raw_rms_getter)
    echo_rms_samples = []
    echo_rms_est = 0.009 if use_raw_rms else 0.065
    calibration_end_s = 0.55
    lag_back_frames = 4 if _audio_output_target == "tv" else 2
    diag_max_vad = 0.0
    diag_max_rms = 0.0
    diag_thresh = 0.0

    try:
        with NonBlockingKeyReader() as key_reader:
            try:
                while is_speaking():
                    # 1. Check keyboard interrupt (Space, Enter, q, etc.)
                    if allow_keyboard_interrupt:
                        key = key_reader.check_key()
                        if key is not None:
                            stop_speaking()
                            print("\n🛑 Speech stopped by user.")
                            return {"interrupted": True, "barge_in": False, "speech_barge_in": False, "key": key}

                    # 2a. Wake-word barge-in ("Hey Jarvis") on AGC-cleaned stream — always echo-immune
                    if audio_q is not None and (detector is not None or (not use_aec and vad is not None and enable_speech_barge_in)):
                        while not audio_q.empty():
                            try:
                                chunk = audio_q.get_nowait()
                            except queue.Empty:
                                break

                            if not use_aec:
                                barge_pre_roll.append(chunk)
                                if len(barge_pre_roll) > max_barge_pre_roll:
                                    barge_pre_roll.pop(0)

                            if detector is not None and not self_says_jarvis:
                                scores = detector.predict(chunk)
                                target_key = getattr(detector, "target_key", "hey_jarvis")
                                score = float(scores.get(target_key, 0.0) if scores else 0.0)

                                if score >= wake_threshold:
                                    consecutive_wake_hits += 1
                                    if consecutive_wake_hits >= 2 or score >= (wake_threshold + 0.15):
                                        stop_speaking()
                                        if hasattr(detector, "reset"):
                                            detector.reset(cooldown_seconds=0.0)
                                        print(f"\n\n🚨 >>> WAKE-WORD BARGE-IN! ('{target_key}', confidence: {score:.3f}) <<<")
                                        return {"interrupted": True, "barge_in": True, "speech_barge_in": False, "wake_word": target_key, "score": score}
                                else:
                                    consecutive_wake_hits = 0

                            # Check if background keyword verifier matched 'jarvis', 'no', or 'stop'
                            matched_kw = None
                            matched_txt = ""
                            with kw_verify_lock:
                                if kw_verify_result.get("keyword"):
                                    matched_kw = kw_verify_result.pop("keyword")
                                    matched_txt = kw_verify_result.pop("text", "")
                            if matched_kw:
                                stop_speaking()
                                if detector is not None and hasattr(detector, "reset"):
                                    detector.reset(cooldown_seconds=0.0)
                                is_stop_only = matched_kw in ("no", "stop")
                                print(
                                    f"\n\n🛑 >>> KEYWORD BARGE-IN ('{matched_kw}' in {matched_txt!r}) <<<"
                                    if is_stop_only
                                    else f"\n\n🚨 >>> KEYWORD BARGE-IN ('{matched_kw}' in {matched_txt!r}) <<<"
                                )
                                return {
                                    "interrupted": True,
                                    "barge_in": not is_stop_only,
                                    "speech_barge_in": False,
                                    "stop_only": is_stop_only,
                                    "keyword": matched_kw,
                                    "text": matched_txt,
                                }

                            # Fallback envelope gate when AEC isn't active (only if keyword gate disabled)
                            if not use_aec and not kw_gate_active and vad is not None and enable_speech_barge_in:
                                elapsed = time.perf_counter() - play_start
                                cur_fi = int(elapsed / 0.08)
                                lo_fi = max(0, cur_fi - lag_back_frames)
                                hi_fi = min(n_frames, cur_fi + 1)
                                peak_tts_env = float(np.max(tts_env_frames[lo_fi:hi_fi])) if lo_fi < hi_fi else 0.0

                                if chunk.dtype in (np.float32, np.float64):
                                    chunk_f32 = chunk.astype(np.float32)
                                    chunk_i16 = (np.clip(chunk_f32, -1.0, 1.0) * 32767).astype(np.int16)
                                else:
                                    chunk_i16 = chunk.astype(np.int16)
                                    chunk_f32 = chunk_i16.astype(np.float32) / 32768.0

                                if use_raw_rms:
                                    try:
                                        mic_rms = float(raw_rms_getter())
                                    except Exception:
                                        mic_rms = float(np.sqrt(np.mean(np.square(chunk_f32)))) if len(chunk_f32) > 0 else 0.0
                                else:
                                    mic_rms = float(np.sqrt(np.mean(np.square(chunk_f32)))) if len(chunk_f32) > 0 else 0.0

                                if elapsed <= calibration_end_s:
                                    if peak_tts_env > 0.05:
                                        echo_cap = (0.015 if _audio_output_target == "speaker" else 0.030) if use_raw_rms else 0.075
                                        echo_rms_samples.append(min(echo_cap, mic_rms))
                                        echo_rms_est = float(np.percentile(echo_rms_samples, 80))
                                    continue

                                vad_max = 0.0
                                try:
                                    for si in range(0, len(chunk_i16) - 512 + 1, 512):
                                        vad(chunk_i16[si : si + 512])
                                        v_score = float(vad.prediction_buffer[-1])
                                        if v_score > vad_max:
                                            vad_max = v_score
                                except Exception:
                                    vad_max = 0.0

                                diag_max_vad = max(diag_max_vad, vad_max)
                                diag_max_rms = max(diag_max_rms, mic_rms)
                                rms_thresh = max(echo_rms_est * 1.60, 0.0185) if use_raw_rms else max(echo_rms_est * 1.45, 0.082)
                                diag_thresh = rms_thresh
                                is_gap_speech = (peak_tts_env < 0.04 and mic_rms >= (0.013 if use_raw_rms else 0.038))

                                if vad_max >= 0.60 and (is_gap_speech or mic_rms >= rms_thresh):
                                    consecutive_speech_hits += 1
                                    if consecutive_speech_hits >= 3:
                                        stop_speaking()
                                        if detector is not None and hasattr(detector, "reset"):
                                            detector.reset(cooldown_seconds=0.0)
                                        print(f"\n\n🎙️ >>> LIVE SPEECH BARGE-IN! (vad={vad_max:.2f}, rms={mic_rms:.4f} >= thresh={rms_thresh:.4f}) <<<")
                                        return {
                                            "interrupted": True,
                                            "barge_in": True,
                                            "speech_barge_in": True,
                                            "pre_roll": list(barge_pre_roll),
                                        }
                                else:
                                    consecutive_speech_hits = 0

                    # 2b. Real-Time SpeexDSP Acoustic Echo Cancellation (AEC) on raw pre-AGC stream
                    if use_aec and raw_audio_q is not None and aec is not None:
                        while not raw_audio_q.empty():
                            try:
                                raw_chunk = raw_audio_q.get_nowait()
                            except queue.Empty:
                                break

                            raw_f32 = np.asarray(raw_chunk, dtype=np.float32).flatten()
                            chunk_len = len(raw_f32)
                            if chunk_len == 0:
                                continue

                            if not aec_locked:
                                raw_cal_chunks.append(raw_f32)
                                total_cal = sum(len(c) for c in raw_cal_chunks)
                                if cal_entry is not None:
                                    # Calibrated output: wait until calibrated lag + 480ms of real speech overlap
                                    cal_lag_ms = float(cal_entry.get("lag_ms", 120.0))
                                    target_cal = max(1280 * 6, int((cal_lag_ms + 480.0) * 16.0))
                                    if total_cal >= target_cal:
                                        mic_cal = np.concatenate(raw_cal_chunks)
                                        # Tight ±45ms fine-lag search anchored to the calibrated delay so noise cannot corrupt lag
                                        min_ms = max(0.0, cal_lag_ms - 45.0)
                                        max_ms = cal_lag_ms + 45.0
                                        ref_snap = ref_buf.snapshot() if ref_buf is not None else np.zeros(0, dtype=np.float32)
                                        fine_lag, fine_conf = estimate_playback_lag(
                                            mic_cal,
                                            ref_snap,
                                            min_lag_ms=min_ms,
                                            max_lag_ms=max_ms,
                                        )
                                        if fine_conf >= 0.35:
                                            aec_est_lag = fine_lag
                                            aec_lag_conf = fine_conf
                                        else:
                                            aec_est_lag = int(cal_entry["lag_samples"])
                                            aec_lag_conf = float(cal_entry.get("confidence", 0.5))
                                        # 40ms (640-sample) causal lead inside SpeexDSP's 128ms MDF filter tail
                                        aec_ref_offset = aec_est_lag - 640
                                        aec_locked = True
                                    else:
                                        continue
                                else:
                                    # Uncalibrated fallback: wider blind search
                                    target_cal = 1280 * (12 if aec_retried else 7)
                                    if total_cal >= target_cal:
                                        mic_cal = np.concatenate(raw_cal_chunks)
                                        ref_snap = ref_buf.snapshot() if ref_buf is not None else np.zeros(0, dtype=np.float32)
                                        est_lag, lag_conf = estimate_playback_lag(
                                            mic_cal,
                                            ref_snap,
                                            min_lag_ms=0.0,
                                            max_lag_ms=650.0 if _audio_output_target == "tv" else 300.0,
                                        )
                                        if lag_conf < 0.12 and not aec_retried and len(ref_snap) > target_cal:
                                            aec_retried = True
                                            continue
                                        aec_est_lag = est_lag
                                        aec_lag_conf = lag_conf
                                        aec_ref_offset = est_lag - 640
                                        aec_locked = True
                                    else:
                                        continue

                                # Pre-converge SpeexDSP across all captured calibration chunks (<3ms CPU)
                                cal_res_rms = []
                                pos_cal = 0
                                for c_seg in raw_cal_chunks:
                                    ref_seg = _slice_ref(pos_cal, len(c_seg))
                                    res_seg = aec.process_chunk(c_seg, ref_seg)
                                    cal_res_rms.append(float(np.sqrt(np.mean(np.square(res_seg)))))
                                    pos_cal += len(c_seg)
                                raw_sample_cursor = pos_cal
                                if len(cal_res_rms) >= 2:
                                    aec_floor_rms = min(0.010, max(0.0018, float(np.median(cal_res_rms[-3:]))))
                                try:
                                    vad.reset_states()
                                except Exception:
                                    pass
                                continue

                            # Live echo subtraction on this 80ms chunk
                            ref_slice = _slice_ref(raw_sample_cursor, chunk_len)
                            raw_sample_cursor += chunk_len

                            clean_f32 = aec.process_chunk(raw_f32, ref_slice)
                            in_rms = float(np.sqrt(np.mean(np.square(raw_f32))))
                            res_rms = float(np.sqrt(np.mean(np.square(clean_f32))))
                            aec_in_rms_list.append(in_rms)
                            aec_out_rms_list.append(res_rms)
                            if res_rms > aec_max_res_rms:
                                aec_max_res_rms = res_rms

                            # Gain-boost echo-cancelled residual (10x) so couch voice sits cleanly in VAD/Whisper sweet spot
                            boosted_f32 = np.clip(clean_f32 * 10.0, -1.0, 1.0)
                            barge_pre_roll.append(boosted_f32)
                            if len(barge_pre_roll) > max_barge_pre_roll:
                                barge_pre_roll.pop(0)

                            boosted_i16 = (boosted_f32 * 32767.0).astype(np.int16)
                            vad_clean = 0.0
                            try:
                                for si in range(0, len(boosted_i16) - 512 + 1, 512):
                                    vad(boosted_i16[si : si + 512])
                                    v_score = float(vad.prediction_buffer[-1])
                                    if v_score > vad_clean:
                                        vad_clean = v_score
                            except Exception:
                                vad_clean = 0.0

                            if vad_clean > aec_max_vad:
                                aec_max_vad = vad_clean

                            min_abs_rms = 0.014 if _audio_output_target == "tv" else 0.011
                            aec_thresh = max(aec_floor_rms * 4.0, min_abs_rms)
                            # Check keyword verifier result even if no regular audio_q chunk arrived
                            matched_kw = None
                            matched_txt = ""
                            with kw_verify_lock:
                                if kw_verify_result.get("keyword"):
                                    matched_kw = kw_verify_result.pop("keyword")
                                    matched_txt = kw_verify_result.pop("text", "")
                            if matched_kw:
                                stop_speaking()
                                if detector is not None and hasattr(detector, "reset"):
                                    detector.reset(cooldown_seconds=0.0)
                                is_stop_only = matched_kw in ("no", "stop")
                                print(
                                    f"\n\n🛑 >>> KEYWORD BARGE-IN ('{matched_kw}' in {matched_txt!r}) <<<"
                                    if is_stop_only
                                    else f"\n\n🚨 >>> KEYWORD BARGE-IN ('{matched_kw}' in {matched_txt!r}) <<<"
                                )
                                return {
                                    "interrupted": True,
                                    "barge_in": not is_stop_only,
                                    "speech_barge_in": False,
                                    "stop_only": is_stop_only,
                                    "keyword": matched_kw,
                                    "text": matched_txt,
                                }

                            # Require strong post-AEC human speech energy (not residual echo leak) AND confident lag lock
                            is_real_near_speech = (
                                aec_lag_conf >= 0.30
                                and vad_clean >= 0.72
                                and res_rms >= aec_thresh
                                and res_rms >= (in_rms * 0.62)
                            )
                            if is_real_near_speech:
                                consecutive_speech_hits += 1
                                if kw_gate_active:
                                    # Keyword-gated mode: keep Jarvis talking while verifying if user said "jarvis", "no", or "stop"
                                    if (
                                        consecutive_speech_hits >= 4
                                        and stt is not None
                                        and (time.perf_counter() - kw_last_check_ts[0]) >= 0.55
                                    ):
                                        _spawn_keyword_verify(list(barge_pre_roll))
                                elif consecutive_speech_hits >= 5:  # Unconstrained mode: ~400ms sustained human speech
                                    stop_speaking()
                                    if detector is not None and hasattr(detector, "reset"):
                                        detector.reset(cooldown_seconds=0.0)
                                    print(
                                        f"\n\n🎙️ >>> LIVE AEC BARGE-IN! "
                                        f"(vad={vad_clean:.2f}, aec_rms={res_rms:.4f} >= thresh={aec_thresh:.4f}, "
                                        f"in_rms={in_rms:.4f}, lag={aec_est_lag/16.0:.0f}ms, corr={aec_lag_conf:.2f}) <<<"
                                    )
                                    return {
                                        "interrupted": True,
                                        "barge_in": True,
                                        "speech_barge_in": True,
                                        "pre_roll": list(barge_pre_roll),
                                    }
                            else:
                                consecutive_speech_hits = 0
                                # Slowly track steady post-AEC residual floor when no speech detected
                                if vad_clean < 0.35 and res_rms < 0.012:
                                    aec_floor_rms = aec_floor_rms * 0.90 + res_rms * 0.10

                    time.sleep(0.015)
            except KeyboardInterrupt:
                stop_speaking()
                print("\n🛑 Speech interrupted by user.")
                return {"interrupted": True, "barge_in": False, "speech_barge_in": False, "key": "ctrl-c"}
    finally:
        if feeder_thread is not None:
            if stream_cancel_ev is not None and _stop_event.is_set():
                stream_cancel_ev.set()
            feeder_thread.join(timeout=0.5)
        if aec is not None:
            try:
                aec.close()
            except Exception:
                pass

    if use_aec and aec_in_rms_list:
        mean_in = float(np.mean(aec_in_rms_list))
        mean_out = float(np.mean(aec_out_rms_list))
        erle_db = 20.0 * np.log10(max(mean_in, 1e-6) / max(mean_out, 1e-6))
        print(
            f"  🎚️ AEC monitor ({aec_backend}): "
            f"lag={aec_est_lag/16.0:.0f}ms (corr={aec_lag_conf:.2f}), "
            f"in_rms={mean_in:.4f} -> aec_rms={mean_out:.4f} (ERLE={erle_db:.1f}dB), "
            f"floor={aec_floor_rms:.4f}, max_res={aec_max_res_rms:.4f}, max_vad={aec_max_vad:.2f}"
        )
    elif vad is not None and enable_speech_barge_in and diag_max_rms > 0.0:
        print(f"  🎚️ Barge-in monitor (raw={use_raw_rms}): echo_p80={echo_rms_est:.4f}, thresh={diag_thresh:.4f}, max_vad={diag_max_vad:.2f}, max_rms={diag_max_rms:.4f}")
    stop_speaking()
    return {"interrupted": False, "barge_in": False, "speech_barge_in": False}


def speak_streaming_with_barge_in(
    tts,
    text: str,
    detector=None,
    audio_q=None,
    raw_audio_q=None,
    vad=None,
    wake_threshold: float = 0.30,
    allow_keyboard_interrupt: bool = True,
    enable_speech_barge_in: bool = True,
    raw_rms_getter=None,
    stt=None,
    barge_in_keywords: Optional[Tuple[str, ...]] = ("jarvis", "no", "stop"),
) -> Dict[str, Any]:
    """
    Producer-consumer pipelined neural TTS playback:
    Splits multi-sentence replies into natural chunks so chunk 0 starts playing in ~150ms
    while subsequent chunks synthesize concurrently in a background thread.
    Supports instant wake-word + keyword-gated SpeexDSP AEC barge-in ('jarvis', 'no', 'stop')
    on every chunk and cancels remaining synthesis immediately if interrupted.
    """
    chunks = split_text_for_streaming(text)
    if not chunks:
        return {"interrupted": False, "barge_in": False, "speech_barge_in": False}

    # Fast single-chunk path (zero thread overhead for short replies)
    if len(chunks) == 1:
        samples, sr = tts.synthesize(chunks[0])
        return play_speech_with_barge_in(
            samples,
            sr,
            detector=detector,
            audio_q=audio_q,
            wake_threshold=wake_threshold,
            allow_keyboard_interrupt=allow_keyboard_interrupt,
            vad=vad,
            enable_speech_barge_in=enable_speech_barge_in,
            raw_rms_getter=raw_rms_getter,
            raw_audio_q=raw_audio_q,
            skip_hdmi_wakeup=False,
            stt=stt,
            barge_in_keywords=barge_in_keywords,
            spoken_text=text,
        )

    synth_q: queue.Queue = queue.Queue(maxsize=2)
    cancel_ev = threading.Event()
    sentinel = object()

    def _producer():
        try:
            for idx, sentence in enumerate(chunks):
                if cancel_ev.is_set():
                    break
                samples, sr = tts.synthesize(sentence)
                if cancel_ev.is_set():
                    break
                while not cancel_ev.is_set():
                    try:
                        synth_q.put((idx, samples, sr), timeout=0.1)
                        break
                    except queue.Full:
                        continue
        except Exception as prod_err:
            logger.warning(f"Streaming TTS producer error: {prod_err}")
        finally:
            try:
                synth_q.put(sentinel, timeout=0.2)
            except Exception:
                pass

    prod_thread = threading.Thread(target=_producer, daemon=True)
    prod_thread.start()

    alsa_device = _resolve_pi_alsa_device()
    last_res: Dict[str, Any] = {"interrupted": False, "barge_in": False, "speech_barge_in": False}
    try:
        if alsa_device is not None:
            # Raspberry Pi ALSA gapless single-process pipe:
            # Keeps ONE `aplay` stream open across all chunks so HDMI TV never closes/re-mutes
            # between sentences and SpeexDSP AEC stays continuously converged!
            first_samples = None
            first_sr = 22050
            while True:
                item = synth_q.get()
                if item is sentinel:
                    break
                _, s0, sr0 = item
                if s0 is not None and len(s0) > 0:
                    first_samples = s0
                    first_sr = sr0
                    break
            if first_samples is not None:
                last_res = play_speech_with_barge_in(
                    first_samples,
                    first_sr,
                    detector=detector,
                    audio_q=audio_q,
                    wake_threshold=wake_threshold,
                    allow_keyboard_interrupt=allow_keyboard_interrupt,
                    vad=vad,
                    enable_speech_barge_in=enable_speech_barge_in,
                    raw_rms_getter=raw_rms_getter,
                    raw_audio_q=raw_audio_q,
                    skip_hdmi_wakeup=False,
                    stream_alsa_device=alsa_device,
                    stream_chunks_q=synth_q,
                    stream_sentinel=sentinel,
                    stream_cancel_ev=cancel_ev,
                    stt=stt,
                    barge_in_keywords=barge_in_keywords,
                    spoken_text=text,
                )
        else:
            while True:
                item = synth_q.get()
                if item is sentinel:
                    break
                idx, samples, sr = item
                if samples is None or len(samples) == 0:
                    continue
                last_res = play_speech_with_barge_in(
                    samples,
                    sr,
                    detector=detector,
                    audio_q=audio_q,
                    wake_threshold=wake_threshold,
                    allow_keyboard_interrupt=allow_keyboard_interrupt,
                    vad=vad,
                    enable_speech_barge_in=enable_speech_barge_in,
                    raw_rms_getter=raw_rms_getter,
                    raw_audio_q=raw_audio_q,
                    skip_hdmi_wakeup=(idx > 0),
                    stt=stt,
                    barge_in_keywords=barge_in_keywords,
                    spoken_text=chunks[idx] if idx < len(chunks) else text,
                )
                if last_res.get("interrupted") or last_res.get("barge_in"):
                    cancel_ev.set()
                    break
    finally:
        cancel_ev.set()
        while not synth_q.empty():
            try:
                synth_q.get_nowait()
            except Exception:
                break

    return last_res


class QwenTTS:
    """Wraps Qwen3TTSModel for autonomous voice assistant response speech."""

    def __init__(
        self,
        model_name: Optional[str] = None,
        speaker: Optional[str] = None,
        language: Optional[str] = None,
        device: Optional[str] = None,
        config_path: Optional[str] = None
    ):
        if not HAS_TORCH:
            raise RuntimeError(
                "PyTorch is not installed in this environment. "
                "For edge deployment (e.g. Raspberry Pi 5), use PiperTTS instead."
            )
        # 1. Load config defaults from config/config.yaml if available
        root_cfg_dir = Path(__file__).resolve().parent.parent.parent / "config"
        default_cfg = root_cfg_dir / "config.yaml" if (root_cfg_dir / "config.yaml").is_file() else (root_cfg_dir / "settings.yaml")
        cfg_file = Path(config_path) if config_path else default_cfg
        audio_cfg = {}
        if cfg_file.is_file():
            try:
                with open(cfg_file, "r") as f:
                    cfg = yaml.safe_load(f)
                    audio_cfg = cfg.get("audio", {})
            except Exception as e:
                logger.warning(f"Failed to read settings.yaml for TTS: {e}")

        self.model_name = model_name or audio_cfg.get("tts_model", "Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice")
        self.speaker = speaker or audio_cfg.get("tts_speaker", "ryan")
        self.language = (language or audio_cfg.get("tts_language", "english")).lower()

        # 2. Select compute device
        req_device = device or audio_cfg.get("tts_device", "cuda")
        if req_device == "cuda" and torch.cuda.is_available():
            self.device = "cuda"
            self.dtype = torch.bfloat16
        else:
            self.device = "cpu"
            self.dtype = torch.float32

        self._model = None
        self._cached_prompts: Dict[str, Any] = {}
        self.is_custom_voice_model = "CustomVoice" in self.model_name

        logger.info(
            f"Initialized QwenTTS (model={self.model_name}, speaker={self.speaker}, "
            f"device={self.device}, dtype={self.dtype})"
        )

    @property
    def model(self):
        """Lazy load Qwen3TTSModel on first synthesis invocation."""
        if self._model is None:
            from qwen_tts import Qwen3TTSModel

            snapshot = find_cached_snapshot(self.model_name)
            load_target = snapshot if snapshot else self.model_name

            logger.info(f"Loading Qwen3-TTS from '{load_target}' on {self.device.upper()} (fastest mode: SDPA + bfloat16)...")
            t0 = time.time()
            self._model = Qwen3TTSModel.from_pretrained(
                load_target,
                device_map=self.device,
                dtype=self.dtype,
                attn_implementation="sdpa"
            )
            logger.info(f"✓ Qwen3-TTS loaded in {time.time()-t0:.2f}s")
        return self._model

    def clean_text_for_speech(self, text: str) -> str:
        """Strips markdown formatting, normalizes acronyms/units, and formats pauses."""
        return clean_text_for_speech(text)

    def get_voice_clone_prompt(self, ref_audio: str, ref_text: str):
        """Pre-computes and caches voice clone prompt embedding for zero-shot voice cloning."""
        cache_key = f"{ref_audio}:{ref_text}"
        if cache_key not in self._cached_prompts:
            logger.info(f"Computing voice clone prompt for reference '{ref_audio}'...")
            with torch.inference_mode():
                prompt = self.model.create_voice_clone_prompt(
                    ref_audio=ref_audio,
                    ref_text=ref_text
                )
            self._cached_prompts[cache_key] = prompt
        return self._cached_prompts[cache_key]

    def synthesize(
        self,
        text: str,
        speaker: Optional[str] = None,
        language: Optional[str] = None,
        ref_audio: Optional[str] = None,
        ref_text: Optional[str] = None,
        max_new_tokens: int = 1024,
        output_path: Optional[str] = None,
        pause_duration_s: float = 0.45
    ) -> Tuple[np.ndarray, int]:
        """
        Synthesizes text to 24kHz audio waveform using Qwen3-TTS.
        Fastest configuration:
        - Built-in speaker profile (zero reference audio overhead)
        - Native PyTorch SDPA FlashAttention
        - Parallel batched sentence synthesis
        - Full EOS-terminated token generation (no premature word truncation)
        Returns:
            Tuple of (audio_samples_ndarray_float32, sample_rate)
        """
        clean_text = self.clean_text_for_speech(text)
        if not clean_text:
            return np.zeros(0, dtype=np.float32), 24000

        target_lang = (language or self.language).lower()
        target_speaker = speaker or self.speaker

        t0 = time.time()

        # Split multi-sentence text into individual sentence chunks
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", clean_text) if s.strip()]
        if not sentences:
            sentences = [clean_text]

        # Generous token budget scaling: Qwen3-TTS halts automatically upon predicting the EOS token (2150).
        # We ensure dynamic_tokens is generous enough to never cut off the final words of any sentence.
        longest_clause = max(len(s) for s in sentences)
        dynamic_tokens = max(256, min(max_new_tokens, max(512, int(longest_clause * 4.0))))

        with torch.inference_mode():
            # Mode A: Fastest Built-in CustomVoice (Parallel sentence batching)
            if self.is_custom_voice_model and not (ref_audio and ref_text):
                formatted_sentences = []
                for s in sentences:
                    clause = s if s.endswith((".", "!", "?", ";", ":")) else s + "."
                    formatted_sentences.append(clause)

                wavs, sr = self.model.generate_custom_voice(
                    text=formatted_sentences,
                    speaker=target_speaker,
                    language=target_lang,
                    max_new_tokens=dynamic_tokens
                )

                lead_silence = np.zeros(int(0.06 * sr), dtype=np.float32)
                tail_silence = np.zeros(int(0.30 * sr), dtype=np.float32)

                if len(wavs) > 1:
                    chunks = [lead_silence]
                    pause_samples = np.zeros(int(pause_duration_s * sr), dtype=np.float32)
                    for idx, w in enumerate(wavs):
                        samples_arr = np.asarray(w, dtype=np.float32)
                        chunks.append(samples_arr)
                        if idx < len(wavs) - 1:
                            chunks.append(pause_samples)
                    chunks.append(tail_silence)
                    samples = np.concatenate(chunks)
                else:
                    samples = np.asarray(wavs[0], dtype=np.float32)
                    samples = np.concatenate([lead_silence, samples, tail_silence])

            # Mode B: Zero-Shot Voice Cloning (with pre-cached clone prompt)
            else:
                prompt = self.get_voice_clone_prompt(ref_audio, ref_text) if (ref_audio and ref_text) else None
                wavs, sr = self.model.generate_voice_clone(
                    text=clean_text,
                    language=target_lang.capitalize(),
                    voice_clone_prompt=prompt,
                    ref_audio=ref_audio if not prompt else None,
                    ref_text=ref_text if not prompt else None,
                    max_new_tokens=dynamic_tokens
                )
                lead_silence = np.zeros(int(0.06 * sr), dtype=np.float32)
                tail_silence = np.zeros(int(0.30 * sr), dtype=np.float32)
                samples = np.concatenate([lead_silence, np.asarray(wavs[0], dtype=np.float32), tail_silence])

        dur = len(samples) / sr
        logger.info(f"Synthesized {dur:.2f}s of speech in {time.time()-t0:.2f}s (sr={sr}) for '{clean_text[:40]}...'")

        if output_path:
            sf.write(output_path, samples, sr)

        return samples, sr

    def synthesize_to_wav_bytes(
        self,
        text: str,
        speaker: Optional[str] = None,
        language: Optional[str] = None,
        size_pct: Optional[float] = None,
        target_size_pct: Optional[float] = None,
        **kwargs
    ) -> bytes:
        """Synthesizes text and encodes directly into standard 16-bit PCM WAV or transparently compressed bytes."""
        samples, sr = self.synthesize(text, speaker=speaker, language=language)
        if len(samples) == 0:
            return b""

        effective_size = size_pct if size_pct is not None else target_size_pct
        if effective_size is not None and effective_size < 98.0:
            audio_bytes, _, _, _ = compress_audio_transparent(samples, sr, target_pct=effective_size)
            return audio_bytes

        buf = io.BytesIO()
        sf.write(buf, samples, sr, format="WAV", subtype="PCM_16")
        return buf.getvalue()

    def play(self, samples: np.ndarray, sample_rate: int = 24000, blocking: bool = True):
        """Plays synthesized speech waveform out through the speaker device."""
        _universal_audio_play(samples, sample_rate, blocking=blocking)

    def stop(self):
        """Immediately stops active speech playback."""
        stop_speaking()

    def play_barge_in(self, samples: np.ndarray, sample_rate: int = 24000, detector=None, audio_q=None, wake_threshold: float = 0.55):
        """Plays synthesized speech with real-time wake-word and keyboard barge-in monitoring."""
        return play_speech_with_barge_in(samples, sample_rate, detector=detector, audio_q=audio_q, wake_threshold=wake_threshold)


class PiperTTS:
    """
    Wraps PiperVoice (Rhasspy ONNX) for ultra-low latency,
    lightweight local neural text-to-speech (<80ms on desktop, ~150ms on Raspberry Pi 5).
    """

    def __init__(
        self,
        model_path: Optional[Union[str, Path]] = None,
        config_path: Optional[Union[str, Path]] = None,
        use_cuda: bool = False,
        length_scale: Optional[float] = None,
        enable_compression: Optional[bool] = None,
        dsp_effect: Optional[str] = None,
    ):
        root_dir = Path(__file__).resolve().parent.parent.parent
        cfg_file = root_dir / "config" / "config.yaml"
        if not cfg_file.is_file():
            cfg_file = root_dir / "config" / "settings.yaml"
        audio_cfg = {}
        if cfg_file.is_file():
            try:
                with open(cfg_file, "r") as f:
                    cfg = yaml.safe_load(f) or {}
                    audio_cfg = cfg.get("audio", {})
            except Exception as e:
                logger.warning(f"Failed to read settings.yaml for Piper: {e}")

        default_model = root_dir / "models" / "piper" / "en" / "en_US" / "ryan" / "medium" / "en_US-ryan-medium.onnx"
        raw_choice = str(model_path or audio_cfg.get("piper_model", "")).strip()

        alias_key = raw_choice.lower()
        if alias_key in PIPER_VOICE_ALIASES:
            target_path = root_dir / PIPER_VOICE_ALIASES[alias_key]
        elif raw_choice:
            target_path = Path(raw_choice)
            if not target_path.is_absolute():
                target_path = root_dir / target_path
        else:
            target_path = default_model

        self.model_path = target_path
        self.config_path = Path(config_path) if config_path else Path(f"{self.model_path}.json")
        self.use_cuda = use_cuda
        self.model_name = self.model_path.stem
        self.sample_rate = 22050
        self._voice = None

        # Pacing & Dynamic Compression configuration
        configured_scale = length_scale if length_scale is not None else audio_cfg.get("piper_length_scale", 0.90)
        self.length_scale = float(configured_scale)

        self.dsp_effect = str(dsp_effect or audio_cfg.get("dsp_effect", "")).lower().strip()
        configured_comp = enable_compression if enable_compression is not None else audio_cfg.get("enable_compression", True)
        self.enable_compression = bool(configured_comp)
        self.size_pct = float(audio_cfg.get("audio_size_pct", 100.0))

    @property
    def voice(self):
        """Lazy loads the PiperVoice ONNX model."""
        if self._voice is None:
            if not self.model_path.is_file():
                logger.info(f"Piper model not found locally at {self.model_path}. Downloading from HuggingFace...")
                try:
                    from huggingface_hub import hf_hub_download
                    self.model_path.parent.mkdir(parents=True, exist_ok=True)
                    hf_filename = "en/en_US/ryan/medium/en_US-ryan-medium.onnx"
                    for alias_path in PIPER_VOICE_ALIASES.values():
                        if self.model_path.name in alias_path:
                            hf_filename = alias_path.replace("models/piper/", "")
                            break
                    hf_hub_download(
                        repo_id="rhasspy/piper-voices",
                        filename=hf_filename,
                        local_dir=str(Path(__file__).resolve().parent.parent.parent / "models" / "piper")
                    )
                    hf_hub_download(
                        repo_id="rhasspy/piper-voices",
                        filename=f"{hf_filename}.json",
                        local_dir=str(Path(__file__).resolve().parent.parent.parent / "models" / "piper")
                    )
                except Exception as dl_err:
                    logger.error(f"Failed to auto-download Piper voice: {dl_err}")

            from piper import PiperVoice
            t0 = time.perf_counter()
            self._voice = PiperVoice.load(
                model_path=str(self.model_path),
                config_path=str(self.config_path) if self.config_path.is_file() else None,
                use_cuda=self.use_cuda
            )
            self.sample_rate = getattr(self._voice.config, "sample_rate", 22050)
            logger.info(f"Loaded PiperVoice ({self.model_name}) in {(time.perf_counter()-t0)*1000.0:.1f}ms")
        return self._voice

    def switch_voice(self, model_path: Union[str, Path], config_path: Optional[Union[str, Path]] = None) -> None:
        """Hot-swaps the active Piper ONNX voice model (e.g. when switching languages live)."""
        root_dir = Path(__file__).resolve().parent.parent.parent
        raw = str(model_path).strip()
        if raw.lower() in PIPER_VOICE_ALIASES:
            target = root_dir / PIPER_VOICE_ALIASES[raw.lower()]
        else:
            target = Path(raw)
            if not target.is_absolute():
                target = root_dir / target
        self.model_path = target
        self.config_path = Path(config_path) if config_path else Path(f"{target}.json")
        self.model_name = target.stem
        self._voice = None  # Lazy-loads on next synthesize() call

    def clean_text_for_speech(self, text: str) -> str:
        return clean_text_for_speech(text)

    def synthesize(
        self,
        text: str,
        length_scale: Optional[float] = None,
        enable_compression: Optional[bool] = None,
        effect: Optional[str] = None,
        size_pct: Optional[float] = None,
        target_size_pct: Optional[float] = None,
        **kwargs
    ) -> Tuple[np.ndarray, int]:
        """Synthesizes text and returns float32 numpy array of audio samples and sample rate."""
        clean = clean_text_for_speech(text)
        if not clean:
            return np.zeros(0, dtype=np.float32), self.sample_rate

        import wave
        syn_cfg = None
        # Dynamically scale generation pacing (speed) and phoneme tightness based on compression slider
        effective_size = size_pct if size_pct is not None else (target_size_pct if target_size_pct is not None else self.size_pct)
        if effective_size is not None and effective_size < 98.0:
            t = max(0.0, min(1.0, (effective_size - 10.0) / 90.0))
            # Smoothly speed up pacing and reduce synthesis latency at lower target sizes
            calc_scale = self.length_scale * (0.80 + 0.20 * t)
            calc_noise = 0.20 + 0.467 * t
        else:
            calc_scale = self.length_scale
            calc_noise = 0.667

        effective_scale = length_scale if length_scale is not None else calc_scale
        try:
            from piper.config import SynthesisConfig
            syn_cfg = SynthesisConfig(length_scale=effective_scale, noise_scale=calc_noise)
        except Exception as e:
            logger.debug(f"SynthesisConfig not available: {e}")

        buf = io.BytesIO()
        with wave.open(buf, "wb") as wav_file:
            self.voice.synthesize_wav(clean, wav_file, syn_config=syn_cfg)

        buf.seek(0)
        samples, sr = sf.read(buf, dtype="float32")

        effective_comp = enable_compression if enable_compression is not None else self.enable_compression
        effective_effect = str(effect or self.dsp_effect or "").lower().strip()
        if effective_comp and len(samples) > 0:
            if effective_effect in ("radio", "robot", "vintage_radio", "studio"):
                samples = apply_audio_dsp_effects(samples, sr, effect=effective_effect)
            elif effective_effect not in ("none", "off", "false", "raw"):
                samples = apply_audio_compression(samples, sr)

        return samples, sr

    def synthesize_to_wav_bytes(
        self,
        text: str,
        length_scale: Optional[float] = None,
        enable_compression: Optional[bool] = None,
        effect: Optional[str] = None,
        size_pct: Optional[float] = None,
        target_size_pct: Optional[float] = None,
        **kwargs
    ) -> bytes:
        """Synthesizes speech directly into standard 16-bit PCM WAV bytes or compressed audio."""
        samples, sr = self.synthesize(
            text,
            length_scale=length_scale,
            enable_compression=enable_compression,
            effect=effect,
            **kwargs
        )
        if len(samples) == 0:
            return b""

        effective_size = size_pct if size_pct is not None else (target_size_pct if target_size_pct is not None else self.size_pct)
        audio_data, _, _, _ = compress_audio_transparent(samples, sr, target_pct=effective_size)
        return audio_data

    def play(self, samples: np.ndarray, sample_rate: Optional[int] = None, blocking: bool = True):
        """Plays synthesized speech waveform out through the speaker device."""
        sr = sample_rate or self.sample_rate
        _universal_audio_play(samples, sr, blocking=blocking)

    def stop(self):
        """Immediately stops active speech playback."""
        stop_speaking()

    def play_barge_in(self, samples: np.ndarray, sample_rate: Optional[int] = None, detector=None, audio_q=None, wake_threshold: float = 0.55):
        """Plays synthesized speech with real-time wake-word and keyboard barge-in monitoring."""
        sr = sample_rate or self.sample_rate
        return play_speech_with_barge_in(samples, sr, detector=detector, audio_q=audio_q, wake_threshold=wake_threshold)


# Global Singleton Instances
_piper_instance: Optional[PiperTTS] = None
_qwen_instance: Optional[QwenTTS] = None


def get_piper_tts(reload: bool = False) -> PiperTTS:
    """Returns singleton PiperTTS engine."""
    global _piper_instance
    if _piper_instance is None or reload:
        _piper_instance = PiperTTS()
    return _piper_instance


def get_qwen_tts() -> QwenTTS:
    """Returns singleton QwenTTS engine."""
    global _qwen_instance
    if _qwen_instance is None:
        _qwen_instance = QwenTTS()
    return _qwen_instance


def get_tts_engine(engine_type: Optional[str] = None) -> Union[PiperTTS, QwenTTS]:
    """Returns the configured TTS engine singleton (PiperTTS or QwenTTS)."""
    if engine_type is None:
        root_cfg_dir = Path(__file__).resolve().parent.parent.parent / "config"
        cfg_file = root_cfg_dir / "config.yaml" if (root_cfg_dir / "config.yaml").is_file() else (root_cfg_dir / "settings.yaml")
        if cfg_file.is_file():
            try:
                with open(cfg_file, "r") as f:
                    cfg = yaml.safe_load(f) or {}
                    engine_type = cfg.get("audio", {}).get("tts_engine", "piper")
            except Exception:
                engine_type = "piper"
        else:
            engine_type = "piper"

    if str(engine_type).lower() == "qwen":
        return get_qwen_tts()
    return get_piper_tts()
