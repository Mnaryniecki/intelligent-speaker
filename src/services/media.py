"""
Media Player Service for Autonomous Intelligent Speaker.
Integrates SpotifyService backend (with phonetic artist normalization & radio generation)
and provides unified playback controls for the smart speaker.
"""

from typing import Dict, Any, Optional
from .spotify_service import SpotifyService


class MediaService:
    """Manages audio playback state and audio controls for the smart speaker."""

    def __init__(self, initial_volume: int = 70, spotify: Optional[SpotifyService] = None):
        self.spotify = spotify if spotify is not None else SpotifyService()
        self.volume = max(0, min(100, initial_volume))
        self.spotify.volume = self.volume

    @property
    def status(self) -> str:
        return self.spotify.status

    @property
    def current_track(self) -> Optional[str]:
        return self.spotify.current_track

    @property
    def artist(self) -> Optional[str]:
        return self.spotify.current_artist

    def play(self, query: str = "Daily Ambient Radio") -> Dict[str, Any]:
        """Start or change audio playback (dispatches to Spotify backend with radio detection)."""
        return self.spotify.play(query)

    def play_playlist(self, name: str) -> Dict[str, Any]:
        """Play a specific Spotify playlist by name."""
        return self.spotify.play_playlist(name)

    def pause(self) -> Dict[str, Any]:
        """Pause currently playing audio."""
        return self.spotify.pause()

    def resume(self) -> Dict[str, Any]:
        """Resume paused audio."""
        return self.spotify.resume()

    def stop(self) -> Dict[str, Any]:
        """Stop audio playback."""
        return self.spotify.stop()

    def next_track(self) -> Dict[str, Any]:
        """Skip to next audio track."""
        return self.spotify.next_track()

    def previous_track(self) -> Dict[str, Any]:
        """Return to previous audio track."""
        return self.spotify.previous_track()

    def set_volume(self, level: int) -> Dict[str, Any]:
        """Set playback volume (0-100%)."""
        self.volume = max(0, min(100, int(level)))
        return self.spotify.set_volume(self.volume)

    def get_status(self) -> Dict[str, Any]:
        """Retrieve current media playback summary."""
        return self.spotify.get_status()

    def get_current_playback_info(self) -> Dict[str, Any]:
        """Retrieve detailed live playback telemetry and status message."""
        return self.spotify.get_current_playback_info()

    def play_user_favorites(self, mood: Optional[str] = "general") -> Dict[str, Any]:
        """Play music tailored to user listening history and mood."""
        return self.spotify.play_user_favorites(mood=mood)

    def sync_user_taste(self, force: bool = False) -> Dict[str, Any]:
        """Synchronize user Spotify listening history."""
        return self.spotify.sync_user_taste(force=force)

    def get_taste_summary(self) -> str:
        """Get concise summary of user musical taste for prompts."""
        return self.spotify.get_taste_summary()

    def get_top_tracks(self, limit: int = 10, time_range: str = "short_term") -> Dict[str, Any]:
        """Retrieve user top tracks."""
        return self.spotify.get_top_tracks(limit=limit, time_range=time_range)
