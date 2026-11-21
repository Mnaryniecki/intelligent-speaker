"""
Unified Query Envelope & Data Contracts for the Autonomous Voice Assistant.
Records microsecond latency breakdown and resource metrics across all 3 tiers.
"""

from dataclasses import dataclass, asdict
from typing import Optional, Dict, Any
import time
import uuid


@dataclass
class QueryContext:
    query_id: str
    raw_audio_path: Optional[str] = None
    transcription: str = ""
    selected_tier: str = "EDGE"          # "EDGE", "LAN", "CLOUD"
    routing_reason: str = "UNINITIALIZED" # "DETERMINISTIC_INTENT", "REASONING_REQUIRED", "FALLBACK"
    execution_success: bool = False
    response_text: str = ""
    action_dispatched: Optional[str] = None
    actuator_state: Optional[str] = None
    end_conversation: bool = False
    
    # Timing breakdown (in milliseconds)
    stt_latency_ms: float = 0.0
    routing_latency_ms: float = 0.0
    inference_latency_ms: float = 0.0
    tts_latency_ms: float = 0.0
    total_latency_ms: float = 0.0
    
    # Hardware metrics
    cpu_percent: float = 0.0
    ram_mb: float = 0.0
    
    # Additional metadata
    metadata: Optional[Dict[str, Any]] = None

    @classmethod
    def create(cls, transcription: str = "", raw_audio_path: Optional[str] = None) -> "QueryContext":
        """Factory method to instantiate a new QueryContext with a unique UUID."""
        return cls(
            query_id=str(uuid.uuid4())[:8],
            transcription=transcription,
            raw_audio_path=raw_audio_path,
        )

    def to_dict(self) -> Dict[str, Any]:
        """Convert QueryContext to a plain dictionary for JSON logging and benchmarks."""
        return asdict(self)
