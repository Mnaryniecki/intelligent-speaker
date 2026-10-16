"""
Audio Processing Subsystem for Voice Assistant.
Includes local Speech-To-Text (STT) via faster-whisper.
"""

from .stt import WhisperTranscriber, get_whisper_transcriber

__all__ = ["WhisperTranscriber", "get_whisper_transcriber"]
