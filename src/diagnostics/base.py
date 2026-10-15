"""
Abstract Base Class for Diagnostic Telemetry Monitoring.
Defines interface for reading health status from the ESP32-C3 RTOS co-processor.
"""

from abc import ABC, abstractmethod
from typing import Dict, Any, List


class BaseDiagnosticMonitor(ABC):
    """Abstract interface for reading serial telemetry and system health."""

    @abstractmethod
    def read_telemetry(self) -> Dict[str, Any]:
        """Read and parse the latest telemetry frame from the co-processor."""
        pass

    @abstractmethod
    def get_recent_logs(self, max_lines: int = 10) -> List[str]:
        """Fetch recent diagnostic raw log lines for analysis."""
        pass

    @abstractmethod
    def get_health_summary(self) -> str:
        """Return a human-readable / TTS-ready health status sentence."""
        pass
