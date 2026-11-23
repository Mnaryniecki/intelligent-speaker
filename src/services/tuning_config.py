"""
Read-only, hot-reloading fine-tuning configuration loader (`config/tuning.yaml`).
Makes J.A.R.V.I.S. aware of all its acoustic, VAD, AEC, music ducking, and Kinect vision
fine-tuning parameters while keeping the configuration file strictly user-controlled.
"""

from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Any, Dict, Optional

import yaml

logger = logging.getLogger("tuning_config")

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_TUNING_PATH = PROJECT_ROOT / "config" / "config.yaml"

DEFAULT_TUNING: Dict[str, Dict[str, Any]] = {
    "wake_word": {
        "threshold": 0.25,
        "sleep_wake_threshold": 0.55,
        "sleep_min_raw_rms": 0.0018,
        "debounce_seconds": 1.5,
        "nearmiss_log_threshold": 0.08,
    },
    "vad_and_conversation": {
        "vad_speech_threshold": 0.30,
        "silence_timeout_s": 1.10,
        "max_speech_s": 25.0,
        "min_command_duration_s": 0.40,
        "live_chat_timeout_s": 6.5,
        "extended_chat_timeout_s": 10.0,
        "conversation_memory_timeout_s": 90.0,
        "tv_acoustic_tail_wait_s": 0.28,
        "speaker_acoustic_tail_wait_s": 0.16,
    },
    "barge_in_and_aec": {
        "wake_word_barge_in_threshold": 0.30,
        "keyword_gate_enabled": True,
        "aec_fine_lag_window_ms": 45.0,
        "aec_min_lag_confidence": 0.30,
        "aec_vad_threshold": 0.72,
        "aec_min_rms_tv": 0.014,
        "aec_min_rms_speaker": 0.011,
        "aec_residual_ratio": 0.62,
        "aec_consecutive_chunks": 4,
    },
    "music_ducking": {
        "ducked_volume_percent": 28,
        "normal_volume_percent": 100,
        "fade_down_duration_s": 0.42,
        "fade_up_duration_s": 1.15,
    },
    "kinect_vision": {
        "yolo_model": "yolo11s.pt",
        "confidence_threshold": 0.35,
        "target_fps": 15.0,
        "tracking_deadband_px": 45.0,
        "tracking_step_gain": 0.055,
        "tracking_max_step_deg": 6,
        "tracking_min_interval_s": 2.2,
        "tracking_lost_sweep_after_s": 5.0,
        "foreground_new_object_delta_cm": 30.0,
    },
}


class TuningConfig:
    """Thread-safe mtime-cached reader for `config/tuning.yaml`."""

    def __init__(self, path: Optional[Path] = None):
        self.path = Path(path) if path else DEFAULT_TUNING_PATH
        self._lock = threading.Lock()
        self._last_mtime: float = -1.0
        self._data: Dict[str, Dict[str, Any]] = {
            sec: dict(vals) for sec, vals in DEFAULT_TUNING.items()
        }

    def get_all(self) -> Dict[str, Dict[str, Any]]:
        with self._lock:
            try:
                if self.path.is_file():
                    mtime = self.path.stat().st_mtime
                    if mtime != self._last_mtime:
                        loaded = yaml.safe_load(self.path.read_text(encoding="utf-8")) or {}
                        merged: Dict[str, Dict[str, Any]] = {
                            sec: dict(vals) for sec, vals in DEFAULT_TUNING.items()
                        }
                        if isinstance(loaded, dict):
                            for sec, vals in loaded.items():
                                if isinstance(vals, dict):
                                    merged.setdefault(sec, {}).update(vals)
                        self._data = merged
                        self._last_mtime = mtime
            except Exception as exc:
                logger.debug(f"Could not reload {self.path}: {exc}")
            return {sec: dict(vals) for sec, vals in self._data.items()}

    def get(self, section: str, key: str, default: Any = None) -> Any:
        data = self.get_all()
        sec = data.get(section, {})
        if key in sec:
            return sec[key]
        return default

    def read_raw_config(self, section: Optional[str] = None) -> str:
        """
        Reads `config/config.yaml` (full YAML or a specific top-level section) so J.A.R.V.I.S.
        can inspect all configured parameters and comments when diagnosing issues.
        """
        sec_norm = str(section or "").strip().lower()
        if sec_norm and sec_norm not in ("all", "full", "*"):
            data = self.get_all()
            if sec_norm in data:
                return yaml.safe_dump({sec_norm: data[sec_norm]}, sort_keys=False).strip()
            # Fuzzy section match (e.g. "wake" -> "wake_word", "aec" -> "barge_in_and_aec", "vision" -> "kinect_vision")
            for k, v in data.items():
                if sec_norm in k.lower():
                    return yaml.safe_dump({k: v}, sort_keys=False).strip()
        try:
            if self.path.is_file():
                return self.path.read_text(encoding="utf-8", errors="ignore").strip()
        except Exception as exc:
            logger.debug(f"Failed reading raw config {self.path}: {exc}")
        return yaml.safe_dump(self.get_all(), sort_keys=False).strip()

    def get_prompt_summary(self, router: Any = None) -> str:
        """
        Formats a concise read-only summary of `config/tuning.yaml` and live acoustic telemetry
        so J.A.R.V.I.S. is aware of its exact tuning thresholds during conversation.
        """
        cfg = self.get_all()
        ww = cfg.get("wake_word", {})
        vad = cfg.get("vad_and_conversation", {})
        aec = cfg.get("barge_in_and_aec", {})
        duck = cfg.get("music_ducking", {})
        vis = cfg.get("kinect_vision", {})

        mic_tel = getattr(router, "mic_telemetry", {}) if router is not None else {}
        live_rms = mic_tel.get("raw_rms", "n/a")
        live_wake = mic_tel.get("recent_wake_score", "n/a")

        return (
            "## System & Fine-Tuning Configuration Awareness (the config at `config/config.yaml` — read-only, user-editable):\n"
            f"- **Wake-Word & Sleep Guard (`wake_word`):** threshold={ww.get('threshold')}, "
            f"sleep_wake_threshold={ww.get('sleep_wake_threshold')}, "
            f"sleep_min_raw_rms={ww.get('sleep_min_raw_rms')}, "
            f"debounce_seconds={ww.get('debounce_seconds')}s "
            f"(Live mic telemetry: raw_rms={live_rms}, recent_wake_score={live_wake}).\n"
            f"- **VAD & Live Chat (`vad_and_conversation`):** vad_speech_threshold={vad.get('vad_speech_threshold')}, "
            f"silence_timeout_s={vad.get('silence_timeout_s')}s, "
            f"live_chat_timeout_s={vad.get('live_chat_timeout_s')}s.\n"
            f"- **Barge-In & AEC (`barge_in_and_aec`):** wake_word_barge_in_threshold={aec.get('wake_word_barge_in_threshold')}, "
            f"keyword_gate_enabled={aec.get('keyword_gate_enabled')}, "
            f"aec_fine_lag_window_ms=±{aec.get('aec_fine_lag_window_ms')}ms, "
            f"aec_vad_threshold={aec.get('aec_vad_threshold')}, "
            f"aec_min_rms_tv={aec.get('aec_min_rms_tv')}, aec_min_rms_speaker={aec.get('aec_min_rms_speaker')}.\n"
            f"- **Music Ducking (`music_ducking`):** ducked_volume_percent={duck.get('ducked_volume_percent')}%, "
            f"fade_down={duck.get('fade_down_duration_s')}s, fade_up={duck.get('fade_up_duration_s')}s.\n"
            f"- **Kinect 3D Vision (`kinect_vision`):** model={vis.get('yolo_model')}, "
            f"conf={vis.get('confidence_threshold')}, tracking_deadband_px=±{vis.get('tracking_deadband_px')}px, "
            f"foreground_new_object_delta_cm={vis.get('foreground_new_object_delta_cm')}cm.\n"
            "- Note: In spoken replies, refer to this file naturally as 'the config' (not 'config dot yaml'). You do NOT edit the config directly; if a threshold needs fine-tuning, tell the user which key in the config to adjust (or note the observation in `AGENT.md`). If a runtime service is offline or stuck, call `repair_system_service` to restart and fix it.\n\n"
        )


_tuning_singleton: Optional[TuningConfig] = None


def get_tuning_config() -> TuningConfig:
    global _tuning_singleton
    if _tuning_singleton is None:
        _tuning_singleton = TuningConfig()
    return _tuning_singleton
