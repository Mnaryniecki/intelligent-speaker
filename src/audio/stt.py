"""
Local Speech-to-Text (STT) Engine using faster-whisper (CTranslate2).
Provides on-device low-latency transcription for voice queries,
operating completely decoupled from third-party cloud APIs (e.g. Google Speech API).
"""

import os
import tempfile
import logging
from pathlib import Path
from typing import Optional, Union, BinaryIO
import yaml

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

logger = logging.getLogger("stt_engine")


def clean_stt_hallucinations(text: str) -> str:
    """
    Deduplicates autoregressive token loops and repetition hallucinations
    common in Whisper on short audio chunks or background silence.
    E.g.: 'pause, pause, pause, pause, pause,' -> 'pause'
          'thank you, thank you, thank you' -> 'thank you'
    """
    import re
    s = text.strip()
    if (s.startswith('"') and s.endswith('"')) or (s.startswith("'") and s.endswith("'")):
        s = s[1:-1].strip()

    # 1. Repeated multi-word clauses: 'X, X, X'
    for _ in range(3):
        s = re.sub(r'\b(.+?)(?:,\s*\1)+\b', r'\1', s, flags=re.IGNORECASE)

    # 2. Repeated single words: 'pause, pause, pause' -> 'pause'
    s = re.sub(r'\b(\w+)(?:[,\s]+\1\b)+', r'\1', s, flags=re.IGNORECASE)

    # 3. Strip trailing punctuation
    s = re.sub(r'[.!?,;:\"\'\s]+$', '', s).strip()
    return s


class WhisperTranscriber:
    """Wraps faster-whisper WhisperModel for local offline speech-to-text."""

    def __init__(
        self,
        model_size: str = "base",
        device: Optional[str] = None,
        compute_type: Optional[str] = None,
        config_path: Optional[str] = None
    ):
        # 1. Load defaults from config/config.yaml (or settings.yaml) if available
        root_cfg_dir = Path(__file__).resolve().parent.parent.parent / "config"
        default_cfg = root_cfg_dir / "config.yaml" if (root_cfg_dir / "config.yaml").is_file() else (root_cfg_dir / "settings.yaml")
        cfg_file = Path(config_path) if config_path else default_cfg
        if cfg_file.is_file():
            try:
                with open(cfg_file, "r") as f:
                    cfg = yaml.safe_load(f)
                    audio_cfg = cfg.get("audio", {})
                    model_size = audio_cfg.get("whisper_model", model_size)
                    device = device or audio_cfg.get("device", "cpu")
                    compute_type = compute_type or audio_cfg.get("compute_type", "int8")
            except Exception as e:
                logger.warning(f"Failed to load audio config from {cfg_file}: {e}")

        # 2. Check hardware accelerator availability
        try:
            import ctranslate2
            cuda_count = ctranslate2.get_cuda_device_count()
            if device == "cuda" and cuda_count == 0:
                logger.info("CUDA requested but not available. Falling back to CPU with int8.")
                device = "cpu"
                compute_type = "int8"
        except Exception:
            device = "cpu"
            compute_type = "int8"

        self.default_language = audio_cfg.get("whisper_language", "en") if 'audio_cfg' in locals() else "en"
        self.default_beam_size = int(audio_cfg.get("whisper_beam_size", 3)) if 'audio_cfg' in locals() else 3
        self.cpu_threads = int(audio_cfg.get("whisper_cpu_threads", 4)) if 'audio_cfg' in locals() else 4
        self.speech_pad_ms = int(audio_cfg.get("whisper_speech_pad_ms", 400)) if 'audio_cfg' in locals() else 400
        self.peak_normalize = bool(audio_cfg.get("whisper_peak_normalize", True)) if 'audio_cfg' in locals() else True
        self.custom_initial_prompt: Optional[str] = None

        self.model_size = model_size
        self.device = device or "cpu"
        self.compute_type = compute_type or "int8"

        self._model = None
        logger.info(
            f"Initialized WhisperTranscriber (model={self.model_size}, device={self.device}, "
            f"compute={self.compute_type}, beam={self.default_beam_size}, threads={self.cpu_threads})"
        )

    def set_language(self, language_code: Optional[str], initial_prompt: Optional[str] = None) -> None:
        """Updates the active Whisper transcription language (e.g. 'en', 'pl', 'de', or None for auto-detect)."""
        code = str(language_code).strip().lower() if language_code else None
        self.default_language = None if code in (None, "", "auto") else code
        self.custom_initial_prompt = initial_prompt
        logger.info(f"WhisperTranscriber active language set to: {self.default_language or 'auto'}")

    @property
    def model(self):
        """Lazy load the WhisperModel upon first transcription call."""
        if self._model is None:
            from faster_whisper import WhisperModel
            logger.info(f"Loading faster-whisper '{self.model_size}' onto {self.device} (threads={self.cpu_threads})...")
            self._model = WhisperModel(
                self.model_size,
                device=self.device,
                compute_type=self.compute_type,
                cpu_threads=self.cpu_threads if self.device == "cpu" else 0
            )
        return self._model

    def transcribe(
        self,
        audio_input: Union[str, Path, bytes, BinaryIO],
        language: Optional[str] = None,
        initial_prompt: Optional[str] = (
            "Hey Jarvis, check the config and run diagnostics on all systems, or control Spotify, "
            "the TV over HDMI, Xbox One, the Kinect camera, and the Panda robot arm."
        ),
        beam_size: Optional[int] = None,
        vad_filter: bool = True
    ) -> str:
        """
        Transcribes audio from a file path or raw bytes to text.
        Supports WebM, WAV, OGG, MP3 containers through PyAV.
        Uses beam search, natural-sentence initial_prompt + hotwords, gated peak normalization,
        and padded VAD filtering for high accuracy across the room.
        """
        tmp_file_path = None
        target_lang = language if language is not None else getattr(self, "default_language", "en")
        if isinstance(target_lang, str) and target_lang.strip().lower() in ("", "auto"):
            target_lang = None
        target_beam = beam_size or getattr(self, "default_beam_size", 3)
        effective_prompt = getattr(self, "custom_initial_prompt", None) or initial_prompt
        hotwords_str = (
            "Jarvis, Spotify, Kinect, Webots, Raspberry Pi, HDMI, Xbox One, config, diagnostics, calibrate, gripper"
            if (target_lang in (None, "en") and not getattr(self, "custom_initial_prompt", None))
            else None
        )
        vad_params = {
            "threshold": 0.25,
            "speech_pad_ms": int(getattr(self, "speech_pad_ms", 400)),
            "min_silence_duration_ms": 800,
        }

        try:
            import numpy as np

            if isinstance(audio_input, np.ndarray):
                # Directly pass float32 numpy array to faster-whisper with gated peak normalization
                arr = audio_input.astype(np.float32)
                if getattr(self, "peak_normalize", True) and len(arr) > 0:
                    peak = float(np.max(np.abs(arr)))
                    if 0.020 <= peak < 0.55:
                        gain = min(3.5, 0.80 / peak)
                        arr = np.clip(arr * gain, -0.98, 0.98).astype(np.float32)
                input_source = arr
            elif isinstance(audio_input, (bytes, bytearray)):
                # Write in-memory bytes to temporary file for PyAV stream parsing
                with tempfile.NamedTemporaryFile(suffix=".webm", delete=False) as tmp:
                    tmp.write(audio_input)
                    tmp_file_path = tmp.name
                input_source = tmp_file_path
            elif hasattr(audio_input, "read"):
                # Binary file-like object
                content = audio_input.read()
                with tempfile.NamedTemporaryFile(suffix=".webm", delete=False) as tmp:
                    tmp.write(content)
                    tmp_file_path = tmp.name
                input_source = tmp_file_path
            else:
                input_source = str(audio_input)

            segments, info = self.model.transcribe(
                input_source,
                language=target_lang,
                beam_size=target_beam,
                initial_prompt=effective_prompt,
                hotwords=hotwords_str,
                vad_filter=vad_filter,
                vad_parameters=vad_params if vad_filter else None,
                temperature=0.0,
                repetition_penalty=1.2,
                no_repeat_ngram_size=3,
                hallucination_silence_threshold=1.5,
                condition_on_previous_text=False
            )

            raw_text = " ".join(seg.text.strip() for seg in segments if seg.text.strip())
            return clean_stt_hallucinations(raw_text)

        except Exception as e:
            if "out of memory" in str(e).lower() and self.device == "cuda":
                logger.warning("CUDA OOM in Whisper. Switching persistently to cached CPU int8 fallback...")
                try:
                    import gc
                    import sys
                    from faster_whisper import WhisperModel
                    self._model = None
                    gc.collect()
                    torch_mod = sys.modules.get("torch")
                    if torch_mod is not None and hasattr(torch_mod, "cuda"):
                        try:
                            torch_mod.cuda.empty_cache()
                        except Exception:
                            pass
                    self.device = "cpu"
                    self.compute_type = "int8"
                    self._model = WhisperModel(
                        self.model_size,
                        device="cpu",
                        compute_type="int8",
                        cpu_threads=self.cpu_threads,
                    )
                    segments, info = self._model.transcribe(
                        input_source,
                        language=target_lang,
                        beam_size=target_beam,
                        initial_prompt=effective_prompt,
                        hotwords=hotwords_str,
                        vad_filter=vad_filter,
                        vad_parameters=vad_params if vad_filter else None,
                        temperature=0.0,
                        repetition_penalty=1.2,
                        no_repeat_ngram_size=3,
                        hallucination_silence_threshold=1.5,
                        condition_on_previous_text=False
                    )
                    raw_text = " ".join(seg.text.strip() for seg in segments if seg.text.strip())
                    return clean_stt_hallucinations(raw_text)
                except Exception as fb_err:
                    logger.error(f"CPU STT fallback error: {fb_err}")
            logger.error(f"STT transcription error: {e}")
            return ""

        finally:
            if tmp_file_path and os.path.exists(tmp_file_path):
                try:
                    os.remove(tmp_file_path)
                except OSError:
                    pass


# Global singleton instance for web/CLI reuse
_transcriber_instance: Optional[WhisperTranscriber] = None


def get_whisper_transcriber() -> WhisperTranscriber:
    global _transcriber_instance
    if _transcriber_instance is None:
        _transcriber_instance = WhisperTranscriber()
    return _transcriber_instance
