"""
Audio Processing Subsystem for Voice Assistant.
Includes local Speech-To-Text (STT) via faster-whisper.
"""

from .stt import WhisperTranscriber, get_whisper_transcriber
from .tts import QwenTTS, get_qwen_tts

__all__ = ["WhisperTranscriber", "get_whisper_transcriber", "QwenTTS", "get_qwen_tts"]
