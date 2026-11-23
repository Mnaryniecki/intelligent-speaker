"""
Multi-Language Pack Manager for J.A.R.V.I.S. (Piper ONNX TTS + Whisper STT + LLM + Barge-In).
Supports installing official `rhasspy/piper-voices` ONNX language packs on demand (no extra
dependencies) and hot-swapping active speech synthesis, speech recognition, LLM response
language, and localized barge-in stop words without restarting the service.
"""

from __future__ import annotations

import json
import logging
import threading
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml

logger = logging.getLogger("language_manager")

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
PIPER_MODELS_DIR = PROJECT_ROOT / "models" / "piper"
DEFAULT_SETTINGS_PATH = PROJECT_ROOT / "config" / "config.yaml"
HF_PIPER_BASE_URL = "https://huggingface.co/rhasspy/piper-voices/resolve/main"


LANGUAGE_CATALOG: Dict[str, Dict[str, Any]] = {
    "en": {
        "code": "en",
        "name": "English",
        "native_name": "English",
        "aliases": ["en", "en-us", "en-gb", "english", "angielski", "po angielsku"],
        "piper_hf_path": "en/en_US/ryan/medium/en_US-ryan-medium.onnx",
        "voice_label": "Ryan (en_US medium)",
        "whisper_language": "en",
        "barge_in_keywords": ("jarvis", "no", "stop"),
        "whisper_prompt": (
            "Jarvis, Spotify, music, song, artist, playlist, play, pause, resume, stop, "
            "volume, mute, calibrate, audio, delay, HDMI, TV, Xbox One, speaker, "
            "shutdown, reboot, Raspberry Pi, robot, arm, gripper, move, centimeters, "
            "language, Polish, English, German, Spanish, French."
        ),
        "llm_instruction": "",
    },
    "pl": {
        "code": "pl",
        "name": "Polish",
        "native_name": "Polski",
        "aliases": ["pl", "pl-pl", "polish", "polski", "polsku", "po polsku"],
        "piper_hf_path": "pl/pl_PL/jarvis_wg_glos/medium/pl_PL-jarvis_wg_glos-medium.onnx",
        "piper_hf_url": "https://huggingface.co/WitoldG/polish_piper_models/resolve/main/pl_PL-jarvis_wg_glos-medium.onnx",
        "voice_label": "Jarvis WG (pl_PL medium)",
        "whisper_language": "pl",
        "barge_in_keywords": ("jarvis", "no", "stop", "nie", "stój", "przestań"),
        "whisper_prompt": (
            "Jarvis, Spotify, muzyka, piosenka, pauza, wznów, stop, głośność, ciszej, głośniej, "
            "telewizor, TV, HDMI, Xbox, głośnik, wyłącz, restart, Raspberry Pi, robot, ramię, chwytak, "
            "centymetry, język, polski, angielski, niemiecki, hiszpański, francuski."
        ),
        "llm_instruction": "IMPORTANT: Always respond naturally and concisely in Polish (Polski).",
    },
    "de": {
        "code": "de",
        "name": "German",
        "native_name": "Deutsch",
        "aliases": ["de", "de-de", "german", "deutsch", "niemiecki", "po niemiecku"],
        "piper_hf_path": "de/de_DE/thorsten/high/de_DE-thorsten-high.onnx",
        "voice_label": "Thorsten (de_DE high)",
        "whisper_language": "de",
        "barge_in_keywords": ("jarvis", "no", "stop", "nein", "stopp", "halt"),
        "whisper_prompt": (
            "Jarvis, Spotify, Musik, Pause, weiter, Stopp, Lautstärke, Fernseher, HDMI, "
            "Lautsprecher, ausschalten, Neustart, Roboter, Arm, Greifer, Sprache, Deutsch, Englisch."
        ),
        "llm_instruction": "IMPORTANT: Always respond naturally and concisely in German (Deutsch).",
    },
    "es": {
        "code": "es",
        "name": "Spanish",
        "native_name": "Español",
        "aliases": ["es", "es-es", "spanish", "español", "espanol", "hiszpański"],
        "piper_hf_path": "es/es_ES/davefx/medium/es_ES-davefx-medium.onnx",
        "voice_label": "DaveFX (es_ES medium)",
        "whisper_language": "es",
        "barge_in_keywords": ("jarvis", "no", "stop", "para", "alto", "detente"),
        "whisper_prompt": (
            "Jarvis, Spotify, música, pausa, reproducir, volumen, televisor, HDMI, "
            "altavoz, apagar, reiniciar, robot, brazo, idioma, español, inglés."
        ),
        "llm_instruction": "IMPORTANT: Always respond naturally and concisely in Spanish (Español).",
    },
    "fr": {
        "code": "fr",
        "name": "French",
        "native_name": "Français",
        "aliases": ["fr", "fr-fr", "french", "français", "francais", "francuski"],
        "piper_hf_path": "fr/fr_FR/upmc/medium/fr_FR-upmc-medium.onnx",
        "voice_label": "UPMC (fr_FR medium)",
        "whisper_language": "fr",
        "barge_in_keywords": ("jarvis", "no", "stop", "non", "arrête", "arrete"),
        "whisper_prompt": (
            "Jarvis, Spotify, musique, pause, lecture, volume, télé, HDMI, haut-parleur, "
            "éteindre, redémarrer, robot, bras, langue, français, anglais."
        ),
        "llm_instruction": "IMPORTANT: Always respond naturally and concisely in French (Français).",
    },
    "it": {
        "code": "it",
        "name": "Italian",
        "native_name": "Italiano",
        "aliases": ["it", "it-it", "italian", "italiano", "włoski"],
        "piper_hf_path": "it/it_IT/paola/medium/it_IT-paola-medium.onnx",
        "voice_label": "Paola (it_IT medium)",
        "whisper_language": "it",
        "barge_in_keywords": ("jarvis", "no", "stop", "ferma", "basta"),
        "whisper_prompt": "Jarvis, Spotify, musica, pausa, volume, TV, HDMI, robot, lingua, italiano, inglese.",
        "llm_instruction": "IMPORTANT: Always respond naturally and concisely in Italian (Italiano).",
    },
    "uk": {
        "code": "uk",
        "name": "Ukrainian",
        "native_name": "Українська",
        "aliases": ["uk", "uk-ua", "ukrainian", "українська", "ukraiński"],
        "piper_hf_path": "uk/uk_UA/ukrainian_tts/medium/uk_UA-ukrainian_tts-medium.onnx",
        "voice_label": "Ukrainian TTS (uk_UA medium)",
        "whisper_language": "uk",
        "barge_in_keywords": ("jarvis", "no", "stop", "ні", "стоп"),
        "whisper_prompt": "Jarvis, Spotify, музика, пауза, стоп, гучність, телевізор, робот, українська, англійська.",
        "llm_instruction": "IMPORTANT: Always respond naturally and concisely in Ukrainian (Українська).",
    },
    "cs": {
        "code": "cs",
        "name": "Czech",
        "native_name": "Čeština",
        "aliases": ["cs", "cs-cz", "czech", "čeština", "cestina", "czeski"],
        "piper_hf_path": "cs/cs_CZ/jirka/medium/cs_CZ-jirka-medium.onnx",
        "voice_label": "Jirka (cs_CZ medium)",
        "whisper_language": "cs",
        "barge_in_keywords": ("jarvis", "no", "stop", "ne", "stůj"),
        "whisper_prompt": "Jarvis, Spotify, hudba, pauza, stop, hlasitost, televize, robot, čeština, angličtina.",
        "llm_instruction": "IMPORTANT: Always respond naturally and concisely in Czech (Čeština).",
    },
    "nl": {
        "code": "nl",
        "name": "Dutch",
        "native_name": "Nederlands",
        "aliases": ["nl", "nl-nl", "dutch", "nederlands", "holenderski"],
        "piper_hf_path": "nl/nl_NL/ronnie/medium/nl_NL-ronnie-medium.onnx",
        "voice_label": "Ronnie (nl_NL medium)",
        "whisper_language": "nl",
        "barge_in_keywords": ("jarvis", "no", "stop", "nee"),
        "whisper_prompt": "Jarvis, Spotify, muziek, pauze, stop, volume, televisie, robot, Nederlands, Engels.",
        "llm_instruction": "IMPORTANT: Always respond naturally and concisely in Dutch (Nederlands).",
    },
    "pt": {
        "code": "pt",
        "name": "Portuguese",
        "native_name": "Português",
        "aliases": ["pt", "pt-br", "pt-pt", "portuguese", "português", "portugues", "portugalski"],
        "piper_hf_path": "pt/pt_BR/faber/medium/pt_BR-faber-medium.onnx",
        "voice_label": "Faber (pt_BR medium)",
        "whisper_language": "pt",
        "barge_in_keywords": ("jarvis", "no", "stop", "não", "nao", "pare"),
        "whisper_prompt": "Jarvis, Spotify, música, pausa, volume, TV, robô, idioma, português, inglês.",
        "llm_instruction": "IMPORTANT: Always respond naturally and concisely in Portuguese (Português).",
    },
}


class LanguageManager:
    """Manages installation, inspection, and live hot-swapping of J.A.R.V.I.S. language packs."""

    def __init__(
        self,
        models_dir: Optional[Path] = None,
        settings_path: Optional[Path] = None,
    ):
        self.models_dir = Path(models_dir) if models_dir else PIPER_MODELS_DIR
        self.settings_path = Path(settings_path) if settings_path else DEFAULT_SETTINGS_PATH
        self._lock = threading.Lock()
        self._active_code = self._load_configured_language()

    def _load_configured_language(self) -> str:
        if self.settings_path.is_file():
            try:
                cfg = yaml.safe_load(self.settings_path.read_text(encoding="utf-8")) or {}
                raw = str(cfg.get("audio", {}).get("whisper_language", "en")).strip().lower()
                resolved = self.resolve_language(raw)
                if resolved:
                    return resolved
            except Exception as exc:
                logger.debug(f"Could not read language from {self.settings_path}: {exc}")
        return "en"

    @staticmethod
    def resolve_language(query: str) -> Optional[str]:
        """Resolves a language code, English name, or native name (e.g. 'polski' -> 'pl')."""
        q = str(query or "").strip().lower()
        if not q:
            return None
        if q in LANGUAGE_CATALOG:
            return q
        for code, meta in LANGUAGE_CATALOG.items():
            if q in meta["aliases"] or q == meta["name"].lower() or q == meta["native_name"].lower():
                return code
        return None

    def get_model_paths(self, lang_code: str) -> Tuple[Path, Path]:
        meta = LANGUAGE_CATALOG[lang_code]
        onnx_path = self.models_dir / meta["piper_hf_path"]
        json_path = Path(f"{onnx_path}.json")
        return onnx_path, json_path

    def is_installed(self, lang_code: str) -> bool:
        code = self.resolve_language(lang_code)
        if not code:
            return False
        onnx_path, json_path = self.get_model_paths(code)
        return onnx_path.is_file() and onnx_path.stat().st_size > 100_000 and json_path.is_file()

    def get_active_language(self) -> str:
        return self._active_code

    def get_active_meta(self) -> Dict[str, Any]:
        return dict(LANGUAGE_CATALOG.get(self._active_code, LANGUAGE_CATALOG["en"]))

    def get_active_barge_in_keywords(self) -> Tuple[str, ...]:
        return tuple(self.get_active_meta().get("barge_in_keywords", ("jarvis", "no", "stop")))

    def get_active_llm_instruction(self) -> str:
        return str(self.get_active_meta().get("llm_instruction", ""))

    def list_languages(self) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for code, meta in LANGUAGE_CATALOG.items():
            onnx_path, _ = self.get_model_paths(code)
            installed = self.is_installed(code)
            size_mb = round(onnx_path.stat().st_size / (1024 * 1024), 1) if installed else None
            out.append({
                "code": code,
                "name": meta["name"],
                "native_name": meta["native_name"],
                "voice": meta["voice_label"],
                "installed": installed,
                "active": code == self._active_code,
                "size_mb": size_mb,
            })
        return out

    def _download_file(self, url: str, dest: Path, timeout: float = 120.0) -> None:
        dest.parent.mkdir(parents=True, exist_ok=True)
        part = dest.with_suffix(dest.suffix + ".part")
        req = urllib.request.Request(url, headers={"User-Agent": "JARVIS-Language-Installer/1.0"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp, open(part, "wb") as fh:
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    fh.write(chunk)
            part.replace(dest)
        except Exception:
            if part.exists():
                try:
                    part.unlink()
                except Exception:
                    pass
            raise

    def install_language(self, lang_query: str, force: bool = False) -> Dict[str, Any]:
        """Downloads and validates the Piper ONNX voice pack for the requested language."""
        code = self.resolve_language(lang_query)
        if not code:
            supported = ", ".join(f"{m['name']} ({c})" for c, m in LANGUAGE_CATALOG.items())
            return {
                "success": False,
                "message": f"Unknown language '{lang_query}'. Supported languages: {supported}.",
            }

        meta = LANGUAGE_CATALOG[code]
        onnx_path, json_path = self.get_model_paths(code)

        with self._lock:
            if self.is_installed(code) and not force:
                return {
                    "success": True,
                    "already_installed": True,
                    "code": code,
                    "name": meta["name"],
                    "model_path": str(onnx_path),
                    "message": f"{meta['name']} language pack ({meta['voice_label']}) is already installed.",
                }

            hf_rel = meta["piper_hf_path"]
            onnx_url = meta.get("piper_hf_url") or f"{HF_PIPER_BASE_URL}/{hf_rel}"
            json_url = f"{onnx_url}.json"
            logger.info(f"Downloading Piper voice pack for {meta['name']} ({code}): {onnx_url}")
            try:
                self._download_file(json_url, json_path, timeout=30.0)
                # Validate JSON config before downloading large ONNX weights
                json.loads(json_path.read_text(encoding="utf-8"))
                self._download_file(onnx_url, onnx_path, timeout=180.0)
            except Exception as exc:
                logger.error(f"Failed to install language '{code}': {exc}")
                return {
                    "success": False,
                    "code": code,
                    "name": meta["name"],
                    "message": f"Failed to download {meta['name']} language pack: {exc}",
                }

        size_mb = round(onnx_path.stat().st_size / (1024 * 1024), 1)
        return {
            "success": True,
            "already_installed": False,
            "code": code,
            "name": meta["name"],
            "voice": meta["voice_label"],
            "size_mb": size_mb,
            "model_path": str(onnx_path),
            "message": f"Installed {meta['name']} language pack ({meta['voice_label']}, {size_mb} MB).",
        }

    def _persist_to_settings(self, code: str, onnx_path: Path) -> None:
        if not self.settings_path.is_file():
            return
        try:
            cfg = yaml.safe_load(self.settings_path.read_text(encoding="utf-8")) or {}
            audio_cfg = cfg.setdefault("audio", {})
            meta = LANGUAGE_CATALOG[code]
            try:
                rel_model = str(onnx_path.relative_to(PROJECT_ROOT))
            except ValueError:
                rel_model = str(onnx_path)
            audio_cfg["whisper_language"] = meta["whisper_language"]
            audio_cfg["piper_model"] = rel_model
            audio_cfg["tts_language"] = meta["name"].lower()
            self.settings_path.write_text(
                yaml.safe_dump(cfg, sort_keys=False, allow_unicode=True),
                encoding="utf-8",
            )
        except Exception as exc:
            logger.warning(f"Failed to persist language to {self.settings_path}: {exc}")

    def set_active_language(
        self,
        lang_query: str,
        auto_install: bool = True,
        persist: bool = True,
        hot_swap_engines: bool = True,
    ) -> Dict[str, Any]:
        """Switches active STT, Piper TTS, LLM prompt language, and barge-in keywords live."""
        code = self.resolve_language(lang_query)
        if not code:
            return {"success": False, "message": f"Unknown language '{lang_query}'."}

        meta = LANGUAGE_CATALOG[code]
        if not self.is_installed(code):
            if auto_install:
                inst = self.install_language(code)
                if not inst.get("success"):
                    return inst
            else:
                return {
                    "success": False,
                    "code": code,
                    "installed": False,
                    "message": (
                        f"{meta['name']} is not installed yet. "
                        f"Say 'install {meta['name']} language' or run `python scripts/install_language.py {code}`."
                    ),
                }

        onnx_path, json_path = self.get_model_paths(code)
        self._active_code = code

        if hot_swap_engines:
            try:
                from src.audio.tts import get_piper_tts
                get_piper_tts().switch_voice(onnx_path, config_path=json_path)
            except Exception as exc:
                logger.warning(f"Piper hot-swap skipped: {exc}")
            try:
                from src.audio.stt import get_whisper_transcriber
                get_whisper_transcriber().set_language(
                    meta["whisper_language"],
                    initial_prompt=meta.get("whisper_prompt"),
                )
            except Exception as exc:
                logger.warning(f"Whisper language switch skipped: {exc}")

        if persist:
            self._persist_to_settings(code, onnx_path)

        return {
            "success": True,
            "code": code,
            "name": meta["name"],
            "native_name": meta["native_name"],
            "voice": meta["voice_label"],
            "message": f"Language switched to {meta['name']} ({meta['voice_label']}).",
        }


_language_manager_singleton: Optional[LanguageManager] = None


def get_language_manager() -> LanguageManager:
    global _language_manager_singleton
    if _language_manager_singleton is None:
        _language_manager_singleton = LanguageManager()
    return _language_manager_singleton
