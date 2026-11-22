"""
Real-Time Acoustic Echo Cancellation (AEC) for Full-Duplex HRI Voice Barge-In.

Subtracts J.A.R.V.I.S.'s own outgoing TTS playback waveform from the live I2S
microphone stream using:
1. FFT Cross-Correlation Delay Estimation (sample-accurate lag lock covering both
   I2S MAX98357A ~60-150ms and HDMI TV ~120-350ms playback paths).
2. SpeexDSP Multi-Delay Block Frequency-Domain Adaptive Filter (MDF/PBFDAF) +
   coupled Speex residual echo suppressor via ctypes to `libspeexdsp.so.1`
   (with a pure-NumPy NLMS fallback if `libspeexdsp` is unavailable).
"""

import ctypes
import ctypes.util
import json
import logging
import queue
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
import numpy as np

logger = logging.getLogger("aec_engine")

_DEFAULT_CALIBRATION_PATH = Path(__file__).resolve().parent.parent.parent / "config" / "aec_calibration.json"
_active_raw_audio_q: Optional[queue.Queue] = None
_raw_q_lock = threading.Lock()


def register_raw_audio_queue(q: Optional[queue.Queue]) -> None:
    """Registers the live voice-loop raw pre-AGC 16kHz audio queue for calibration and AEC."""
    global _active_raw_audio_q
    with _raw_q_lock:
        _active_raw_audio_q = q


def get_raw_audio_queue() -> Optional[queue.Queue]:
    """Returns the currently registered live raw audio queue, if any."""
    with _raw_q_lock:
        return _active_raw_audio_q


def generate_calibration_chirp(
    sample_rate: int = 16000,
    duration_s: float = 0.25,
    f0: float = 350.0,
    f1: float = 3800.0,
) -> np.ndarray:
    """
    Generates a Hann-windowed logarithmic chirp (350 Hz -> 3800 Hz) for high-SNR
    matched-filter acoustic round-trip delay calibration across I2S and HDMI TV outputs.
    """
    n = max(160, int(round(sample_rate * duration_s)))
    t = np.linspace(0.0, duration_s, n, endpoint=False, dtype=np.float64)
    k = np.log(f1 / f0) / duration_s
    phase = 2.0 * np.pi * f0 * (np.exp(k * t) - 1.0) / k
    window = np.hanning(n)
    chirp = (np.sin(phase) * window * 0.72).astype(np.float32)
    return chirp


def load_aec_calibration(path: Optional[Path] = None) -> Dict[str, Any]:
    """Loads persisted per-output AEC round-trip delay calibration from disk."""
    p = Path(path) if path else _DEFAULT_CALIBRATION_PATH
    if not p.is_file():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_aec_calibration(
    output_name: str,
    lag_samples: int,
    confidence: float,
    echo_gain: float = 0.0,
    path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Persists measured round-trip delay calibration for 'speaker' or 'tv'."""
    p = Path(path) if path else _DEFAULT_CALIBRATION_PATH
    data = load_aec_calibration(p)
    entry = {
        "lag_samples": int(lag_samples),
        "lag_ms": round(float(lag_samples) / 16.0, 2),
        "confidence": round(float(confidence), 4),
        "echo_gain": round(float(echo_gain), 5),
        "updated_at": round(time.time(), 1),
    }
    data[str(output_name).lower()] = entry
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    except Exception as exc:
        logger.warning(f"Failed to persist AEC calibration to {p}: {exc}")
    return entry


def get_calibrated_lag(output_name: str, path: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    """Returns calibrated delay entry for the given audio output ('speaker' or 'tv'), if available."""
    data = load_aec_calibration(path)
    entry = data.get(str(output_name).lower())
    if isinstance(entry, dict) and "lag_samples" in entry:
        return entry
    return None


def estimate_envelope_lag(
    mic_16k: np.ndarray,
    ref_16k: np.ndarray,
    min_lag_ms: float = 0.0,
    max_lag_ms: float = 900.0,
    sample_rate: int = 16000,
    env_step: int = 32,
) -> Tuple[int, float]:
    """
    Phase-invariant acoustic envelope cross-correlation (immune to TV EQ phase shift
    and across-the-room reverberation). Computes smoothed RMS envelopes at 2 ms resolution
    (env_step=32 samples @ 16 kHz) and finds the lag maximizing normalized correlation.
    """
    m = np.asarray(mic_16k, dtype=np.float32).flatten()
    r = np.asarray(ref_16k, dtype=np.float32).flatten()
    if len(m) < env_step * 10 or len(r) < env_step * 10:
        return 0, 0.0

    # Bandpass around 300-3800 Hz to suppress low-frequency room hum & high-frequency hiss
    try:
        import scipy.signal
        b, a = scipy.signal.butter(2, [300.0, 3800.0], btype="bandpass", fs=sample_rate)
        m_bp = scipy.signal.lfilter(b, a, m - np.mean(m))
        r_bp = scipy.signal.lfilter(b, a, r - np.mean(r))
    except Exception:
        m_bp = m - np.mean(m)
        r_bp = r - np.mean(r)

    # Frame-wise RMS envelope (2ms hop)
    nm = len(m_bp) // env_step
    nr = len(r_bp) // env_step
    m_env = np.sqrt(np.mean(m_bp[: nm * env_step].reshape(nm, env_step) ** 2, axis=1))
    r_env = np.sqrt(np.mean(r_bp[: nr * env_step].reshape(nr, env_step) ** 2, axis=1))

    m_env = m_env - np.mean(m_env)
    r_env = r_env - np.mean(r_env)
    if float(np.linalg.norm(m_env)) < 1e-6 or float(np.linalg.norm(r_env)) < 1e-6:
        return 0, 0.0

    try:
        import scipy.signal
        corr = scipy.signal.correlate(m_env, r_env, mode="full", method="fft")
    except Exception:
        corr = np.correlate(m_env, r_env, mode="full")

    zero_idx = len(r_env) - 1
    min_d = int(round((min_lag_ms * sample_rate / 1000.0) / env_step))
    max_d = min(len(m_env) - len(r_env), int(round((max_lag_ms * sample_rate / 1000.0) / env_step)))
    if max_d <= min_d:
        return max(0, min_d * env_step), 0.0

    lo = max(0, zero_idx + min_d)
    hi = min(len(corr), zero_idx + max_d + 1)
    if lo >= hi:
        return max(0, min_d * env_step), 0.0

    best_rel = int(np.argmax(corr[lo:hi]))
    best_d_env = min_d + best_rel
    m_ov = m_env[best_d_env : best_d_env + len(r_env)]
    denom = float(np.linalg.norm(m_ov) * np.linalg.norm(r_env))
    conf = float(max(0.0, np.dot(m_ov, r_env)) / denom) if denom > 1e-8 else 0.0
    return int(best_d_env * env_step), min(1.0, conf)


def calibrate_audio_delay(
    output_target: Optional[str] = None,
    raw_audio_q: Optional[queue.Queue] = None,
    record_seconds: float = 1.25,
    calibration_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Actively measures acoustic + audio-pipeline round-trip delay (in samples and ms)
    for the active output device ('speaker' or 'tv') using a logarithmic chirp
    and hybrid waveform + phase-invariant envelope FFT cross-correlation, then persists it.
    For HDMI TVs, prepends a quiet 650ms HDMI audio wake-up preamble so the TV's
    IEC958 decoder unlocks before the chirp fires.
    """
    from src.audio.tts import get_audio_output, set_audio_output, _universal_audio_play, stop_speaking

    if output_target:
        sw = set_audio_output(output_target, sync_airplay=False)
        if not sw.get("success", False):
            return sw

    active_out = get_audio_output()
    is_tv = (active_out == "tv")
    label = "TV over HDMI" if is_tv else "built-in speaker"

    # Build probe signal: for HDMI TVs, prepend a 650ms ultra-quiet wake-up hum so the TV unmutes its HDMI audio decoder first
    chirp = generate_calibration_chirp(sample_rate=16000, duration_s=0.32 if is_tv else 0.25)
    preamble_samples = int(0.65 * 16000) if is_tv else 0
    if preamble_samples > 0:
        t_pre = np.linspace(0.0, preamble_samples / 16000.0, preamble_samples, endpoint=False, dtype=np.float32)
        wake_hum = (np.sin(2.0 * np.pi * 220.0 * t_pre) * 0.015).astype(np.float32)
        probe = np.concatenate([wake_hum, chirp])
        eff_record_s = max(record_seconds, 2.10)
    else:
        probe = chirp
        eff_record_s = record_seconds

    q_use = raw_audio_q if raw_audio_q is not None else get_raw_audio_queue()
    stop_speaking()

    mic_rec = None
    if q_use is not None:
        def _flush_q():
            while not q_use.empty():
                try:
                    q_use.get_nowait()
                except Exception:
                    break

        _flush_q()
        _universal_audio_play(
            probe,
            16000,
            blocking=False,
            volume_scale=0.95 if is_tv else 0.85,
            on_before_spawn=_flush_q,
            native_48k=True,
            hdmi_wakeup=False,
        )

        target_samples = int(round(eff_record_s * 16000))
        chunks = []
        collected = 0
        deadline = time.perf_counter() + eff_record_s + 0.7
        while collected < target_samples and time.perf_counter() < deadline:
            try:
                c = q_use.get(timeout=0.15)
                c_f32 = np.asarray(c, dtype=np.float32).flatten()
                chunks.append(c_f32)
                collected += len(c_f32)
            except queue.Empty:
                continue
        if chunks:
            mic_rec = np.concatenate(chunks)
    else:
        # Standalone fallback when voice loop isn't running
        try:
            import sounddevice as sd
            capture_rate = 16000
            capture_ch = 1
            target_dev = None
            for idx, dev in enumerate(sd.query_devices()):
                if "voicehat" in dev["name"].lower():
                    target_dev = idx
                    capture_rate = 48000
                    capture_ch = 2
                    break
            rec = sd.rec(int(round(eff_record_s * capture_rate)), samplerate=capture_rate, channels=capture_ch, device=target_dev, dtype="float32")
            time.sleep(0.02)
            _universal_audio_play(probe, 16000, blocking=False, volume_scale=0.95 if is_tv else 0.85)
            sd.wait()
            ch0 = rec[:, 0] if rec.ndim > 1 else rec.flatten()
            dec = capture_rate // 16000 if capture_rate >= 16000 else 1
            mic_rec = ch0[::dec].astype(np.float32)
        except Exception as exc:
            return {
                "success": False,
                "output": active_out,
                "message": f"Calibration failed because microphone capture was unavailable: {exc}",
            }

    stop_speaking()
    if mic_rec is None or len(mic_rec) < preamble_samples + len(chirp) + 800:
        return {
            "success": False,
            "output": active_out,
            "message": f"Calibration failed: did not receive enough microphone audio for {label}.",
        }

    # Slice off the known preamble window so detected lag is true playback->mic delay
    mic_search = mic_rec[preamble_samples:]
    max_search_ms = min(900.0, (len(mic_search) - len(chirp)) / 16.0)

    # 1. Raw waveform matched-filter correlation (pinpoint sample accuracy for close speaker)
    wf_lag, wf_conf = estimate_playback_lag(
        mic_search,
        chirp,
        min_lag_ms=5.0,
        max_lag_ms=max_search_ms,
        sample_rate=16000,
    )
    # 2. Phase-invariant envelope correlation (reverb & TV-EQ resilient for across-the-room TV)
    env_lag, env_conf = estimate_envelope_lag(
        mic_search,
        chirp,
        min_lag_ms=5.0,
        max_lag_ms=max_search_ms,
        sample_rate=16000,
    )

    if wf_conf >= 0.22 or wf_conf >= env_conf:
        lag_samples, conf, method = wf_lag, wf_conf, "waveform"
    else:
        # Refine envelope peak with a tight ±12ms waveform search if possible
        fine_lo = max(5.0, (env_lag / 16.0) - 12.0)
        fine_hi = min(max_search_ms, (env_lag / 16.0) + 12.0)
        f_lag, f_conf = estimate_playback_lag(mic_search, chirp, min_lag_ms=fine_lo, max_lag_ms=fine_hi, sample_rate=16000)
        lag_samples = f_lag if f_conf >= 0.12 else env_lag
        conf = env_conf
        method = "envelope"

    lag_ms = round(lag_samples / 16.0, 1)

    chirp_rms = float(np.sqrt(np.mean(np.square(chirp))))
    ov_end = min(len(mic_search), lag_samples + len(chirp))
    ov_seg = mic_search[lag_samples:ov_end] if lag_samples < ov_end else np.zeros(1, dtype=np.float32)
    mic_echo_rms = float(np.sqrt(np.mean(np.square(ov_seg - np.mean(ov_seg)))))
    echo_gain = mic_echo_rms / max(chirp_rms, 1e-6)

    min_accept_conf = 0.20 if method == "envelope" else 0.14
    if conf < min_accept_conf:
        return {
            "success": False,
            "output": active_out,
            "lag_samples": int(lag_samples),
            "lag_ms": lag_ms,
            "confidence": round(conf, 3),
            "echo_gain": round(echo_gain, 5),
            "method": method,
            "message": (
                f"Could not detect a strong calibration chirp from {label} "
                f"(confidence {int(round(conf * 100))} percent). Make sure the output is unmuted and try again."
            ),
        }

    entry = save_aec_calibration(
        output_name=active_out,
        lag_samples=lag_samples,
        confidence=conf,
        echo_gain=echo_gain,
        path=calibration_path,
    )
    return {
        "success": True,
        "output": active_out,
        "method": method,
        **entry,
        "message": (
            f"Calibrated {label} audio delay to {int(round(lag_ms))} milliseconds "
            f"with {int(round(conf * 100))} percent confidence."
        ),
    }

# SpeexDSP C API constants (from <speex/speex_echo.h> & <speex/speex_preprocess.h>)
_SPEEX_ECHO_SET_SAMPLING_RATE = 24
_SPEEX_PREPROCESS_SET_DENOISE = 0
_SPEEX_PREPROCESS_SET_NOISE_SUPPRESS = 18
_SPEEX_PREPROCESS_SET_ECHO_SUPPRESS = 20
_SPEEX_PREPROCESS_SET_ECHO_SUPPRESS_ACTIVE = 22
_SPEEX_PREPROCESS_SET_ECHO_STATE = 24


def _load_speexdsp() -> Optional[ctypes.CDLL]:
    """Attempts to load libspeexdsp.so.1 via ctypes."""
    candidates = [
        "libspeexdsp.so.1",
        ctypes.util.find_library("speexdsp"),
        "/usr/lib/aarch64-linux-gnu/libspeexdsp.so.1",
        "/usr/lib/x86_64-linux-gnu/libspeexdsp.so.1",
        "/usr/lib/libspeexdsp.so.1",
    ]
    for path in candidates:
        if not path:
            continue
        try:
            lib = ctypes.CDLL(path)
            lib.speex_echo_state_init.argtypes = [ctypes.c_int, ctypes.c_int]
            lib.speex_echo_state_init.restype = ctypes.c_void_p
            lib.speex_echo_state_destroy.argtypes = [ctypes.c_void_p]
            lib.speex_echo_state_destroy.restype = None
            lib.speex_echo_ctl.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
            lib.speex_echo_ctl.restype = ctypes.c_int
            lib.speex_echo_cancellation.argtypes = [
                ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_int16),
                ctypes.POINTER(ctypes.c_int16),
                ctypes.POINTER(ctypes.c_int16),
            ]
            lib.speex_echo_cancellation.restype = None

            lib.speex_preprocess_state_init.argtypes = [ctypes.c_int, ctypes.c_int]
            lib.speex_preprocess_state_init.restype = ctypes.c_void_p
            lib.speex_preprocess_state_destroy.argtypes = [ctypes.c_void_p]
            lib.speex_preprocess_state_destroy.restype = None
            lib.speex_preprocess_ctl.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
            lib.speex_preprocess_ctl.restype = ctypes.c_int
            lib.speex_preprocess_run.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_int16)]
            lib.speex_preprocess_run.restype = ctypes.c_int
            return lib
        except OSError:
            continue
    return None


_SPEEX_LIB: Optional[ctypes.CDLL] = _load_speexdsp()


def resample_to_16k(samples: np.ndarray, orig_sr: int) -> np.ndarray:
    """Resamples a 1-D float32 audio array from orig_sr to 16000 Hz."""
    x = np.asarray(samples, dtype=np.float32).flatten()
    if len(x) == 0 or orig_sr == 16000:
        return x
    try:
        from math import gcd
        import scipy.signal
        g = gcd(16000, int(orig_sr))
        up = 16000 // g
        down = int(orig_sr) // g
        return scipy.signal.resample_poly(x, up, down).astype(np.float32)
    except Exception:
        new_len = max(1, int(round(len(x) * 16000.0 / float(orig_sr))))
        xp = np.linspace(0.0, 1.0, len(x), endpoint=False)
        fp = np.linspace(0.0, 1.0, new_len, endpoint=False)
        return np.interp(fp, xp, x).astype(np.float32)


def estimate_playback_lag(
    mic_16k: np.ndarray,
    ref_16k: np.ndarray,
    min_lag_ms: float = 0.0,
    max_lag_ms: float = 420.0,
    sample_rate: int = 16000,
) -> Tuple[int, float]:
    """
    Estimates the positive playback-to-microphone delay D (in samples) where
    mic[n] ~= h * ref[n - D], using FFT cross-correlation.

    Returns:
        (lag_samples: int, normalized_confidence: float in [0.0, 1.0])
    """
    m = np.asarray(mic_16k, dtype=np.float32).flatten()
    r = np.asarray(ref_16k, dtype=np.float32).flatten()
    if len(m) < 320 or len(r) < 320:
        return 0, 0.0

    # Zero-mean both signals to remove any I2S DC offset before correlation
    m = m - np.mean(m)
    r_seg = r[: len(m)]
    r_seg = r_seg - np.mean(r_seg)

    m_norm = float(np.linalg.norm(m))
    r_norm = float(np.linalg.norm(r_seg))
    if m_norm < 1e-6 or r_norm < 1e-6:
        return 0, 0.0

    try:
        import scipy.signal
        corr = scipy.signal.correlate(m, r_seg, mode="full", method="fft")
    except Exception:
        corr = np.correlate(m, r_seg, mode="full")

    # Index k corresponds to lag d = k - (len(r_seg) - 1)
    zero_idx = len(r_seg) - 1
    min_d = int(round(min_lag_ms * sample_rate / 1000.0))
    max_d = min(len(m) - 320, int(round(max_lag_ms * sample_rate / 1000.0)))
    if max_d <= min_d:
        return max(0, min_d), 0.0

    lo = max(0, zero_idx + min_d)
    hi = min(len(corr), zero_idx + max_d + 1)
    if lo >= hi:
        return max(0, min_d), 0.0

    window = np.abs(corr[lo:hi])
    best_rel = int(np.argmax(window))
    best_lag = min_d + best_rel

    # Compute normalized peak correlation over the overlapping slice
    overlap_len = min(len(m) - best_lag, len(r_seg))
    if overlap_len < 320:
        return best_lag, 0.0
    m_ov = m[best_lag : best_lag + overlap_len]
    r_ov = r_seg[:overlap_len]
    denom = float(np.linalg.norm(m_ov) * np.linalg.norm(r_ov))
    conf = float(abs(np.dot(m_ov, r_ov)) / denom) if denom > 1e-8 else 0.0
    return int(best_lag), min(1.0, conf)


class SpeexEchoCanceller:
    """
    Real-time 16 kHz Acoustic Echo Canceller backed by libspeexdsp (MDF adaptive filter
    + coupled residual echo suppressor), with pure-NumPy NLMS fallback.
    """

    def __init__(
        self,
        sample_rate: int = 16000,
        frame_size: int = 160,
        filter_length: int = 3200,
        enable_preprocess: bool = True,
        echo_suppress_db: int = -40,
        echo_suppress_active_db: int = -15,
    ):
        self.sample_rate = int(sample_rate)
        self.frame_size = int(frame_size)
        self.filter_length = int(filter_length)
        self._lib = _SPEEX_LIB
        self._echo_st = None
        self._prep_st = None
        self._nlms_w = None
        self._nlms_buf = None

        if self._lib is not None:
            self._echo_st = self._lib.speex_echo_state_init(self.frame_size, self.filter_length)
            sr_val = ctypes.c_int(self.sample_rate)
            self._lib.speex_echo_ctl(self._echo_st, _SPEEX_ECHO_SET_SAMPLING_RATE, ctypes.byref(sr_val))

            if enable_preprocess:
                self._prep_st = self._lib.speex_preprocess_state_init(self.frame_size, self.sample_rate)
                self._lib.speex_preprocess_ctl(self._prep_st, _SPEEX_PREPROCESS_SET_ECHO_STATE, self._echo_st)
                denoise = ctypes.c_int(1)
                self._lib.speex_preprocess_ctl(self._prep_st, _SPEEX_PREPROCESS_SET_DENOISE, ctypes.byref(denoise))
                ns_db = ctypes.c_int(-15)
                self._lib.speex_preprocess_ctl(self._prep_st, _SPEEX_PREPROCESS_SET_NOISE_SUPPRESS, ctypes.byref(ns_db))
                es_db = ctypes.c_int(int(echo_suppress_db))
                self._lib.speex_preprocess_ctl(self._prep_st, _SPEEX_PREPROCESS_SET_ECHO_SUPPRESS, ctypes.byref(es_db))
                esa_db = ctypes.c_int(int(echo_suppress_active_db))
                self._lib.speex_preprocess_ctl(self._prep_st, _SPEEX_PREPROCESS_SET_ECHO_SUPPRESS_ACTIVE, ctypes.byref(esa_db))
        else:
            # Lightweight NLMS fallback (512 taps = 32ms) for environments without libspeexdsp
            taps = min(512, self.filter_length)
            self._nlms_w = np.zeros(taps, dtype=np.float32)
            self._nlms_buf = np.zeros(taps, dtype=np.float32)

    @property
    def backend(self) -> str:
        return "speexdsp" if self._echo_st is not None else "nlms_fallback"

    def process_chunk(self, mic_chunk: np.ndarray, ref_chunk: np.ndarray) -> np.ndarray:
        """
        Cancels far-end reference `ref_chunk` from `mic_chunk` (both 1-D arrays of equal length,
        float32 in [-1, 1] or int16). Returns echo-cancelled float32 audio in [-1, 1].
        """
        if mic_chunk.dtype in (np.float32, np.float64):
            mic_i16 = np.ascontiguousarray((np.clip(mic_chunk, -1.0, 1.0) * 32767.0).astype(np.int16))
        else:
            mic_i16 = np.ascontiguousarray(mic_chunk.astype(np.int16))

        if ref_chunk.dtype in (np.float32, np.float64):
            ref_i16 = np.ascontiguousarray((np.clip(ref_chunk, -1.0, 1.0) * 32767.0).astype(np.int16))
        else:
            ref_i16 = np.ascontiguousarray(ref_chunk.astype(np.int16))

        n = min(len(mic_i16), len(ref_i16))
        if n == 0:
            return np.zeros(0, dtype=np.float32)

        if self._echo_st is not None and self._lib is not None:
            out_i16 = np.empty(n, dtype=np.int16)
            fs = self.frame_size
            i16_ptr = ctypes.POINTER(ctypes.c_int16)
            frame_out = np.empty(fs, dtype=np.int16)

            pos = 0
            while pos + fs <= n:
                rec_slice = np.ascontiguousarray(mic_i16[pos : pos + fs])
                ref_slice = np.ascontiguousarray(ref_i16[pos : pos + fs])
                self._lib.speex_echo_cancellation(
                    self._echo_st,
                    rec_slice.ctypes.data_as(i16_ptr),
                    ref_slice.ctypes.data_as(i16_ptr),
                    frame_out.ctypes.data_as(i16_ptr),
                )
                if self._prep_st is not None:
                    self._lib.speex_preprocess_run(self._prep_st, frame_out.ctypes.data_as(i16_ptr))
                out_i16[pos : pos + fs] = frame_out
                pos += fs

            if pos < n:
                out_i16[pos:n] = mic_i16[pos:n]
            return out_i16.astype(np.float32) / 32768.0

        # Pure-NumPy NLMS fallback
        mic_f = mic_i16[:n].astype(np.float32) / 32768.0
        ref_f = ref_i16[:n].astype(np.float32) / 32768.0
        out_f = np.empty(n, dtype=np.float32)
        w = self._nlms_w
        buf = self._nlms_buf
        mu = 0.25
        for idx in range(n):
            buf[1:] = buf[:-1]
            buf[0] = ref_f[idx]
            y_hat = float(np.dot(w, buf))
            err = mic_f[idx] - y_hat
            out_f[idx] = err
            norm = float(np.dot(buf, buf)) + 1e-4
            w += (mu * err / norm) * buf
        return np.clip(out_f, -1.0, 1.0).astype(np.float32)

    def close(self):
        if self._lib is not None:
            if self._prep_st is not None:
                self._lib.speex_preprocess_state_destroy(self._prep_st)
                self._prep_st = None
            if self._echo_st is not None:
                self._lib.speex_echo_state_destroy(self._echo_st)
                self._echo_st = None

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass


class ContinuousMusicAEC:
    """
    Continuous real-time Music Echo Canceller for hands-free wake-word detection over loud playback.
    Captures a sample-locked digital tap of the outgoing mixed music bus (`hdmi_tap` ALSA dsnoop)
    in a background thread, automatically aligns the acoustic propagation lag via phase-invariant
    envelope cross-correlation, and subtracts the playing music from the raw INMP441 microphone
    stream using SpeexDSP MDF adaptive filtering before openWakeWord.

    When no music is playing (`ref_rms < active_threshold`), it is 100% bypassed so quiet-room
    far-field wake-word sensitivity is completely unaffected.
    """

    def __init__(
        self,
        tap_device: str = "hdmi_tap",
        sample_rate: int = 16000,
        chunk_samples: int = 1280,
        active_threshold: float = 0.0035,
    ):
        self.tap_device = tap_device
        self.sample_rate = int(sample_rate)
        self.chunk_samples = int(chunk_samples)
        self.active_threshold = float(active_threshold)

        self._ring_len = self.sample_rate * 2  # 2.0s circular reference buffer
        self._ref_ring = np.zeros(self._ring_len, dtype=np.float32)
        self._ref_write_total = 0
        self._ref_lock = threading.Lock()

        # Rolling 1.5s history for automatic online lag lock
        self._hist_len = int(self.sample_rate * 1.5)
        self._mic_hist = np.zeros(self._hist_len, dtype=np.float32)
        self._ref_hist = np.zeros(self._hist_len, dtype=np.float32)
        self._hist_filled = 0

        self._lag_samples: int = 1600  # ~100ms initial default for TV HDMI
        self._lag_locked: bool = False
        self._last_lag_check: float = 0.0
        self._last_output_mode: str = ""
        self._last_active_ts: float = 0.0
        self._erle_ema_db: float = 0.0
        self._last_ref_rms: float = 0.0
        self._is_active_now: bool = False

        # SpeexDSP 256ms adaptive tail (frame_size=256 divides 1280 cleanly: 5 frames per 80ms chunk)
        self._aec = SpeexEchoCanceller(
            sample_rate=self.sample_rate,
            frame_size=256,
            filter_length=4096,
            enable_preprocess=True,
            echo_suppress_db=-36,
            echo_suppress_active_db=-12,
        )

        self._stop_evt = threading.Event()
        self._proc = None
        self._thread: Optional[threading.Thread] = None
        self._seed_calibrated_lag()

    @staticmethod
    def is_tap_available(tap_device: str = "hdmi_tap") -> bool:
        import shutil
        if not shutil.which("arecord"):
            return False
        try:
            asound = Path("/etc/asound.conf")
            return asound.is_file() and f"pcm.{tap_device}" in asound.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            return False

    def _seed_calibrated_lag(self) -> None:
        try:
            from src.audio.tts import get_audio_output
            out_mode = get_audio_output()
        except Exception:
            out_mode = "tv"
        if out_mode != self._last_output_mode:
            self._last_output_mode = out_mode
            self._lag_locked = False
            cal = get_calibrated_lag(out_mode)
            if cal and cal.get("lag_samples") is not None:
                # Account for ~20ms causal headroom before direct sound
                self._lag_samples = max(160, min(self._ring_len - self.chunk_samples - 320, int(cal["lag_samples"]) - 320))
            else:
                self._lag_samples = 1600 if out_mode == "tv" else 320

    def start(self) -> bool:
        if not self.is_tap_available(self.tap_device):
            return False
        if self._thread is not None and self._thread.is_alive():
            return True
        self._stop_evt.clear()
        self._thread = threading.Thread(target=self._reader_loop, daemon=True, name="music-aec-tap")
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop_evt.set()
        proc = self._proc
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=0.5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
            self._proc = None
        if self._aec is not None:
            self._aec.close()

    def _reader_loop(self) -> None:
        import subprocess
        # Read 48 kHz stereo S16_LE in 20ms blocks (960 frames * 4 bytes = 3840 bytes -> 320 samples @ 16kHz)
        block_bytes = 960 * 4
        while not self._stop_evt.is_set():
            proc = None
            try:
                proc = subprocess.Popen(
                    [
                        "arecord",
                        "-D",
                        self.tap_device,
                        "-q",
                        "-f",
                        "S16_LE",
                        "-r",
                        "48000",
                        "-c",
                        "2",
                        "-t",
                        "raw",
                    ],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                )
                self._proc = proc
                stdout = proc.stdout
                while not self._stop_evt.is_set() and stdout is not None:
                    buf = stdout.read(block_bytes)
                    if not buf or len(buf) < block_bytes:
                        break
                    arr = np.frombuffer(buf, dtype=np.int16).reshape(-1, 2)
                    mono_48k = arr.mean(axis=1, dtype=np.float32) / 32768.0
                    mono_16k = mono_48k.reshape(-1, 3).mean(axis=1)
                    n = len(mono_16k)
                    with self._ref_lock:
                        self._ref_ring = np.roll(self._ref_ring, -n)
                        self._ref_ring[-n:] = mono_16k
                        self._ref_write_total += n
            except Exception as exc:
                logger.debug(f"Music AEC tap reader error: {exc}")
            finally:
                if proc is not None:
                    try:
                        proc.terminate()
                        proc.wait(timeout=0.3)
                    except Exception:
                        pass
                self._proc = None
            if not self._stop_evt.is_set():
                time.sleep(0.5)

    def _read_aligned_ref(self, n: int, lag_samples: int) -> Optional[np.ndarray]:
        with self._ref_lock:
            if self._ref_write_total < lag_samples + n:
                return None
            if lag_samples <= 0:
                return self._ref_ring[-n:].copy()
            start = self._ring_len - lag_samples - n
            end = self._ring_len - lag_samples
            if start < 0:
                return None
            return self._ref_ring[start:end].copy()

    def process_mic_chunk(self, raw_mic_16k: np.ndarray) -> Optional[np.ndarray]:
        """
        Cancels currently playing music from `raw_mic_16k` (16 kHz pre-AGC float32).
        Returns echo-cancelled float32 array when music is active, or None to bypass when quiet.
        """
        self._seed_calibrated_lag()
        n = len(raw_mic_16k)
        if n == 0:
            return None

        # Check recent un-delayed tap RMS to know whether music is active right now
        recent_ref = self._read_aligned_ref(n, 0)
        if recent_ref is None:
            self._is_active_now = False
            self._last_ref_rms = 0.0
            return None

        ref_rms = float(np.sqrt(np.mean(np.square(recent_ref))))
        self._last_ref_rms = ref_rms
        now = time.monotonic()
        if ref_rms >= self.active_threshold:
            self._last_active_ts = now

        # Bypass completely during quiet rooms (>0.5s since last music activity)
        if (now - self._last_active_ts) > 0.5:
            self._is_active_now = False
            self._erle_ema_db = 0.0
            return None

        self._is_active_now = True

        # Update rolling 1.5s history for automatic online lag lock
        self._mic_hist = np.roll(self._mic_hist, -n)
        self._mic_hist[-n:] = raw_mic_16k
        self._ref_hist = np.roll(self._ref_hist, -n)
        self._ref_hist[-n:] = recent_ref
        self._hist_filled = min(self._hist_len, self._hist_filled + n)

        if (
            self._hist_filled >= self._hist_len
            and ref_rms >= 0.008
            and (not self._lag_locked and (now - self._last_lag_check) >= 2.0 or (now - self._last_lag_check) >= 12.0)
        ):
            self._last_lag_check = now
            try:
                est_lag, conf = estimate_envelope_lag(
                    self._mic_hist,
                    self._ref_hist,
                    min_lag_ms=10.0,
                    max_lag_ms=360.0,
                    sample_rate=self.sample_rate,
                )
                if conf >= 0.30:
                    # Lead mic by 20ms (320 samples) so SpeexDSP's 256ms filter stays strictly causal
                    new_lag = max(0, min(self._ring_len - n - 320, int(est_lag) - 320))
                    if abs(new_lag - self._lag_samples) >= 96 or not self._lag_locked:
                        self._lag_samples = new_lag
                        self._lag_locked = True
                        logger.info(
                            f"Music AEC locked acoustic lag: raw={est_lag / 16.0:.1f}ms, "
                            f"aligned={self._lag_samples / 16.0:.1f}ms (conf={conf:.2f})"
                        )
            except Exception as exc:
                logger.debug(f"Music AEC lag estimation skipped: {exc}")

        aligned_ref = self._read_aligned_ref(n, self._lag_samples)
        if aligned_ref is None:
            return None

        cleaned = self._aec.process_chunk(raw_mic_16k, aligned_ref)
        mic_rms = float(np.sqrt(np.mean(np.square(raw_mic_16k))))
        out_rms = float(np.sqrt(np.mean(np.square(cleaned))))
        if mic_rms > 1e-4:
            inst_erle = 20.0 * float(np.log10(mic_rms / max(out_rms, 1e-5)))
            self._erle_ema_db = 0.85 * self._erle_ema_db + 0.15 * max(-6.0, min(40.0, inst_erle))
        return cleaned

    def get_telemetry(self) -> Dict[str, Any]:
        return {
            "music_aec_active": bool(self._is_active_now),
            "music_ref_rms": round(self._last_ref_rms, 5),
            "music_erle_db": round(self._erle_ema_db, 1),
            "music_lag_ms": round(self._lag_samples / 16.0, 1),
            "music_lag_locked": bool(self._lag_locked),
        }

