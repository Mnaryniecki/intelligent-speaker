"""
Local Wake-Word Detection Engine using openWakeWord (ONNX Runtime).
Provides high-efficiency on-device wake-word spotting ("Hey Jarvis") with
sub-5ms inference latency and zero cloud dependencies.
"""

import os
import time
import logging
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Union, Callable
import numpy as np
import yaml

logger = logging.getLogger("wakeword_engine")


class WakeWordDetector:
    """
    Manages openWakeWord acoustic model inference with debounce, thresholding,
    and optional Silero VAD gating.
    """

    def __init__(
        self,
        model_name: Optional[str] = None,
        threshold: Optional[float] = None,
        debounce_seconds: Optional[float] = None,
        vad_threshold: Optional[float] = None,
        models_dir: Optional[Union[str, Path]] = None,
        config_path: Optional[str] = None,
    ):
        # 1. Load defaults from settings.yaml if present
        cfg_file = (
            Path(config_path)
            if config_path
            else Path(__file__).resolve().parent.parent.parent / "config" / "settings.yaml"
        )
        ww_cfg = {}
        if cfg_file.is_file():
            try:
                with open(cfg_file, "r") as f:
                    cfg = yaml.safe_load(f) or {}
                    ww_cfg = cfg.get("wakeword", {})
            except Exception as e:
                logger.warning(f"Failed to read wakeword config from {cfg_file}: {e}")

        self.model_name = model_name or ww_cfg.get("model_name", "hey_jarvis")
        self.threshold = threshold if threshold is not None else float(ww_cfg.get("threshold", 0.50))
        self.debounce_seconds = (
            debounce_seconds
            if debounce_seconds is not None
            else float(ww_cfg.get("debounce_seconds", 1.5))
        )
        self.vad_threshold = (
            vad_threshold
            if vad_threshold is not None
            else float(ww_cfg.get("vad_threshold", 0.0))
        )

        # 2. Resolve model path
        models_dir_path = (
            Path(models_dir)
            if models_dir
            else Path(__file__).resolve().parent.parent.parent / ww_cfg.get("models_dir", "models/openwakeword")
        )

        resolved_model_path = None
        if models_dir_path.is_dir():
            # Look for matching ONNX model in project directory
            candidates = list(models_dir_path.glob(f"*{self.model_name}*.onnx"))
            if candidates:
                resolved_model_path = str(candidates[0])
                logger.info(f"Using local bundled wake-word model: {resolved_model_path}")

        # 3. Initialize openWakeWord Model (compatible with 0.4.x and 0.6.x)
        import inspect
        from openwakeword.model import Model

        model_arg = [resolved_model_path] if resolved_model_path else [self.model_name]
        logger.info(
            f"Initializing openWakeWord (model={model_arg}, threshold={self.threshold}, "
            f"debounce={self.debounce_seconds}s)..."
        )

        from openwakeword.utils import AudioFeatures
        af_sig = inspect.signature(AudioFeatures.__init__)
        sig = inspect.signature(Model.__init__)

        model_kwargs = {
            "vad_threshold": self.vad_threshold,
        }
        # Only pass inference_framework if AudioFeatures supports it (openWakeWord >=0.6.x)
        if "inference_framework" in af_sig.parameters:
            model_kwargs["inference_framework"] = "onnx"

        if "wakeword_model_paths" in sig.parameters:
            model_kwargs["wakeword_model_paths"] = model_arg
        else:
            model_kwargs["wakeword_models"] = model_arg

        self._model = Model(**model_kwargs)

        # Store model key name as resolved by openWakeWord
        self.loaded_keys = list(self._model.models.keys())
        self.target_key = self.loaded_keys[0] if self.loaded_keys else self.model_name

        self._last_trigger_time = 0.0
        logger.info(f"WakeWordDetector ready. Active key: '{self.target_key}'")

    @property
    def model(self):
        return self._model

    def predict(self, chunk: np.ndarray) -> Dict[str, float]:
        """
        Feed 16kHz audio chunk (ideally 1280 samples / 80ms) and return detection scores.
        Automatically handles int16 conversion if float audio is provided.
        """
        if chunk.dtype in (np.float32, np.float64):
            # Convert float [-1.0, 1.0] to int16
            chunk_int16 = (np.clip(chunk, -1.0, 1.0) * 32767).astype(np.int16)
        else:
            chunk_int16 = chunk.astype(np.int16)

        return self._model.predict(chunk_int16)

    def is_detected(self, chunk: np.ndarray, threshold: Optional[float] = None) -> Tuple[bool, Optional[str], float]:
        """
        Processes audio chunk and checks if wake-word confidence meets threshold
        while enforcing debounce cooldown.

        Returns:
            (is_detected: bool, model_name: Optional[str], score: float)
        """
        scores = self.predict(chunk)
        now = time.time()
        active_threshold = self.threshold if threshold is None else threshold

        for key, score in scores.items():
            if score >= active_threshold:
                if (now - self._last_trigger_time) >= self.debounce_seconds:
                    self._last_trigger_time = now
                    logger.info(f"Wake word detected: '{key}' with confidence {score:.3f}")
                    return True, key, float(score)

        highest_score = max(scores.values()) if scores else 0.0
        return False, None, float(highest_score)

    def reset(self, cooldown_seconds: Optional[float] = None):
        """
        Thoroughly purges openWakeWord internal feature and audio buffers,
        flushes model state with silence, and enforces debounce cooldown.
        """
        self._model.reset()

        # Purge preprocessor buffers (compatible with openWakeWord 0.4.x and 0.6.x)
        if hasattr(self._model, "preprocessor"):
            prep = self._model.preprocessor
            if hasattr(prep, "raw_data_buffer"):
                try:
                    prep.raw_data_buffer.clear()
                except Exception:
                    pass
            if hasattr(prep, "melspectrogram_buffer"):
                try:
                    prep.melspectrogram_buffer = np.ones((76, 32), dtype=np.float32)
                except Exception:
                    pass
            if hasattr(prep, "accumulated_samples"):
                prep.accumulated_samples = 0
            if hasattr(prep, "feature_buffer"):
                try:
                    prep.feature_buffer = prep._get_embeddings(np.zeros(16000 * 3, dtype=np.int16))
                except Exception:
                    pass

        # Flush model moving window with silence chunks
        silence = np.zeros(1280, dtype=np.int16)
        for _ in range(5):
            try:
                self._model.predict(silence)
            except Exception:
                pass

        # Enforce debounce cooldown
        if cooldown_seconds is not None and cooldown_seconds > 0:
            self._last_trigger_time = time.time() - (self.debounce_seconds - cooldown_seconds)
        else:
            self._last_trigger_time = 0.0


class SpeechRecorder:
    """
    Records speech using Silero VAD to detect speech start and end.
    Maintains a pre-roll buffer so initial words are never clipped.
    """

    def __init__(
        self,
        vad_model_path: Optional[Union[str, Path]] = None,
        silence_timeout_s: float = 1.2,
        max_duration_s: float = 10.0,
        min_duration_s: float = 0.5,
        vad_speech_threshold: float = 0.40,
        sample_rate: int = 16000,
    ):
        self.sample_rate = sample_rate
        self.silence_timeout_s = silence_timeout_s
        self.max_duration_s = max_duration_s
        self.min_duration_s = min_duration_s
        self.vad_threshold = vad_speech_threshold

        # Resolve Silero VAD path
        if vad_model_path is None:
            proj_vad = (
                Path(__file__).resolve().parent.parent.parent
                / "models"
                / "openwakeword"
                / "silero_vad.onnx"
            )
            if proj_vad.is_file():
                vad_model_path = str(proj_vad)

        from openwakeword.vad import VAD

        self.vad = VAD(model_path=str(vad_model_path)) if vad_model_path else VAD()
        logger.info(
            f"SpeechRecorder initialized (silence_timeout={silence_timeout_s}s, "
            f"max_duration={max_duration_s}s, threshold={vad_speech_threshold})"
        )

    def record_until_silence(
        self,
        audio_stream_generator,
        pre_roll_chunks: Optional[List[np.ndarray]] = None,
        on_chunk_recorded: Optional[Callable[[float], None]] = None,
        initial_speech_timeout_s: float = 3.0,
        speech_already_started: bool = False,
    ) -> Optional[np.ndarray]:
        """
        Accumulates audio frames from a streaming generator until silence is detected
        for `silence_timeout_s` or `max_duration_s` is reached.

        Args:
            audio_stream_generator: Yields 16kHz mono int16 chunks (e.g. 512 or 1280 samples)
            pre_roll_chunks: Audio chunks captured just before wake-word/barge-in trigger to avoid cut-off
            on_chunk_recorded: Optional callback passing elapsed recording time in seconds
            speech_already_started: True when invoked immediately after live speech barge-in

        Returns:
            np.ndarray: Recorded audio as float32 in [-1.0, 1.0] ready for Whisper, or None if too short.
        """
        # Reset Silero VAD LSTM hidden states before each recording to prevent drift
        try:
            self.vad.reset_states()
        except Exception:
            pass

        recorded_chunks: List[np.ndarray] = []
        if pre_roll_chunks:
            for pc in pre_roll_chunks:
                if pc.dtype in (np.float32, np.float64):
                    recorded_chunks.append((np.clip(pc, -1.0, 1.0) * 32767).astype(np.int16))
                else:
                    recorded_chunks.append(pc.astype(np.int16))

        start_time = time.time()
        speech_started = bool(speech_already_started)
        speech_start_time = start_time if speech_started else None
        last_speech_time = time.time()

        for chunk in audio_stream_generator:
            # Ensure int16 for VAD
            if chunk.dtype in (np.float32, np.float64):
                c_i16 = (np.clip(chunk, -1.0, 1.0) * 32767).astype(np.int16)
            else:
                c_i16 = chunk.astype(np.int16)

            # Update VAD (VAD expects 512 samples at 16kHz)
            # Process in 512-sample sub-slices if chunk is larger
            vad_scores = []
            for i in range(0, len(c_i16) - 512 + 1, 512):
                self.vad(c_i16[i : i + 512])
                vad_scores.append(float(self.vad.prediction_buffer[-1]))

            vad_max = max(vad_scores) if vad_scores else 0.0
            now = time.time()
            elapsed = now - start_time

            recorded_chunks.append(c_i16)

            if on_chunk_recorded:
                on_chunk_recorded(elapsed)

            if vad_max >= self.vad_threshold:
                if not speech_started:
                    speech_started = True
                    speech_start_time = now
                last_speech_time = now

            # Check termination conditions
            if speech_started:
                silence_duration = now - last_speech_time
                if silence_duration >= self.silence_timeout_s:
                    logger.info(
                        f"Speech completed: {silence_duration:.2f}s trailing silence detected."
                    )
                    break
                if speech_start_time is not None and (now - speech_start_time) >= self.max_duration_s:
                    logger.info(f"Max speech duration ({self.max_duration_s}s) reached.")
                    break
            else:
                # If no speech started within initial timeout, abort
                if elapsed >= initial_speech_timeout_s:
                    logger.info(f"No speech detected within initial timeout ({initial_speech_timeout_s:.1f}s).")
                    return None

        total_audio_i16 = np.concatenate(recorded_chunks)
        duration_s = len(total_audio_i16) / self.sample_rate

        if duration_s < self.min_duration_s:
            logger.info(f"Recorded audio too short ({duration_s:.2f}s < {self.min_duration_s}s). Discarding.")
            return None

        # Return as normalized float32 for Whisper
        return total_audio_i16.astype(np.float32) / 32768.0


_detector_instance: Optional[WakeWordDetector] = None


def get_wakeword_detector(config_path: Optional[str] = None) -> WakeWordDetector:
    """Singleton getter for WakeWordDetector."""
    global _detector_instance
    if _detector_instance is None:
        _detector_instance = WakeWordDetector(config_path=config_path)
    return _detector_instance
