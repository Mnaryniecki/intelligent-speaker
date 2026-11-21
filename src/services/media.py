"""
Media Player Service for Autonomous Intelligent Speaker.
Integrates SpotifyService backend (with phonetic artist normalization & radio generation)
and AirPlayService backend (Shairport-Sync via MPRIS / D-Bus),
providing unified multi-source playback controls for the smart speaker.
"""

from typing import Dict, Any, Optional
from .spotify_service import SpotifyService
from .airplay_service import AirPlayService


class MediaService:
    """Manages audio playback state and audio controls across Spotify and AirPlay."""

    def __init__(
        self,
        initial_volume: int = 70,
        spotify: Optional[SpotifyService] = None,
        airplay: Optional[AirPlayService] = None
    ):
        self.spotify = spotify if spotify is not None else SpotifyService()
        self.airplay = airplay if airplay is not None else AirPlayService()
        self.volume = max(0, min(100, initial_volume))
        self.spotify.volume = self.volume

    @property
    def status(self) -> str:
        if self.airplay.is_available():
            if self.airplay.is_playing():
                return "PLAYING"
            if self.airplay.has_stream():
                return "PAUSED"
        return self.spotify.status

    @property
    def current_track(self) -> Optional[str]:
        if self.airplay.is_available() and self.airplay.has_stream():
            meta = self.airplay.get_metadata()
            if meta.get("track"):
                return meta["track"]
        return self.spotify.current_track

    @property
    def artist(self) -> Optional[str]:
        if self.airplay.is_available() and self.airplay.has_stream():
            meta = self.airplay.get_metadata()
            if meta.get("artist"):
                return meta["artist"]
        return self.spotify.current_artist

    def play(self, query: str = "Daily Ambient Radio") -> Dict[str, Any]:
        """Start or change audio playback (unpausing active AirPlay stream if generic query or matching current song)."""
        clean_q = query.strip().lower() if query else ""
        if clean_q in ("", "the music", "music", "song", "a song", "some music", "audio", "playback") and self.airplay.is_available() and self.airplay.has_stream():
            return self.airplay.resume()

        # If query matches the currently loaded AirPlay track, resume AirPlay
        if self.airplay.is_available() and self.airplay.has_stream():
            meta = self.airplay.get_metadata()
            track = (meta.get("track") or "").lower()
            if track and (track in clean_q or clean_q in track):
                return self.airplay.resume()

        # If Spotify is rate limited and AirPlay is connected, resume AirPlay instead of failing
        if self.airplay.is_available() and self.airplay.has_stream() and self.spotify.is_rate_limited:
            return self.airplay.resume()

        return self.spotify.play(query)

    def play_playlist(self, name: str) -> Dict[str, Any]:
        """Play a specific Spotify playlist by name."""
        return self.spotify.play_playlist(name)

    def pause(self) -> Dict[str, Any]:
        """Pause currently playing audio (prioritizing active stream)."""
        if self.airplay.is_available() and (self.airplay.is_playing() or self.airplay.has_stream()):
            res = self.airplay.pause()
            try:
                if self.spotify.status == "PLAYING":
                    self.spotify.pause()
            except Exception:
                pass
            return res
        return self.spotify.pause()

    def resume(self) -> Dict[str, Any]:
        """Resume paused audio."""
        if self.airplay.is_available() and self.airplay.has_stream():
            return self.airplay.resume()
        return self.spotify.resume()

    def stop(self) -> Dict[str, Any]:
        """Stop audio playback."""
        if self.airplay.is_available() and self.airplay.has_stream():
            try:
                res = self.airplay.stop()
                try:
                    if self.spotify.status == "PLAYING":
                        self.spotify.stop()
                except Exception:
                    pass
                return res
            except Exception:
                pass
        return self.spotify.stop()

    def next_track(self) -> Dict[str, Any]:
        """Skip to next audio track."""
        if self.airplay.is_available() and self.airplay.has_stream():
            return self.airplay.next_track()
        return self.spotify.next_track()

    def previous_track(self) -> Dict[str, Any]:
        """Return to previous audio track."""
        if self.airplay.is_available() and self.airplay.has_stream():
            return self.airplay.previous_track()
        return self.spotify.previous_track()

    def set_volume(self, level: int) -> Dict[str, Any]:
        """Set playback volume (0-100%)."""
        self.volume = max(0, min(100, int(level)))
        return self.spotify.set_volume(self.volume)

    def get_status(self) -> Dict[str, Any]:
        """Retrieve current media playback summary."""
        if self.airplay.is_available() and self.airplay.has_stream():
            is_play = self.airplay.is_playing()
            meta = self.airplay.get_metadata()
            return {
                "status": "PLAYING" if is_play else "PAUSED",
                "current_track": meta.get("track") or "AirPlay Stream",
                "current_artist": meta.get("artist") or "Apple Device",
                "device": "AirPlay",
                "is_radio": False,
                "volume": self.volume,
                "is_spotify_connected": self.spotify.is_authenticated,
                "mode": "airplay"
            }
        return self.spotify.get_status()

    def get_current_playback_info(self) -> Dict[str, Any]:
        """Retrieve detailed live playback telemetry and status message."""
        if self.airplay.is_available() and self.airplay.has_stream():
            meta = self.airplay.get_metadata()
            track = meta.get("track") or "AirPlay Stream"
            artist = meta.get("artist") or "Apple Device"
            is_play = self.airplay.is_playing()
            msg = (
                f"Currently playing '{track}' by {artist} on AirPlay."
                if is_play
                else f"Playback is currently paused on '{track}' by {artist} on AirPlay."
            )
            return {
                "is_playing": is_play,
                "track": track,
                "artist": artist,
                "device": "AirPlay",
                "status": "PLAYING" if is_play else "PAUSED",
                "message": msg
            }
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
