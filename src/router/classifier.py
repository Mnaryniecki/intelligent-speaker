"""
Deterministic Intent Classifier (Tier 1 Edge Decision Engine).
Parses imperative HRI commands, actuator triggers, diagnostic requests,
and smart speaker native controls (media, clock, timers, calendar) via compiled regex.
Executes in sub-millisecond time (<1ms) to keep Tier 1 latency well below the 150ms budget.
"""

import re
from dataclasses import dataclass
from typing import Optional, Dict, Any


@dataclass
class IntentMatch:
    intent: str
    tier: str  # Always "EDGE" for deterministic matches
    confidence: float
    params: Dict[str, Any]


def clean_stt_hallucinations(text: str) -> str:
    """Deduplicates autoregressive Whisper token loops (e.g. 'pause, pause, pause' -> 'pause')."""
    s = text.strip()
    if (s.startswith('"') and s.endswith('"')) or (s.startswith("'") and s.endswith("'")):
        s = s[1:-1].strip()
    for _ in range(3):
        s = re.sub(r'\b(.+?)(?:,\s*\1)+\b', r'\1', s, flags=re.IGNORECASE)
    s = re.sub(r'\b(\w+)(?:[,\s]+\1\b)+', r'\1', s, flags=re.IGNORECASE)
    return s.strip()


class DeterministicClassifier:
    """Compiled regex pattern matcher for zero-latency on-device speaker and robot commands."""

    def __init__(self):
        # 1. Robotics & Safety Patterns
        self.speech_stop_pattern = re.compile(
            r"^(?:(?:just|please|ok|okay|alright)\s+)?(?:stop(?:\s+(?:talking|speaking|saying(?:\s+anything)?|it|noise|voice|reading|already))?|shut(?:\s+the\s+fuck)?\s+up|be\s+quiet|quiet(?:\s+please)?|silence|mute(?:\s+speech|\s+voice)?|hush|cancel|enough)$",
            re.IGNORECASE
        )
        self.servo_pattern = re.compile(
            r"(?:turn|rotate|move|set)\s+(?:the\s+)?(?:servo|joint|motor|pwm)\s*(?:channel\s*)?(\d+)?\s+(?:to\s+)?(\d+(?:\.\d+)?)\s*(?:deg|degrees)?\b|"
            r"(?:turn|rotate|set)\s+(?:(?:the\s+)?channel\s*(\d+)\s+)?(?:to\s+)?(\d+(?:\.\d+)?)\s*(?:deg|degrees)\b",
            re.IGNORECASE
        )
        self.gripper_pattern = re.compile(
            r"^(?:(open|close|release|grip|clamp)\s+(?:the\s+)?(?:gripper|claw|hand|fingers?|held\s+item|item|object)|(?:gripper|claw|hand)\s+(open|close))$",
            re.IGNORECASE
        )
        self.reset_simulation_pattern = re.compile(
            r"^(?:please\s+)?(?:reset|restart|reload)\s+(?:the\s+)?(?:webots(?:\s+(?:simulation|sim|world))?|simulation|sim|world|scene|blocks?|table(?:top)?|robot\s+simulation)$",
            re.IGNORECASE
        )
        self.relative_move_pattern = re.compile(
            r"^(?:please\s+)?(?:move|shift|slide|nudge|go)\s+"
            r"(?:(?:the\s+)?(?:robot\s+)?(?:arm|gripper|hand|claw|robot|it)\s+)?"
            r"(?:(in\s+a\s+straight\s+line|straight|linearly)\s+)?"
            r"(?:(forward|forwards|ahead|backward|backwards|back|left|right|up|upward|upwards|down|downward|downwards)\s+"
            r"(?:by\s+)?(\d+(?:\.\d+)?)\s*(?:cm|centimeters?|centimetres?)|"
            r"(?:by\s+)?(\d+(?:\.\d+)?)\s*(?:cm|centimeters?|centimetres?)\s+"
            r"(forward|forwards|ahead|backward|backwards|back|left|right|up|upward|upwards|down|downward|downwards))"
            r"(?:\s+(in\s+a\s+straight\s+line|straight|linearly))?$",
            re.IGNORECASE
        )
        self.cartesian_pattern = re.compile(
            r"^(?:move|reach|go|position|set\s+position)(?:\s+(?:the\s+)?(?:arm|robot|gripper|hand))?\s+(?:to\s+)?(?:origin|home|x\s*[:=]?\s*(-?\d+(?:\.\d+)?)\s*(?:y\s*[:=]?\s*(-?\d+(?:\.\d+)?))?\s*(?:z\s*[:=]?\s*(-?\d+(?:\.\d+)?))?|coordinate[s]?\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)(?:\s*,\s*(-?\d+(?:\.\d+)?))?)$",
            re.IGNORECASE
        )
        self.stop_pattern = re.compile(
            r"(?:emergency\s+stop|halt(?:\s+all)?|kill\s+power|stop(?:\s+now)?$|e-stop|freeze)",
            re.IGNORECASE
        )
        self.health_pattern = re.compile(
            r"(?:(?:system|robot)\s+)?(?:status|health|battery(?:\s+level)?|diagnostics|telemetry)",
            re.IGNORECASE
        )
        self.logs_pattern = re.compile(
            r"(?:show|read|check|get)\s+(?:serial\s+)?logs?",
            re.IGNORECASE
        )

        # 2. Smart Speaker Native Media Patterns
        self.media_stop_pattern = re.compile(
            r"^(?:stop\s+(?:playing(?:\s+(?:the|my))?\s+|(?:the|my)\s+)?(?:music|playback|audio|song|track|video|youtube|movie|show)|cancel\s+playback)[.!?]*$",
            re.IGNORECASE
        )
        self.media_pause_pattern = re.compile(
            r"^(?:pause(?:\s+(?:(?:the|my|this)\s+)?(?:music|playback|audio|song|track|video|youtube|movie|show))?|mute(?:\s+music)?)[.!?]*$",
            re.IGNORECASE
        )
        self.media_resume_pattern = re.compile(
            r"^(?:(?:resume|unpause)(?:\s+(?:playing(?:\s+(?:the|my))?\s+|(?:the|my|this)\s+)?(?:music|playback|audio|song|track|video|youtube|movie|show))?|continue\s+(?:playing|playback(?:\s+of)?)(?:\s+(?:(?:the|my|this)\s+)?(?:music|playback|audio|song|track|video|youtube|movie|show))?|continue\s+(?:(?:the|my|this)\s+)?(?:music|playback|audio|song|track|video|youtube|movie|show)|keep\s+playing|play(?:\s+(?:(?:the|my)\s+)?(?:music|song|playback|audio|video))?)[.!?]*$",
            re.IGNORECASE
        )
        self.media_next_pattern = re.compile(
            r"^(?:(?:(?:go\s+)?to\s+)?(?:the\s+)?(?:next|skip)(?:\s+(?:to\s+)?(?:the\s+|this\s+|a\s+)?(?:next\s+)?(?:music|playback|audio|song|track))?|skip\s+(?:this|the|a)\s+song|(?:go\s+to\s+)?next\s+song)[.!?]*$",
            re.IGNORECASE
        )
        self.media_prev_pattern = re.compile(
            r"^(?:(?:(?:go\s+)?back|previous|prev)(?:\s+(?:to\s+)?(?:the\s+|this\s+|a\s+)?(?:previous\s+|last\s+)?(?:music|playback|audio|song|track))?|go\s+(?:back\s+)?to\s+(?:the\s+)?(?:start|beginning)(?:\s+of\s+(?:this\s+|the\s+|a\s+)?(?:song|track))?|start\s+over|(?:replay|restart)\s+(?:this\s+|the\s+|a\s+)?(?:song|track)|last\s+song|previous\s+song)[.!?]*$",
            re.IGNORECASE
        )
        self.play_playlist_pattern = re.compile(
            r"^(?:play|put\s+on|start|listen\s+to|stream)\s+(?:(?:the|my)\s+)?playlist\s+(?:called\s+)?(.+?)(?:\s+on\s+spotify)?[.!?]*$|"
            r"^(?:play|put\s+on|start|listen\s+to|stream)\s+(?:my\s+)?(.+?)\s+playlist(?:\s+on\s+spotify)?[.!?]*$",
            re.IGNORECASE
        )
        self.media_play_pattern = re.compile(
            r"^(?:play|put\s+on|start|listen\s+to|stream)\s+(?:the\s+)?(?:music|song|track|artist\s+)?(.+)$",
            re.IGNORECASE
        )
        self.media_taste_pattern = re.compile(
            r"^(?:play|put\s+on|start|listen\s+to|stream)\s+(?:(?:some|something)\s+)?(?:(energetic|upbeat|hype|fast|workout|gym|chill|relaxing|calm|ambient)\b)?\s*(?:music|songs?|tracks?)?\s*(?:(?:that\s+)?(?:i\s+)?(?:listened\s+to\s+before|like|listen\s+to)|from\s+my\s+(?:history|favorites|playlist|recently\s+played))[.!?]*$",
            re.IGNORECASE
        )
        self.media_favorites_pattern = re.compile(
            r"^(?:play|put\s+on|start|listen\s+to|stream)\s+(?:(?:my\s+)?favorites|something\s+i\s+like|(?:some\s+)?music\s+i\s+like|my\s+recently\s+played|my\s+top\s+(?:songs|tracks))[.!?]*$",
            re.IGNORECASE
        )
        self.top_tracks_pattern = re.compile(
            r"^(?:(?:can\s+you\s+)?(?:tell\s+me|give\s+me)|what\s+are|list|show\s+me)?\s*(?:my\s+)?top\s*(\d+)?\s*(?:songs?|tracks?)(?:\s+(?:that\s+)?(?:i\s+)?(?:listen(?:ed)?\s+to|heard|played|streamed|liked))?(?:\s+(?:this\s+month|recently|this\s+week|this\s+year|of\s+all\s+time))?[.!?]*$",
            re.IGNORECASE
        )
        self.volume_pattern = re.compile(
            r"(?:(?:set|change|turn|put|make)\s+)?(?:(?:the|your|my|jarvis(?:'s)?)\s+)?(?:(?:speaker|voice|tts|hdmi|tv|audio)\s+)?volume\s+(?:to\s+|at\s+)?(\d+)\s*(?:%|percent)?",
            re.IGNORECASE
        )
        self.volume_max_pattern = re.compile(
            r"\b(?:max(?:imum)?|full)\s+(?:out\s+)?(?:(?:the|your|my|them)\s+)?(?:(?:speaker|voice|tts|hdmi|tv|audio)\s+)?volume\b|"
            r"\b(?:(?:speaker|voice|tts|hdmi|tv|audio)\s+)?volume\s+(?:up\s+)?(?:to\s+(?:the\s+)?)?(?:max(?:imum)?|full)\b",
            re.IGNORECASE
        )
        self.volume_up_pattern = re.compile(
            r"(?:(?:turn|crank|bump|put|bring)\s+(?:up\s+(?:(?:the|your|my)\s+)?(?:(?:speaker|voice|tts|hdmi|tv|audio)\s+)?(?:volume|sound)|(?:(?:the|your|my)\s+)?(?:(?:speaker|voice|tts|hdmi|tv|audio)\s+)?(?:volume|sound|it)\s+up)|(?:increase|raise|boost|up)\s+(?:(?:the|your|my)\s+)?(?:(?:speaker|voice|tts|hdmi|tv|audio)\s+)?(?:volume|sound)|volume\s+up|(?:speak|talk|be|make\s+yourself|get)\s+(?:a\s+(?:little|bit)\s+)?louder|^louder$)(?:\s+by\s+(\d+)\s*(?:%|percent)?)?",
            re.IGNORECASE
        )
        self.volume_down_pattern = re.compile(
            r"(?:(?:turn|bring|put)\s+(?:down\s+(?:(?:the|your|my)\s+)?(?:(?:speaker|voice|tts|hdmi|tv|audio)\s+)?(?:volume|sound)|(?:(?:the|your|my)\s+)?(?:(?:speaker|voice|tts|hdmi|tv|audio)\s+)?(?:volume|sound|it)\s+down)|(?:decrease|lower|reduce)\s+(?:(?:the|your|my)\s+)?(?:(?:speaker|voice|tts|hdmi|tv|audio)\s+)?(?:volume|sound)|volume\s+down|(?:speak|talk|be|make\s+yourself|get)\s+(?:a\s+(?:little|bit)\s+)?(?:quieter|softer|lower)|^(?:quieter|softer)$)(?:\s+by\s+(\d+)\s*(?:%|percent)?)?",
            re.IGNORECASE
        )
        self.current_song_pattern = re.compile(
            r"^(?:(?:what(?:'s|\s+is|\s+was)?|was)(?:\s+the)?\s+(?:current\s+)?(?:song|track|music|artist|playing)|what\s+song\s+is\s+(?:this|playing)|what\s+is\s+playing|current\s+(?:song|track)|what\s+are\s+we\s+listening\s+to)(?:\s+(?:right\s+)?now)?[.!?]*$",
            re.IGNORECASE
        )

        # 3. Smart Speaker Clock, Date & Timers Patterns
        self.time_pattern = re.compile(
            r"(?:what(?:'s|\s+is)\s+(?:the\s+)?(?:current\s+)?time|what\s+time\s+is\s+it|current\s+time|tell\s+me\s+the\s+time)",
            re.IGNORECASE
        )
        self.date_pattern = re.compile(
            r"(?:what(?:'s|\s+is)\s+(?:the\s+)?(?:current\s+)?date|what\s+is\s+today(?:'s)?\s+date|today(?:'s)?\s+date|what\s+day\s+is\s+it)",
            re.IGNORECASE
        )
        self.timers_pattern = re.compile(
            r"(?:check\s+(?:active\s+)?timers?|active\s+timers?|how\s+much\s+time\s+(?:is\s+)?left(?:\s+on\s+timer)?|timer\s+status)",
            re.IGNORECASE
        )
        self.set_timer_pattern = re.compile(
            r"^(?:set(?:\s+a)?\s+timer\s+for\s+(\d+)\s*(minutes?|mins?|seconds?|secs?|hours?)|timer\s+(\d+)\s*(minutes?|mins?|seconds?|secs?|hours?))[.!?]*$",
            re.IGNORECASE
        )
        self.stop_timer_pattern = re.compile(
            r"^(?:stop|cancel|clear|delete)\s+(?:the\s+)?(?:timer|alarm)[.!?]*$",
            re.IGNORECASE
        )
        self.calendar_summary_pattern = re.compile(
            r"(?:what(?:'s|\s+is)\s+on\s+(?:my\s+)?(?:calendar|schedule)(?:\s+today)?|check\s+(?:my\s+)?calendar)",
            re.IGNORECASE
        )
        self.test_pattern = re.compile(
            r"^(?:test|ping|testing(?:\s+1\s*2\s*3)?|system\s+check)$",
            re.IGNORECASE
        )
        self.greeting_pattern = re.compile(
            r"^(?:hello|hi|hey(?:\s+jarvis)?|good\s+(?:morning|afternoon|evening)|yo(?:\s+jarvis)?)$",
            re.IGNORECASE
        )

        # 4. KDE Connect & PC Workstation Control Patterns
        self.ring_device_pattern = re.compile(
            r"^(?:ring|find|locate)\s+(?:my\s+)?(phone|tablet|ipad|mobile|galaxy|iphone)$",
            re.IGNORECASE
        )
        self.lock_pc_pattern = re.compile(
            r"^(?:lock(?:\s+up)?)\s+(?:the\s+|my\s+)?(?:pc|computer|workstation|screen|desktop)$",
            re.IGNORECASE
        )
        self.list_devices_pattern = re.compile(
            r"^(?:(?:list|check|show|what\s+are(?:\s+the)?)\s+(?:all\s+)?(?:connected\s+|available\s+|paired\s+)?(?:spotify\s+)?devices(?:\s+(?:i\s+have|available))?(?:\s+right\s+now)?|what\s+devices\s+are\s+(?:connected|available|paired))$",
            re.IGNORECASE
        )
        self.list_media_players_pattern = re.compile(
            r"^(?:(?:list|check|show|tell\s+me|what\s+are(?:\s+the)?|which)\s+(?:all\s+)?(?:the\s+)?(?:possible\s+|available\s+|active\s+|connected\s+|open\s+)?(?:media\s+|video\s+|music\s+)?players(?:\s+(?:do\s+)?(?:you|i)\s+(?:have\s+access\s+to|can\s+control|have))?(?:\s+right\s+now)?|(?:what|which)\s+(?:possible\s+|available\s+)?(?:media\s+|video\s+|music\s+)?players\s+(?:do\s+you\s+have(?:\s+access\s+to)?|can\s+you\s+(?:control|access|use)|are\s+(?:available|active|open|connected|running)))$",
            re.IGNORECASE
        )
        self.transfer_playback_pattern = re.compile(
            r"^(?:(?:transfer|switch|move|route)\s+(?:the\s+)?(?:music|playback|audio|song)\s+to\s+(?:the\s+|my\s+)?(.+)|(?:play|cast)\s+(?:this|music|playback)?\s*on\s+(?:the\s+|my\s+)?(.+))$",
            re.IGNORECASE
        )
        self.pc_media_pattern = re.compile(
            r"^(?:(next|skip|previous|prev|pause|resume|stop)\s+(?:(?:the\s+)?(?:song|track|music)\s+)?on\s+(?:the\s+|my\s+)?pc)$",
            re.IGNORECASE
        )
        self.device_media_pattern = re.compile(
            r"(?:^|\b)(continue|resume|unpause|play|pause|stop|next|skip|previous|prev)\b"
            r"(?:\s+(?:the\s+|my\s+|this\s+|that\s+)?(video|youtube|movie|show|episode|music|song|track|audio|media|playback|it)"
            r"(?:\s+(?:i\s+was\s+(?:playing|watching)|that(?:'s|\s+is|\s+was)\s+(?:playing|on)))?)?"
            r"\s+(?:on\s+)?(?:the\s+|my\s+)?(tablet|tab|galaxy\s+tab(?:\s+s9)?|s9|phone|mobile|iphone|pc|computer|workstation|desktop)\b",
            re.IGNORECASE
        )
        self.lan_reasoning_off_pattern = re.compile(
            r"(?:turn\s+off|disable|shut\s*down|kill|stop)\s+(?:the\s+)?(lan\s+(?:reasoning|llm|server|model|mode)|local\s+(?:reasoning|llm|model)|ollama|host\s+server)\b|"
            r"\b(?:lan\s+reasoning|host\s+server|ollama)\s+off\b",
            re.IGNORECASE
        )
        # 4b. Multi-Language Pack Installation & Switching Patterns
        _lang_names = (
            r"english|polish|polski|polsku|german|deutsch|niemiecki|spanish|español|espanol|hiszpański|"
            r"french|français|francais|francuski|italian|italiano|włoski|ukrainian|ukraiński|"
            r"czech|čeština|cestina|czeski|dutch|nederlands|portuguese|português|portugues|"
            r"angielski|en|pl|de|es|fr|it|uk|cs|nl|pt"
        )
        self.install_language_pattern = re.compile(
            rf"(?:install|download|add|get|zainstaluj|pobierz)\s+(?:the\s+)?(?:(?:language|voice|język|głos)\s+(?:pack\s+)?(?:for\s+)?)?({_lang_names})(?:\s+(?:language|voice|pack|model|język))?\b",
            re.IGNORECASE,
        )
        self.set_language_pattern = re.compile(
            rf"(?:(?:switch|change|set|zmień)\s+(?:your\s+|the\s+)?(?:language|voice|język)\s+(?:back\s+)?(?:to|na)\s+|"
            rf"(?:speak|talk|respond|reply|mów)\s+(?:in\s+|to\s+me\s+in\s+|po\s+)?)({_lang_names})\b",
            re.IGNORECASE,
        )
        self.list_languages_pattern = re.compile(
            r"(?:what|which|list|show)\s+(?:all\s+)?(?:installed\s+|available\s+|supported\s+)?languages(?:\s+(?:are\s+)?(?:installed|available|supported|do\s+you\s+(?:have|speak|support)))?|"
            r"jakie\s+języki\s+(?:masz|obsługujesz|są\s+zainstalowane)",
            re.IGNORECASE,
        )
        # 4c. Kinect 3D Room Calibration & Camera Tilt Patterns
        self.calibrate_room_pattern = re.compile(
            r"(?:calibrate|scan|map|baseline)\s+(?:the\s+|my\s+)?(?:room|kinect(?:\s+room)?|camera(?:\s+room)?|3d\s+room|background)\b|"
            r"\broom\s+calibration\b",
            re.IGNORECASE,
        )
        self.reset_room_cal_pattern = re.compile(
            r"(?:reset|clear|delete|remove)\s+(?:the\s+)?(?:room|kinect)\s+(?:calibration|baseline|map)\b",
            re.IGNORECASE,
        )
        self.tilt_camera_pattern = re.compile(
            r"(?:tilt|angle|pitch|point|move)\s+(?:the\s+)?(?:kinect|camera)\s+(?:(up|down|level|center|straight)(?:\s+(?:by\s+)?(\d+))?|to\s+(-?\d+)(?:\s*degrees?)?)",
            re.IGNORECASE,
        )
        self.camera_follow_on_pattern = re.compile(
            r"(?:follow\s+me|track\s+me|enable\s+(?:camera\s+|person\s+)?tracking|turn\s+on\s+(?:camera\s+|person\s+)?tracking|start\s+(?:following|tracking)\s+me|lock\s+(?:the\s+)?camera\s+on\s+me)\b",
            re.IGNORECASE,
        )
        self.camera_follow_off_pattern = re.compile(
            r"(?:stop\s+(?:following|tracking)(?:\s+me)?|disable\s+(?:camera\s+|person\s+)?tracking|turn\s+off\s+(?:camera\s+|person\s+)?tracking)\b",
            re.IGNORECASE,
        )
        self.camera_find_me_pattern = re.compile(
            r"(?:find\s+me|look\s+for\s+me|locate\s+me|where\s+am\s+i(?:\s+on\s+camera)?|center\s+(?:the\s+)?camera\s+on\s+me)\b",
            re.IGNORECASE,
        )
        self.lan_reasoning_on_pattern = re.compile(
            r"(?:turn\s+on|enable|start|resume|wake\s+up)\s+(?:the\s+)?(lan\s+(?:reasoning|llm|server|model|mode)|local\s+(?:reasoning|llm|model)|ollama|host\s+server)\b|"
            r"\b(?:lan\s+reasoning|host\s+server|ollama)\s+on\b",
            re.IGNORECASE
        )
        self.hdmi_off_pattern = re.compile(
            r"(?:shut\s*down|turn\s+off|power\s+off|disable|kill|sleep|blank)\s+"
            r"(?:the\s+|your\s+)?(?:hdmi(?:\s+(?:output|display|screen|port|signal))?|tv\s+(?:display|screen|output)|kiosk(?:\s+display)?|hud(?:\s+display)?|display|screen)\b|"
            r"\b(?:hdmi|display|screen|hud)\s+(?:off|shut\s*down)\b",
            re.IGNORECASE
        )
        self.hdmi_on_pattern = re.compile(
            r"(?:turn\s+on|power\s+on|enable|wake(?:\s+up)?|start|restore)\s+"
            r"(?:the\s+|your\s+)?(?:hdmi(?:\s+(?:output|display|screen|port|signal))?|tv\s+(?:display|screen|output)|kiosk(?:\s+display)?|hud(?:\s+display)?|display|screen)\b|"
            r"\b(?:hdmi|display|screen|hud)\s+on\b",
            re.IGNORECASE
        )
        self.tv_off_pattern = re.compile(
            r"(?:turn\s+off|shut\s*down|power\s+off|power\s+down|sleep)\s+(?:the\s+|my\s+)?(?:tv|television)\b|"
            r"put\s+(?:the\s+|my\s+)?(?:tv|television)\s+to\s+sleep\b|"
            r"^(?:tv|television)\s+(?:off|standby|sleep)$",
            re.IGNORECASE
        )
        self.tv_on_pattern = re.compile(
            r"(?:turn\s+on|power\s+on|wake(?:\s+up)?)\s+(?:the\s+|my\s+)?(?:tv|television)\b|"
            r"^(?:tv|television)\s+on$",
            re.IGNORECASE
        )
        self.tv_switch_jarvis_pattern = re.compile(
            r"(?:switch|change|set)\s+(?:the\s+|my\s+)?(?:tv|television)(?:\s+(?:input|source))?\s+to\s+(?:jarvis|the\s+pi|raspberry\s+pi)\b|"
            r"(?:show|put|display)\s+jarvis\s+on\s+(?:the\s+|my\s+)?(?:tv|television)\b",
            re.IGNORECASE
        )
        self.tv_switch_input_pattern = re.compile(
            r"(?:switch|change|set)\s+(?:(?:the\s+|my\s+)?(?:tv|television)(?:\s+(?:input|source))?\s+)?to\s+"
            r"(?:(hdmi)\s*(\d)|(xbox(?:\s+one)?|console))\b|"
            r"(?:switch|change)\s+(?:the\s+|my\s+)?(?:tv|television)\s+(?:input|source)\s+to\s+(?:(hdmi)\s*(\d)|(xbox(?:\s+one)?|console))\b",
            re.IGNORECASE
        )
        self.tv_cec_volume_pattern = re.compile(
            r"(?:turn|volume|set|nudge|bump)\s+(up|down)\s+(?:the\s+|my\s+)?(?:tv|television)(?:\s+volume)?(?:\s+by\s+(\d+))?\b|"
            r"(?:increase|raise|boost)\s+(?:the\s+|my\s+)?(?:tv|television)\s+volume(?:\s+by\s+(\d+))?\b|"
            r"(?:decrease|lower|reduce)\s+(?:the\s+|my\s+)?(?:tv|television)\s+volume(?:\s+by\s+(\d+))?\b|"
            r"(?:the\s+|my\s+)?(?:tv|television)\s+volume\s+(up|down)(?:\s+by\s+(\d+))?\b|"
            r"(?:mute|unmute)\s+(?:the\s+|my\s+)?(?:tv|television)\b|"
            r"^(?:tv|television)\s+(mute|unmute)$",
            re.IGNORECASE
        )
        self.pi_shutdown_pattern = re.compile(
            r"(?:shut\s*down|power\s+off|power\s+down|turn\s+off|halt)\s+"
            r"(?:the\s+)?(?:raspberry\s+pi(?:\s*5)?|raspi|rpi|pi(?:\s*5)?|yourself|jarvis|this\s+device|system)\b|"
            r"^(?:shut\s*down|power\s+off|power\s+down)$",
            re.IGNORECASE
        )
        self.pi_reboot_pattern = re.compile(
            r"(?:reboot|restart)\s+"
            r"(?:the\s+)?(?:raspberry\s+pi(?:\s*5)?|raspi|rpi|pi(?:\s*5)?|yourself|jarvis|this\s+device|system)\b|"
            r"^(?:reboot|restart\s+system|reboot\s+now)$",
            re.IGNORECASE
        )
        self.sleep_mode_pattern = re.compile(
            r"^(?:please\s+)?(?:go\s+to\s+sleep|go\s+into\s+sleep\s+mode|enter\s+sleep\s+mode|sleep\s+mode|activate\s+sleep\s+mode|turn\s+on\s+sleep\s+mode|put\s+(?:yourself|jarvis|the\s+system)\s+to\s+sleep|enter\s+standby(?:\s+mode)?|standby\s+mode|sleep\s+now|jarvis\s+sleep|good\s*night\s+jarvis)(?:\s+jarvis)?$",
            re.IGNORECASE,
        )
        self.wake_up_pattern = re.compile(
            r"^(?:please\s+)?(?:wake\s+up(?:\s+jarvis)?|jarvis\s+wake\s+up|exit\s+sleep(?:\s+mode)?|leave\s+sleep(?:\s+mode)?|disable\s+sleep(?:\s+mode)?|turn\s+off\s+sleep(?:\s+mode)?|spin\s+up\s+(?:all\s+)?services|start\s+all\s+services)$",
            re.IGNORECASE,
        )
        self.wake_threshold_pattern = re.compile(
            r"(?:set|change|adjust|update)\s+(?:the\s+|your\s+)?(?:wake[- ]?word|wake|trigger)\s+(?:threshold|sensitivity)\s+(?:to\s+)?(0?\.\d+|\d+\s*%?)|"
            r"(increase|raise|lower|decrease)\s+(?:the\s+|your\s+)?(?:wake[- ]?word|wake|trigger)\s+(?:threshold|sensitivity)(?:\s+(?:to\s+)?(0?\.\d+))?|"
            r"make\s+(?:the\s+|your\s+)?(?:wake[- ]?word|wake\s+trigger)\s+(more|less)\s+sensitive",
            re.IGNORECASE,
        )
        self.repair_service_pattern = re.compile(
            r"(?:fix|repair|restart|reset|recover|heal|troubleshoot)\s+(?:the\s+|your\s+|my\s+)?"
            r"(kinect(?:\s+(?:3d\s+)?(?:vision\s+)?bridge|\s+camera)?|vision\s+bridge|3d\s+vision|camera|webcam|spotify|host\s+services?|all\s+services?|services?|broken\s+services?)\b",
            re.IGNORECASE,
        )
        self.audio_output_tv_pattern = re.compile(
            r"(?:switch|change|set|route|send|move|redirect|output|play|put)\s+"
            r"(?:(?:the|your|my)\s+)?(?:audio|sound|voice|output|speech|speaker)(?:\s+output)?\s+"
            r"(?:back\s+)?(?:to|through|on|over|via)\s+(?:the\s+|my\s+)?(?:tv|television|hdmi|tv\s+speakers?|hdmi\s+audio)\b|"
            r"\b(?:use|switch\s+to|output\s+to)\s+(?:the\s+|my\s+)?(?:tv|television|hdmi)(?:\s+(?:speakers?|audio|sound|output))?\b|"
            r"\b(?:talk|speak)\s+(?:through|on|via)\s+(?:the\s+|my\s+)?(?:tv|television|hdmi)\b",
            re.IGNORECASE
        )
        self.audio_output_speaker_pattern = re.compile(
            r"(?:switch|change|set|route|send|move|redirect|output|play|put)\s+"
            r"(?:(?:the|your|my)\s+)?(?:audio|sound|voice|output|speech)(?:\s+output)?\s+"
            r"(?:back\s+)?(?:to|through|on|over|via)\s+(?:the\s+|your\s+|my\s+)?(?:built[- ]?in\s+|internal\s+|own\s+|jarvis(?:'s)?\s+|local\s+)?(?:speaker|jarvis)\b|"
            r"\b(?:use|switch\s+(?:back\s+)?to|output\s+to)\s+(?:the\s+|your\s+|my\s+)?(?:built[- ]?in\s+|internal\s+|own\s+|jarvis(?:'s)?\s+)?speaker\b|"
            r"\b(?:talk|speak)\s+(?:through|on|via)\s+(?:the\s+|your\s+)?(?:built[- ]?in\s+|internal\s+|own\s+)?speaker\b",
            re.IGNORECASE
        )
        self.audio_output_query_pattern = re.compile(
            r"^(?:what|which)\s+(?:audio\s+output|speaker|output)\s+(?:are\s+you\s+using|is\s+active|is\s+selected)|"
            r"^where\s+is\s+(?:the\s+|your\s+)?(?:audio|sound|voice)\s+(?:playing|going|routed)$",
            re.IGNORECASE
        )
        self.calibrate_audio_pattern = re.compile(
            r"(?:calibrat\w*|color\s*brat\w*|measure|sync|calculate|test)\s+(?:the\s+|your\s+)?(?:(tv|television|hdmi|speaker|built[- ]?in)\s+)?(?:audio|sound|echo|mic|microphone|speaker|tv|hdmi)?\s*(?:delay|latency|echo|cancellation|aec|offset|sync)\b|"
            r"\b(?:calibrat\w*|color\s*brat\w*|measure)\s+(?:the\s+|your\s+)?(?:(tv|television|hdmi|speaker|built[- ]?in)\s+)?(?:audio|sound|echo|mic|microphone)\b",
            re.IGNORECASE
        )

    def classify(self, text: str) -> Optional[IntentMatch]:
        clean_text = text.strip()
        if (clean_text.startswith('"') and clean_text.endswith('"')) or (clean_text.startswith("'") and clean_text.endswith("'")):
            clean_text = clean_text[1:-1].strip()
        clean_text = re.sub(r"[.!?,;:\"'\s]+$", "", clean_text).strip()
        if not clean_text:
            return None

        # Clean repetitive autoregressive STT loops: 'pause, pause, pause, pause, pause,' -> 'pause'
        dedup_text = clean_stt_hallucinations(clean_text)

        # Normalize internal pauses/commas to single spaces for pattern matching
        # E.g. "Pause, music" -> "Pause music", "Hey, Jarvis" -> "Hey Jarvis"
        normalized_text = re.sub(r"[,;:]+", " ", clean_text)
        normalized_text = re.sub(r"\s+", " ", normalized_text).strip()

        normalized_dedup = re.sub(r"[,;:]+", " ", dedup_text)
        normalized_dedup = re.sub(r"\s+", " ", normalized_dedup).strip()

        # Target list of candidate forms to match against
        candidates = tuple(dict.fromkeys([clean_text, normalized_text, dedup_text, normalized_dedup]))

        # 0. Instant Speech Halt / Be Quiet (Highest priority instant mute)
        if any(self.speech_stop_pattern.match(c) for c in candidates):
            return IntentMatch(
                intent="STOP_SPEECH",
                tier="EDGE",
                confidence=1.0,
                params={}
            )

        # 0b. LAN Reasoning / Host Server Toggle (prioritize before generic stop/media patterns)
        for c in candidates:
            lan_off_m = self.lan_reasoning_off_pattern.search(c)
            if lan_off_m:
                target_phrase = (lan_off_m.group(1) or c).lower()
                stop_all = "host server" in target_phrase or "host server" in c.lower()
                return IntentMatch(
                    intent="SET_LAN_REASONING",
                    tier="EDGE",
                    confidence=1.0,
                    params={"enabled": False, "stop_all": stop_all}
                )
            lan_on_m = self.lan_reasoning_on_pattern.search(c)
            if lan_on_m:
                return IntentMatch(
                    intent="SET_LAN_REASONING",
                    tier="EDGE",
                    confidence=1.0,
                    params={"enabled": True, "stop_all": False}
                )

        # 0b2. Raspberry Pi Power & HDMI Display Control (deferred post-speech execution)
        for c in candidates:
            if self.hdmi_off_pattern.search(c):
                return IntentMatch(
                    intent="SHUTDOWN_HDMI",
                    tier="EDGE",
                    confidence=1.0,
                    params={}
                )
            if self.hdmi_on_pattern.search(c):
                return IntentMatch(
                    intent="WAKE_HDMI",
                    tier="EDGE",
                    confidence=1.0,
                    params={}
                )
            if self.tv_off_pattern.search(c):
                return IntentMatch(
                    intent="TV_POWER_OFF",
                    tier="EDGE",
                    confidence=1.0,
                    params={}
                )
            if self.tv_on_pattern.search(c):
                return IntentMatch(
                    intent="TV_POWER_ON",
                    tier="EDGE",
                    confidence=1.0,
                    params={}
                )
            if self.tv_switch_jarvis_pattern.search(c):
                return IntentMatch(
                    intent="TV_SWITCH_JARVIS",
                    tier="EDGE",
                    confidence=1.0,
                    params={}
                )
            sw_in = self.tv_switch_input_pattern.search(c)
            if sw_in:
                _, port_a, alias_a, _, port_b, alias_b = sw_in.groups()
                alias = (alias_a or alias_b or "").strip().lower()
                if alias:
                    return IntentMatch(
                        intent="TV_SWITCH_INPUT",
                        tier="EDGE",
                        confidence=1.0,
                        params={"port": 1, "label": "Xbox One (HDMI 1)"}
                    )
                port_num = int(port_a or port_b or 1)
                lbl = "Jarvis (HDMI 2)" if port_num == 2 else f"HDMI {port_num}"
                return IntentMatch(
                    intent="TV_SWITCH_INPUT",
                    tier="EDGE",
                    confidence=1.0,
                    params={"port": port_num, "label": lbl}
                )
            tv_vol = self.tv_cec_volume_pattern.search(c)
            if tv_vol:
                g = tv_vol.groups()
                c_low = c.lower()
                if "mute" in c_low:
                    act, steps = "mute", 1
                elif g[0]:
                    act, steps = g[0].lower(), int(g[1] or 3)
                elif g[2] is not None or any(w in c_low for w in ("increase", "raise", "boost")):
                    act, steps = "up", int(g[2] or 3)
                elif g[3] is not None or any(w in c_low for w in ("decrease", "lower", "reduce")):
                    act, steps = "down", int(g[3] or 3)
                elif g[4]:
                    act, steps = g[4].lower(), int(g[5] or 3)
                else:
                    act, steps = "up", 3
                return IntentMatch(
                    intent="TV_CEC_VOLUME",
                    tier="EDGE",
                    confidence=1.0,
                    params={"action": act, "steps": steps}
                )
            if self.pi_reboot_pattern.search(c):
                return IntentMatch(
                    intent="REBOOT_PI",
                    tier="EDGE",
                    confidence=1.0,
                    params={}
                )
            if self.pi_shutdown_pattern.search(c):
                return IntentMatch(
                    intent="SHUTDOWN_PI",
                    tier="EDGE",
                    confidence=1.0,
                    params={}
                )
            if self.sleep_mode_pattern.search(c):
                return IntentMatch(
                    intent="SLEEP_MODE",
                    tier="EDGE",
                    confidence=1.0,
                    params={},
                )
            if self.wake_up_pattern.search(c):
                return IntentMatch(
                    intent="WAKE_UP",
                    tier="EDGE",
                    confidence=1.0,
                    params={},
                )
            wt_m = self.wake_threshold_pattern.search(c)
            if wt_m:
                g1, g2, g3, g4 = wt_m.groups()
                params_wt: Dict[str, Any] = {}
                raw_val = g1 or g3
                if raw_val:
                    s_val = raw_val.replace("%", "").strip()
                    val = float(s_val)
                    if val > 1.0:
                        val = val / 100.0
                    params_wt["threshold"] = round(max(0.15, min(0.85, val)), 2)
                elif g2:
                    d_word = g2.lower()
                    # "increase threshold" -> higher number (less sensitive); "increase sensitivity" -> depends on noun
                    if "sensitivity" in c.lower():
                        params_wt["delta"] = -0.08 if d_word in ("increase", "raise") else 0.08
                    else:
                        params_wt["delta"] = 0.08 if d_word in ("increase", "raise") else -0.08
                elif g4:
                    params_wt["delta"] = -0.08 if g4.lower() == "more" else 0.08
                return IntentMatch(
                    intent="SET_WAKE_THRESHOLD",
                    tier="EDGE",
                    confidence=1.0,
                    params=params_wt,
                )
            rep_m = self.repair_service_pattern.search(c)
            if rep_m:
                raw_srv = (rep_m.group(1) or "auto").strip().lower()
                if any(k in raw_srv for k in ("kinect", "vision", "camera", "webcam", "3d")):
                    srv = "kinect"
                elif "spotify" in raw_srv:
                    srv = "spotify"
                else:
                    srv = "auto"
                return IntentMatch(
                    intent="REPAIR_SERVICE",
                    tier="EDGE",
                    confidence=1.0,
                    params={"service": srv},
                )

        # 0c. Hardware Audio Output Switching (Built-in I2S Speaker <-> HDMI TV)
        for c in candidates:
            if self.audio_output_tv_pattern.search(c):
                return IntentMatch(
                    intent="SET_AUDIO_OUTPUT",
                    tier="EDGE",
                    confidence=1.0,
                    params={"target": "tv"}
                )
            if self.audio_output_speaker_pattern.search(c):
                return IntentMatch(
                    intent="SET_AUDIO_OUTPUT",
                    tier="EDGE",
                    confidence=1.0,
                    params={"target": "speaker"}
                )
            if self.audio_output_query_pattern.search(c):
                return IntentMatch(
                    intent="GET_AUDIO_OUTPUT",
                    tier="EDGE",
                    confidence=1.0,
                    params={}
                )
            cal_m = self.calibrate_audio_pattern.search(c)
            if cal_m:
                raw_tgt = (cal_m.group(1) or cal_m.group(2) or "").strip().lower()
                tgt = None
                if raw_tgt in ("tv", "television", "hdmi"):
                    tgt = "tv"
                elif raw_tgt in ("speaker", "built-in", "builtin", "built in"):
                    tgt = "speaker"
                return IntentMatch(
                    intent="CALIBRATE_AUDIO_DELAY",
                    tier="EDGE",
                    confidence=1.0,
                    params={"target": tgt}
                )
            inst_lang_m = self.install_language_pattern.search(c)
            if inst_lang_m and re.search(r"\b(?:language|voice|pack|model|język|głos|install|download|zainstaluj|pobierz)\b", c, re.IGNORECASE):
                return IntentMatch(
                    intent="INSTALL_LANGUAGE",
                    tier="EDGE",
                    confidence=1.0,
                    params={"language": inst_lang_m.group(1).strip().lower()},
                )
            set_lang_m = self.set_language_pattern.search(c)
            if set_lang_m:
                return IntentMatch(
                    intent="SET_LANGUAGE",
                    tier="EDGE",
                    confidence=1.0,
                    params={"language": set_lang_m.group(1).strip().lower()},
                )
            if self.list_languages_pattern.search(c):
                return IntentMatch(
                    intent="LIST_LANGUAGES",
                    tier="EDGE",
                    confidence=1.0,
                    params={},
                )
            if self.reset_room_cal_pattern.search(c):
                return IntentMatch(
                    intent="RESET_ROOM_CALIBRATION",
                    tier="EDGE",
                    confidence=1.0,
                    params={},
                )
            if self.calibrate_room_pattern.search(c):
                return IntentMatch(
                    intent="CALIBRATE_ROOM",
                    tier="EDGE",
                    confidence=1.0,
                    params={},
                )
            tilt_m = self.tilt_camera_pattern.search(c)
            if tilt_m:
                direction = (tilt_m.group(1) or "").strip().lower()
                delta_s = tilt_m.group(2)
                abs_s = tilt_m.group(3)
                params: Dict[str, Any] = {}
                if abs_s is not None:
                    params["degrees"] = int(abs_s)
                elif direction in ("level", "center", "straight"):
                    params["degrees"] = 0
                elif direction == "up":
                    params["delta"] = int(delta_s) if delta_s else 8
                elif direction == "down":
                    params["delta"] = -(int(delta_s) if delta_s else 8)
                return IntentMatch(
                    intent="TILT_CAMERA",
                    tier="EDGE",
                    confidence=1.0,
                    params=params,
                )
            if self.camera_follow_off_pattern.search(c):
                return IntentMatch(
                    intent="CAMERA_TRACKING",
                    tier="EDGE",
                    confidence=1.0,
                    params={"enabled": False},
                )
            if self.camera_follow_on_pattern.search(c):
                return IntentMatch(
                    intent="CAMERA_TRACKING",
                    tier="EDGE",
                    confidence=1.0,
                    params={"enabled": True},
                )
            if self.camera_find_me_pattern.search(c):
                return IntentMatch(
                    intent="FIND_PERSON",
                    tier="EDGE",
                    confidence=1.0,
                    params={},
                )

        # 1. Media Stop / Pause / Resume / Skip / Current Track
        media_hint = "video" if re.search(r"\b(?:video|youtube|movie|show)\b", normalized_text, re.IGNORECASE) else None
        if any(self.media_stop_pattern.search(c) for c in candidates):
            return IntentMatch(
                intent="MEDIA_STOP",
                tier="EDGE",
                confidence=1.0,
                params={"media_hint": media_hint} if media_hint else {}
            )
        if any(self.media_pause_pattern.search(c) for c in candidates):
            return IntentMatch(
                intent="MEDIA_PAUSE",
                tier="EDGE",
                confidence=1.0,
                params={"media_hint": media_hint} if media_hint else {}
            )
        if any(self.media_resume_pattern.search(c) for c in candidates):
            return IntentMatch(
                intent="MEDIA_RESUME",
                tier="EDGE",
                confidence=1.0,
                params={"media_hint": media_hint} if media_hint else {}
            )
        if any(self.media_next_pattern.search(c) for c in candidates):
            return IntentMatch(
                intent="MEDIA_NEXT",
                tier="EDGE",
                confidence=1.0,
                params={}
            )
        if any(self.media_prev_pattern.search(c) for c in candidates):
            return IntentMatch(
                intent="MEDIA_PREV",
                tier="EDGE",
                confidence=1.0,
                params={}
            )
        if any(self.current_song_pattern.match(c) for c in candidates):
            return IntentMatch(
                intent="QUERY_CURRENT_TRACK",
                tier="EDGE",
                confidence=1.0,
                params={}
            )

        # Device-targeted media control (e.g. "continue the video I was playing on my tablet", "pause YouTube on my PC")
        for c in candidates:
            dev_med_m = self.device_media_pattern.search(c)
            if dev_med_m:
                act_raw = dev_med_m.group(1).strip().lower()
                hint_raw = (dev_med_m.group(2) or "").strip().lower()
                target_raw = dev_med_m.group(3).strip().lower()
                # Let explicit "play music/this on my <device>" fall through to TRANSFER_PLAYBACK if Spotify transfer was meant
                if act_raw == "play" and hint_raw in ("", "this", "music", "playback", "it"):
                    continue
                act_norm = {
                    "continue": "play",
                    "resume": "play",
                    "unpause": "play",
                    "skip": "next",
                    "prev": "previous",
                }.get(act_raw, act_raw)
                return IntentMatch(
                    intent="DEVICE_MEDIA",
                    tier="EDGE",
                    confidence=1.0,
                    params={"action": act_norm, "target": target_raw, "media_hint": hint_raw}
                )

        # Device playback transfer & PC media (prioritize over generic playback search)
        transfer_m = self.transfer_playback_pattern.match(clean_text)
        if transfer_m:
            dev_target = (transfer_m.group(1) or transfer_m.group(2) or "").strip()
            return IntentMatch(
                intent="TRANSFER_PLAYBACK",
                tier="EDGE",
                confidence=1.0,
                params={"device": dev_target}
            )

        pc_med_m = self.pc_media_pattern.match(clean_text)
        if pc_med_m:
            act = pc_med_m.group(1).strip()
            return IntentMatch(
                intent="PC_MEDIA",
                tier="EDGE",
                confidence=1.0,
                params={"action": act}
            )

        for c in candidates:
            # Direct title mention or command for the primary playlist
            if re.search(r"\bmindless\s+(?:sing\s+along|single[- ]long)\b", c, re.IGNORECASE):
                return IntentMatch(
                    intent="PLAY_PLAYLIST",
                    tier="EDGE",
                    confidence=1.0,
                    params={"name": "Mindless sing along"}
                )

            pl_match = self.play_playlist_pattern.match(c)
            if pl_match:
                pl_target = (pl_match.group(1) or pl_match.group(2) or "").strip()
                if pl_target.lower() in ("make", "me", "may", "my", "a", "the", ""):
                    pl_target = "Mindless sing along"
                else:
                    # Specific Whisper phoneme fix for "mindless sing along"
                    pl_target = re.sub(r"\bmindless\s+single[- ]long\b", "mindless sing along", pl_target, flags=re.IGNORECASE)
                return IntentMatch(
                    intent="PLAY_PLAYLIST",
                    tier="EDGE",
                    confidence=1.0,
                    params={"name": pl_target}
                )

        taste_match = self.media_taste_pattern.match(clean_text)
        if taste_match:
            mood_str = (taste_match.group(1) or "general").lower()
            return IntentMatch(
                intent="PLAY_USER_FAVORITES",
                tier="EDGE",
                confidence=0.99,
                params={"mood": mood_str}
            )

        fav_match = self.media_favorites_pattern.match(clean_text)
        if fav_match:
            return IntentMatch(
                intent="PLAY_USER_FAVORITES",
                tier="EDGE",
                confidence=0.99,
                params={"mood": "general"}
            )

        top_match = self.top_tracks_pattern.match(clean_text)
        if top_match:
            limit_str = top_match.group(1)
            limit_val = int(limit_str) if limit_str else 10
            return IntentMatch(
                intent="GET_TOP_TRACKS",
                tier="EDGE",
                confidence=0.99,
                params={"limit": limit_val, "time_range": "short_term"}
            )

        play_match = self.media_play_pattern.match(clean_text)
        if play_match:
            raw_target = play_match.group(1).strip()
            if not any(w in raw_target.lower() for w in ("servo", "arm", "cartesian", "circle", "drive")):
                return IntentMatch(
                    intent="MEDIA_PLAY",
                    tier="EDGE",
                    confidence=0.98,
                    params={"query": raw_target}
                )

        speaker_only = bool(re.search(r"\b(?:speaker|your|voice|tts|not\s+(?:the\s+)?spotify|jarvis(?:'s)?)\b", normalized_text, re.IGNORECASE))

        vol_match = self.volume_pattern.search(normalized_text)
        if vol_match:
            return IntentMatch(
                intent="SET_VOLUME",
                tier="EDGE",
                confidence=1.0,
                params={"level": int(vol_match.group(1)), "speaker_only": speaker_only}
            )

        if self.volume_max_pattern.search(normalized_text):
            return IntentMatch(
                intent="SET_VOLUME",
                tier="EDGE",
                confidence=1.0,
                params={"level": 100, "speaker_only": speaker_only}
            )

        vol_up_match = self.volume_up_pattern.search(normalized_text)
        if vol_up_match:
            delta = int(vol_up_match.group(1)) if vol_up_match.group(1) else 15
            return IntentMatch(
                intent="VOLUME_UP",
                tier="EDGE",
                confidence=1.0,
                params={"delta": delta, "speaker_only": speaker_only}
            )

        vol_down_match = self.volume_down_pattern.search(normalized_text)
        if vol_down_match:
            delta = int(vol_down_match.group(1)) if vol_down_match.group(1) else 15
            return IntentMatch(
                intent="VOLUME_DOWN",
                tier="EDGE",
                confidence=1.0,
                params={"delta": delta, "speaker_only": speaker_only}
            )

        # 2. Emergency Stop (Highest Priority for hardware safety)
        if self.stop_pattern.search(clean_text):
            return IntentMatch(
                intent="EMERGENCY_STOP",
                tier="EDGE",
                confidence=1.0,
                params={}
            )

        # 3. Servo Actuation (only when explicitly mentioning servo/joint/channel/motor or degrees — never hijack Cartesian axis/position moves)
        if not any(c_cue in clean_text.lower() for c_cue in ("axis", "position", "centimeter", "cm", "straight line", "forward", "backward", "left", "right", "upward", "downward")) or "servo" in clean_text.lower():
            servo_match = self.servo_pattern.search(clean_text)
            if servo_match:
                channel_str = servo_match.group(1) if servo_match.group(1) is not None else servo_match.group(3)
                angle_str = servo_match.group(2) if servo_match.group(2) is not None else servo_match.group(4)
                channel = int(channel_str) if channel_str is not None else 0
                angle = float(angle_str)
                return IntentMatch(
                    intent="SET_SERVO_ANGLE",
                    tier="EDGE",
                    confidence=1.0,
                    params={"channel": channel, "angle": angle}
                )

        # 3b. Gripper Actuation
        grip_match = self.gripper_pattern.search(clean_text)
        if grip_match:
            action = (grip_match.group(1) or grip_match.group(2) or "open").lower()
            state = action in ("open", "release")
            return IntentMatch(
                intent="SET_GRIPPER",
                tier="EDGE",
                confidence=1.0,
                params={"state": state, "action": action}
            )

        # 3b2. Full Webots Simulation Reset
        if any(self.reset_simulation_pattern.match(c) for c in candidates):
            return IntentMatch(
                intent="RESET_SIMULATION",
                tier="EDGE",
                confidence=1.0,
                params={}
            )

        # 3b3. Deterministic Directional Relative Arm Move ("move forward 10 cm [in a straight line]")
        for c in candidates:
            rel_m = self.relative_move_pattern.match(c)
            if rel_m:
                lin_pre, dir1, dist1, dist2, dir2, lin_post = rel_m.groups()
                direction = (dir1 or dir2 or "").lower()
                dist_cm = float(dist1 or dist2 or 0.0)
                linear = bool(lin_pre or lin_post)
                dx = dy = dz = 0.0
                if direction in ("forward", "forwards", "ahead"):
                    dx = dist_cm
                elif direction in ("backward", "backwards", "back"):
                    dx = -dist_cm
                elif direction == "left":
                    dy = dist_cm
                elif direction == "right":
                    dy = -dist_cm
                elif direction in ("up", "upward", "upwards"):
                    dz = dist_cm
                elif direction in ("down", "downward", "downwards"):
                    dz = -dist_cm
                return IntentMatch(
                    intent="MOVE_RELATIVE",
                    tier="EDGE",
                    confidence=1.0,
                    params={"x": dx, "y": dy, "z": dz, "direction": direction, "distance_cm": dist_cm, "linear": linear}
                )

        # 3c. Cartesian Positioning
        if clean_text.lower() in ("move to origin", "move to home", "home", "origin", "go home", "return arm to home position", "return to home", "arm to home"):
            return IntentMatch(
                intent="MOVE_CARTESIAN",
                tier="EDGE",
                confidence=1.0,
                params={"x": 41.0, "y": 0.0, "z": 52.2}
            )

        cart_match = self.cartesian_pattern.search(clean_text)
        if cart_match:
            g1, g2, g3, g4, g5, g6 = cart_match.groups()
            if g1 is not None:
                x = float(g1)
                y = float(g2) if g2 is not None else 15.0
                z = float(g3) if g3 is not None else 10.0
            elif g4 is not None:
                x = float(g4)
                y = float(g5)
                z = float(g6) if g6 is not None else 10.0
            else:
                x, y, z = 20.0, 15.0, 10.0
            return IntentMatch(
                intent="MOVE_CARTESIAN",
                tier="EDGE",
                confidence=1.0,
                params={"x": x, "y": y, "z": z}
            )

        # 4. System Health & Diagnostics
        if self.health_pattern.search(clean_text):
            return IntentMatch(
                intent="QUERY_HEALTH",
                tier="EDGE",
                confidence=0.95,
                params={}
            )

        # 5. Serial Log Inspection
        if self.logs_pattern.search(clean_text):
            return IntentMatch(
                intent="QUERY_LOGS",
                tier="EDGE",
                confidence=0.90,
                params={"lines": 5}
            )

        # 6. Speaker Clock, Date & Timers
        if self.time_pattern.search(clean_text):
            return IntentMatch(
                intent="GET_TIME",
                tier="EDGE",
                confidence=1.0,
                params={}
            )
        if self.date_pattern.search(clean_text):
            return IntentMatch(
                intent="GET_DATE",
                tier="EDGE",
                confidence=1.0,
                params={}
            )
        if self.timers_pattern.search(clean_text):
            return IntentMatch(
                intent="CHECK_TIMERS",
                tier="EDGE",
                confidence=0.95,
                params={}
            )
        set_tm = self.set_timer_pattern.match(clean_text)
        if set_tm:
            num = int(set_tm.group(1) or set_tm.group(3))
            unit = (set_tm.group(2) or set_tm.group(4) or "minutes").lower()
            multiplier = 60
            if "sec" in unit:
                multiplier = 1
            elif "hour" in unit:
                multiplier = 3600
            return IntentMatch(
                intent="SET_TIMER",
                tier="EDGE",
                confidence=1.0,
                params={"duration_seconds": num * multiplier, "label": f"{num} {unit}"}
            )
        if self.stop_timer_pattern.match(clean_text):
            return IntentMatch(
                intent="STOP_TIMER",
                tier="EDGE",
                confidence=1.0,
                params={}
            )
        if self.calendar_summary_pattern.search(clean_text):
            return IntentMatch(
                intent="CHECK_CALENDAR",
                tier="EDGE",
                confidence=0.95,
                params={"date": "today"}
            )
        if self.test_pattern.search(clean_text):
            return IntentMatch(
                intent="SYSTEM_PING",
                tier="EDGE",
                confidence=1.0,
                params={}
            )
        if self.greeting_pattern.search(clean_text):
            return IntentMatch(
                intent="SYSTEM_GREETING",
                tier="EDGE",
                confidence=1.0,
                params={}
            )

        # 7. KDE Connect & PC Workstation Controls
        ring_m = self.ring_device_pattern.match(clean_text)
        if ring_m:
            target = ring_m.group(1).strip()
            return IntentMatch(
                intent="RING_DEVICE",
                tier="EDGE",
                confidence=1.0,
                params={"target": target}
            )

        if self.lock_pc_pattern.match(clean_text):
            return IntentMatch(
                intent="LOCK_PC",
                tier="EDGE",
                confidence=1.0,
                params={}
            )

        if any(self.list_media_players_pattern.match(c) for c in candidates):
            return IntentMatch(
                intent="LIST_MEDIA_PLAYERS",
                tier="EDGE",
                confidence=1.0,
                params={}
            )

        if self.list_devices_pattern.match(clean_text):
            return IntentMatch(
                intent="LIST_DEVICES",
                tier="EDGE",
                confidence=1.0,
                params={}
            )

        # No deterministic rule matched -> requires Tier 2 (LAN LLM) or Tier 3 (Cloud)
        return None
