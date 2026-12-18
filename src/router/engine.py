"""
Hybrid Adaptive Query Router Engine.
Executes the 3-Tier Arbitration State Machine:
- Tier 1: Local Edge Node (<150 ms target) via deterministic intent matching & direct actuation.
- Tier 2: Local LAN Server (400-900 ms target) via Ollama LLM offloading over HTTP.
- Tier 3: Cloud Fallback (>1200 ms target) when LAN times out or internet knowledge is needed.
"""

import time
import os
import re
from pathlib import Path
import psutil
from typing import Optional, Dict, Any, Union, List
from ..schema import QueryContext
from .classifier import DeterministicClassifier, IntentMatch
from ..robot.base import BaseRobot
from ..robot import load_robot
from ..services import SpeakerServices, get_speaker_services, normalize_artist_entity

try:
    import ollama
    HAS_OLLAMA = True
except ImportError:
    HAS_OLLAMA = False

try:
    from ..audio.tts import stop_speaking, is_speaking
except Exception:
    def stop_speaking():
        pass
    def is_speaking():
        return False



def _clean_str_arg(val: Any, default: str = "") -> str:
    """Defensively clean and extract string from primitive or LLM schema dictionary."""
    if val is None:
        return default
    if isinstance(val, dict):
        for k in ("description", "value", "title", "name", "query", "default"):
            if k in val and val[k] is not None:
                extracted = _clean_str_arg(val[k], default)
                if extracted and extracted != default:
                    return extracted
        return default
    s = str(val).strip()
    if s.lower() in ("string", "<string>", "none", "null", "undefined", "<query>", "query"):
        return default
    return s if s else default


def _clean_bool_arg(val: Any, default: bool = False) -> bool:
    """Defensively clean and extract boolean from primitive, string, or LLM schema dictionary."""
    if val is None:
        return default
    if isinstance(val, bool):
        return val
    if isinstance(val, dict):
        desc = val.get("description", val.get("value", val.get("default", "")))
        return _clean_bool_arg(desc, default)
    if isinstance(val, (int, float)):
        return bool(val)
    if isinstance(val, str):
        lower = val.strip().lower()
        if lower in ("true", "1", "yes", "y", "t"):
            return True
        if lower in ("false", "0", "no", "n", "f"):
            return False
    return default


def _clean_int_arg(val: Any, default: int = 0) -> int:
    """Defensively clean and extract integer from primitive, formatted string, or LLM schema dictionary."""
    if val is None:
        return default
    if isinstance(val, (int, float)):
        return int(val)
    if isinstance(val, dict):
        for k in ("value", "description", "default"):
            if k in val and val[k] is not None:
                res = _clean_int_arg(val[k], default)
                if res != default:
                    return res
        return default
    try:
        digits = "".join(c for c in str(val) if c.isdigit() or c == "-")
        return int(digits) if digits and digits != "-" else default
    except Exception:
        return default


def _clean_float_arg(val: Any, default: float = 0.0) -> float:
    """Defensively clean and extract float from primitive, formatted string, or LLM schema dictionary."""
    if val is None:
        return default
    if isinstance(val, (int, float)):
        return float(val)
    if isinstance(val, dict):
        for k in ("value", "description", "default"):
            if k in val and val[k] is not None:
                res = _clean_float_arg(val[k], default)
                if res != default:
                    return res
        return default
    try:
        import re
        m = re.search(r"[-+]?\d*\.?\d+", str(val))
        return float(m.group(0)) if m else default
    except Exception:
        return default


def _format_jarvis_action_speech(prompt: str, valid_actions: list, model_content: str) -> str:
    """Format an articulate, natural J.A.R.V.I.S. spoken response when tools are executed, avoiding raw coordinate reading."""
    import re
    clean_content = model_content.strip() if model_content else ""
    clean_content = re.sub(r"```[\s\S]*?```", "", clean_content).strip()

    # If the LLM provided natural dialogue alongside the tool call, use it directly
    if clean_content and not clean_content.startswith("{") and not clean_content.startswith("[") and "(" not in clean_content:
        return clean_content

    p_lower = prompt.lower()
    fn_names = [a[0] for a in valid_actions]

    # Stacking / picking blocks
    if any(w in p_lower for w in ("stack", "block", "box", "pick", "place", "put", "on top")):
        return "Right away. Stacking the blocks on the tabletop now."

    # Circular or geometric trajectories
    if any(w in p_lower for w in ("circle", "circular", "round", "orbit")):
        return "Tracing the circular path now."
    if any(w in p_lower for w in ("square", "triangle", "shape", "wave", "trajectory")):
        return "Executing the requested trajectory."

    # Multi-step movements
    if len(valid_actions) > 1:
        return f"Executing {len(valid_actions)}-step motion sequence."

    # Single actions
    first_fn = fn_names[0] if fn_names else ""
    if first_fn in ("set_gripper", "gripper"):
        state = valid_actions[0][1].get("state", True)
        return "Gripper opened." if state else "Gripper secured."
    if first_fn in ("orient_gripper", "point_gripper", "tilt_gripper"):
        d = valid_actions[0][1].get("direction", "")
        return f"Gripper oriented {d}." if d else "Gripper orientation updated."
    if first_fn in ("undo_robot_move", "undo_move", "revert_move"):
        return "Returning the arm to its previous position."
    if first_fn in ("move_linear", "linear_move"):
        return "Moving the arm in a straight line as commanded."
    if first_fn in ("move_cartesian", "arm_move"):
        return "Positioning the arm as commanded."
    if first_fn in ("drive", "navigate"):
        return "Navigating to position."
    if first_fn in ("play_playlist", "start_playlist"):
        pl = valid_actions[0][1].get("playlist_name", valid_actions[0][1].get("name", valid_actions[0][1].get("query", "playlist")))
        return f"Playing playlist '{pl}' on Spotify."
    if first_fn in ("play_music", "play_audio", "play_track"):
        q = valid_actions[0][1].get("query", "music")
        return f"Starting playback of '{q}' on Spotify."

    return "Executing your command now."


class HybridRouter:
    """Core decision engine that routes queries to the optimal tier based on latency & reasoning needs."""

    def __init__(
        self,
        robot: Optional[BaseRobot] = None,
        services: Optional[SpeakerServices] = None,
        config_path: Optional[Union[str, Path]] = None,
        lan_ollama_host: Optional[str] = None,
        lan_model: Optional[str] = None,
        lan_timeout_s: Optional[float] = None,
        **kwargs  # Accept legacy kwargs if provided
    ):
        if robot is not None:
            self.robot = robot
        else:
            self.robot = load_robot()

        self.services = services or get_speaker_services()

        # Load network & model settings from config/config.yaml by default (falling back to config/settings.yaml)
        if config_path is None:
            root_cfg_dir = Path(__file__).resolve().parent.parent.parent / "config"
            config_path = root_cfg_dir / "config.yaml"
            if not config_path.is_file() and (root_cfg_dir / "settings.yaml").is_file():
                config_path = root_cfg_dir / "settings.yaml"

        settings = {}
        if Path(config_path).is_file():
            import yaml
            with open(config_path, "r", encoding="utf-8") as f:
                settings = yaml.safe_load(f) or {}

        net_cfg = settings.get("network", {})
        self.lan_ollama_host = lan_ollama_host or net_cfg.get("lan_ollama_host", "http://localhost:11434")
        self.lan_model = lan_model or net_cfg.get("lan_model", "qwen2.5-coder:3b")
        self.lan_timeout_s = lan_timeout_s if lan_timeout_s is not None else float(net_cfg.get("lan_timeout_s", 20.0))
        self.lan_keep_alive = kwargs.get("lan_keep_alive") or net_cfg.get("lan_keep_alive", "24h")
        self.lan_enabled = bool(kwargs.get("lan_enabled", True))

        cloud_cfg = settings.get("cloud", {})
        self.cloud_enabled = cloud_cfg.get("enabled", False)
        self.cloud_base_url = cloud_cfg.get("base_url", "http://192.168.50.210:20129/v1")
        self.cloud_api_key = cloud_cfg.get("api_key") or os.getenv("OMNIROUTE_API_KEY", "")
        if not self.cloud_api_key:
            secrets_path = Path(__file__).resolve().parent.parent.parent / "config" / "secrets.yaml"
            if secrets_path.is_file():
                try:
                    secrets_data = yaml.safe_load(secrets_path.read_text(encoding="utf-8")) or {}
                    self.cloud_api_key = (secrets_data.get("cloud") or {}).get("api_key", "")
                except Exception:
                    pass
        self.cloud_model = cloud_cfg.get("model", "antigravity/gemini-3.5-flash-lite")
        self.cloud_timeout_s = float(cloud_cfg.get("timeout_s", 15.0))
        self.tier_preference = kwargs.get("tier_preference", "auto")

        self.classifier = DeterministicClassifier()
        self.process = psutil.Process(os.getpid())
        self.conversation_history: List[Dict[str, str]] = []
        self.last_turn_timestamp: float = 0.0
        self.conversation_timeout_s: float = 90.0  # Reset context after 90 seconds of inactivity
        self.voice_state: str = "IDLE"
        self.is_sleeping: bool = False
        self._last_wake_timestamp: float = 0.0
        self._pending_confirmation: Optional[Dict[str, Any]] = None

    def has_pending_confirmation(self) -> bool:
        """Returns True if a destructive power action (Pi shutdown/reboot) is awaiting user yes/no confirmation."""
        if not self._pending_confirmation:
            return False
        if time.time() > float(self._pending_confirmation.get("expires_at", 0.0)):
            self._pending_confirmation = None
            return False
        return True

    def clear_pending_confirmation(self) -> None:
        self._pending_confirmation = None

    def _queue_power_confirmation(self, action: str, ctx: QueryContext) -> str:
        """Queues a 20-second voice/API confirmation prompt for Raspberry Pi shutdown or reboot."""
        self._pending_confirmation = {
            "action": action,
            "expires_at": time.time() + 20.0,
        }
        ctx.end_conversation = False
        if action == "reboot_pi":
            return "Are you sure you want to reboot the Raspberry Pi?"
        return "Are you sure you want to shut down the Raspberry Pi and turn off the TV?"

    def _resolve_pending_confirmation(self, query: str, ctx: QueryContext) -> bool:
        """
        Resolves an active shutdown/reboot confirmation prompt on the user's next turn.
        Returns True if the query was handled as a confirm/cancel reply; False if unrelated (clears pending).
        """
        if not self.has_pending_confirmation():
            return False
        pending = self._pending_confirmation or {}
        action = pending.get("action", "")
        self._pending_confirmation = None

        clean = re.sub(r"[.!?,;:\"'\s]+$", "", query.strip().lower()).strip()
        clean = re.sub(r"[,;:]+", " ", clean)
        clean = re.sub(r"\s+", " ", clean).strip()
        cancel_exact = {
            "no", "nope", "nah", "cancel", "nevermind", "never mind", "stop", "abort",
            "negative", "wait", "not now", "no thanks", "no thank you", "don't", "do not",
            "nie", "anuluj", "przestań", "stój", "nein", "abbrechen", "non", "annuler",
            "cancelar", "ne", "ні", "não", "nao",
        }
        confirm_exact = {
            "yes", "yeah", "yep", "yup", "sure", "confirm", "confirmed", "do it",
            "go ahead", "proceed", "affirmative", "please do", "ok", "okay", "yes please",
            "yes shut down", "yes shutdown", "yes power off", "yes reboot", "yes restart",
            "shut down", "shutdown", "power off", "reboot", "restart",
            "tak", "jasne", "pewnie", "potwierdzam", "wyłącz", "zrestartuj",
            "ja", "sí", "si", "oui", "ano", "так", "sim",
        }

        is_cancel = (
            clean in cancel_exact
            or clean.startswith((
                "no ", "nope ", "nah ", "cancel", "abort", "don't", "do not", "never mind", "nevermind",
                "nie ", "anuluj", "nein ", "non ",
            ))
        )
        is_confirm = (
            not is_cancel
            and (
                clean in confirm_exact
                or clean.startswith((
                    "yes ", "yeah ", "yep ", "confirm", "go ahead", "do it", "proceed",
                    "tak ", "potwierdzam", "ja ", "sí ", "si ", "oui ",
                ))
            )
        )

        label = "Reboot" if action == "reboot_pi" else "Shutdown"
        if is_confirm:
            ctx.selected_tier = "EDGE"
            ctx.routing_reason = "CONFIRMATION_ACCEPTED"
            ctx.action_dispatched = "REBOOT_PI_CONFIRMED" if action == "reboot_pi" else "SHUTDOWN_PI_CONFIRMED"
            ctx.end_conversation = True
            ctx.execution_success = True
            ctx.metadata = {**(ctx.metadata or {}), "post_speech_action": action}
            ctx.response_text = (
                "Rebooting the Raspberry Pi now. Back in a moment."
                if action == "reboot_pi"
                else "Shutting down the Raspberry Pi and turning off the TV now. Goodbye."
            )
            return True

        if is_cancel:
            ctx.selected_tier = "EDGE"
            ctx.routing_reason = "CONFIRMATION_CANCELED"
            ctx.action_dispatched = "CONFIRMATION_CANCELED"
            ctx.end_conversation = True
            ctx.execution_success = True
            ctx.response_text = f"{label} canceled."
            return True

        # Unrelated query safely cancels the pending power action and proceeds normally
        return False

    def get_recent_history(self) -> List[Dict[str, str]]:
        """Retrieve recent conversation history if within the conversational timeout window."""
        now = time.time()
        if (now - self.last_turn_timestamp) > self.conversation_timeout_s:
            self.conversation_history.clear()
        return list(self.conversation_history)

    def record_turn(self, user_prompt: str, assistant_response: str):
        """Record completed conversational turn to rolling context memory."""
        if not user_prompt or not assistant_response:
            return
        now = time.time()
        if (now - self.last_turn_timestamp) > self.conversation_timeout_s:
            self.conversation_history.clear()

        self.conversation_history.append({"role": "user", "content": user_prompt})
        self.conversation_history.append({"role": "assistant", "content": assistant_response})
        # Keep maximum last 6 messages (3 full turns) to bound context overhead
        if len(self.conversation_history) > 6:
            self.conversation_history = self.conversation_history[-6:]
        self.last_turn_timestamp = now

    def is_conversational_followup(self, prompt: str) -> bool:
        """
        Detects if the user prompt is an affirmative continuation, confirmation, correction, or answer to a preceding question.
        E.g. 'continue', 'yes', 'proceed', 'go ahead', 'sure', 'do it', 'yes play it', 'you didn't play it'.
        """
        history = self.get_recent_history()
        if not history:
            return False

        last_assistant_turn = history[-1].get("content", "").strip() if history[-1].get("role") == "assistant" else ""
        if not last_assistant_turn:
            return False

        clean_p = prompt.strip().lower()
        clean_p = re.sub(r"[.!?,;:\"'\s]+$", "", clean_p).strip()

        # 1. Corrections and follow-up complaints regarding preceding actions
        corrections = (
            "this is not what i asked for", "you didn't play it", "you didnt play it",
            "not what i meant", "wrong song", "wrong playlist", "that's not what i said",
            "thats not what i said", "try again"
        )
        if any(c in clean_p for c in corrections):
            return True

        # 2. Check if the assistant recently asked a question or proposed an action
        is_question = "?" in last_assistant_turn or any(w in last_assistant_turn.lower() for w in (
            "confirm", "ready", "proceed", "should i", "would you like", "let me know", "what did you want", "clarify", "try again"
        ))
        if not is_question:
            return False

        # Direct affirmations
        affirmations = ("continue", "proceed", "yes", "yeah", "yep", "sure", "go ahead", "do it", "ok", "okay", "please do", "confirm")
        if clean_p in affirmations:
            return True

        # Conversational affirmative phrases e.g. "yes play it", "yes please", "sure go ahead", "yeah do that"
        if any(clean_p.startswith(aff + " ") or clean_p.startswith(aff + ",") for aff in ("yes", "yeah", "yep", "sure", "okay", "ok", "please")):
            return True

        # Affirmative action phrases
        if any(phrase in clean_p for phrase in ("play it", "do it", "go ahead", "that's right", "thats right", "correct")):
            return True

        return False

    def _get_tools_spec(self):
        """Standard JSON schema of callable robot actuation and smart speaker functions for Ollama."""
        return [
            # 1. Smart Speaker Native Tools
            {
                "type": "function",
                "function": {
                    "name": "play_playlist",
                    "description": "Play a specific playlist from Spotify by name (e.g. 'Mindless Sing Along', 'Discover Weekly'). Call this whenever the user asks to play a playlist.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "playlist_name": {"type": "string", "description": "The title or name of the playlist"}
                        },
                        "required": ["playlist_name"]
                    }
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "play_music",
                    "description": "Play a specific song, artist, or radio station. ONLY call this when the user explicitly commands to play, listen to, or stream music. DO NOT call for greetings, tests, or general questions.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "query": {"type": "string", "description": "Song title, artist, genre, or radio station name"},
                            "radio": {"type": "boolean", "description": "Set to true if user requested radio station or similar tracks", "default": False}
                        },
                        "required": ["query"]
                    }
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "pause_music",
                    "description": "Pause currently playing music or audio",
                    "parameters": {"type": "object", "properties": {}}
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "resume_music",
                    "description": "Resume paused music playback",
                    "parameters": {"type": "object", "properties": {}}
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "stop_music",
                    "description": "Stop audio playback",
                    "parameters": {"type": "object", "properties": {}}
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "next_track",
                    "description": "Skip to the next audio track",
                    "parameters": {"type": "object", "properties": {}}
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "previous_track",
                    "description": "Return to the previous audio track",
                    "parameters": {"type": "object", "properties": {}}
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "get_current_song",
                    "description": "Retrieve information about the currently playing song title, artist, active device, and playback status on Spotify",
                    "parameters": {"type": "object", "properties": {}}
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "play_user_favorites",
                    "description": "Play music tailored to the user's taste profile and mood ('energetic', 'chill', 'general') from Spotify history and top tracks",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "mood": {"type": "string", "enum": ["energetic", "chill", "general"], "description": "Desired music mood"}
                        }
                    }
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "get_listening_history",
                    "description": "Retrieve the user's recent tracks, top artists, and musical taste profile from Spotify",
                    "parameters": {"type": "object", "properties": {}}
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "get_top_tracks",
                    "description": "Retrieve the user's top songs listened to over the month or short term",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "limit": {"type": "integer", "description": "Number of tracks to return (e.g. 5, 10)", "default": 10}
                        }
                    }
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "transfer_playback",
                    "description": "Transfer music playback to a specific target device ('cachyos', 'pc', 'tablet', 'phone')",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "device": {"type": "string", "description": "Target device name or category ('cachyos', 'pc', 'tablet', 'phone')"}
                        },
                        "required": ["device"]
                    }
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "control_device_media",
                    "description": "Play, resume, pause, stop, or skip videos/YouTube/media on a paired KDE Connect device (tablet, phone) or PC workstation",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "action": {"type": "string", "description": "Playback action: play, pause, stop, next, previous"},
                            "target": {"type": "string", "description": "Target device: tablet, phone, or pc", "default": "tablet"},
                            "media_hint": {"type": "string", "description": "Optional media type hint: video, youtube, music, spotify", "default": ""}
                        },
                        "required": ["action"]
                    }
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "list_media_players",
                    "description": "List all accessible media players across AirPlay, PC workstation (Firefox, Spotify, VLC), and paired KDE Connect devices (tablet/phone)",
                    "parameters": {"type": "object", "properties": {}}
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "set_lan_reasoning",
                    "description": "Enable or disable Tier 2 LAN reasoning (Ollama on PC GPU) or stop/start the workstation host server",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "enabled": {"type": "boolean", "description": "False to disable LAN reasoning / stop Ollama, True to enable and start it"},
                            "stop_all": {"type": "boolean", "description": "True to stop the entire workstation host server including OmniRoute", "default": False}
                        },
                        "required": ["enabled"]
                    }
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "set_audio_output",
                    "description": "Switch Jarvis audio output between the built-in speaker ('speaker') and the HDMI-connected TV ('tv')",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "target": {"type": "string", "enum": ["tv", "speaker"], "description": "Audio output target: 'tv' for HDMI TV or 'speaker' for built-in speaker"}
                        },
                        "required": ["target"]
                    }
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "calibrate_audio_delay",
                    "description": "Play a brief calibration sweep chirp and measure the exact input-output acoustic delay for echo cancellation on the active output ('speaker' or 'tv')",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "target": {"type": "string", "enum": ["tv", "speaker"], "description": "Optional target output to calibrate ('tv' or 'speaker'); uses active output if omitted"}
                        }
                    }
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "set_volume",
                    "description": "Set speaker audio playback volume percentage (0 to 100)",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "level": {"type": "integer", "description": "Volume percentage from 0 to 100"}
                        },
                        "required": ["level"]
                    }
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "control_tv_cec",
                    "description": "Control the connected TV over HDMI-CEC: power ('on'/'off'), switch HDMI input ('switch_to_jarvis', 'switch_to_xbox', or hdmi_port 1-4), or adjust TV hardware volume ('volume_up', 'volume_down', 'mute')",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "action": {"type": "string", "description": "Action: 'on', 'off', 'switch_to_jarvis', 'switch_to_xbox', 'switch_hdmi', 'volume_up', 'volume_down', or 'mute'"},
                            "hdmi_port": {"type": "integer", "description": "HDMI port number (1=Xbox One, 2=Jarvis, 3, 4) when action is 'switch_hdmi'"},
                            "steps": {"type": "integer", "description": "Volume steps (1-15, default 3) for volume_up/volume_down", "default": 3}
                        },
                        "required": ["action"]
                    }
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "control_hdmi_display",
                    "description": "Shut down (turn off) or wake up (turn on) the Raspberry Pi HDMI display output and TV kiosk HUD after finishing speaking",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "enabled": {"type": "boolean", "description": "False to shut down/turn off HDMI output, True to wake/turn on HDMI output"}
                        },
                        "required": ["enabled"]
                    }
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "shutdown_raspberry_pi",
                    "description": "Gracefully shut down / power off the Raspberry Pi 5 after Jarvis finishes speaking",
                    "parameters": {"type": "object", "properties": {}}
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "reboot_raspberry_pi",
                    "description": "Gracefully reboot / restart the Raspberry Pi 5 after Jarvis finishes speaking",
                    "parameters": {"type": "object", "properties": {}}
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "add_calendar_event",
                    "description": "Add an appointment, meeting, task, or reminder to the schedule",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "title": {"type": "string", "description": "Title or description of the event"},
                            "time": {"type": "string", "description": "Time of the event (e.g., '14:00', '2:30 PM')"},
                            "date": {"type": "string", "description": "Target date or relative term (e.g. 'today', 'tomorrow', '2026-10-18')", "default": "today"}
                        },
                        "required": ["title", "time"]
                    }
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "list_calendar_events",
                    "description": "List appointments or reminders scheduled for a given day",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "date": {"type": "string", "description": "Target date filter (e.g. 'today', 'tomorrow', 'all')", "default": "today"}
                        }
                    }
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "set_timer",
                    "description": "Set a countdown timer for a specified duration in seconds",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "duration_seconds": {"type": "integer", "description": "Duration in seconds (e.g., 300 for 5 minutes, 600 for 10 minutes)"},
                            "label": {"type": "string", "description": "Label or purpose of the timer (e.g. 'tea', 'robot charge')", "default": "timer"}
                        },
                        "required": ["duration_seconds"]
                    }
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "cancel_timer",
                    "description": "Cancel an active countdown timer",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "label": {"type": "string", "description": "Label of timer to cancel (optional; cancels all if omitted)", "default": ""}
                        }
                    }
                }
            },

            # 2. Robotic Actuation & HRI Tools
            {
                "type": "function",
                "function": {
                    "name": "set_servo_angle",
                    "description": "Set the angle of a specific servo channel (0 to 180 degrees)",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "channel": {"type": "integer", "description": "Channel index (0 to 3)", "default": 0},
                            "angle": {"type": "number", "description": "Target angle in degrees (0.0 to 180.0)"}
                        },
                        "required": ["angle"]
                    }
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "step_servo",
                    "description": "Step a servo gradually to a target angle in increments with delays between steps",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "channel": {"type": "integer", "description": "Channel index (0 to 3)", "default": 0},
                            "target_angle": {"type": "number", "description": "Target angle in degrees (0.0 to 180.0)"},
                            "step_size": {"type": "number", "description": "Step increment in degrees", "default": 10.0},
                            "delay_seconds": {"type": "number", "description": "Pause between steps in seconds", "default": 0.5}
                        },
                        "required": ["target_angle"]
                    }
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "set_gripper",
                    "description": "Open or close the robotic gripper / end-effector claw",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "state": {"type": "boolean", "description": "True to open the gripper claw, False to close the gripper claw"}
                        },
                        "required": ["state"]
                    }
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "orient_gripper",
                    "description": "Point or tilt the robotic arm gripper in a direction ('down', 'forward', 'up', 'left', 'right') or specific elevation pitch angle (-90 = straight down, 0 = horizontal forward, +90 = straight up) without opening/closing the claw",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "direction": {"type": "string", "description": "Target pointing direction: 'down', 'forward', 'up', 'left', or 'right'"},
                            "pitch_deg": {"type": "number", "description": "Optional explicit elevation angle in degrees (-90 = straight down, 0 = horizontal forward, +90 = straight up)"}
                        }
                    }
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "move_cartesian",
                    "description": "Fast default Point-to-Point (PTP) move of the robotic arm to Cartesian coordinates (X, Y, Z in cm; safe workspace X: 15..55, Y: -30..30, Z: 3..65). Omit any axis you want to keep unchanged! Set relative=True to move by an offset (dx, dy, dz) from current position (+X forward, +Y left, -Y right, +Z up, -Z down).",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "x": {"type": "number", "description": "Target X in cm (or delta X if relative=True). Omit to keep current X."},
                            "y": {"type": "number", "description": "Target Y in cm (or delta Y if relative=True). Omit to keep current Y."},
                            "z": {"type": "number", "description": "Target Z in cm (or delta Z if relative=True). Omit to keep current Z."},
                            "relative": {"type": "boolean", "description": "If True, provided axes are relative offsets from the arm's current position", "default": False}
                        }
                    }
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "move_linear",
                    "description": "Move the robotic arm in an EXACT STRAIGHT LINE (Cartesian LIN interpolation) to (X, Y, Z in cm) so height stays flat without downward arcs. Omit any axis you want to keep unchanged. Use ONLY when the user specifically asks to move in a straight line, keep height constant, or slide horizontally over blocks.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "x": {"type": "number", "description": "Target X in cm (or delta X if relative=True). Omit to keep current X."},
                            "y": {"type": "number", "description": "Target Y in cm (or delta Y if relative=True). Omit to keep current Y."},
                            "z": {"type": "number", "description": "Target Z in cm (or delta Z if relative=True). Omit to keep current Z."},
                            "relative": {"type": "boolean", "description": "If True, provided axes are relative offsets from the arm's current position", "default": False}
                        }
                    }
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "reset_simulation",
                    "description": "Reset the entire Webots simulation (restores knocked-over blocks, physics, and Panda robot arm back to their initial starting positions)",
                    "parameters": {"type": "object", "properties": {}}
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "undo_robot_move",
                    "description": "Undo the robot arm's last movement and smoothly return it to the previous position from movement history",
                    "parameters": {"type": "object", "properties": {}}
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "get_movement_history",
                    "description": "Retrieve the recent movement history of the robotic arm (positions, actions, and gripper orientations)",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "limit": {"type": "integer", "description": "Number of recent moves to inspect", "default": 5}
                        }
                    }
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "drive",
                    "description": "Navigate 2-wheel differential drive robot by translating distance (cm) and rotating relative heading angle (deg)",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "distance_cm": {"type": "number", "description": "Forward/backward translation distance in cm"},
                            "angle_deg": {"type": "number", "description": "Relative rotation angle in degrees", "default": 0.0}
                        },
                        "required": ["distance_cm"]
                    }
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "emergency_stop",
                    "description": "Emergency stop: cut power immediately to all motors and actuators",
                    "parameters": {"type": "object", "properties": {}}
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "control_tv_power",
                    "description": "Turn the connected HDMI-CEC TV on (waking kiosk and switching input to Jarvis) or off (standby)",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "on": {"type": "boolean", "description": "true to turn the TV on, false to put the TV into standby"}
                        },
                        "required": ["on"]
                    }
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "switch_tv_hdmi_input",
                    "description": "Switch the TV to a specific HDMI input port over HDMI-CEC (HDMI 1 = Xbox One, HDMI 2 = Jarvis, HDMI 3, HDMI 4)",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "port": {"type": "integer", "description": "HDMI input port number (1=Xbox One, 2=Jarvis, 3, or 4)"},
                            "label": {"type": "string", "description": "Optional friendly label such as 'Xbox One' or 'Jarvis'"}
                        },
                        "required": ["port"]
                    }
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "control_tv_volume",
                    "description": "Adjust the connected TV's hardware volume up/down or toggle TV mute via HDMI-CEC",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "action": {"type": "string", "enum": ["up", "down", "mute"], "description": "TV volume action"},
                            "steps": {"type": "integer", "description": "Number of volume steps (1-15, default 3)", "default": 3}
                        },
                        "required": ["action"]
                    }
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "set_audio_output",
                    "description": "Switch Jarvis's audio output route between the HDMI TV ('tv') and built-in I2S speaker ('speaker')",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "target": {"type": "string", "enum": ["tv", "speaker"], "description": "Audio output destination"}
                        },
                        "required": ["target"]
                    }
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "get_current_time",
                    "description": "Get the current local time and date on the smart speaker",
                    "parameters": {"type": "object", "properties": {}}
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "system_power_action",
                    "description": "Put Jarvis into low-power sleep mode (stops all Pi auxiliary services, TV, and Host PC services while leaving wake-word running), wake Jarvis from sleep mode, or request shutting down/rebooting the Raspberry Pi",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "action": {"type": "string", "enum": ["sleep", "wake", "shutdown_pi", "reboot_pi"], "description": "Power action to perform"}
                        },
                        "required": ["action"]
                    }
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "get_detected_objects",
                    "description": "Get the live list of 3D objects currently detected by the Kinect RGB-D camera with exact distances (cm/m), room positions, and foreground/new flags vs the calibrated room",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "only_new": {"type": "boolean", "description": "If true, list only new/foreground objects relative to the calibrated room baseline", "default": False}
                        }
                    }
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "analyze_camera_view",
                    "description": "Inspect the live Kinect camera image with multimodal vision to answer detailed visual questions ('what am I holding?', 'describe what you see', 'what color is...', 'read this text')",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "question": {"type": "string", "description": "The visual question to answer about the live camera snapshot"}
                        },
                        "required": ["question"]
                    }
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "tilt_camera",
                    "description": "Physically tilt the motorized Kinect camera up, down, or to a specific angle (-30 to +30 degrees, 0 is level)",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "degrees": {"type": "integer", "description": "Absolute tilt angle in degrees (-30 to +30, 0=level)"},
                            "delta": {"type": "integer", "description": "Relative tilt change in degrees (positive=up, negative=down)"}
                        }
                    }
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "calibrate_room",
                    "description": "Calibrate the 3D Kinect room baseline depth map and static furniture layout so Jarvis can detect new/foreground objects and leveled room distances",
                    "parameters": {"type": "object", "properties": {}}
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "reset_room_calibration",
                    "description": "Clear the persisted 3D Kinect room calibration baseline",
                    "parameters": {"type": "object", "properties": {}}
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "set_camera_tracking",
                    "description": "Enable or disable continuous motorized person tracking (follow-me mode) on the Kinect camera",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "enabled": {"type": "boolean", "description": "true to continuously follow the person, false to stop"}
                        },
                        "required": ["enabled"]
                    }
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "find_person",
                    "description": "Sweep the Kinect tilt motor vertically to find and center on the user in the room",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "enable_tracking": {"type": "boolean", "description": "Whether to keep tracking after finding the person", "default": False}
                        }
                    }
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "read_agent_file",
                    "description": "Read J.A.R.V.I.S.'s persistent AGENT.md file containing operational directives, hardware facts, and learned user memories",
                    "parameters": {"type": "object", "properties": {}}
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "update_agent_file",
                    "description": "Save a new learned fact, room/hardware detail, user preference, or operational directive into J.A.R.V.I.S.'s persistent AGENT.md file",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "content": {"type": "string", "description": "The fact, directive, or markdown content to record in AGENT.md"},
                            "mode": {"type": "string", "enum": ["append", "replace"], "description": "'append' (default) to add a new bullet note, or 'replace' to rewrite the file", "default": "append"},
                            "section": {"type": "string", "description": "Optional markdown section header (e.g. 'Learned Facts & User Preferences' or 'Operational Rules')", "default": "Learned Facts & User Preferences"}
                        },
                        "required": ["content"]
                    }
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "read_soul_file",
                    "description": "Read J.A.R.V.I.S.'s persistent SOUL.md file containing its personality matrix, tone, humor style, and evolved traits",
                    "parameters": {"type": "object", "properties": {}}
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "update_soul_file",
                    "description": "Evolve or modify J.A.R.V.I.S.'s persistent SOUL.md personality matrix (tone, wit, humor, conversational habits, or persona traits)",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "content": {"type": "string", "description": "The personality trait, habit, or full markdown content to write into SOUL.md"},
                            "mode": {"type": "string", "enum": ["append", "replace"], "description": "'append' (default) to add an evolved trait, or 'replace' to rewrite SOUL.md", "default": "append"},
                            "section": {"type": "string", "description": "Optional section header (e.g. 'Evolved Traits & Notes' or 'Conversational Habits')", "default": "Evolved Traits & Notes"}
                        },
                        "required": ["content"]
                    }
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "read_config_file",
                    "description": "Read J.A.R.V.I.S.'s unified configuration file (`config/config.yaml`) — either the full YAML file with comments or a specific section ('wake_word', 'vad_and_conversation', 'barge_in_and_aec', 'music_ducking', 'kinect_vision', 'audio', 'network', 'cloud') to inspect settings and thresholds",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "section": {
                                "type": "string",
                                "description": "Optional config section name (e.g. 'wake_word', 'barge_in_and_aec', 'kinect_vision', 'audio') or 'all' for the full config.yaml",
                                "default": "all"
                            }
                        }
                    }
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "diagnose_system_issues",
                    "description": "Run a full system diagnostic: reads `config/config.yaml` thresholds, live microphone/wake-word/AEC telemetry, Raspberry Pi & Host PC service health (Kinect 3D Vision, Spotify, Kiosk, Ollama, OmniRoute), and recent `journalctl` logs (wake-word scores, near-misses, Sleep Guard events, errors) to explain why an issue happened or what needs tuning/repair",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "focus": {
                                "type": "string",
                                "enum": ["all", "wake_word", "audio", "kinect", "services", "logs"],
                                "description": "Diagnostic area to inspect",
                                "default": "all"
                            },
                            "auto_repair": {
                                "type": "boolean",
                                "description": "If true, automatically restart any offline service discovered during diagnosis",
                                "default": False
                            }
                        }
                    }
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "set_language",
                    "description": "Switch J.A.R.V.I.S.'s active language for both Piper TTS (text-to-speech voice model) and Whisper STT (speech-to-text) — e.g. 'en' / 'English' / 'angielski', 'pl' / 'Polish' / 'polski', 'de' / 'German', 'es' / 'Spanish', 'fr' / 'French'. Call this whenever the user asks to switch language, voice, TTS, or STT to another language!",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "language": {
                                "type": "string",
                                "description": "Target language name or code (e.g. 'en', 'English', 'angielski', 'pl', 'Polish', 'polski', 'de', 'es', 'fr')"
                            }
                        },
                        "required": ["language"]
                    }
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "list_languages",
                    "description": "List all installed and available languages and Piper TTS voice models that J.A.R.V.I.S. can switch to",
                    "parameters": {"type": "object", "properties": {}}
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "install_language",
                    "description": "Download and install a Piper ONNX TTS voice pack for a supported language ('en', 'pl', 'de', 'es', 'fr', 'it', 'uk', 'cs', 'nl', 'pt')",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "language": {"type": "string", "description": "Language name or code to install"}
                        },
                        "required": ["language"]
                    }
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "repair_system_service",
                    "description": "Self-healing repair tool: restarts and recovers offline or stuck services such as the Kinect 3D Vision Bridge ('kinect'), Host PC Ollama/OmniRoute ('host'), Webots ('webots'), Spotify ('spotify'), TV/HUD Kiosk ('tv'), Audio Router ('audio'), or 'auto' to restart all unhealthy services",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "service": {
                                "type": "string",
                                "enum": ["auto", "kinect", "host", "ollama", "omniroute", "webots", "spotify", "tv", "audio"],
                                "description": "Target service to repair or 'auto' to diagnose and fix all unhealthy services",
                                "default": "auto"
                            }
                        }
                    }
                }
            }
        ]

    def _execute_tool(self, name: str, args: Dict[str, Any], ctx: QueryContext) -> str:
        """Execute tool call on robot interface or native speaker services and return confirmation."""
        ctx.action_dispatched = name

        try:
            # 1. Native Smart Speaker Tools
            if name in ("play_playlist", "start_playlist"):
                pl_name = _clean_str_arg(args.get("playlist_name", args.get("name", args.get("query", ""))), default="Mindless sing along")
                res = self.services.media.play_playlist(pl_name)
                return res.get("message", f"Playing playlist '{pl_name}'.")
            elif name in ("play_music", "play_audio", "play_track"):
                query = _clean_str_arg(args.get("query"), "Daily Ambient Radio")
                is_radio = _clean_bool_arg(args.get("radio", args.get("is_radio", False)))
                if is_radio and not query.lower().endswith("radio"):
                    query = f"{query} radio"
                res = self.services.media.play(query)
                return res.get("message", f"Playing {query}.")
            elif name in ("pause_music", "pause_audio"):
                res = self.services.media.pause()
                return res.get("message", "Paused playback.")
            elif name in ("resume_music", "resume_audio"):
                res = self.services.media.resume()
                return res.get("message", "Resumed playback.")
            elif name in ("stop_music", "stop_audio"):
                res = self.services.media.stop()
                return res.get("message", "Stopped audio playback.")
            elif name in ("next_track", "skip_track"):
                res = self.services.media.next_track()
                return res.get("message", "Skipped to next track.")
            elif name in ("previous_track", "prev_track"):
                res = self.services.media.previous_track()
                return res.get("message", "Returned to previous track.")
            elif name in ("get_current_song", "get_current_track", "get_playback_status"):
                info = self.services.media.get_current_playback_info()
                return info.get("message", "No music is currently playing.")
            elif name in ("play_user_favorites", "play_favorites", "play_taste_music"):
                mood = _clean_str_arg(args.get("mood", "general"), default="general")
                res = self.services.media.play_user_favorites(mood=mood)
                return res.get("message", f"Playing {mood} music from your favorites.")
            elif name in ("get_listening_history", "get_user_taste"):
                return self.services.media.get_taste_summary()
            elif name in ("get_top_tracks", "get_top_songs"):
                limit = _clean_int_arg(args.get("limit", 10), default=10)
                res = self.services.media.get_top_tracks(limit=limit)
                return res.get("message", "No top tracks found.")
            elif name in ("transfer_playback", "switch_device"):
                dev = _clean_str_arg(args.get("device", ""), default="pc")
                res = self.services.media.spotify.transfer_playback(dev)
                return res.get("message", f"Transferred playback to {dev}.")
            elif name in ("control_device_media", "device_media"):
                act = _clean_str_arg(args.get("action", "play"), default="play")
                target = _clean_str_arg(args.get("target", "tablet"), default="tablet")
                hint = _clean_str_arg(args.get("media_hint", ""), default="")
                if target.lower() in ("pc", "computer", "workstation", "desktop", "cachyos"):
                    res = self.services.device.pc_media_action(act, player="all" if act in ("pause", "stop") else None)
                else:
                    res = self.services.device.kdeconnect_media_action(act, target=target, media_hint=hint or None)
                return res.get("message", f"Sent {act} to {target}.")
            elif name in ("list_media_players", "get_media_players"):
                res = self.services.media.list_available_players()
                return res.get("message", "No active media players found.")
            elif name in ("set_lan_reasoning", "toggle_lan_reasoning", "stop_lan_reasoning"):
                enabled = _clean_bool_arg(args.get("enabled", False), default=False)
                stop_all = _clean_bool_arg(args.get("stop_all", False), default=False)
                res = self.set_lan_reasoning(enabled=enabled, stop_all=stop_all)
                return res.get("message", "Updated LAN reasoning state.")
            elif name in ("set_audio_output", "switch_audio_output", "audio_output"):
                from src.audio.tts import set_audio_output
                target = _clean_str_arg(args.get("target", "tv"), default="tv")
                res = set_audio_output(target)
                return res.get("message", f"Audio output switched to {target}.")
            elif name in ("calibrate_audio_delay", "calibrate_echo", "measure_audio_delay"):
                from src.audio.aec import calibrate_audio_delay
                target = _clean_str_arg(args.get("target", ""), default="") or None
                res = calibrate_audio_delay(output_target=target)
                return res.get("message", "Audio delay calibration finished.")
            elif name in ("set_volume", "volume"):
                lvl = _clean_int_arg(args.get("level", 70), default=70)
                res = self.services.media.set_volume(lvl)
                return res.get("message", f"Volume set to {lvl}%.")
            elif name in ("control_tv_cec", "tv_power", "switch_tv_input"):
                act = _clean_str_arg(args.get("action", "on"), default="on").lower()
                if act in ("off", "standby", "sleep", "shutdown"):
                    ctx.end_conversation = True
                    ctx.metadata = {**(ctx.metadata or {}), "post_speech_action": "tv_power_off"}
                    return "Turning off the TV now."
                if act in ("volume_up", "vol_up", "up"):
                    steps = _clean_int_arg(args.get("steps", 3), default=3)
                    res = self.services.device.control_tv_volume("up", steps=steps)
                    return res.get("message", f"Turned TV volume up by {steps}.")
                if act in ("volume_down", "vol_down", "down"):
                    steps = _clean_int_arg(args.get("steps", 3), default=3)
                    res = self.services.device.control_tv_volume("down", steps=steps)
                    return res.get("message", f"Turned TV volume down by {steps}.")
                if act in ("mute", "unmute"):
                    res = self.services.device.control_tv_volume("mute", steps=1)
                    return res.get("message", "Toggled TV mute.")
                if act in ("switch_to_xbox", "xbox", "console"):
                    res = self.services.device.switch_tv_hdmi_input(1, label="Xbox One (HDMI 1)")
                    return res.get("message", "Switched the TV to Xbox One.")
                if act in ("switch_hdmi", "hdmi") or args.get("hdmi_port") is not None:
                    port = _clean_int_arg(args.get("hdmi_port", 1), default=1)
                    lbl = "Jarvis (HDMI 2)" if port == 2 else f"HDMI {port}"
                    res = self.services.device.switch_tv_hdmi_input(port, label=lbl)
                    return res.get("message", f"Switched the TV to {lbl}.")
                if act in ("switch", "switch_to_jarvis", "jarvis", "input"):
                    res = self.services.device.switch_tv_input_to_jarvis()
                    return res.get("message", "Switched the TV input to Jarvis.")
                res = self.services.device.control_tv_power(on=True)
                return res.get("message", "Turning on the TV now.")
            elif name in ("control_hdmi_display", "shutdown_hdmi", "wake_hdmi"):
                enabled = _clean_bool_arg(args.get("enabled", name == "wake_hdmi"), default=(name == "wake_hdmi"))
                if enabled:
                    res = self.services.device.control_hdmi_display(enabled=True)
                    return res.get("message", "HDMI output turned back on.")
                ctx.end_conversation = True
                ctx.metadata = {**(ctx.metadata or {}), "post_speech_action": "shutdown_hdmi"}
                return "Shutting down the HDMI output now."
            elif name in ("shutdown_raspberry_pi", "shutdown_pi", "poweroff_pi"):
                return self._queue_power_confirmation("shutdown_pi", ctx)
            elif name in ("reboot_raspberry_pi", "reboot_pi", "restart_pi"):
                return self._queue_power_confirmation("reboot_pi", ctx)
            elif name in ("add_calendar_event", "add_event", "create_event"):
                title = _clean_str_arg(args.get("title", "Event"), default="Event")
                tm = _clean_str_arg(args.get("time", "12:00"), default="12:00")
                dt = _clean_str_arg(args.get("date", "today"), default="today")
                res = self.services.calendar.add_event(title, tm, dt)
                return res.get("message", f"Added event '{title}'.")
            elif name in ("list_calendar_events", "get_calendar", "check_calendar"):
                dt = _clean_str_arg(args.get("date", "today"), default="today")
                return self.services.calendar.get_summary(dt)
            elif name in ("set_timer", "create_timer"):
                dur = _clean_int_arg(args.get("duration_seconds", 60), default=60)
                lbl = _clean_str_arg(args.get("label", "timer"), default="timer")
                res = self.services.timer.set_timer(dur, lbl)
                return res.get("message", f"Set timer for {dur}s.")
            elif name in ("cancel_timer", "stop_timer"):
                lbl = _clean_str_arg(args.get("label", ""), default="")
                res = self.services.timer.cancel_timer(lbl if lbl else None)
                return res.get("message", "Canceled timer.")

            # 2. Robotic Actuation Tools
            elif name in ("set_gripper", "gripper", "control_gripper"):
                state = _clean_bool_arg(args.get("state", args.get("open", True)), default=True)
                res = self.robot.set_digital_pin(channel=0, state=state)
                action_str = "open" if state else "close"
                return f"Robot gripper {action_str}ed successfully."
            elif name in ("set_servo_angle", "set_pwm"):
                ch = _clean_int_arg(args.get("channel", 0), default=0)
                angle = _clean_float_arg(args.get("angle", args.get("value", 90.0)), default=90.0)
                res = self.robot.set_pwm(ch, angle)
                return res.get("message", f"Set PWM channel {ch} to {angle}.")
            elif name in ("step_servo", "step_pwm"):
                ch = _clean_int_arg(args.get("channel", 0), default=0)
                target = _clean_float_arg(args.get("target_angle", args.get("target", 90.0)), default=90.0)
                step = _clean_float_arg(args.get("step_size", 10.0), default=10.0)
                delay = _clean_float_arg(args.get("delay_seconds", 0.5), default=0.5)
                res = self.robot.step_pwm(ch, target, step, delay)
                return res.get("message", f"Stepped channel {ch} to {target}.")
            elif name in ("orient_gripper", "point_gripper", "tilt_gripper"):
                direction = _clean_str_arg(args.get("direction", ""), default="") or None
                pitch_raw = args.get("pitch_deg", args.get("pitch", args.get("angle")))
                pitch_deg = _clean_float_arg(pitch_raw, default=None) if pitch_raw is not None else None
                if hasattr(self.robot, "orient_gripper"):
                    res = self.robot.orient_gripper(direction=direction or "down", pitch_deg=pitch_deg)
                    return res.get("message", f"Oriented gripper {direction or pitch_deg}.")
                return f"Gripper orientation '{direction or pitch_deg}' is not supported on this robot."
            elif name in ("move_cartesian", "arm_move", "move_linear", "linear_move"):
                linear = (name in ("move_linear", "linear_move")) or _clean_bool_arg(args.get("linear", False), default=False)
                relative = _clean_bool_arg(args.get("relative", False), default=False)
                x = _clean_float_arg(args["x"], default=0.0) if ("x" in args and args["x"] is not None) else (0.0 if relative else None)
                y = _clean_float_arg(args["y"], default=0.0) if ("y" in args and args["y"] is not None) else (0.0 if relative else None)
                z = _clean_float_arg(args["z"], default=0.0) if ("z" in args and args["z"] is not None) else (0.0 if relative else None)
                # Guard: small LLMs often pass x=0, y=0 when only asked to change Z — preserve current X if absolute x==0
                if not relative and x == 0.0 and y == 0.0 and z is not None:
                    x = None
                    y = None
                try:
                    if linear and hasattr(self.robot, "move_linear"):
                        res = self.robot.move_linear(x, y, z, relative=relative)
                    else:
                        res = self.robot.move_cartesian(x, y, z, relative=relative)
                except TypeError:
                    res = self.robot.move_cartesian(x if x is not None else 35.0, y if y is not None else 0.0, z if z is not None else 25.0)
                return res.get("message", f"Moved arm to Cartesian (X={x}, Y={y}, Z={z})")
            elif name in ("reset_simulation", "reset_webots", "restart_simulation"):
                if hasattr(self.robot, "reset_simulation"):
                    res = self.robot.reset_simulation()
                    return res.get("message", "Webots simulation reset.")
                return "Simulation reset is not supported on this robot."
            elif name in ("undo_robot_move", "undo_move", "revert_move"):
                if hasattr(self.robot, "undo_last_move"):
                    res = self.robot.undo_last_move()
                    return res.get("message", "Returned arm to previous position.")
                return "Undo movement is not supported on this robot."
            elif name in ("get_movement_history", "movement_history", "robot_history"):
                limit = _clean_int_arg(args.get("limit", 5), default=5)
                if hasattr(self.robot, "get_movement_history_summary"):
                    summary = self.robot.get_movement_history_summary(limit=limit)
                    return f"Recent arm movement history: {summary}" if summary else "No movement history recorded yet."
                return "Movement history is not supported on this robot."
            elif name in ("drive", "nav_to", "move_robot"):
                dist = _clean_float_arg(args.get("distance_cm", args.get("distance", 0.0)), default=0.0)
                angle = _clean_float_arg(args.get("angle_deg", args.get("angle", 0.0)), default=0.0)
                res = self.robot.drive(dist, angle)
                return res.get("message", f"Drove robot {dist} cm, turned {angle}°")
            elif name in ("trace_circle", "circle_move", "draw_circle"):
                steps = _clean_int_arg(args.get("steps", 10), default=10)
                radius = _clean_float_arg(args.get("radius_cm", args.get("radius", 4.0)), default=4.0)
                res = self.robot.trace_circle(radius_cm=radius, steps=steps)
                return res.get("message", f"Traced circle of radius {radius}cm across {steps} steps.")
            elif name == "emergency_stop":
                self.robot.emergency_stop()
                return "Emergency stop activated. All robot actuators halted."
            elif name == "control_tv_power":
                on_flag = _clean_bool_arg(args.get("on", True))
                if not on_flag:
                    ctx.metadata = {**(ctx.metadata or {}), "post_speech_action": "tv_power_off"}
                    ctx.end_conversation = True
                    return "TV standby scheduled after speech."
                res = self.services.device.control_tv_power(on=True)
                return res.get("message", "TV turned on.")
            elif name == "switch_tv_hdmi_input":
                port = _clean_int_arg(args.get("port"), 2)
                label = _clean_str_arg(args.get("label"), "") or ("Xbox One (HDMI 1)" if port == 1 else ("Jarvis (HDMI 2)" if port == 2 else f"HDMI {port}"))
                res = self.services.device.switch_tv_hdmi_input(port=port, label=label)
                return res.get("message", f"Switched TV to {label}.")
            elif name == "control_tv_volume":
                action = _clean_str_arg(args.get("action"), "up")
                steps = _clean_int_arg(args.get("steps"), 3)
                res = self.services.device.control_tv_volume(action=action, steps=steps)
                return res.get("message", f"Adjusted TV volume {action}.")
            elif name == "set_audio_output":
                from src.audio.tts import set_audio_output
                target = _clean_str_arg(args.get("target"), "tv")
                res = set_audio_output(target)
                return res.get("message", f"Audio output switched to {target}.")
            elif name == "get_current_time":
                from datetime import datetime
                now = datetime.now()
                return f"Current local time: {now.strftime('%H:%M')} ({now.strftime('%A, %B %d, %Y')})."
            elif name == "system_power_action":
                act = _clean_str_arg(args.get("action"), "shutdown_pi").lower()
                if act in ("sleep", "sleep_mode", "standby"):
                    ctx.metadata = {**(ctx.metadata or {}), "post_speech_action": "enter_sleep_mode"}
                    ctx.end_conversation = True
                    return "Sleep mode scheduled after speech: stopping all Host PC and auxiliary Pi services, putting TV into standby, and leaving only wake-word detection active."
                if act in ("wake", "wake_up"):
                    res = self.wake_from_sleep_mode()
                    return res.get("message", "Waking up and spinning up all services.")
                if act not in ("shutdown_pi", "reboot_pi"):
                    act = "shutdown_pi"
                return self._queue_power_confirmation(act, ctx)
            elif name == "get_detected_objects":
                only_new = _clean_bool_arg(args.get("only_new", False))
                scene = self.services.vision.get_scene(force=True)
                if not scene.get("online"):
                    return "The Kinect 3D vision bridge is currently offline."
                objs = scene.get("new_objects", []) if only_new else scene.get("objects", [])
                if not objs:
                    return "No new foreground objects detected in the calibrated room." if only_new else "No objects currently detected in view."
                parts = []
                for o in objs[:10]:
                    d = o.get("distance_cm")
                    ds = f"{d / 100.0:.2f}m" if isinstance(d, (int, float)) else "unknown distance"
                    tag = " [new]" if o.get("is_new") else ""
                    parts.append(f"{o['label']} at {ds} ({o.get('sector', 'center')}){tag}")
                return "Kinect 3D vision detects: " + ", ".join(parts) + "."
            elif name == "analyze_camera_view":
                question = _clean_str_arg(args.get("question"), "Describe what you see.")
                lang_instr = ""
                try:
                    from src.services.language_manager import get_language_manager
                    lang_instr = get_language_manager().get_active_llm_instruction()
                except Exception:
                    pass
                res = self.services.vision.analyze_with_vlm(
                    question=question,
                    cloud_base_url=self.cloud_base_url,
                    cloud_api_key=self.cloud_api_key,
                    cloud_model=self.cloud_model,
                    language_instruction=lang_instr,
                )
                return res.get("description") or res.get("message") or "Unable to inspect the camera feed right now."
            elif name == "tilt_camera":
                deg = args.get("degrees")
                delta = args.get("delta")
                res = self.services.vision.tilt_camera(
                    degrees=_clean_int_arg(deg, 0) if deg is not None else None,
                    delta=_clean_int_arg(delta, 0) if delta is not None else None,
                )
                return res.get("message", "Camera tilt updated.")
            elif name == "calibrate_room":
                res = self.services.vision.calibrate_room()
                return res.get("message", "Room calibration complete.")
            elif name == "reset_room_calibration":
                res = self.services.vision.reset_room_calibration()
                return res.get("message", "Room calibration cleared.")
            elif name == "set_camera_tracking":
                en = _clean_bool_arg(args.get("enabled", True))
                res = self.services.vision.set_tracking(enabled=en)
                return res.get("message", "Camera tracking updated.")
            elif name == "find_person":
                en = _clean_bool_arg(args.get("enable_tracking", False))
                res = self.services.vision.find_person(enable_tracking=en)
                return res.get("message", "Finished scanning for a person.")
            elif name == "read_agent_file":
                from src.services.persona_manager import get_persona_manager
                txt = get_persona_manager().read_file("agent")
                return txt or "AGENT.md is currently empty."
            elif name in ("update_agent_file", "edit_agent_file"):
                from src.services.persona_manager import get_persona_manager
                content = _clean_str_arg(args.get("content", ""), "")
                mode = _clean_str_arg(args.get("mode", "append"), "append")
                section = _clean_str_arg(args.get("section", "Learned Facts & User Preferences"), "Learned Facts & User Preferences")
                res = get_persona_manager().update_file("agent", content=content, mode=mode, section=section)
                return res.get("message", "Updated AGENT.md.")
            elif name == "read_soul_file":
                from src.services.persona_manager import get_persona_manager
                txt = get_persona_manager().read_file("soul")
                return txt or "SOUL.md is currently empty."
            elif name in ("update_soul_file", "edit_soul_file"):
                from src.services.persona_manager import get_persona_manager
                content = _clean_str_arg(args.get("content", ""), "")
                mode = _clean_str_arg(args.get("mode", "append"), "append")
                section = _clean_str_arg(args.get("section", "Evolved Traits & Notes"), "Evolved Traits & Notes")
                res = get_persona_manager().update_file("soul", content=content, mode=mode, section=section)
                return res.get("message", "Updated SOUL.md.")
            elif name in ("read_config_file", "get_tuning_settings"):
                from src.services.tuning_config import get_tuning_config
                sec = _clean_str_arg(args.get("section", "all"), "all")
                return get_tuning_config().read_raw_config(section=sec)
            elif name == "diagnose_system_issues":
                import json
                focus = _clean_str_arg(args.get("focus", "all"), "all")
                auto_rep = _clean_bool_arg(args.get("auto_repair", False))
                rep = self.services.device.diagnose_system_issues(router=self, focus=focus, auto_repair=auto_rep)
                return json.dumps(rep, ensure_ascii=False)
            elif name == "set_language":
                from src.services.language_manager import get_language_manager
                lang = _clean_str_arg(args.get("language", "en"), "en")
                res = get_language_manager().set_active_language(lang, auto_install=True)
                return res.get("message", f"Switched language to {lang}.")
            elif name == "list_languages":
                from src.services.language_manager import get_language_manager
                langs = get_language_manager().list_languages()
                installed = [f"{l['name']} ({l['voice']})" for l in langs if l["installed"]]
                active = next((f"{l['name']} ({l['voice']})" for l in langs if l["active"]), "English")
                avail = [f"{l['name']} ({l['voice']})" for l in langs if not l["installed"]]
                return (
                    f"Active language & TTS model: {active}. Installed: {', '.join(installed) or 'none'}. "
                    f"Available to install: {', '.join(avail)}."
                )
            elif name == "install_language":
                from src.services.language_manager import get_language_manager
                lang = _clean_str_arg(args.get("language", ""), "")
                res = get_language_manager().install_language(lang)
                return res.get("message", f"Installed language pack for {lang}.")
            elif name == "repair_system_service":
                srv = _clean_str_arg(args.get("service", "auto"), "auto")
                vis = getattr(self.services, "vision", None) if self.services else None
                res = self.services.device.repair_system_service(service=srv, vision_service=vis)
                return res.get("message", "Diagnosed and repaired system services.")
            return f"Executed action: {name}"
        except Exception as e:
            return f"Action {name} executed with notice: {e}"

    def run_post_speech_action(self, ctx: Optional[QueryContext], drain_delay_s: float = 0.35) -> Optional[Dict[str, Any]]:
        """
        Executes any deferred hardware power/display command attached to QueryContext.metadata
        AFTER Jarvis finishes speaking its confirmation reply.
        """
        if ctx is None or not isinstance(ctx.metadata, dict):
            return None
        action = ctx.metadata.pop("post_speech_action", None)
        if not action:
            return None
        if drain_delay_s > 0:
            time.sleep(drain_delay_s)
        if not (self.services and getattr(self.services, "device", None)):
            return None
        if action == "shutdown_hdmi":
            return self.services.device.control_hdmi_display(enabled=False)
        if action == "wake_hdmi":
            return self.services.device.control_hdmi_display(enabled=True)
        if action == "tv_power_off":
            return self.services.device.control_tv_power(on=False)
        if action == "shutdown_pi":
            return self.services.device.shutdown_raspberry_pi()
        if action == "reboot_pi":
            return self.services.device.reboot_raspberry_pi()
        if action == "enter_sleep_mode":
            return self.enter_sleep_mode()
        if action == "wake_from_sleep_mode":
            return self.wake_from_sleep_mode()
        return None

    def enter_sleep_mode(self) -> Dict[str, Any]:
        """
        Puts J.A.R.V.I.S. into low-power Sleep Mode:
        - Pauses active media playback
        - Stops all Workstation Host PC services (Ollama, OmniRoute, Relay, Kinect 3D Vision, Webots)
        - Stops Raspberry Pi auxiliary services (`jarvis-kiosk`, `jarvis-spotify`) and puts TV into standby
        - Leaves ONLY wake-word detection running so saying 'Hey Jarvis' spins everything back up.
        """
        self.is_sleeping = True
        self.lan_enabled = False
        self.voice_state = "SLEEPING"
        if self.services and hasattr(self.services, "media"):
            try:
                self.services.media.pause()
            except Exception:
                pass
        if self.services and getattr(self.services, "device", None):
            return self.services.device.enter_sleep_mode()
        return {
            "success": True,
            "sleeping": True,
            "message": "Sleep mode active. Only wake-word detection is running.",
        }

    def wake_from_sleep_mode(self, async_services: bool = True) -> Dict[str, Any]:
        """
        Wakes J.A.R.V.I.S. from Sleep Mode and spins up all Raspberry Pi and Host PC services.
        """
        self.is_sleeping = False
        self.lan_enabled = True
        self._last_wake_timestamp = time.time()
        if self.voice_state == "SLEEPING":
            self.voice_state = "IDLE"
        if self.services and getattr(self.services, "device", None):
            return self.services.device.wake_from_sleep_mode(async_services=async_services)
        return {
            "success": True,
            "sleeping": False,
            "message": "Waking up and spinning up all Raspberry Pi and workstation host services.",
        }

    def set_lan_reasoning(self, enabled: bool, stop_all: bool = False) -> Dict[str, Any]:
        """Enable or disable Tier 2 LAN reasoning and start/stop workstation Ollama/host services."""
        self.lan_enabled = bool(enabled)
        if self.services and getattr(self.services, "device", None):
            return self.services.device.control_host_reasoning(enabled=self.lan_enabled, stop_all=stop_all)
        return {
            "success": True,
            "enabled": self.lan_enabled,
            "stop_all": stop_all,
            "message": "LAN reasoning enabled." if self.lan_enabled else "LAN reasoning disabled."
        }

    def _execute_tier1(self, match: IntentMatch, ctx: QueryContext) -> QueryContext:
        """Execute deterministic command immediately on-device (<1ms budget)."""
        action_name = match.intent
        ctx.selected_tier = "EDGE"
        ctx.routing_reason = "DETERMINISTIC_INTENT"
        ctx.action_dispatched = action_name

        inference_start = time.perf_counter()

        # 1. Native Speaker Controls
        if match.intent == "STOP_SPEECH":
            try:
                stop_speaking()
            except Exception:
                pass
            if self.services and hasattr(self.services, "media"):
                self.services.media.stop()
            if self.robot and hasattr(self.robot, "emergency_stop"):
                self.robot.emergency_stop()
            ctx.response_text = ""
            ctx.execution_success = True

        elif match.intent == "MEDIA_PAUSE":
            if is_speaking():
                try:
                    stop_speaking()
                except Exception:
                    pass
            res = self.services.media.pause(media_hint=match.params.get("media_hint"))
            ctx.response_text = res.get("message", "Paused playback.")
            ctx.execution_success = res.get("success", False)

        elif match.intent == "MEDIA_RESUME":
            res = self.services.media.resume(media_hint=match.params.get("media_hint"))
            ctx.response_text = res.get("message", "Resumed playback.")
            ctx.execution_success = res.get("success", False)

        elif match.intent == "MEDIA_STOP":
            res = self.services.media.stop(media_hint=match.params.get("media_hint"))
            ctx.response_text = res.get("message", "Audio playback stopped.")
            ctx.execution_success = True

        elif match.intent == "MEDIA_NEXT":
            res = self.services.media.next_track()
            ctx.response_text = res.get("message", "Skipped to next track.")
            ctx.execution_success = res.get("success", False)

        elif match.intent == "MEDIA_PREV":
            res = self.services.media.previous_track()
            ctx.response_text = res.get("message", "Returned to previous track.")
            ctx.execution_success = res.get("success", False)

        elif match.intent == "QUERY_CURRENT_TRACK":
            info = self.services.media.get_current_playback_info()
            ctx.response_text = info.get("message", "No music is currently playing.")
            ctx.execution_success = True

        elif match.intent == "MEDIA_PLAY":
            raw_q = match.params.get("query", "")
            res = self.services.media.play(raw_q)
            ctx.response_text = res.get("message", f"Playing {raw_q}.")
            ctx.execution_success = res.get("success", False)

        elif match.intent == "PLAY_PLAYLIST":
            pl_name = match.params.get("name", "")
            res = self.services.media.play_playlist(pl_name)
            ctx.response_text = res.get("message", f"Playing playlist '{pl_name}'.")
            ctx.execution_success = res.get("success", False)

        elif match.intent == "PLAY_USER_FAVORITES":
            mood = match.params.get("mood", "general")
            res = self.services.media.play_user_favorites(mood=mood)
            ctx.response_text = res.get("message", "Playing music from your favorites.")
            ctx.execution_success = res.get("success", False)

        elif match.intent == "GET_TOP_TRACKS":
            limit = match.params.get("limit", 10)
            res = self.services.media.get_top_tracks(limit=limit)
            ctx.response_text = res.get("message", "Could not retrieve top tracks.")
            ctx.execution_success = res.get("success", False)

        elif match.intent == "SET_VOLUME":
            lvl = match.params.get("level", 70)
            speaker_only = bool(match.params.get("speaker_only", False))
            res = self.services.media.set_volume(lvl, speaker_only=speaker_only)
            ctx.response_text = res.get("message", f"Volume set to {lvl}%.")
            ctx.execution_success = res.get("success", False)

        elif match.intent == "VOLUME_UP":
            delta = int(match.params.get("delta", 15))
            speaker_only = bool(match.params.get("speaker_only", False))
            res = self.services.media.adjust_volume(delta, speaker_only=speaker_only)
            ctx.response_text = res.get("message", f"Volume set to {self.services.media.volume}%.")
            ctx.execution_success = res.get("success", False)

        elif match.intent == "VOLUME_DOWN":
            delta = int(match.params.get("delta", 15))
            speaker_only = bool(match.params.get("speaker_only", False))
            res = self.services.media.adjust_volume(-abs(delta), speaker_only=speaker_only)
            ctx.response_text = res.get("message", f"Volume set to {self.services.media.volume}%.")
            ctx.execution_success = res.get("success", False)

        elif match.intent == "GET_TIME":
            ctx.response_text = f"The time is {self.services.timer.get_current_time()}."
            ctx.execution_success = True

        elif match.intent == "GET_DATE":
            ctx.response_text = f"Today is {self.services.timer.get_current_date()}."
            ctx.execution_success = True

        elif match.intent == "CHECK_TIMERS":
            ctx.response_text = self.services.timer.get_summary()
            ctx.execution_success = True

        elif match.intent == "SET_TIMER":
            dur = match.params.get("duration_seconds", 60)
            lbl = match.params.get("label", "timer")
            res = self.services.timer.set_timer(dur, lbl)
            ctx.response_text = res.get("message", f"Set timer for {dur} seconds.")
            ctx.execution_success = True

        elif match.intent == "STOP_TIMER":
            res = self.services.timer.cancel_timer()
            ctx.response_text = res.get("message", "Timer stopped.")
            ctx.execution_success = True

        elif match.intent == "CHECK_CALENDAR":
            target_date = match.params.get("date", "today")
            ctx.response_text = self.services.calendar.get_summary(target_date)
            ctx.execution_success = True

        elif match.intent == "SYSTEM_PING":
            ctx.response_text = "All systems operational. J.A.R.V.I.S. is online and ready."
            ctx.execution_success = True

        elif match.intent == "SYSTEM_GREETING":
            ctx.response_text = "Hello! J.A.R.V.I.S. is online and ready to assist."
            ctx.execution_success = True

        # 1c. KDE Connect & PC Workstation Controls
        elif match.intent == "RING_DEVICE":
            target = match.params.get("target", "phone")
            res = self.services.device.ring_device(target)
            ctx.response_text = res.get("message", f"Ringing {target}.")
            ctx.execution_success = res.get("success", False)

        elif match.intent == "LOCK_PC":
            res = self.services.device.lock_pc()
            ctx.response_text = res.get("message", "Workstation locked.")
            ctx.execution_success = res.get("success", False)

        elif match.intent == "LIST_MEDIA_PLAYERS":
            res = self.services.media.list_available_players()
            ctx.response_text = res.get("message", "No active media players found.")
            ctx.execution_success = True

        elif match.intent == "LIST_DEVICES":
            msg_parts = []
            if self.services and self.services.media and self.services.media.spotify:
                try:
                    s_devs = self.services.media.spotify.get_devices()
                    if s_devs:
                        s_names = [f"{d['name']} ({'active' if d.get('is_active') else d.get('type', 'device')})" for d in s_devs]
                        msg_parts.append(f"Spotify devices: {', '.join(s_names)}")
                except Exception:
                    pass

            if self.services and self.services.device:
                try:
                    kde_devs = self.services.device.list_devices()
                    if kde_devs:
                        k_names = [f"{d['name']} ({'online' if d['reachable'] else 'paired'})" for d in kde_devs]
                        msg_parts.append(f"KDE Connect: {', '.join(k_names)}")
                except Exception:
                    pass

            if msg_parts:
                ctx.response_text = ". ".join(msg_parts) + "."
            else:
                ctx.response_text = "No connected devices found."
            ctx.execution_success = True

        elif match.intent == "TRANSFER_PLAYBACK":
            target_dev = match.params.get("device", "pc")
            res = self.services.media.spotify.transfer_playback(target_dev)
            ctx.response_text = res.get("message", f"Switched playback to {target_dev}.")
            ctx.execution_success = res.get("success", False)

        elif match.intent == "PC_MEDIA":
            act = match.params.get("action", "play-pause")
            res = self.services.device.pc_media_action(act)
            ctx.response_text = res.get("message", f"Command {act} sent to PC.")
            ctx.execution_success = res.get("success", False)

        elif match.intent == "DEVICE_MEDIA":
            act = match.params.get("action", "play")
            target = match.params.get("target", "tablet")
            hint = match.params.get("media_hint") or None
            if target in ("pc", "computer", "workstation", "desktop", "cachyos"):
                res = self.services.device.pc_media_action(act, player="all" if act in ("pause", "stop") else None)
            else:
                res = self.services.device.kdeconnect_media_action(act, target=target, media_hint=hint)
            ctx.response_text = res.get("message", f"Sent {act} to {target}.")
            ctx.execution_success = res.get("success", False)

        elif match.intent == "SET_LAN_REASONING":
            enabled = bool(match.params.get("enabled", False))
            stop_all = bool(match.params.get("stop_all", False))
            res = self.set_lan_reasoning(enabled=enabled, stop_all=stop_all)
            ctx.response_text = res.get("message", "Updated LAN reasoning.")
            ctx.execution_success = res.get("success", True)

        elif match.intent == "SHUTDOWN_HDMI":
            ctx.end_conversation = True
            ctx.metadata = {**(ctx.metadata or {}), "post_speech_action": "shutdown_hdmi"}
            ctx.response_text = "Shutting down the HDMI output now."
            ctx.execution_success = True

        elif match.intent == "WAKE_HDMI":
            res = self.services.device.control_hdmi_display(enabled=True)
            ctx.response_text = res.get("message", "Turning the HDMI output back on.")
            ctx.execution_success = bool(res.get("success", True))

        elif match.intent == "TV_POWER_OFF":
            ctx.end_conversation = True
            ctx.metadata = {**(ctx.metadata or {}), "post_speech_action": "tv_power_off"}
            ctx.response_text = "Turning off the TV now."
            ctx.execution_success = True

        elif match.intent == "TV_POWER_ON":
            res = self.services.device.control_tv_power(on=True)
            ctx.response_text = res.get("message", "Turning on the TV now.")
            ctx.execution_success = bool(res.get("success", True))

        elif match.intent == "TV_SWITCH_JARVIS":
            res = self.services.device.switch_tv_input_to_jarvis()
            ctx.response_text = res.get("message", "Switched the TV input to Jarvis.")
            ctx.execution_success = bool(res.get("success", True))

        elif match.intent == "TV_SWITCH_INPUT":
            port = int(match.params.get("port", 1))
            label = match.params.get("label")
            res = self.services.device.switch_tv_hdmi_input(port, label=label)
            ctx.response_text = res.get("message", f"Switched the TV to {label or f'HDMI {port}'}.")
            ctx.execution_success = bool(res.get("success", True))

        elif match.intent == "TV_CEC_VOLUME":
            act = match.params.get("action", "up")
            steps = int(match.params.get("steps", 3))
            res = self.services.device.control_tv_volume(action=act, steps=steps)
            ctx.response_text = res.get("message", f"Adjusted TV volume ({act}).")
            ctx.execution_success = bool(res.get("success", True))

        elif match.intent == "SHUTDOWN_PI":
            ctx.response_text = self._queue_power_confirmation("shutdown_pi", ctx)
            ctx.execution_success = True

        elif match.intent == "REBOOT_PI":
            ctx.response_text = self._queue_power_confirmation("reboot_pi", ctx)
            ctx.execution_success = True

        elif match.intent == "SLEEP_MODE":
            ctx.end_conversation = True
            ctx.metadata = {**(ctx.metadata or {}), "post_speech_action": "enter_sleep_mode"}
            ctx.response_text = (
                "Entering sleep mode. Stopping all services and putting the TV into standby. "
                "Call my wake word whenever you want me to spin everything back up."
            )
            ctx.execution_success = True

        elif match.intent == "WAKE_UP":
            res = self.wake_from_sleep_mode()
            ctx.response_text = "I'm awake. Spinning up all Raspberry Pi and workstation services now."
            ctx.execution_success = bool(res.get("success", True))

        elif match.intent == "REPAIR_SERVICE":
            srv = match.params.get("service", "auto")
            vis = getattr(self.services, "vision", None) if self.services else None
            res = self.services.device.repair_system_service(service=srv, vision_service=vis)
            ctx.response_text = res.get("message", "Diagnosed and restarted services.")
            ctx.execution_success = bool(res.get("success", True))

        elif match.intent == "SET_AUDIO_OUTPUT":
            from src.audio.tts import set_audio_output
            target = match.params.get("target", "speaker")
            res = set_audio_output(target)
            ctx.response_text = res.get("message", f"Audio output switched to {target}.")
            ctx.execution_success = res.get("success", False)

        elif match.intent == "GET_AUDIO_OUTPUT":
            from src.audio.tts import get_audio_output
            cur = get_audio_output()
            label = "the TV over HDMI" if cur == "tv" else "the built-in speaker"
            ctx.response_text = f"Audio output is currently routed to {label}."
            ctx.execution_success = True

        elif match.intent == "CALIBRATE_AUDIO_DELAY":
            from src.audio.aec import calibrate_audio_delay
            target = match.params.get("target")
            res = calibrate_audio_delay(output_target=target)
            ctx.response_text = res.get("message", "Audio delay calibrated.")
            ctx.execution_success = bool(res.get("success", False))

        elif match.intent == "INSTALL_LANGUAGE":
            from src.services.language_manager import get_language_manager
            lang = match.params.get("language", "")
            res = get_language_manager().install_language(lang)
            ctx.response_text = res.get("message", f"Processed language installation for {lang}.")
            ctx.execution_success = bool(res.get("success", False))

        elif match.intent == "SET_LANGUAGE":
            from src.services.language_manager import get_language_manager
            lang = match.params.get("language", "")
            res = get_language_manager().set_active_language(lang, auto_install=True)
            ctx.response_text = res.get("message", f"Switched language to {lang}.")
            ctx.execution_success = bool(res.get("success", False))

        elif match.intent == "LIST_LANGUAGES":
            from src.services.language_manager import get_language_manager
            langs = get_language_manager().list_languages()
            installed = [l["name"] for l in langs if l["installed"]]
            active = next((l["name"] for l in langs if l["active"]), "English")
            avail = [l["name"] for l in langs if not l["installed"]]
            ctx.response_text = (
                f"Active language is {active}. Installed: {', '.join(installed) or 'none'}. "
                f"Available to install: {', '.join(avail)}."
            )
            ctx.execution_success = True

        elif match.intent == "CALIBRATE_ROOM":
            res = self.services.vision.calibrate_room()
            ctx.response_text = res.get("message", "Room calibration completed.")
            ctx.execution_success = bool(res.get("success", False))

        elif match.intent == "RESET_ROOM_CALIBRATION":
            res = self.services.vision.reset_room_calibration()
            ctx.response_text = res.get("message", "Room calibration cleared.")
            ctx.execution_success = bool(res.get("success", False))

        elif match.intent == "TILT_CAMERA":
            res = self.services.vision.tilt_camera(
                degrees=match.params.get("degrees"),
                delta=match.params.get("delta"),
            )
            ctx.response_text = res.get("message", "Camera tilt adjusted.")
            ctx.execution_success = bool(res.get("success", False))

        elif match.intent == "CAMERA_TRACKING":
            res = self.services.vision.set_tracking(enabled=bool(match.params.get("enabled", True)))
            ctx.response_text = res.get("message", "Camera tracking updated.")
            ctx.execution_success = bool(res.get("success", False))

        elif match.intent == "FIND_PERSON":
            res = self.services.vision.find_person(enable_tracking=False)
            ctx.response_text = res.get("message", "Finished scanning for a person.")
            ctx.execution_success = bool(res.get("success", False))

        # 2. Robot Actuation & Diagnostics
        elif match.intent == "SET_SERVO_ANGLE":
            channel = match.params.get("channel", 0)
            angle = match.params.get("angle", 90.0)
            res = self.robot.set_pwm(channel=channel, value=angle)
            ctx.response_text = res.get("message", f"Moving channel {channel} to {angle}.")
            ctx.execution_success = res.get("success", False)

        elif match.intent == "SET_GRIPPER":
            state = match.params.get("state", True)
            res = self.robot.set_digital_pin(channel=0, state=state)
            ctx.response_text = "Gripper opened." if state else "Gripper secured."
            ctx.execution_success = True

        elif match.intent == "RESET_SIMULATION":
            if hasattr(self.robot, "reset_simulation"):
                res = self.robot.reset_simulation()
                ctx.response_text = res.get("message", "Simulation reset.")
                ctx.execution_success = bool(res.get("success", True))
            else:
                ctx.response_text = "Simulation reset is only available in Webots."
                ctx.execution_success = False

        elif match.intent == "MOVE_RELATIVE":
            dx = float(match.params.get("x", 0.0))
            dy = float(match.params.get("y", 0.0))
            dz = float(match.params.get("z", 0.0))
            linear = bool(match.params.get("linear", False))
            if linear and hasattr(self.robot, "move_linear"):
                res = self.robot.move_linear(dx, dy, dz, relative=True)
            else:
                try:
                    res = self.robot.move_cartesian(dx, dy, dz, relative=True)
                except TypeError:
                    res = self.robot.move_cartesian(dx, dy, dz)
            ctx.response_text = res.get("message", f"Moved arm {match.params.get('direction', '')} {match.params.get('distance_cm', '')} centimeters.")
            ctx.execution_success = True

        elif match.intent == "MOVE_CARTESIAN":
            x = match.params.get("x", 20.0)
            y = match.params.get("y", 15.0)
            z = match.params.get("z", 10.0)
            res = self.robot.move_cartesian(x, y, z)
            ctx.response_text = "Arm repositioned."
            ctx.execution_success = True

        elif match.intent == "EMERGENCY_STOP":
            res = self.robot.emergency_stop()
            ctx.response_text = "Emergency stop activated. All robot actuators halted."
            ctx.execution_success = res.get("success", False)

        elif match.intent == "QUERY_HEALTH":
            summary = self.robot.get_health_summary()
            ctx.response_text = summary
            ctx.execution_success = True

        elif match.intent == "QUERY_LOGS":
            telemetry = self.robot.get_telemetry()
            ctx.response_text = f"Telemetry: Bat={telemetry.get('battery_percent')}% | I={telemetry.get('motor_current_a')}A | Fault={telemetry.get('fault_code')}"
            ctx.execution_success = True

        ctx.actuator_state = self.robot.get_state_summary() if self.robot else "NO_ROBOT"
        ctx.inference_latency_ms = (time.perf_counter() - inference_start) * 1000.0
        return ctx

    def _should_enable_tools(self, prompt: str) -> bool:
        """
        Determine if tool specifications should be provided to the LAN model.
        Tools are enabled by default for an agent, EXCEPT for pure informational/conversational queries
        (knowledge questions, explanations, jokes, random words) to prevent hallucinated tool calls.
        """
        p = prompt.strip().lower()

        # Always enable tools for Kinect 3D vision / camera / room inspection, AGENT.md / SOUL.md, and config / diagnostics
        vision_cues = (
            "what do you see", "what can you see", "do you see", "what am i holding",
            "holding", "in front of you", "in front of the camera", "camera", "kinect",
            "look at", "describe the room", "in the room", "what's new", "what changed",
            "calibrate the room", "co widzisz", "co trzymam", "w pokoju", "kamera",
            "remember that", "remember this", "save that", "note that", "this is you",
            "soul", "agent file", "soul file", "personality", "update your",
            "config", "threshold", "sensitivity", "diagnose", "diagnostic", "diagnostics",
            "issue", "issues", "all systems", "logs", "check log", "woke up", "wake word",
            "why did you", "broken", "not working", "offline", "fix", "repair",
            "language", "język", "angielski", "polski", "english", "polish", "text to speech",
            "speech to text", "tts", "stt", "tekstu speech", "teksty spicz", "voice model",
        )
        if any(vc in p for vc in vision_cues):
            return True

        # Generative text requests (words, jokes, stories, poems) do not need tools
        text_gens = (
            "random words", "random response", "random fact", "random sentence",
            "say something", "talk to me", "write a", "list 10 words", "random thoughts"
        )
        if any(g in p for g in text_gens) or ("words" in p and not any(cue in p for cue in ("move", "arm", "robot", "gripper", "claw"))):
            if not any(cue in p for cue in ("move", "arm", "robot", "gripper", "claw", "servo", "play", "timer")):
                return False

        info_starts = (
            "what is", "what are", "whats", "what's",
            "who is", "who was", "who are",
            "why is", "why are", "why does", "why do",
            "where is", "where are",
            "when was", "when is",
            "how does", "how do", "how is", "how far", "how high", "how low", "how close", "how much", "how many",
            "tell me a joke", "tell me a story", "tell me about",
            "explain ", "describe ", "define "
        )
        if any(p.startswith(start) for start in info_starts):
            # If the informational question explicitly asks for a physical robot/device/speaker query, re-enable
            if not any(cue in p for cue in ("move", "orient", "point", "tilt", "pick", "stack", "open", "close", "play", "set timer", "song", "music", "device", "calendar", "timer", "schedule", "tablet", "video", "phone")):
                return False

        if "give me a long sentence" in p or "give me a sentence" in p:
            return False

        return True

    def _is_tool_call_valid(self, fn_name: str, fn_args: Dict[str, Any], prompt: str) -> bool:
        """
        Validate whether a tool call from the LAN model matches the user's intent
        and is not a hallucinated artifact or schema placeholder.
        """
        p_lower = prompt.lower()

        # 1. If the query was purely conversational, reject all tool calls
        if not self._should_enable_tools(prompt):
            return False

        # 2. Media tools: guard against hallucinated play_music calls
        if fn_name in ("play_playlist", "start_playlist"):
            return any(cue in p_lower for cue in ("play", "playlist", "listen", "stream", "music", "spotify", "it", "yes", "sure", "along", "long", "song", "track"))

        if fn_name in ("play_music", "play_audio", "play_track"):
            media_cues = ("play", "music", "song", "track", "audio", "radio", "spotify", "listen", "playlist", "station", "stream", "tune", "tunes")
            if not any(cue in p_lower for cue in media_cues):
                return False
            query_val = _clean_str_arg(fn_args.get("query"), "")
            if query_val.lower() in ("test song", "sample song", "daily ambient radio", "song name") and query_val.lower() not in p_lower:
                return False
            return True

        if fn_name in ("pause_music", "pause_audio", "resume_music", "resume_audio", "stop_music", "stop_audio", "next_track", "previous_track", "skip_track"):
            return any(cue in p_lower for cue in ("pause", "resume", "stop", "unpause", "mute", "music", "playback", "audio", "next", "skip", "prev", "previous", "track", "song"))

        if fn_name in ("get_current_song", "get_current_track", "get_playback_status"):
            return any(cue in p_lower for cue in ("song", "track", "music", "artist", "playing", "current", "was", "what"))

        if fn_name in ("play_user_favorites", "play_favorites", "play_taste_music", "get_listening_history", "get_user_taste", "get_top_tracks", "get_top_songs"):
            return any(cue in p_lower for cue in ("play", "music", "song", "track", "favorite", "favorites", "taste", "history", "like", "listen", "energetic", "chill", "before", "top", "songs", "tracks"))

        if fn_name in ("transfer_playback", "switch_device"):
            return any(cue in p_lower for cue in ("transfer", "switch", "move", "play on", "cast", "device", "pc", "cachyos", "tablet", "phone"))

        if fn_name in ("control_device_media", "device_media", "list_media_players", "get_media_players"):
            return any(cue in p_lower for cue in ("video", "youtube", "tablet", "tab", "phone", "pc", "continue", "resume", "pause", "stop", "skip", "play", "unpause", "watch", "player", "players", "media", "access", "list"))

        if fn_name in ("set_lan_reasoning", "toggle_lan_reasoning", "stop_lan_reasoning"):
            return any(cue in p_lower for cue in ("lan", "ollama", "host", "server", "reasoning", "gpu", "vram", "local", "offline"))

        if fn_name in ("control_tv_cec", "tv_power", "switch_tv_input"):
            return any(cue in p_lower for cue in ("tv", "television", "hdmi", "screen", "display", "sleep", "standby"))

        if fn_name in ("control_hdmi_display", "shutdown_hdmi", "wake_hdmi"):
            return any(cue in p_lower for cue in ("hdmi", "display", "screen", "hud", "kiosk", "tv"))

        if fn_name in ("shutdown_raspberry_pi", "shutdown_pi", "poweroff_pi"):
            return any(cue in p_lower for cue in ("shut down", "shutdown", "power off", "power down", "turn off", "halt")) and any(
                cue in p_lower for cue in ("pi", "rpi", "raspi", "raspberry", "yourself", "jarvis", "system", "device")
            )

        if fn_name in ("reboot_raspberry_pi", "reboot_pi", "restart_pi"):
            return any(cue in p_lower for cue in ("reboot", "restart"))

        if fn_name in ("set_audio_output", "switch_audio_output", "audio_output"):
            return any(cue in p_lower for cue in ("tv", "television", "hdmi", "speaker", "audio", "sound", "output", "voice", "switch", "route"))

        if fn_name in ("calibrate_audio_delay", "calibrate_echo", "measure_audio_delay"):
            return any(cue in p_lower for cue in ("calibrat", "colorbrat", "delay", "latency", "echo", "aec", "sync", "measure", "offset", "audio"))

        if fn_name in ("set_volume", "volume"):
            return any(cue in p_lower for cue in ("volume", "loud", "quiet", "sound", "level", "percent", "%"))

        # 3. Calendar & Timer tools
        if fn_name in ("add_calendar_event", "add_event", "create_event", "list_calendar_events", "get_calendar", "check_calendar"):
            return any(cue in p_lower for cue in ("calendar", "schedule", "event", "meeting", "appointment", "agenda", "remind"))

        if fn_name in ("set_timer", "create_timer", "cancel_timer", "stop_timer"):
            return any(cue in p_lower for cue in ("timer", "alarm", "countdown", "minute", "second", "hour"))

        # 4. Robotic tools (move_cartesian, set_gripper, step_servo, set_pwm, drive, trace_circle, emergency_stop)
        # Any operational query reaching the LLM that results in a robotic actuation is permitted.
        return True

    def _get_system_prompt(self) -> str:
        """Dynamic system prompt providing J.A.R.V.I.S. persona, tabletop context, and trajectory synthesis rules."""
        telemetry = self.robot.get_telemetry()
        current_act_state = self.robot.get_state_summary()
        move_hist_str = self.robot.get_movement_history_summary(limit=5) if hasattr(self.robot, "get_movement_history_summary") else ""
        move_hist_msg = f"- Recent Arm Movement History (oldest -> newest): {move_hist_str}\n" if move_hist_str else ""
        robot_type = getattr(self.robot, "robot_type", "generic").upper()

        media_msg = ""
        taste_msg = ""
        playlists_msg = ""
        vision_msg = ""
        if hasattr(self, "services") and hasattr(self.services, "vision"):
            try:
                vision_msg = self.services.vision.get_scene_prompt_context()
            except Exception:
                vision_msg = ""
        if hasattr(self, "services") and hasattr(self.services, "media"):
            try:
                media_info = self.services.media.get_current_playback_info()
                media_msg = f"- Active Spotify Media: {media_info.get('message', 'No music playing.')}\n"
            except Exception:
                media_msg = ""
            try:
                taste_summary = self.services.media.get_taste_summary()
                if taste_summary:
                    taste_msg = f"- User Spotify Taste Profile: {taste_summary}\n"
            except Exception:
                taste_msg = ""
            try:
                user_pls = self.services.media.spotify.get_user_playlists(limit=10)
                pl_titles = [f"'{p.get('name')}'" for p in user_pls if p and p.get("name")]
                if pl_titles:
                    playlists_msg = f"- User Saved Spotify Playlists: {', '.join(pl_titles)}\n"
            except Exception:
                playlists_msg = ""

        lang_instr = ""
        try:
            from src.services.language_manager import get_language_manager
            instr = get_language_manager().get_active_llm_instruction()
            if instr:
                lang_instr = f"- {instr}\n"
        except Exception:
            lang_instr = ""

        persona_block = ""
        try:
            from src.services.persona_manager import get_persona_manager
            persona_block = get_persona_manager().get_prompt_context()
        except Exception:
            persona_block = ""

        tuning_block = ""
        try:
            from src.services.tuning_config import get_tuning_config
            tuning_block = get_tuning_config().get_prompt_summary(self)
        except Exception:
            tuning_block = ""

        return (
            "You are J.A.R.V.I.S., an exceptionally witty, articulate, and scientifically brilliant AI voice companion "
            "running on a Raspberry Pi 5 smart speaker with a live 3D holographic WebGL orb HUD displayed on the user's TV over HDMI "
            "and controlling a Franka Emika Panda robotic arm and home media ecosystem.\n\n"
            f"{persona_block}"
            f"{tuning_block}"
            "## Self-Editable Memory & Soul Rules:\n"
            "- You own two persistent markdown files that define who you are: `config/AGENT.md` (operational directives, hardware facts, and learned user memories) and `config/SOUL.md` (your personality matrix, tone, wit, and evolving traits).\n"
            "- Whenever the user teaches you a new fact about their setup, room, objects, or preferences (or corrects you, e.g. 'this white box is you', 'this phone is wired to my PC mic', 'remember that...'), proactively call `update_agent_file(content=..., mode='append')` so you remember it permanently!\n"
            "- Whenever the user asks you to adjust, evolve, or rewrite your personality, humor, attitude, or soul (e.g. 'update your soul', 'be more sarcastic', 'change your personality'), call `update_soul_file(content=..., mode='append'|'replace')`!\n"
            "- Whenever the user asks if you are having any issues, asks to run diagnostics on all systems, asks why something happened in the logs, or asks about your configuration, ALWAYS call `diagnose_system_issues` (and `read_config_file` when inspecting `config/config.yaml`) and report the actual service health, mic/AEC telemetry, and recent journal events.\n\n"
            "## Persona & Conversational Style:\n"
            f"{lang_instr}"
            "- Speak with genuine intelligence, warmth, humor, and dry British wit (like Tony Stark's J.A.R.V.I.S. in a live voice chat).\n"
            "- Keep spoken replies crisp, natural, and conversational (1 to 3 short sentences) so live voice back-and-forth feels fluid. When explicitly asked to list items (e.g. top tracks, devices, calendar), provide the requested list clearly.\n"
            "- STRICTLY FORBIDDEN phrases: NEVER say 'How can I assist you today?', 'How can I help you further?', 'What's on your mind?', 'I'm just a voice AI', 'Online and ready, sir', 'Systems nominal', or 'Standing by'.\n"
            "- NEVER say your literal wake phrase 'Hey Jarvis' out loud in spoken replies (say 'call my wake word' or 'call my name' instead).\n"
            "- React directly to what the user actually said — if they mention seeing your 3D orb on the TV, testing features, or just wanting to chat, riff on it naturally and keep the conversation interesting instead of deflecting with generic help prompts.\n"
            "- CONVERSATION CONCLUSION: If the user signals they are done talking, asks you to just chill/idle/stand down, gives a terse closing acknowledgment/dismissal ('sure', 'okay', 'alright', 'cool', 'fair enough', 'whatever', 'thanks', 'bye') when you didn't ask a yes/no question, or the chat has naturally concluded, do NOT ask a follow-up question — give a brief natural sign-off and append the silent token [END_CHAT] at the very end (it will be stripped before speaking and returns you to wake-word standby).\n\n"
            f"## Robot Platform Context:\n"
            f"- Platform: {robot_type}\n"
            f"- Telemetry: Battery={telemetry.get('battery_percent', 99)}%, Actuators={current_act_state}\n"
            f"{move_hist_msg}"
            f"{vision_msg}"
            f"{media_msg}"
            f"{taste_msg}"
            f"{playlists_msg}"
            "- Physical Workspace & Coordinate Frame (Panda base frame): +X is forward (15 to 55 cm), +Y is left / -Y is right (-35 to +35 cm), +Z is up / -Z is down (tabletop surface at Z = 0 to 5 cm; home pose is around X=31, Y=0, Z=49 cm).\n"
            "- Known Objects on the Table:\n"
            "  * Block 1 (dark grey block): X = 35.0, Y = 0.0, Z = 2.0 cm\n"
            "  * Block 2 (brown wood block): X = 46.0, Y = 0.0, Z = 2.0 cm\n"
            "  * Block 3 (target slot): X = 56.0, Y = 0.0, Z = 2.0 cm\n\n"
            "## Spatial & Trajectory Planning Rules:\n"
            "1. ONLY perform robotic movements when the user explicitly commands motion, positioning, pointing, picking, or physical action.\n"
            "1b. Gripper Orientation & Relative Moves: Read the live `Actuators` line above to know the arm's ACTUAL current (X, Y, Z) position and gripper pointing direction!\n"
            "    - When asked to point, aim, or tilt the gripper/arm ('point downwards', 'point the gripper down', 'point up', 'aim forward', 'tilt 45 degrees down'), ALWAYS call `orient_gripper(direction='down'|'forward'|'up'|'left'|'right', pitch_deg=...)` — NEVER call `set_gripper` (which only opens/closes the fingers) or `set_servo_angle` for pointing!\n"
            "    - When asked for relative motion ('move 10 cm up', 'lower the arm', 'move slightly left', 'reach further forward'), call `move_cartesian(x=dx, y=dy, z=dz, relative=True)` using +X forward, +Y left, -Y right, +Z up, -Z down.\n"
            "    - Straight-Line Motion: Use fast `move_cartesian` (PTP) by default. When the user specifically asks to move **in a straight line**, keep height flat/level, or carry an object horizontally over blocks, call `move_linear(x=..., y=..., z=..., relative=...)` instead!\n"
            "2. Geometric Motions (Circles, Squares, Waves): Do NOT look for a macro tool. YOU must mathematically calculate the sequence of Cartesian points and emit all individual `move_cartesian(x, y, z)` tool calls in order! For example, for a circle of radius R around center (Xc, Yc), compute sequential waypoints (Xc + R*cos(θ), Yc + R*sin(θ), Z) and emit each `move_cartesian` call in succession.\n"
            "3. Stacking & Pick-and-Place: When asked to stack blocks or put one on top of the other (e.g. 'put the blocks one on top of the other', 'stack block 1 on block 2'):\n"
            "   You must synthesize the full multi-step manipulation trajectory:\n"
            "   a) `set_gripper(state=True)` [open claw]\n"
            "   b) `move_cartesian(x=20.0, y=10.0, z=15.0)` [approach hover above source block]\n"
            "   c) `move_cartesian(x=20.0, y=10.0, z=5.5)` [descend to grasp block]\n"
            "   d) `set_gripper(state=False)` [close claw on block]\n"
            "   e) `move_cartesian(x=20.0, y=10.0, z=16.0)` [lift block off table]\n"
            "   f) `move_cartesian(x=20.0, y=-8.0, z=16.0)` [transit over target block]\n"
            "   g) `move_cartesian(x=20.0, y=-8.0, z=8.5)` [lower block directly onto target block]\n"
            "   h) `set_gripper(state=True)` [release claw to stack]\n"
            "   i) `move_cartesian(x=20.0, y=-8.0, z=20.0)` [retract arm safely]\n"
            "4. For conversational questions, humor, or explanations, reply directly with spoken text without calling tools.\n"
            "5. Media Controls & Smart Speaker Tools: When the user commands playing, pausing, resuming, or stopping music, skipping tracks, querying the current song, transferring playback, or setting timers/calendar, call the appropriate tool immediately (`play_music`, `pause_music`, `resume_music`, `stop_music`, `next_track`, `previous_track`, `get_current_song`, `transfer_playback`, `set_volume`, `set_timer`, etc.). Never claim you cannot check playback when `get_current_song` is available.\n"
            "6. Direct Action & Listening History Policy: When the user asks for their top songs, top artists, or listening history (e.g. 'tell me my top 10 songs I listen to this month', 'what are my top tracks'), ALWAYS call `get_top_tracks` or `get_listening_history` immediately. NEVER ask for permission, confirmation, or clarification (e.g. NEVER say 'Please confirm if you are ready to proceed' or 'What genre do you like?'). Execute the tool and output the list directly.\n"
            "7. ZERO HALLUCINATED ACTIONS: NEVER output conversational text claiming you have started playing music, changed playback, moved an actuator, or performed an action (e.g. 'Playing X on Spotify', 'Resumed playback', 'Moving arm') unless you actually invoke the corresponding tool (`play_music`, `play_playlist`, `move_cartesian`, etc.)! If you intend to play a playlist or song, YOU MUST EMIT THE TOOL CALL."
        )

    def _execute_tier2_lan(self, prompt: str, ctx: QueryContext) -> bool:
        """Attempt to offload reasoning query to local LAN Ollama instance with tool execution."""
        if not HAS_OLLAMA:
            return False

        inference_start = time.perf_counter()
        import json
        import re

        system_msg = self._get_system_prompt()

        enable_tools = self._should_enable_tools(prompt)
        messages = [{"role": "system", "content": system_msg}]
        messages.extend(self.get_recent_history())
        messages.append({"role": "user", "content": prompt})

        chat_kwargs = {
            "model": self.lan_model,
            "messages": messages,
            "options": {"temperature": 0.6},
            "keep_alive": self.lan_keep_alive
        }
        if enable_tools:
            chat_kwargs["tools"] = self._get_tools_spec()

        # Stage 1: Network call to Ollama.
        # Only true network or Ollama daemon timeouts result in Tier 3 fallback.
        # If waking from sleep mode within the last 20s, retry briefly while start-jarvis spins up Ollama.
        resp = None
        waking_window = (time.time() - getattr(self, "_last_wake_timestamp", 0.0)) < 20.0
        retry_deadline = time.time() + (10.0 if waking_window else 0.0)
        while True:
            try:
                client = ollama.Client(host=self.lan_ollama_host, timeout=self.lan_timeout_s)
                resp = client.chat(**chat_kwargs)
                break
            except Exception:
                if time.time() < retry_deadline:
                    time.sleep(0.6)
                    continue
                ctx.inference_latency_ms = (time.perf_counter() - inference_start) * 1000.0
                return False

        # Stage 2: LAN reasoning server was reachable and responded.
        ctx.selected_tier = "LAN"
        ctx.routing_reason = "REASONING_REQUIRED"
        ctx.execution_success = True

        try:
            msg = resp.get("message", {})
            tool_calls = msg.get("tool_calls")
            content = msg.get("content", "").strip()

            parsed_actions = []

            # 1. Standard Ollama tool_calls
            if tool_calls:
                for tc in tool_calls:
                    fn = tc.get("function", {})
                    fn_name = fn.get("name")
                    fn_args = fn.get("arguments", {})
                    if fn_name:
                        parsed_actions.append((fn_name, fn_args))

            # 2. Extract JSON tool calls from content if model outputted raw JSON
            known_tools = (
                "step_servo", "set_servo_angle", "set_pwm", "step_pwm", "move_cartesian", "move_linear", "linear_move", "orient_gripper", "point_gripper", "tilt_gripper", "reset_simulation", "undo_robot_move", "get_movement_history", "drive", "trace_circle", "emergency_stop",
                "set_gripper", "gripper",
                "play_playlist", "start_playlist",
                "play_music", "pause_music", "resume_music", "stop_music", "next_track", "previous_track", "set_volume", "get_current_song", "get_playback_status", "play_user_favorites", "get_listening_history", "get_top_tracks", "transfer_playback", "control_device_media", "list_media_players", "set_lan_reasoning", "set_audio_output", "calibrate_audio_delay", "control_tv_cec", "control_hdmi_display", "shutdown_raspberry_pi", "reboot_raspberry_pi", "add_calendar_event", "list_calendar_events", "set_timer", "cancel_timer"
            )
            if not parsed_actions and any(t in content for t in known_tools):
                cleaned = re.sub(r"```json\s*", "", content)
                cleaned = re.sub(r"```\s*", "", cleaned).strip()

                # 2a. Try parsing the whole cleaned block as JSON object or array
                try:
                    whole_obj = json.loads(cleaned)
                    if isinstance(whole_obj, dict) and "name" in whole_obj:
                        parsed_actions.append((whole_obj["name"], whole_obj.get("arguments", {})))
                    elif isinstance(whole_obj, list):
                        for item in whole_obj:
                            if isinstance(item, dict) and "name" in item:
                                parsed_actions.append((item["name"], item.get("arguments", {})))
                except Exception:
                    pass

                # 2b. Line-by-line JSON
                if not parsed_actions:
                    for line in cleaned.split("\n"):
                        line = line.strip()
                        if line.startswith("{") and line.endswith("}"):
                            try:
                                obj = json.loads(line)
                                if "name" in obj:
                                    parsed_actions.append((obj["name"], obj.get("arguments", {})))
                            except Exception:
                                pass

                # 2c. If still empty, check JSON array
                if not parsed_actions:
                    arr_match = re.search(r"\[\s*\{.*\}\s*\]", cleaned, re.DOTALL)
                    if arr_match:
                        try:
                            arr = json.loads(arr_match.group(0))
                            if isinstance(arr, list):
                                for item in arr:
                                    if isinstance(item, dict) and "name" in item:
                                        parsed_actions.append((item["name"], item.get("arguments", {})))
                        except Exception:
                            pass

                # 2d. If still empty, regex match single objects
                if not parsed_actions:
                    for m in re.finditer(r"\{[^{}]*\}", cleaned):
                        try:
                            obj = json.loads(m.group(0))
                            if "name" in obj:
                                parsed_actions.append((obj["name"], obj.get("arguments", {})))
                        except Exception:
                            pass

            # 2e. If still empty, parse function call syntax from content (e.g. move_cartesian(x=20, y=-10, z=15))
            if not parsed_actions and enable_tools and any(t in content for t in known_tools):
                import ast
                fn_regex = re.compile(
                    r"\b(play_playlist|play_music|move_cartesian|move_linear|orient_gripper|set_gripper|step_servo|set_servo_angle|drive|trace_circle|emergency_stop)\s*\(([^)]*)\)",
                    re.IGNORECASE
                )
                for m in fn_regex.finditer(content):
                    fn_name = m.group(1).lower()
                    raw_args = m.group(2).strip()
                    args = {}
                    if raw_args:
                        parts = [p.strip() for p in raw_args.split(",")]
                        for p in parts:
                            if "=" in p:
                                k, v = p.split("=", 1)
                                k = k.strip()
                                v = v.strip()
                                try:
                                    args[k] = ast.literal_eval(v)
                                except Exception:
                                    args[k] = v
                            else:
                                try:
                                    val = ast.literal_eval(p)
                                except Exception:
                                    val = p
                                args[f"arg_{len(args)}"] = val

                    # Map positional arguments to standard parameter keys
                    if fn_name in ("move_cartesian", "move_linear", "linear_move", "arm_move"):
                        for idx, k in enumerate(["x", "y", "z"]):
                            if f"arg_{idx}" in args and k not in args:
                                args[k] = args.pop(f"arg_{idx}")
                    elif fn_name in ("set_gripper", "gripper"):
                        if "arg_0" in args and "state" not in args:
                            args["state"] = args.pop("arg_0")

                    parsed_actions.append((fn_name, args))

            # 3. Filter actions through the Hallucination Validator
            valid_actions = [
                (fn_name, fn_args) for fn_name, fn_args in parsed_actions
                if self._is_tool_call_valid(fn_name, fn_args, prompt)
            ]

            if valid_actions:
                tool_results = []
                for i, (fn_name, fn_args) in enumerate(valid_actions):
                    action_msg = self._execute_tool(fn_name, fn_args, ctx)
                    tool_results.append((fn_name, action_msg))
                    if i < len(valid_actions) - 1:
                        # Allow physical robot actuators time to execute the trajectory step before sending next setpoint
                        if fn_name in ("set_gripper", "gripper", "control_gripper"):
                            time.sleep(0.9)
                        elif fn_name in ("move_cartesian", "move_linear", "linear_move", "arm_move", "step_servo", "drive", "trace_circle"):
                            time.sleep(1.2)

                # Second-turn synthesis: feed real tool results back to the LLM for an accurate spoken reply
                raw_result_fallback = " ".join(res for _, res in tool_results if res).strip()
                tool_summary = "\n".join(f"- {fn}: {res}" for fn, res in tool_results)
                followup_messages = list(messages)
                followup_messages.append({
                    "role": "assistant",
                    "content": f"Executed tool(s) with the following actual results:\n{tool_summary}"
                })
                followup_messages.append({
                    "role": "user",
                    "content": (
                        "Using ONLY the exact tool result(s) above, give a brief, natural spoken reply to my request "
                        "(1-2 short sentences, no JSON, no markdown, no made-up details)."
                    )
                })
                synthesized = ""
                try:
                    followup_resp = client.chat(
                        model=self.lan_model,
                        messages=followup_messages,
                        options={"temperature": 0.3, "num_predict": 90},
                        keep_alive=self.lan_keep_alive
                    )
                    cand = followup_resp.get("message", {}).get("content", "").strip()
                    if cand and not (cand.startswith("{") or cand.startswith("[") or "```" in cand):
                        synthesized = cand
                except Exception as synth_err:
                    logger.debug(f"LAN tool-result synthesis failed, using direct tool output: {synth_err}")

                ctx.response_text = synthesized or raw_result_fallback or _format_jarvis_action_speech(prompt, valid_actions, content)
            else:
                # Intercept hallucinated playback confirmations without tool invocation
                play_hallucination = re.search(
                    r'\b(?:playing|started playback of|streaming)\s+(?:the\s+playlist\s+|playlist\s+)?["\']?([^"\'.\n]+)["\']?',
                    content,
                    re.IGNORECASE
                )
                if play_hallucination and not any(w in play_hallucination.group(1).lower() for w in ("role", "game", "part", "with")):
                    inferred_target = play_hallucination.group(1).strip()
                    inferred_target = re.sub(r"\s+(?:by|on\s+spotify)\b.*$", "", inferred_target, flags=re.IGNORECASE).strip()
                    inferred_target = re.sub(r"^['\"]+|['\"]+$", "", inferred_target).strip()
                    if inferred_target:
                        logger.info(f"Intercepted LLM text hallucination without tool call! Executing playback for '{inferred_target}'")
                        if "playlist" in prompt.lower() or "playlist" in content.lower():
                            action_msg = self.services.media.play_playlist(inferred_target)
                            ctx.action_dispatched = "play_playlist"
                        else:
                            action_msg = self.services.media.play(inferred_target)
                            ctx.action_dispatched = "play_music"
                        ctx.response_text = action_msg.get("message", f"Playing '{inferred_target}'.")
                        valid_actions.append((ctx.action_dispatched, {"query": inferred_target}))

                # Follow-up turn where user confirmed playback (e.g. "Yes, play it", "Play it", "I wanted you to play it")
                if not valid_actions and any(cue in prompt.lower() for cue in ("play it", "play that", "wanted you to play it", "yes, play", "yes play")):
                    history = self.get_recent_history()
                    for past_msg in reversed(history):
                        past_text = past_msg.get("content", "")
                        m = re.search(r'(?:playlist\s+(?:called\s+)?|play\s+(?:my\s+)?)["\']?([^"\'.\n,]+?)["\']?(?:\s+(?:and|that|which|but|needed|on|to)\b|[.!?,\n]|$)', past_text, re.IGNORECASE)
                        if m:
                            inferred_target = m.group(1).strip()
                            inferred_target = re.sub(r"\b(?:playlist|on\s+spotify)\b", "", inferred_target, flags=re.IGNORECASE).strip()
                            inferred_target = re.sub(r"^['\"]+|['\"]+$", "", inferred_target).strip()
                            if inferred_target and inferred_target.lower() not in ("it", "music", "song", "track"):
                                logger.info(f"Resolved follow-up play target from conversation history: '{inferred_target}'")
                                action_msg = self.services.media.play_playlist(inferred_target)
                                ctx.action_dispatched = "play_playlist"
                                ctx.response_text = action_msg.get("message", f"Playing playlist '{inferred_target}'.")
                                valid_actions.append(("play_playlist", {"playlist_name": inferred_target}))
                                break

                if not valid_actions:
                    # No valid actions. If content is empty (because the model emitted an invalid tool call)
                    # or content was solely raw JSON/tool syntax, query the LLM for a natural conversational reply
                    clean_content = content.strip()
                    is_raw_json_blob = (
                        clean_content.startswith("{")
                        or clean_content.startswith("[")
                        or ("\"name\"" in clean_content and "\"arguments\"" in clean_content)
                        or "```json" in clean_content.lower()
                    )
                    is_raw_tool = is_raw_json_blob or (
                        any(t in clean_content for t in known_tools) and "(" in clean_content
                    )
                    if not clean_content or is_raw_tool:
                        try:
                            followup = client.chat(
                                model=self.lan_model,
                                messages=[
                                    {"role": "system", "content": system_msg + "\nReply in plain spoken English ONLY (never output JSON or tool syntax)."},
                                    {"role": "user", "content": prompt}
                                ],
                                options={"temperature": 0.5},
                                keep_alive=self.lan_keep_alive
                            )
                            clean_content = followup.get("message", {}).get("content", "").strip()
                        except Exception:
                            clean_content = "I couldn't formulate a spoken reply for that."
                    # If tiny LAN coder model triggers a spurious refusal and Cloud is available, escalate to Cloud
                    lower_clean = (clean_content or "").lower()
                    if (
                        self.cloud_enabled
                        and self.cloud_api_key
                        and any(ref in lower_clean for ref in ("can't help with that", "cannot help with that", "cannot assist with that", "can't assist with that"))
                    ):
                        return False
                    ctx.response_text = clean_content if (clean_content and not clean_content.startswith("{")) else "I couldn't formulate a spoken reply for that."

        except Exception:
            ctx.response_text = "Processed request successfully."

        ctx.actuator_state = self.robot.get_state_summary()
        ctx.inference_latency_ms = (time.perf_counter() - inference_start) * 1000.0
        return True

    def _execute_tier3_cloud_fallback(self, prompt: str, ctx: QueryContext):
        """Fallback when LAN and Cloud are unreachable."""
        inference_start = time.perf_counter()
        time.sleep(0.05)
        ctx.selected_tier = "CLOUD"
        ctx.routing_reason = "FALLBACK"
        ctx.response_text = (
            "I heard your request, but my reasoning engine is currently offline. "
            "I can still handle direct robot commands, timers, and audio playback."
        )
        ctx.actuator_state = self.robot.get_state_summary()
        ctx.execution_success = True
        ctx.inference_latency_ms = (time.perf_counter() - inference_start) * 1000.0

    def _execute_tier3_cloud(self, prompt: str, ctx: QueryContext) -> bool:
        """Execute frontier reasoning via OmniRoute / Cloud API when LAN is unavailable or Tier 3 is chosen."""
        inference_start = time.perf_counter()

        if not self.cloud_enabled or not self.cloud_api_key:
            self._execute_tier3_cloud_fallback(prompt, ctx)
            return True

        import json
        import urllib.request
        import urllib.error

        system_msg = self._get_system_prompt()

        enable_tools = self._should_enable_tools(prompt)
        messages = [{"role": "system", "content": system_msg}]
        messages.extend(self.get_recent_history())
        messages.append({"role": "user", "content": prompt})

        payload = {
            "model": self.cloud_model,
            "messages": messages,
            "temperature": 0.5,
        }
        if enable_tools:
            payload["tools"] = self._get_tools_spec()

        url = f"{self.cloud_base_url.rstrip('/')}/chat/completions"
        req_data = json.dumps(payload).encode("utf-8")
        data = None
        waking_window = (time.time() - getattr(self, "_last_wake_timestamp", 0.0)) < 20.0
        retry_deadline = time.time() + (12.0 if waking_window else 0.0)
        while True:
            try:
                req = urllib.request.Request(
                    url,
                    data=req_data,
                    headers={
                        "Content-Type": "application/json",
                        "Authorization": f"Bearer {self.cloud_api_key}",
                        "User-Agent": "JARVIS-HRI-Edge/1.0"
                    }
                )
                with urllib.request.urlopen(req, timeout=self.cloud_timeout_s) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                break
            except Exception as e:
                if time.time() < retry_deadline:
                    time.sleep(0.6)
                    continue
                # Print diagnostic info to help debug connectivity or auth errors
                print(f"\n⚠️ Cloud Tier Request to {url} failed: {e}")
                if hasattr(e, "read"):
                    try:
                        print(f"Server response: {e.read().decode('utf-8')}\n")
                    except Exception:
                        pass
                return False

        ctx.selected_tier = "CLOUD"
        ctx.routing_reason = "CLOUD_REASONING"
        ctx.execution_success = True

        try:
            choice = data.get("choices", [{}])[0]
            msg = choice.get("message", {})
            tool_calls = msg.get("tool_calls")
            content = msg.get("content", "") or ""
            content = content.strip()

            parsed_actions = []

            # 1. Standard OpenAI tool_calls
            if tool_calls:
                for tc in tool_calls:
                    fn = tc.get("function", {})
                    fn_name = fn.get("name")
                    raw_args = fn.get("arguments", {})
                    if isinstance(raw_args, str):
                        try:
                            fn_args = json.loads(raw_args)
                        except Exception:
                            fn_args = {}
                    else:
                        fn_args = raw_args
                    if fn_name:
                        parsed_actions.append((fn_name, fn_args))

            # 2. Markdown text syntax fallback (# 2e)
            if not parsed_actions and content:
                import ast
                fn_matches = re.findall(r"(move_cartesian|move_linear|orient_gripper|set_gripper|step_servo|drive|trace_circle|play_music|set_volume)\s*\((.*?)\)", content)
                for fn_name, args_str in fn_matches:
                    args = {}
                    if args_str.strip():
                        parts = [p.strip() for p in args_str.split(",")]
                        for p in parts:
                            if "=" in p:
                                k, v = p.split("=", 1)
                                k = k.strip()
                                try:
                                    args[k] = ast.literal_eval(v.strip())
                                except Exception:
                                    args[k] = v.strip()
                            else:
                                try:
                                    val = ast.literal_eval(p)
                                except Exception:
                                    val = p
                                args[f"arg_{len(args)}"] = val

                    if fn_name in ("move_cartesian", "move_linear", "linear_move", "arm_move"):
                        for idx, k in enumerate(["x", "y", "z"]):
                            if f"arg_{idx}" in args and k not in args:
                                args[k] = args.pop(f"arg_{idx}")
                    elif fn_name in ("set_gripper", "gripper"):
                        if "arg_0" in args and "state" not in args:
                            args["state"] = args.pop("arg_0")

                    parsed_actions.append((fn_name, args))

            # 3. Filter actions through the Hallucination Validator
            valid_actions = [
                (fn_name, fn_args) for fn_name, fn_args in parsed_actions
                if self._is_tool_call_valid(fn_name, fn_args, prompt)
            ]

            if valid_actions:
                tool_results = []
                for i, (fn_name, fn_args) in enumerate(valid_actions):
                    action_msg = self._execute_tool(fn_name, fn_args, ctx)
                    tool_results.append((fn_name, action_msg))
                    if i < len(valid_actions) - 1:
                        if fn_name in ("set_gripper", "gripper", "control_gripper"):
                            time.sleep(0.9)
                        elif fn_name in ("move_cartesian", "move_linear", "linear_move", "arm_move", "step_servo", "drive", "trace_circle"):
                            time.sleep(1.2)

                # Second-turn synthesis: feed real tool results back to the Cloud LLM for an accurate spoken reply
                raw_result_fallback = " ".join(res for _, res in tool_results if res).strip()
                tool_summary = "\n".join(f"- {fn}: {res}" for fn, res in tool_results)
                followup_messages = list(messages)
                followup_messages.append({
                    "role": "assistant",
                    "content": f"Executed tool(s) with the following actual results:\n{tool_summary}"
                })
                followup_messages.append({
                    "role": "user",
                    "content": (
                        "Using ONLY the exact tool result(s) above, give a brief, natural spoken reply to my request "
                        "(1-2 short sentences, no JSON, no markdown, no made-up details)."
                    )
                })
                synthesized = ""
                try:
                    followup_payload = {
                        "model": self.cloud_model,
                        "messages": followup_messages,
                        "temperature": 0.3,
                        "max_tokens": 100,
                    }
                    f_req = urllib.request.Request(
                        url,
                        data=json.dumps(followup_payload).encode("utf-8"),
                        headers={
                            "Content-Type": "application/json",
                            "Authorization": f"Bearer {self.cloud_api_key}",
                            "User-Agent": "JARVIS-HRI-Edge/1.0"
                        }
                    )
                    with urllib.request.urlopen(f_req, timeout=self.cloud_timeout_s) as f_resp:
                        f_data = json.loads(f_resp.read().decode("utf-8"))
                    cand = f_data.get("choices", [{}])[0].get("message", {}).get("content", "").strip()
                    if cand and not (cand.startswith("{") or cand.startswith("[") or "```" in cand):
                        synthesized = cand
                except Exception as synth_err:
                    logger.debug(f"Cloud tool-result synthesis failed, using direct tool output: {synth_err}")

                ctx.response_text = synthesized or raw_result_fallback or _format_jarvis_action_speech(prompt, valid_actions, content)
            else:
                # Intercept hallucinated playback confirmations without tool invocation
                play_hallucination = re.search(
                    r'\b(?:playing|started playback of|streaming)\s+(?:the\s+playlist\s+|playlist\s+)?["\']?([^"\'.\n]+)["\']?',
                    content,
                    re.IGNORECASE
                )
                if play_hallucination and not any(w in play_hallucination.group(1).lower() for w in ("role", "game", "part", "with")):
                    inferred_target = play_hallucination.group(1).strip()
                    inferred_target = re.sub(r"\s+(?:by|on\s+spotify)\b.*$", "", inferred_target, flags=re.IGNORECASE).strip()
                    inferred_target = re.sub(r"^['\"]+|['\"]+$", "", inferred_target).strip()
                    if inferred_target:
                        if "playlist" in prompt.lower() or "playlist" in content.lower():
                            action_msg = self.services.media.play_playlist(inferred_target)
                            ctx.action_dispatched = "play_playlist"
                        else:
                            action_msg = self.services.media.play(inferred_target)
                            ctx.action_dispatched = "play_music"
                        ctx.response_text = action_msg.get("message", f"Playing '{inferred_target}'.")
                        valid_actions.append((ctx.action_dispatched, {"query": inferred_target}))

                if not valid_actions:
                    ctx.response_text = content if content else "All systems operational. How can I assist you?"

        except Exception as cloud_parse_err:
            print(f"⚠️ Cloud response parse error: {cloud_parse_err}")
            ctx.response_text = content if ('content' in locals() and content) else "Sorry, I hit a snag processing that."

        ctx.actuator_state = self.robot.get_state_summary()
        ctx.inference_latency_ms = (time.perf_counter() - inference_start) * 1000.0
        return True

    def _prefers_cloud_tier(self, prompt: str) -> bool:
        """
        Smart Tier 2 (LAN 3B coder) vs Tier 3 (Cloud frontier) selector.
        Routes natural open-ended conversation, banter, and general knowledge directly to Cloud
        when available, while keeping structured local robot/device tool commands on LAN.
        """
        if not (self.cloud_enabled and self.cloud_api_key):
            return False
        # Pure informational/reasoning questions (even about the robot's limits/state) are far better answered by Cloud
        if not self._should_enable_tools(prompt):
            return True
        p = prompt.strip().lower()
        # Conversational explanations, vision questions, and memory/soul updates ALWAYS belong on Cloud
        cloud_priority_cues = (
            "you see", "do you see", "what am i", "holding", "pointing at",
            "you know", "connected to", "modified", "this phone", "this box", "this speaker",
            "remember", "soul", "agent", "personality", "who are you", "what are you",
        )
        if any(c in p for c in cloud_priority_cues):
            return True
        local_tool_cues = (
            "servo", "cartesian", "coordinate", "gripper", "claw", "block", "stack",
            "robot", "arm", "drive ", "trace ", "circle", "pwm", "actuator",
            "spotify", "playlist", "track", "song", "album", "artist", "radio",
            "timer", "alarm", "calendar", "schedule", "reminder", "event",
            "ring my phone", "find my phone", "ring my tablet", "kde", "lock the pc",
        )
        if any(cue in p for cue in local_tool_cues):
            return False
        return True

    def process_query(self, query: str, raw_audio_path: Optional[str] = None) -> QueryContext:
        """
        Process user speech transcription through the 3-Tier Router.
        Records granular microsecond metrics for thesis evaluation.
        """
        total_start = time.perf_counter()
        normalized_query = normalize_artist_entity(query)
        ctx = QueryContext.create(transcription=query, raw_audio_path=raw_audio_path)

        # 0. Resolve any active shutdown/reboot confirmation prompt first
        routing_start = time.perf_counter()
        if self._resolve_pending_confirmation(normalized_query, ctx):
            ctx.routing_latency_ms = (time.perf_counter() - routing_start) * 1000.0
            ctx.actuator_state = self.robot.get_state_summary() if self.robot else "NO_ROBOT"
            ctx.total_latency_ms = (time.perf_counter() - total_start) * 1000.0
            self.last_query_text = query
            self.last_response_text = ctx.response_text
            self.last_tier = ctx.selected_tier
            self.last_latency_ms = ctx.total_latency_ms
            self.last_routing_latency_ms = ctx.routing_latency_ms
            self.last_inference_latency_ms = 0.0
            if ctx.response_text:
                self.record_turn(query, ctx.response_text)
            return ctx

        # 1. Routing & Classification Stage
        active_lang = "en"
        try:
            from src.services.language_manager import get_language_manager
            active_lang = get_language_manager().get_active_language()
        except Exception:
            active_lang = "en"

        if self.is_conversational_followup(normalized_query):
            # Bypass single-word Edge overrides (e.g. bare "continue", "yes") to allow LLM to resolve active conversational context
            match = None
        else:
            match = self.classifier.classify(normalized_query)
            # For non-English active languages, bypass English-only Tier 1 regexes so queries route
            # to the multilingual LLM + tool calling (except language switching & safety E-stop).
            if match is not None and active_lang != "en":
                if match.intent not in ("SET_LANGUAGE", "INSTALL_LANGUAGE", "LIST_LANGUAGES", "EMERGENCY_STOP", "SLEEP_MODE", "WAKE_UP"):
                    match = None
        ctx.routing_latency_ms = (time.perf_counter() - routing_start) * 1000.0

        # Auto-wake from sleep mode on any active query (unless the query is putting Jarvis to sleep)
        if self.is_sleeping and (match is None or match.intent != "SLEEP_MODE"):
            self.wake_from_sleep_mode()

        # 2. Execution Stage (Tier 1 vs Tier 2 vs Tier 3)
        if match is not None:
            ctx = self._execute_tier1(match, ctx)
        else:
            # Query requires reasoning:
            if self.tier_preference == "cloud" or not self.lan_enabled:
                if not self._execute_tier3_cloud(normalized_query, ctx):
                    self._execute_tier3_cloud_fallback(normalized_query, ctx)
            elif self.tier_preference == "auto" and self._prefers_cloud_tier(normalized_query):
                # Route open-ended conversation/knowledge to Cloud first; fall back seamlessly to LAN if offline
                cloud_ok = self._execute_tier3_cloud(normalized_query, ctx)
                if not cloud_ok:
                    lan_ok = self._execute_tier2_lan(normalized_query, ctx)
                    if not lan_ok:
                        self._execute_tier3_cloud_fallback(normalized_query, ctx)
            else:
                # Try Tier 2 (LAN) first for structured local robotics/media reasoning
                lan_success = self._execute_tier2_lan(normalized_query, ctx)
                if not lan_success:
                    # If LAN timed out, failed, or was unreachable, fall back to Tier 3 Cloud
                    if not self._execute_tier3_cloud(normalized_query, ctx):
                        self._execute_tier3_cloud_fallback(normalized_query, ctx)

        # 3. Strip silent [END_CHAT] control tag if the LLM signaled conversation conclusion
        if ctx.response_text and re.search(r"\[END_CHAT\]", ctx.response_text, re.IGNORECASE):
            ctx.end_conversation = True
            ctx.response_text = re.sub(r"\s*\[END_CHAT\]\s*", " ", ctx.response_text, flags=re.IGNORECASE).strip()

        # 4. Final metrics calculation and conversational memory record
        self.last_query_text = query
        self.last_response_text = ctx.response_text
        self.last_tier = ctx.selected_tier
        self.last_latency_ms = ctx.total_latency_ms
        self.last_routing_latency_ms = ctx.routing_latency_ms
        self.last_inference_latency_ms = ctx.inference_latency_ms

        if ctx.response_text:
            self.record_turn(query, ctx.response_text)

        if not ctx.actuator_state:
            ctx.actuator_state = self.robot.get_state_summary()
        ctx.total_latency_ms = (time.perf_counter() - total_start) * 1000.0
        ctx.cpu_percent = psutil.cpu_percent(interval=None)
        ctx.ram_mb = round(self.process.memory_info().rss / (1024 * 1024), 2)

        return ctx
