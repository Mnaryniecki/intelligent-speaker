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
import logging
from typing import Optional, Tuple
import numpy as np

logger = logging.getLogger("aec_engine")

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
