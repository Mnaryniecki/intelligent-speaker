"""
Neural Text-to-Speech (TTS) Engine powered by Qwen3-TTS.
Provides expressive, low-latency voice synthesis for J.A.R.V.I.S.
Supports both built-in neural speaker profiles (CustomVoice) and zero-shot voice cloning (Base).
"""

import os
import re
import glob
import time
import io
import logging
from pathlib import Path
from typing import Optional, Tuple, Dict, Any
import numpy as np
import soundfile as sf
import torch
import yaml

logger = logging.getLogger("qwen_tts_engine")


def find_cached_snapshot(model_name: str) -> Optional[str]:
    """Finds existing local HuggingFace cache snapshot directory for the given model name."""
    clean_name = model_name.replace("/", "--")
    cache_pattern = os.path.expanduser(f"~/.cache/huggingface/hub/models--{clean_name}/snapshots/*")
    matches = glob.glob(cache_pattern)
    if matches and os.path.isdir(matches[0]):
        return matches[0]
    return None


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
        # 1. Load config defaults from settings.yaml if available
        cfg_file = Path(config_path) if config_path else Path(__file__).resolve().parent.parent.parent / "config" / "settings.yaml"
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
        # 6. Normalize whitespace
        text = re.sub(r"\s+", " ", text).strip()
        return text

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
        language: Optional[str] = None
    ) -> bytes:
        """Synthesizes text and encodes directly into standard 16-bit PCM WAV bytes in memory."""
        samples, sr = self.synthesize(text, speaker=speaker, language=language)
        if len(samples) == 0:
            return b""

        buf = io.BytesIO()
        sf.write(buf, samples, sr, format="WAV", subtype="PCM_16")
        return buf.getvalue()

    def play(self, samples: np.ndarray, sample_rate: int = 24000, blocking: bool = False):
        """Plays synthesized speech waveform out through the speaker device."""
        if len(samples) == 0:
            return
        try:
            import sounddevice as sd
            sd.play(samples, samplerate=sample_rate)
            if blocking:
                sd.wait()
        except Exception as e:
            logger.warning(f"Failed to play via sounddevice: {e}")


# Global Singleton Instance
_tts_instance: Optional[QwenTTS] = None


def get_qwen_tts() -> QwenTTS:
    global _tts_instance
    if _tts_instance is None:
        _tts_instance = QwenTTS()
    return _tts_instance
