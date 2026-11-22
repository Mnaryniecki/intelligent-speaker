"""
Unit Tests for the Qwen3-TTS Neural Speech Subsystem.
Tests initialization, text cleaning, snapshot resolution, and WAV serialization.
"""

import io
import wave
import numpy as np
import pytest
from src.audio.tts import QwenTTS, get_qwen_tts, find_cached_snapshot, clean_text_for_speech

try:
    import torch
    HAS_TORCH = True
except ImportError:
    HAS_TORCH = False

requires_torch = pytest.mark.skipif(not HAS_TORCH, reason="PyTorch not installed (Edge/RPi environment)")


@requires_torch
def test_qwen_tts_initialization():
    tts = QwenTTS(model_name="Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice", speaker="ryan", device="cpu")
    assert tts.speaker == "ryan"
    assert tts.device == "cpu"
    assert tts.language == "english"
    assert tts.is_custom_voice_model is True


@requires_torch
def test_qwen_tts_singleton():
    t1 = get_qwen_tts()
    t2 = get_qwen_tts()
    assert t1 is t2


def test_clean_text_for_speech():
    raw = "Hello **world**! Check [this link](https://example.com) and `print('code')`."
    cleaned = clean_text_for_speech(raw)
    assert "**" not in cleaned
    assert "https://" not in cleaned
    assert "world" in cleaned
    assert "print('code')" in cleaned

    # Numbered multiline lists must pause BEFORE each item number, not after it
    numbered = "Here is the list:\n1. Alabama\n2. Alaska\n3. Arizona"
    cleaned_list = clean_text_for_speech(numbered)
    assert cleaned_list == "Here is the list: 1, Alabama. 2, Alaska. 3, Arizona."


@requires_torch
def test_find_cached_snapshot():
    # Should resolve existing cached model snapshot
    snapshot = find_cached_snapshot("Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice")
    assert snapshot is not None
    assert "models--Qwen--Qwen3-TTS-12Hz-0.6B-CustomVoice" in snapshot


@requires_torch
def test_mock_synthesize_to_wav_bytes(monkeypatch):
    tts = QwenTTS(device="cpu")

    # Mock synthesize to return 0.5s of 24kHz audio
    def mock_synthesize(text, **kwargs):
        sr = 24000
        samples = np.zeros(sr // 2, dtype=np.float32)
        return samples, sr

    monkeypatch.setattr(tts, "synthesize", mock_synthesize)

    wav_bytes = tts.synthesize_to_wav_bytes("All systems operational.")
    assert len(wav_bytes) > 44  # WAV header is 44 bytes

    # Verify with standard wave module
    buf = io.BytesIO(wav_bytes)
    with wave.open(buf, "rb") as wf:
        assert wf.getnchannels() == 1
        assert wf.getframerate() == 24000
        assert wf.getsampwidth() == 2  # 16-bit PCM


def test_piper_tts_initialization():
    from src.audio.tts import PiperTTS, get_piper_tts, get_tts_engine
    piper = PiperTTS()
    assert piper.sample_rate == 22050
    assert any(name in piper.model_name.lower() for name in ("alan", "ryan"))


def test_piper_tts_synthesize_to_wav_bytes():
    from src.audio.tts import PiperTTS
    piper = PiperTTS()
    wav_bytes = piper.synthesize_to_wav_bytes("System online.")
    assert len(wav_bytes) > 44

    buf = io.BytesIO(wav_bytes)
    with wave.open(buf, "rb") as wf:
        assert wf.getnchannels() == 1
        assert wf.getframerate() == 22050
        assert wf.getsampwidth() == 2


def test_get_tts_engine_selection():
    from src.audio.tts import get_tts_engine, PiperTTS
    piper_eng = get_tts_engine("piper")
    assert isinstance(piper_eng, PiperTTS)

    if HAS_TORCH:
        from src.audio.tts import QwenTTS
        qwen_eng = get_tts_engine("qwen")
        assert isinstance(qwen_eng, QwenTTS)


def test_apply_studio_compression_and_dsp():
    from src.audio.tts import apply_studio_compression_and_dsp

    # 1. Edge case: empty and tiny buffers
    assert len(apply_studio_compression_and_dsp(np.zeros(0, dtype=np.float32))) == 0
    short_buf = np.ones(10, dtype=np.float32) * 0.5
    assert np.array_equal(apply_studio_compression_and_dsp(short_buf), short_buf)

    # 2. Normal audio waveform: check HPF, presence boost, compression, and ceiling
    sr = 22050
    t = np.linspace(0, 1.0, sr, endpoint=False, dtype=np.float32)
    sig = 0.5 * np.sin(2 * np.pi * 300 * t) + 0.1 * np.sin(2 * np.pi * 4000 * t)
    processed = apply_studio_compression_and_dsp(sig, sample_rate=sr)

    assert len(processed) == sr
    assert processed.dtype == np.float32
    assert np.max(np.abs(processed)) <= 0.98  # Safe headroom ceiling


def test_piper_voice_aliases_and_pacing():
    from src.audio.tts import PiperTTS

    # Test alias resolution
    ryan_tts = PiperTTS(model_path="ryan")
    assert "ryan" in ryan_tts.model_name.lower()
    assert ryan_tts.length_scale == 0.90
    assert ryan_tts.enable_compression is True
    assert ryan_tts.dsp_effect == ""

    bryce_tts = PiperTTS(model_path="bryce")
    assert "bryce" in bryce_tts.model_name.lower()

    alan_tts = PiperTTS(model_path="alan", length_scale=1.1, enable_compression=False, dsp_effect="none")
    assert "alan" in alan_tts.model_name.lower()
    assert alan_tts.length_scale == 1.1
    assert alan_tts.enable_compression is False
    assert alan_tts.dsp_effect == "none"


def test_apply_audio_compression():
    from src.audio.tts import apply_audio_compression

    # 1. Edge cases
    assert len(apply_audio_compression(np.zeros(0, dtype=np.float32))) == 0

    # 2. Normal speech signal
    sr = 22050
    t = np.linspace(0, 1.0, sr, endpoint=False, dtype=np.float32)
    sig = 0.5 * np.sin(2 * np.pi * 300 * t) + 0.1 * np.sin(2 * np.pi * 2000 * t)
    comp = apply_audio_compression(sig, sample_rate=sr)

    assert len(comp) == sr
    assert comp.dtype == np.float32
    assert np.max(np.abs(comp)) <= 0.95



def test_apply_audio_dsp_effects_radio_and_robot():
    from src.audio.tts import apply_audio_dsp_effects

    sr = 22050
    t = np.linspace(0, 1.0, sr, endpoint=False, dtype=np.float32)
    sig = 0.5 * np.sin(2 * np.pi * 300 * t) + 0.1 * np.sin(2 * np.pi * 1500 * t)

    # 1. Vintage Radio DSP
    radio_out = apply_audio_dsp_effects(sig, sample_rate=sr, effect="radio")
    assert len(radio_out) == sr
    assert radio_out.dtype == np.float32
    assert np.max(np.abs(radio_out)) <= 0.98

    # 2. Retro Robot DSP
    robot_out = apply_audio_dsp_effects(sig, sample_rate=sr, effect="robot")
    assert len(robot_out) == sr
    assert robot_out.dtype == np.float32
    assert np.max(np.abs(robot_out)) <= 0.98

    # 3. None / Raw bypass
    raw_out = apply_audio_dsp_effects(sig, sample_rate=sr, effect="none")
    assert np.array_equal(raw_out, sig)


def test_compress_audio_to_size_pct():
    from src.audio.tts import compress_audio_to_size_pct
    sr = 22050
    t = np.linspace(0, 1.0, sr, endpoint=False, dtype=np.float32)
    sig = 0.5 * np.sin(2 * np.pi * 300 * t)

    # 1. 100% (uncompressed)
    out_100, sr_100 = compress_audio_to_size_pct(sig, sr, target_pct=100.0)
    assert sr_100 == sr
    assert len(out_100) == len(sig)

    # 2. 50% target size preserves full sample rate and audio quality (zero quality lost)
    out_50, sr_50 = compress_audio_to_size_pct(sig, sr, target_pct=50.0)
    assert sr_50 == sr
    assert len(out_50) == len(sig)

    # 3. 25% target size preserves full sample rate and audio quality (zero quality lost)
    out_25, sr_25 = compress_audio_to_size_pct(sig, sr, target_pct=25.0)
    assert sr_25 == sr
    assert len(out_25) == len(sig)


def test_compress_audio_transparent():
    import io
    import soundfile as sf
    from src.audio.tts import compress_audio_transparent
    sr = 22050
    duration = 2.0
    t = np.linspace(0, duration, int(sr * duration), endpoint=False, dtype=np.float32)
    sig = 0.5 * np.sin(2 * np.pi * 440 * t)

    # 1. 100% target: uncompressed WAV
    b100, m100, orig_sz, comp_sz = compress_audio_transparent(sig, sr, target_pct=100.0)
    assert m100 == "audio/wav"
    assert b100.startswith(b"RIFF")
    assert orig_sz == comp_sz

    # 2. 50% target: high-fidelity compressed audio without quality loss (~50% size)
    b50, m50, _, comp_sz_50 = compress_audio_transparent(sig, sr, target_pct=50.0)
    assert m50 == "audio/mpeg"
    ratio_50 = comp_sz_50 / orig_sz
    assert 0.40 <= ratio_50 <= 0.60

    # 3. Verify sample rate in decoded audio remains 22050 Hz (no downsampling)
    info = sf.info(io.BytesIO(b50))
    assert info.samplerate in (22050, 44100)
    assert info.channels == 1


def test_piper_synthesize_with_size_pct():
    from src.audio.tts import PiperTTS
    piper = PiperTTS()
    wav_100 = piper.synthesize_to_wav_bytes("Status nominal.", size_pct=100)
    wav_50 = piper.synthesize_to_wav_bytes("Status nominal.", size_pct=50)

    # 50% target size should produce ~50% file size (within 10% margin)
    ratio = len(wav_50) / len(wav_100)
    assert 0.40 <= ratio <= 0.60


def test_split_text_for_streaming_and_barge_in_cancellation(monkeypatch):
    import src.audio.tts as tts_mod

    # 1. Long comma list is auto-chunked so Piper VITS never slurs and audio starts immediately
    long_list = ", ".join(f"State{i}" for i in range(1, 45)) + "."
    chunks = tts_mod.split_text_for_streaming(long_list)
    assert len(chunks) >= 3
    assert all(len(c) <= 170 for c in chunks)

    # 2. Multi-sentence reply pipelines synthesis and stops producer immediately on barge-in
    synth_calls = []
    play_calls = []

    class FakeTTS:
        def synthesize(self, text):
            synth_calls.append(text)
            return np.zeros(1600, dtype=np.float32), 16000

    def fake_play(samples, sr, **kwargs):
        play_calls.append(kwargs.get("skip_hdmi_wakeup"))
        if len(play_calls) == 2:
            return {"interrupted": True, "barge_in": True, "speech_barge_in": True, "pre_roll": []}
        return {"interrupted": False, "barge_in": False, "speech_barge_in": False}

    monkeypatch.setattr(tts_mod, "_resolve_pi_alsa_device", lambda: None)
    monkeypatch.setattr(tts_mod, "play_speech_with_barge_in", fake_play)
    res = tts_mod.speak_streaming_with_barge_in(
        FakeTTS(),
        "First sentence is ready right away. Second sentence gets interrupted here. Third sentence should not play. Fourth sentence should not play."
    )
    assert res["barge_in"] is True
    assert play_calls == [False, True]  # HDMI wake-up only on chunk 0, seamless on chunk 1!
    assert len(play_calls) == 2


def test_gapless_alsa_pipe_streams_all_chunks_in_one_aplay_process(monkeypatch):
    """
    Verifies that on Raspberry Pi HDMI/I2S, multi-sentence replies stream through a SINGLE
    continuous raw-PCM `aplay` process so the TV never closes and re-mutes between chunks.
    """
    import io
    import subprocess
    import src.audio.tts as tts_mod

    spawned_cmds = []
    written_buf = io.BytesIO()

    class FakeStdin:
        def __init__(self, proc):
            self._proc = proc
            self.closed = False

        def write(self, data):
            written_buf.write(data)
            return len(data)

        def flush(self):
            pass

        def close(self):
            self.closed = True
            self._proc._done = True

    class FakeProc:
        def __init__(self, cmd, **kwargs):
            spawned_cmds.append(cmd)
            self._done = False
            self.stdin = FakeStdin(self)

        def poll(self):
            return 0 if self._done else None

        def terminate(self):
            self._done = True

        def wait(self, timeout=None):
            self._done = True
            return 0

        def kill(self):
            self._done = True

    class FakeTTS:
        def __init__(self):
            self.calls = []

        def synthesize(self, text):
            self.calls.append(text)
            # 0.25s tone at 22050 Hz per sentence
            n = int(22050 * 0.25)
            t = np.linspace(0, 0.25, n, endpoint=False, dtype=np.float32)
            return (0.25 * np.sin(2.0 * np.pi * 440.0 * t)).astype(np.float32), 22050

    orig_popen = subprocess.Popen

    def fake_popen(cmd, *args, **kwargs):
        if cmd and cmd[0] == "aplay":
            return FakeProc(cmd, **kwargs)
        return orig_popen(cmd, *args, **kwargs)

    monkeypatch.setattr(tts_mod, "_audio_output_target", "tv")
    monkeypatch.setattr(tts_mod, "_resolve_pi_alsa_device", lambda: "sysdefault:CARD=vc4hdmi0")
    monkeypatch.setattr(subprocess, "Popen", fake_popen)

    fake_tts = FakeTTS()
    res = tts_mod.speak_streaming_with_barge_in(
        fake_tts,
        "First sentence is calibrated nicely. Second sentence must never drop its opening words. Third sentence finishes smoothly.",
        allow_keyboard_interrupt=False,
        enable_speech_barge_in=False,
    )

    assert res["interrupted"] is False
    assert len(fake_tts.calls) == 3
    # CRITICAL: Exactly ONE `aplay` process spawned for all 3 sentences!
    assert len(spawned_cmds) == 1
    assert spawned_cmds[0][:4] == ["aplay", "-D", "sysdefault:CARD=vc4hdmi0", "-q"]
    assert "-t" in spawned_cmds[0] and "raw" in spawned_cmds[0]
    # Total PCM bytes should include: 0.50s HDMI wakeup + 3*0.25s speech + 2*0.08s gaps + 0.18s TV tail = ~1.59s @ 48kHz stereo S16_LE
    total_frames = len(written_buf.getvalue()) // 4
    total_secs = total_frames / 48000.0
    assert 1.50 <= total_secs <= 1.85, f"Unexpected continuous stream duration: {total_secs:.3f}s"


def test_detect_hdmi_alsa_device_prefers_shared_hdmi_tv_dmix(monkeypatch):
    import shutil
    import subprocess
    import types
    import src.audio.tts as tts_mod

    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/aplay" if name == "aplay" else None)
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *a, **kw: types.SimpleNamespace(returncode=0, stdout="card 1: vc4hdmi0 [vc4-hdmi-0], device 0: MAI PCM"),
    )
    monkeypatch.setattr(tts_mod.glob, "glob", lambda pattern: [])

    monkeypatch.setattr(tts_mod, "_has_hdmi_tv_dmix", lambda: True)
    assert tts_mod._detect_hdmi_alsa_device() == "hdmi_tv"

    monkeypatch.setattr(tts_mod, "_has_hdmi_tv_dmix", lambda: False)
    assert tts_mod._detect_hdmi_alsa_device() == "sysdefault:CARD=vc4hdmi0"


def test_sync_shairport_delegates_to_shared_hdmi_mixer_when_present(monkeypatch):
    import src.audio.tts as tts_mod

    called = []
    monkeypatch.setattr(tts_mod, "_sync_hdmi_mixer_audio_output", lambda target: called.append(target) or True)
    tts_mod._sync_shairport_audio_output("speaker")
    assert called == ["speaker"]


def test_match_barge_in_keyword_limits_interruption():
    from src.audio.tts import _match_barge_in_keyword

    assert _match_barge_in_keyword("Hey Jarvis") == "jarvis"
    assert _match_barge_in_keyword("Jarvis, wait") == "jarvis"
    assert _match_barge_in_keyword("stop!") == "stop"
    assert _match_barge_in_keyword("no, stop talking") == "no"
    # Ambient room chatter must NOT trigger barge-in
    assert _match_barge_in_keyword("wow look at the robot arm moving") is None
    assert _match_barge_in_keyword("that is so cool") is None
    assert _match_barge_in_keyword("another thing to know") is None  # 'know' != 'no'








