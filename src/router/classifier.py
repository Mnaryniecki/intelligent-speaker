"""
Deterministic Intent Classifier (Tier 1 Edge Decision Engine).
Parses imperative HRI commands, actuator triggers, and diagnostic requests via compiled regex.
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


class DeterministicClassifier:
    """Compiled regex pattern matcher for immediate on-device robot commands."""

    def __init__(self):
        # Compiled patterns for zero-latency runtime evaluation
        self.servo_pattern = re.compile(
            r"(?:turn|rotate|move|set)\s+(?:(?:the\s+)?servo\s*(?:channel\s*)?(\d+)?\s+)?(?:to\s+)?(\d+(?:\.\d+)?)\s*(?:deg|degrees)?",
            re.IGNORECASE
        )
        self.stop_pattern = re.compile(
            r"(?:emergency\s+stop|halt(?:\s+all)?|kill\s+power|stop(?:\s+now)?|freeze)",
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

    def classify(self, text: str) -> Optional[IntentMatch]:
        clean_text = text.strip()
        if not clean_text:
            return None

        # 1. Emergency Stop (Highest Priority)
        if self.stop_pattern.search(clean_text):
            return IntentMatch(
                intent="EMERGENCY_STOP",
                tier="EDGE",
                confidence=1.0,
                params={}
            )

        # 2. Servo Actuation
        servo_match = self.servo_pattern.search(clean_text)
        if servo_match:
            channel_str, angle_str = servo_match.groups()
            channel = int(channel_str) if channel_str is not None else 0
            angle = float(angle_str)
            return IntentMatch(
                intent="SET_SERVO_ANGLE",
                tier="EDGE",
                confidence=1.0,
                params={"channel": channel, "angle": angle}
            )

        # 3. System Health & Battery
        if self.health_pattern.search(clean_text):
            return IntentMatch(
                intent="QUERY_HEALTH",
                tier="EDGE",
                confidence=0.95,
                params={}
            )

        # 4. Serial Log Inspection
        if self.logs_pattern.search(clean_text):
            return IntentMatch(
                intent="QUERY_LOGS",
                tier="EDGE",
                confidence=0.90,
                params={"lines": 5}
            )

        # No deterministic rule matched -> requires Tier 2 (LAN LLM) or Tier 3 (Cloud)
        return None
