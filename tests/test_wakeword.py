"""
Unit and Integration Tests for openWakeWord and SpeechRecorder.
"""

import sys
import unittest
import numpy as np
import scipy.signal

from src.audio.wakeword import WakeWordDetector, SpeechRecorder
from src.audio.tts import get_tts_engine


class TestWakeWordDetector(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.detector = WakeWordDetector(threshold=0.5, debounce_seconds=1.0)
        cls.tts = get_tts_engine()

        # Pre-synthesize test phrases
        raw_ww, sr_ww = cls.tts.synthesize("Hey Jarvis")
        cls.ww_16k = scipy.signal.resample_poly(raw_ww, 16000, sr_ww)

        raw_other, sr_other = cls.tts.synthesize("Turn on the living room lamps.")
        cls.other_16k = scipy.signal.resample_poly(raw_other, 16000, sr_other)

    def setUp(self):
        self.detector.reset()

    def test_initialization(self):
        self.assertIsNotNone(self.detector.model)
        self.assertTrue(len(self.detector.loaded_keys) > 0)
        self.assertIn("hey_jarvis", self.detector.target_key)

    def test_positive_wakeword_detection(self):
        """Feeding 'Hey Jarvis' must trigger detection with high confidence."""
        audio_i16 = (self.ww_16k * 32767).astype(np.int16)
        # Pad with 0.5s silence before and after
        silence = np.zeros(8000, dtype=np.int16)
        full_audio = np.concatenate([silence, audio_i16, silence])

        detected = False
        max_score = 0.0
        chunk_size = 1280

        for i in range(0, len(full_audio) - chunk_size + 1, chunk_size):
            chunk = full_audio[i : i + chunk_size]
            is_det, name, score = self.detector.is_detected(chunk)
            if score > max_score:
                max_score = score
            if is_det:
                detected = True

        self.assertTrue(detected, f"Failed to detect 'Hey Jarvis'. Max score: {max_score:.4f}")
        self.assertGreater(max_score, 0.60)

    def test_negative_rejection(self):
        """Non-wakeword speech must NOT trigger detection."""
        audio_i16 = (self.other_16k * 32767).astype(np.int16)
        silence = np.zeros(8000, dtype=np.int16)
        full_audio = np.concatenate([silence, audio_i16, silence])

        detected = False
        max_score = 0.0
        chunk_size = 1280

        for i in range(0, len(full_audio) - chunk_size + 1, chunk_size):
            chunk = full_audio[i : i + chunk_size]
            is_det, _, score = self.detector.is_detected(chunk)
            if score > max_score:
                max_score = score
            if is_det:
                detected = True

        self.assertFalse(detected, f"False positive triggered! Max score: {max_score:.4f}")
        self.assertLess(max_score, 0.30)

    def test_debounce_behavior(self):
        """Once triggered, subsequent detections within debounce window must be suppressed."""
        audio_i16 = (self.ww_16k * 32767).astype(np.int16)
        silence = np.zeros(8000, dtype=np.int16)
        full_audio = np.concatenate([silence, audio_i16, silence])

        trigger_count = 0
        chunk_size = 1280

        for i in range(0, len(full_audio) - chunk_size + 1, chunk_size):
            chunk = full_audio[i : i + chunk_size]
            is_det, _, _ = self.detector.is_detected(chunk)
            if is_det:
                trigger_count += 1

        self.assertEqual(trigger_count, 1, f"Expected exactly 1 trigger, got {trigger_count}")


class TestSpeechRecorder(unittest.TestCase):
    def test_speech_recording_with_silero_vad(self):
        tts = get_tts_engine()
        phrase, sr = tts.synthesize("What is the current system status?")
        phrase_16k = scipy.signal.resample_poly(phrase, 16000, sr)
        phrase_i16 = (phrase_16k * 32767).astype(np.int16)

        # Create stream generator: 0.5s silence + phrase + 1.5s trailing silence
        stream_chunks = []
        silence_chunk = np.zeros(1280, dtype=np.int16)
        # 0.5s silence = ~6 chunks
        stream_chunks.extend([silence_chunk.copy() for _ in range(6)])

        for i in range(0, len(phrase_i16) - 1280 + 1, 1280):
            stream_chunks.append(phrase_i16[i : i + 1280])

        # 2.0s trailing silence = 25 chunks (exceeds silence_timeout_s=1.0)
        stream_chunks.extend([silence_chunk.copy() for _ in range(25)])

        def chunk_gen():
            for c in stream_chunks:
                yield c

        recorder = SpeechRecorder(silence_timeout_s=1.0, max_duration_s=8.0)
        recorded_audio = recorder.record_until_silence(chunk_gen())

        self.assertIsNotNone(recorded_audio)
        self.assertIsInstance(recorded_audio, np.ndarray)
        # Recorded audio should capture the phrase duration (~1.5-2.5s)
        duration = len(recorded_audio) / 16000
        self.assertGreater(duration, 1.0)
        self.assertLess(duration, 5.0)


if __name__ == "__main__":
    unittest.main()
