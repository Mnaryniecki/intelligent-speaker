"""
Media Player Service for Autonomous Intelligent Speaker.
Simulates local playback state, volume management, and track navigation.
"""

from typing import Dict, Any, Optional


class MediaService:
    """Manages audio playback state and audio controls for the smart speaker."""

    def __init__(self, initial_volume: int = 70):
        self.status = "STOPPED"  # "STOPPED", "PLAYING", "PAUSED"
        self.current_track: Optional[str] = None
        self.artist: Optional[str] = None
        self.volume = max(0, min(100, initial_volume))

    def play(self, query: str = "Daily Ambient Radio") -> Dict[str, Any]:
        """Start or change audio playback."""
        self.status = "PLAYING"
        self.current_track = query.strip() or "Daily Ambient Radio"
        self.artist = "Local Stream"
        return {
            "success": True,
            "status": self.status,
            "track": self.current_track,
            "volume": self.volume,
            "message": f"Now playing: {self.current_track} at {self.volume}% volume."
        }

    def pause(self) -> Dict[str, Any]:
        """Pause currently playing audio."""
        if self.status == "PLAYING":
            self.status = "PAUSED"
            return {
                "success": True,
                "status": self.status,
                "message": f"Paused playback of '{self.current_track}'."
            }
        return {
            "success": False,
            "status": self.status,
            "message": "No active playback to pause."
        }

    def resume(self) -> Dict[str, Any]:
        """Resume paused audio."""
        if self.status == "PAUSED":
            self.status = "PLAYING"
            return {
                "success": True,
                "status": self.status,
                "message": f"Resumed playback of '{self.current_track}'."
            }
        elif self.status == "STOPPED" and self.current_track:
            self.status = "PLAYING"
            return {
                "success": True,
                "status": self.status,
                "message": f"Playing '{self.current_track}'."
            }
        return {
            "success": False,
            "status": self.status,
            "message": "No paused track to resume."
        }

    def stop(self) -> Dict[str, Any]:
        """Stop audio playback."""
        self.status = "STOPPED"
        return {
            "success": True,
            "status": self.status,
            "message": "Audio playback stopped."
        }

    def set_volume(self, level: int) -> Dict[str, Any]:
        """Set playback volume (0-100%)."""
        self.volume = max(0, min(100, int(level)))
        return {
            "success": True,
            "volume": self.volume,
            "message": f"Volume set to {self.volume}%."
        }

    def get_status(self) -> Dict[str, Any]:
        """Retrieve current media playback summary."""
        return {
            "status": self.status,
            "current_track": self.current_track,
            "volume": self.volume
        }
