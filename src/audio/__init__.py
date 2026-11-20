"""
Audio Processing Subsystem for Voice Assistant.
Includes:
- Local Speech-To-Text (STT) via faster-whisper.
- Text-To-Speech (TTS) via Piper and Qwen.
- Local Wake-Word Detection via openWakeWord.
- Voice Activity Detection (VAD) and speech boundary capture.
"""

from .stt import WhisperTranscriber, get_whisper_transcriber
from .tts import QwenTTS, get_qwen_tts, get_tts_engine
from .wakeword import WakeWordDetector, SpeechRecorder, get_wakeword_detector

__all__ = [
    "WhisperTranscriber",
    "get_whisper_transcriber",
    "QwenTTS",
    "get_qwen_tts",
    "get_tts_engine",
    "WakeWordDetector",
    "SpeechRecorder",
    "get_wakeword_detector",
]
