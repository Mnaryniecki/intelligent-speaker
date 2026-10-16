"""
Unit Tests for the Speech-To-Text (STT) Subsystem (faster-whisper wrapper).
"""

import io
import wave
import numpy as np
import pytest
from src.audio.stt import WhisperTranscriber, get_whisper_transcriber


def test_whisper_transcriber_initialization():
    transcriber = WhisperTranscriber(model_size="base", device="cpu", compute_type="int8")
    assert transcriber.model_size == "base"
    assert transcriber.device == "cpu"
    assert transcriber.compute_type == "int8"


def test_whisper_singleton():
    t1 = get_whisper_transcriber()
    t2 = get_whisper_transcriber()
    assert t1 is t2


def test_whisper_transcribe_silent_wav():
    # Generate 0.5s of silence at 16kHz
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(np.zeros(8000, dtype=np.int16).tobytes())

    transcriber = WhisperTranscriber(model_size="base", device="cpu", compute_type="int8")
    text = transcriber.transcribe(buf.getvalue())
    assert isinstance(text, str)
    assert text == ""
