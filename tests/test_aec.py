"""
Unit tests for Real-Time Acoustic Echo Cancellation (AEC) — SpeexDSP MDF + FFT lag alignment.
Verifies sample-accurate delay estimation, >= 15 dB ERLE on simulated room echo,
and double-talk preservation when user speech has the same amplitude as Jarvis's echo.
"""

import numpy as np
from src.audio.aec import SpeexEchoCanceller, estimate_playback_lag, resample_to_16k


def test_estimate_playback_lag_accuracy():
    sr = 16000
    rng = np.random.default_rng(42)
    # Speech-like broadband burst reference (1.0s)
    ref = rng.standard_normal(sr).astype(np.float32) * 0.35
    true_lag = 1920  # 120 ms acoustic + ALSA buffer delay
    mic = np.zeros(sr, dtype=np.float32)
    mic[true_lag:] = ref[: sr - true_lag] * 0.04 + rng.standard_normal(sr - true_lag).astype(np.float32) * 0.001

    est_lag, conf = estimate_playback_lag(mic[:8000], ref[:8000], max_lag_ms=300.0)
    assert abs(est_lag - true_lag) <= 2
    assert conf > 0.70


def test_speex_aec_erle_and_double_talk():
    sr = 16000
    rng = np.random.default_rng(7)
    dur_s = 3.0
    n = int(sr * dur_s)

    # Simulated TTS playback reference (band-limited speech-like signal)
    t = np.linspace(0, dur_s, n, endpoint=False, dtype=np.float32)
    ref = (
        0.25 * np.sin(2 * np.pi * 220 * t)
        + 0.15 * np.sin(2 * np.pi * 680 * t)
        + 0.20 * rng.standard_normal(n).astype(np.float32)
    ).astype(np.float32)
    ref = np.clip(ref, -0.9, 0.9)

    # Simulated room impulse response: 20ms direct path + 32ms reflection (~0.015 raw RMS echo)
    rir = np.zeros(800, dtype=np.float32)
    rir[240] = 0.045
    rir[512] = 0.018
    echo = np.convolve(ref, rir)[:n].astype(np.float32)

    # User double-talk starting at t=2.0s at the EXACT SAME amplitude (~0.018 RMS) as Jarvis's echo!
    user_voice = np.zeros(n, dtype=np.float32)
    dt_start = int(2.0 * sr)
    user_voice[dt_start:] = (
        0.025 * np.sin(2 * np.pi * 410 * t[dt_start:])
        + 0.015 * np.sin(2 * np.pi * 1150 * t[dt_start:])
    ).astype(np.float32)

    mic = echo + user_voice

    aec = SpeexEchoCanceller(sample_rate=sr, frame_size=160, filter_length=3200, enable_preprocess=True)
    assert aec.backend == "speexdsp"

    chunk_sz = 1280  # 80ms chunks (matching voice_loop)
    out = np.zeros(n, dtype=np.float32)
    for pos in range(0, n - chunk_sz + 1, chunk_sz):
        out[pos : pos + chunk_sz] = aec.process_chunk(mic[pos : pos + chunk_sz], ref[pos : pos + chunk_sz])
    aec.close()

    # 1. Measure ERLE after convergence (1.0s to 2.0s: echo only, no user voice)
    echo_rms = float(np.sqrt(np.mean(echo[sr : 2 * sr] ** 2)))
    res_only_rms = float(np.sqrt(np.mean(out[sr : 2 * sr] ** 2)))
    erle_db = 20.0 * np.log10(max(echo_rms, 1e-9) / max(res_only_rms, 1e-9))
    assert erle_db >= 15.0, f"Expected >= 15 dB ERLE, got {erle_db:.1f} dB"

    # 2. Measure double-talk preservation (2.1s to 3.0s: user voice MUST stand out cleanly above cancelled echo!)
    dt_rms = float(np.sqrt(np.mean(out[int(2.1 * sr) : n] ** 2)))
    assert dt_rms > res_only_rms * 3.0, f"Double-talk ({dt_rms:.4f}) did not stand out over residual ({res_only_rms:.4f})"


def test_resample_to_16k():
    sr = 22050
    x = np.sin(2 * np.pi * 440 * np.linspace(0, 1.0, sr, endpoint=False)).astype(np.float32)
    y = resample_to_16k(x, sr)
    assert abs(len(y) - 16000) <= 2


def test_chirp_calibration_and_persistence(tmp_path, monkeypatch):
    import queue
    from src.audio.aec import (
        generate_calibration_chirp,
        calibrate_audio_delay,
        get_calibrated_lag,
    )
    from src.router.classifier import DeterministicClassifier
    import src.audio.tts as tts_mod

    # 1. Verify Tier 1 classifier recognizes calibration commands for speaker and TV
    clf = DeterministicClassifier()
    m1 = clf.classify("calibrate audio delay")
    assert m1 is not None and m1.intent == "CALIBRATE_AUDIO_DELAY" and m1.params["target"] is None
    m2 = clf.classify("calibrate TV audio delay")
    assert m2 is not None and m2.intent == "CALIBRATE_AUDIO_DELAY" and m2.params["target"] == "tv"
    m3 = clf.classify("measure speaker echo latency")
    assert m3 is not None and m3.intent == "CALIBRATE_AUDIO_DELAY" and m3.params["target"] == "speaker"

    # 2. Simulate high-latency HDMI TV (480 ms = 7680 samples) + 650ms HDMI wake-up preamble + phase-distorted room echo
    chirp = generate_calibration_chirp(sample_rate=16000, duration_s=0.32)
    preamble_samples = int(0.65 * 16000)
    true_lag = 7680  # 480 ms TV DSP lag
    rng = np.random.default_rng(123)
    sim_mic = rng.standard_normal(34560).astype(np.float32) * 0.001
    # Place echo after the 650ms preamble + 480ms TV delay
    start_idx = preamble_samples + true_lag
    sim_mic[start_idx : start_idx + len(chirp)] += chirp * 0.04

    fake_q: queue.Queue = queue.Queue()

    def fake_play(*args, **kwargs):
        for off in range(0, len(sim_mic), 1280):
            fake_q.put(sim_mic[off : off + 1280])

    monkeypatch.setattr(tts_mod, "_universal_audio_play", fake_play)
    monkeypatch.setattr(tts_mod, "stop_speaking", lambda: None)
    tts_mod.set_audio_output("tv", sync_airplay=False)

    cal_file = tmp_path / "aec_cal.json"
    res = calibrate_audio_delay(raw_audio_q=fake_q, record_seconds=2.1, calibration_path=cal_file)
    assert res["success"] is True
    assert res["output"] == "tv"
    assert abs(res["lag_samples"] - true_lag) <= 32
    assert res["confidence"] > 0.65

    loaded = get_calibrated_lag("tv", path=cal_file)
    assert loaded is not None
    assert abs(loaded["lag_ms"] - 480.0) <= 2.5
    tts_mod.set_audio_output("speaker", sync_airplay=False)


def test_music_duck_controller_smooth_cosine_fade(monkeypatch):
    from src.audio.ducking import MusicDuckController

    applied = []
    ctrl = MusicDuckController(duck_level_pct=16, full_level_pct=100)
    monkeypatch.setattr(ctrl, "is_available", lambda: True)
    monkeypatch.setattr(ctrl, "_apply_pct", lambda pct: (applied.append(pct), setattr(ctrl, "_current_pct", pct), True)[-1])

    assert ctrl.duck(duration_s=0.12, blocking=True) is True
    assert ctrl.is_ducked is True
    assert applied[0] < 100 and applied[-1] == 16
    assert applied == sorted(applied, reverse=True)

    applied.clear()
    assert ctrl.restore(duration_s=0.12, blocking=True) is True
    assert ctrl.is_ducked is False
    assert applied[0] > 16 and applied[-1] == 100
    assert applied == sorted(applied)


def test_continuous_music_aec_quiet_bypass_and_active_cancellation():
    from src.audio.aec import ContinuousMusicAEC

    aec = ContinuousMusicAEC(tap_device="hdmi_tap", chunk_samples=1280, active_threshold=0.004)
    try:
        # 1. Quiet room (silent reference) -> 100% bypass returns None
        silence = np.zeros(1280, dtype=np.float32)
        with aec._ref_lock:
            aec._ref_ring[:] = 0.0
            aec._ref_write_total = 16000
        assert aec.process_mic_chunk(silence) is None
        assert aec.get_telemetry()["music_aec_active"] is False

        # 2. Active music playback -> cancels echo & reports positive ERLE
        rng = np.random.default_rng(7)
        music = (rng.standard_normal(1280 * 16).astype(np.float32) * 0.25)
        lag = 640
        aec._lag_samples = lag
        aec._lag_locked = True
        with aec._ref_lock:
            aec._ref_ring[:] = 0.0
            aec._ref_write_total = 0

        last_out = None
        for i in range(12):
            ref_blk = music[i * 1280 : (i + 1) * 1280]
            with aec._ref_lock:
                aec._ref_ring = np.roll(aec._ref_ring, -1280)
                aec._ref_ring[-1280:] = ref_blk
                aec._ref_write_total += 1280
            # Mic receives delayed music echo
            echo_start = max(0, i * 1280 - lag)
            mic_blk = music[echo_start : echo_start + 1280] * 0.35
            if len(mic_blk) < 1280:
                mic_blk = np.pad(mic_blk, (0, 1280 - len(mic_blk)))
            last_out = aec.process_mic_chunk(mic_blk)

        assert last_out is not None
        tel = aec.get_telemetry()
        assert tel["music_aec_active"] is True
        assert tel["music_erle_db"] > 6.0
    finally:
        aec.stop()

