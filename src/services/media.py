"""
Media Player Service for Autonomous Intelligent Speaker.
Integrates SpotifyService backend (with phonetic artist normalization & radio generation)
and AirPlayService backend (Shairport-Sync via MPRIS / D-Bus),
providing unified multi-source playback controls for the smart speaker.
"""

from typing import Dict, Any, Optional
from .spotify_service import SpotifyService
from .airplay_service import AirPlayService
from .pi_spotify_web import PiSpotifyWebService


class MediaService:
    """Manages audio playback state and audio controls across Spotify, Pi Web Player, AirPlay, and PC/KDE Connect."""

    def __init__(
        self,
        initial_volume: int = 70,
        spotify: Optional[SpotifyService] = None,
        airplay: Optional[AirPlayService] = None,
        device: Optional[Any] = None,
        pi_spotify: Optional[PiSpotifyWebService] = None,
    ):
        self.spotify = spotify if spotify is not None else SpotifyService()
        self.airplay = airplay if airplay is not None else AirPlayService()
        self.pi_spotify = pi_spotify if pi_spotify is not None else PiSpotifyWebService()
        if device is not None:
            self.device = device
        else:
            try:
                from .device_control import DeviceControlService
                self.device = DeviceControlService()
            except Exception:
                self.device = None
        self.volume = max(0, min(100, initial_volume))
        self.spotify.volume = self.volume
        try:
            from src.audio.tts import set_tts_volume
            set_tts_volume(self.volume)
        except Exception:
            pass

    @property
    def status(self) -> str:
        pi_sp = self.pi_spotify.get_state()
        if pi_sp.get("status") == "PLAYING":
            return "PLAYING"
        if self.airplay.is_available() and self.airplay.is_playing():
            return "PLAYING"
        if self.spotify.status == "PLAYING":
            return "PLAYING"
        if hasattr(self, "device") and self.device:
            try:
                pc_info = self.device.get_pc_media_info()
                if pc_info.get("is_playing"):
                    return "PLAYING"
            except Exception:
                pass
        if pi_sp.get("status") == "PAUSED":
            return "PAUSED"
        if self.airplay.is_available() and self.airplay.has_stream():
            return "PAUSED"
        return self.spotify.status

    @property
    def current_track(self) -> Optional[str]:
        pi_sp = self.pi_spotify.get_state()
        if pi_sp.get("track") and pi_sp.get("status") in ("PLAYING", "PAUSED"):
            return pi_sp["track"]
        if self.airplay.is_available() and self.airplay.has_stream():
            meta = self.airplay.get_metadata()
            if meta.get("track"):
                return meta["track"]
        if hasattr(self, "device") and self.device:
            try:
                pc_info = self.device.get_pc_media_info()
                if pc_info.get("track"):
                    return pc_info["track"]
            except Exception:
                pass
        return self.spotify.current_track

    @property
    def artist(self) -> Optional[str]:
        pi_sp = self.pi_spotify.get_state()
        if pi_sp.get("artist") and pi_sp.get("status") in ("PLAYING", "PAUSED"):
            return pi_sp["artist"]
        if self.airplay.is_available() and self.airplay.has_stream():
            meta = self.airplay.get_metadata()
            if meta.get("artist"):
                return meta["artist"]
        if hasattr(self, "device") and self.device:
            try:
                pc_info = self.device.get_pc_media_info()
                if pc_info.get("artist"):
                    return pc_info["artist"]
            except Exception:
                pass
        return self.spotify.current_artist

    def play(self, query: str = "Daily Ambient Radio") -> Dict[str, Any]:
        """Start or change audio playback (unpausing active AirPlay stream or falling back to PC/KDE Connect if Spotify API is rate-limited)."""
        clean_q = query.strip().lower() if query else ""
        is_generic = clean_q in ("", "the music", "music", "song", "a song", "some music", "audio", "playback", "play")

        if is_generic and self.airplay.is_available() and self.airplay.has_stream():
            return self.airplay.resume()

        # If query matches the currently loaded AirPlay track, resume AirPlay
        if self.airplay.is_available() and self.airplay.has_stream():
            meta = self.airplay.get_metadata()
            track = (meta.get("track") or "").lower()
            if track and (track in clean_q or clean_q in track):
                return self.airplay.resume()

        # If Spotify is rate-limited (HTTP 429), fall back to AirPlay or PC/KDE Connect playerctl
        if self.spotify.is_rate_limited:
            if self.airplay.is_available() and self.airplay.has_stream():
                return self.airplay.resume()
            if hasattr(self, "device") and self.device:
                pc_res = self.device.pc_media_action("play")
                if pc_res.get("success"):
                    return pc_res
            return {"success": False, "message": "Spotify API is on cooldown and no PC media player is available."}

        res = self.spotify.play(query)
        # If live Spotify Web API failed (e.g. 403 Restriction violated / 404), fall back to AirPlay or PC/KDE Connect
        if self.spotify.is_authenticated and res.get("mode") in ("mock_fallback", "spotify_error"):
            if self.airplay.is_available() and self.airplay.has_stream():
                return self.airplay.resume()
            if hasattr(self, "device") and self.device:
                pc_res = self.device.pc_media_action("play")
                if pc_res.get("success"):
                    return pc_res
                kde_res = self.device.kdeconnect_media_action("play", media_hint="music")
                if kde_res.get("success"):
                    return kde_res
        return res

    def play_playlist(self, name: str) -> Dict[str, Any]:
        """Play a specific Spotify playlist by name."""
        return self.spotify.play_playlist(name)

    def pause(self, media_hint: Optional[str] = None) -> Dict[str, Any]:
        """Pause currently playing audio/video across AirPlay, Spotify, PC players, and KDE Connect devices."""
        if media_hint == "video" and hasattr(self, "device") and self.device:
            kde_res = self.device.kdeconnect_media_action("pause", media_hint="video")
            try:
                self.device.pc_media_action("pause", player="all")
            except Exception:
                pass
            if kde_res.get("success"):
                return kde_res
            return {"success": True, "message": "Paused video playback across PC and connected devices."}

        # 0. Standalone Pi Spotify Web Player (instant ~15ms pause via local CDP!)
        pi_sp_paused = False
        try:
            if self.pi_spotify.is_playing():
                pi_sp_res = self.pi_spotify.pause()
                pi_sp_paused = bool(pi_sp_res.get("success"))
        except Exception:
            pass

        # 1. Universal pause across PC workstation players (Spotify, YouTube, browser videos) and KDE Connect
        if hasattr(self, "device") and self.device:
            try:
                self.device.pc_media_action("pause", player="all")
            except Exception:
                pass

        # 2. AirPlay
        if self.airplay.is_available() and (self.airplay.is_playing() or self.airplay.has_stream()):
            res = self.airplay.pause()
            try:
                if self.spotify.status == "PLAYING":
                    self.spotify.pause()
            except Exception:
                pass
            return {"success": True, "message": "Paused playback across speaker, PC, and connected devices."}

        # 3. Spotify Web API
        try:
            if self.spotify.status == "PLAYING":
                self.spotify.pause()
        except Exception:
            pass

        if pi_sp_paused:
            return {"success": True, "message": "Paused Spotify playback on the TV."}
        return {"success": True, "message": "Paused playback across PC players and connected devices."}

    def resume(self, media_hint: Optional[str] = None) -> Dict[str, Any]:
        """Resume paused audio/video across Pi Spotify Web Player, AirPlay, Spotify, or PC Workstation / KDE Connect."""
        # 0. Video-targeted resume bypasses Spotify and targets PC active video / KDE Connect (e.g. Firefox or YouTube ReVanced)
        if media_hint == "video" and hasattr(self, "device") and self.device:
            pc_res = self.device.pc_media_action("play")
            if pc_res.get("success"):
                return pc_res
            kde_res = self.device.kdeconnect_media_action("play", media_hint="video")
            if kde_res.get("success"):
                return kde_res
            return {"success": False, "message": "No active video player found on PC or tablet."}

        # 0b. Standalone Pi Spotify Web Player
        try:
            if self.pi_spotify.has_track():
                pi_res = self.pi_spotify.resume()
                if pi_res.get("success"):
                    return pi_res
        except Exception:
            pass

        # 1. AirPlay
        if self.airplay.is_available() and self.airplay.has_stream():
            return self.airplay.resume()

        # 2. Spotify Web API / Local Mock (if not rate limited)
        if not self.spotify.is_rate_limited:
            try:
                res = self.spotify.resume()
                if res.get("success"):
                    return res
            except Exception:
                pass

        # 3. PC Workstation (playerctl) & KDE Connect fallback (bypasses Spotify 404/429)
        if hasattr(self, "device") and self.device:
            try:
                pc_res = self.device.pc_media_action("play")
                if pc_res.get("success"):
                    return pc_res
            except Exception:
                pass
            try:
                kde_res = self.device.kdeconnect_media_action("play")
                if kde_res.get("success"):
                    return kde_res
            except Exception:
                pass

        return {"success": False, "message": "No active media player found to resume."} if self.spotify.is_authenticated else self.spotify.resume()

    def stop(self, media_hint: Optional[str] = None) -> Dict[str, Any]:
        """Stop audio/video playback across AirPlay, Spotify, PC players, and KDE Connect devices."""
        if media_hint == "video" and hasattr(self, "device") and self.device:
            kde_res = self.device.kdeconnect_media_action("stop", media_hint="video")
            try:
                self.device.pc_media_action("stop", player="all")
            except Exception:
                pass
            if kde_res.get("success"):
                return kde_res
            return {"success": True, "message": "Stopped video playback across PC and connected devices."}
        # 0. Standalone Pi Spotify Web Player
        try:
            if self.pi_spotify.is_playing():
                self.pi_spotify.pause()
        except Exception:
            pass

        # 1. Stop PC players and KDE Connect devices
        if hasattr(self, "device") and self.device:
            try:
                self.device.pc_media_action("stop", player="all")
            except Exception:
                pass

        # 2. AirPlay
        if self.airplay.is_available() and self.airplay.has_stream():
            try:
                self.airplay.stop()
            except Exception:
                pass
            try:
                if self.spotify.status == "PLAYING":
                    self.spotify.stop()
            except Exception:
                pass
            return {"success": True, "message": "Audio playback stopped across all sources."}

        # 3. Spotify
        try:
            if self.spotify.status == "PLAYING":
                self.spotify.stop()
        except Exception:
            pass

        return {"success": True, "message": "Audio playback stopped across all sources."}

    def next_track(self) -> Dict[str, Any]:
        """Skip to next audio track across Pi Spotify Web Player, AirPlay, Spotify, or PC/KDE Connect."""
        try:
            if self.pi_spotify.has_track():
                pi_res = self.pi_spotify.next_track()
                if pi_res.get("success"):
                    return pi_res
        except Exception:
            pass
        if self.airplay.is_available() and self.airplay.has_stream():
            return self.airplay.next_track()
        if self.spotify.is_authenticated and not self.spotify.is_rate_limited and self.spotify.status == "PLAYING":
            return self.spotify.next_track()
        if hasattr(self, "device") and self.device:
            return self.device.pc_media_action("next")
        return self.spotify.next_track()

    def previous_track(self) -> Dict[str, Any]:
        """Return to previous audio track across Pi Spotify Web Player, AirPlay, Spotify, or PC/KDE Connect."""
        try:
            if self.pi_spotify.has_track():
                pi_res = self.pi_spotify.previous_track()
                if pi_res.get("success"):
                    return pi_res
        except Exception:
            pass
        if self.airplay.is_available() and self.airplay.has_stream():
            return self.airplay.previous_track()
        if self.spotify.is_authenticated and not self.spotify.is_rate_limited and self.spotify.status == "PLAYING":
            return self.spotify.previous_track()
        if hasattr(self, "device") and self.device:
            return self.device.pc_media_action("previous")
        return self.spotify.previous_track()

    def set_volume(self, level: int, speaker_only: bool = False) -> Dict[str, Any]:
        """Set speaker volume (0-100%). When speaker_only=True, adjusts only Jarvis's TTS speaker gain without touching Spotify."""
        self.volume = max(0, min(100, int(level)))

        # 1. Update Jarvis's own TTS speaker gain immediately
        try:
            from src.audio.tts import set_tts_volume
            set_tts_volume(self.volume)
        except Exception:
            pass

        if speaker_only:
            return {
                "success": True,
                "volume": self.volume,
                "speaker_only": True,
                "message": f"Speaker volume set to {self.volume}%."
            }

        self.spotify.volume = self.volume

        # 2. Update AirPlay software volume if an active stream is present
        if self.airplay.is_available() and self.airplay.has_stream():
            try:
                self.airplay.set_volume_percent(self.volume)
            except Exception:
                pass

        # 3. Update Spotify playback volume (skip cloud API call if currently rate-limited)
        if not self.spotify.is_rate_limited:
            try:
                self.spotify.set_volume(self.volume)
            except Exception:
                pass

        return {
            "success": True,
            "volume": self.volume,
            "message": f"Volume set to {self.volume}%."
        }

    def adjust_volume(self, delta: int, speaker_only: bool = False) -> Dict[str, Any]:
        """Adjust speaker volume relatively by delta percentage points (e.g. +15 or -15)."""
        return self.set_volume(self.volume + int(delta), speaker_only=speaker_only)

    def get_status(self) -> Dict[str, Any]:
        """Retrieve current media playback summary."""
        pi_sp = self.pi_spotify.get_state()
        if pi_sp.get("available") and pi_sp.get("track") and pi_sp.get("status") in ("PLAYING", "PAUSED"):
            return {
                "status": pi_sp["status"],
                "current_track": pi_sp["track"],
                "current_artist": pi_sp.get("artist") or "Spotify",
                "device": "TV (Spotify Web)",
                "is_radio": False,
                "volume": self.volume,
                "is_spotify_connected": True,
                "mode": "pi_spotify_web",
                "position_ms": pi_sp.get("position_ms"),
                "duration_ms": pi_sp.get("duration_ms"),
                "art_url": pi_sp.get("art_url"),
                "position_updated_at": pi_sp.get("position_updated_at"),
            }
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
        if hasattr(self, "device") and self.device:
            try:
                pc_info = self.device.get_pc_media_info()
                if pc_info.get("track"):
                    return {
                        "status": pc_info.get("status", "STOPPED"),
                        "current_track": pc_info.get("track"),
                        "current_artist": pc_info.get("artist"),
                        "device": f"PC ({pc_info.get('player', 'Media')})",
                        "is_radio": False,
                        "volume": self.volume,
                        "is_spotify_connected": self.spotify.is_authenticated,
                        "mode": "mpris"
                    }
            except Exception:
                pass
        return self.spotify.get_status()

    def get_current_playback_info(self) -> Dict[str, Any]:
        """Retrieve detailed live playback telemetry and status message."""
        pi_sp = self.pi_spotify.get_state()
        if pi_sp.get("available") and pi_sp.get("track") and pi_sp.get("status") in ("PLAYING", "PAUSED"):
            track = pi_sp["track"]
            artist = pi_sp.get("artist") or "Spotify"
            is_play = pi_sp["status"] == "PLAYING"
            msg = (
                f"Currently playing '{track}' by {artist} on Spotify."
                if is_play
                else f"Spotify playback is currently paused on '{track}' by {artist}."
            )
            return {
                "is_playing": is_play,
                "track": track,
                "artist": artist,
                "device": "TV (Spotify Web)",
                "status": pi_sp["status"],
                "message": msg,
            }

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

        if self.spotify.is_authenticated and not self.spotify.is_rate_limited:
            try:
                info = self.spotify.get_current_playback_info()
                if info.get("is_playing"):
                    return info
            except Exception:
                pass

        if hasattr(self, "device") and self.device:
            try:
                pc_info = self.device.get_pc_media_info()
                if pc_info.get("track"):
                    return pc_info
            except Exception:
                pass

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

    def list_available_players(self) -> Dict[str, Any]:
        """Lists all accessible media players across AirPlay, PC workstation (MPRIS), and KDE Connect devices."""
        entries: list = []
        spoken_parts: list = []

        # 1. AirPlay receiver on speaker
        if self.airplay.is_available() and self.airplay.has_stream():
            meta = self.airplay.get_metadata()
            ap_status = "Playing" if self.airplay.is_playing() else "Paused"
            track = meta.get("track") or "AirPlay Stream"
            entries.append({"source": "Speaker", "player": "AirPlay", "status": ap_status, "title": track})
            spoken_parts.append(f"AirPlay on speaker ({track}, {ap_status})")

        # 2. PC workstation & KDE Connect devices
        if hasattr(self, "device") and self.device:
            try:
                dev_players = self.device.list_media_players()
                entries.extend(dev_players)
                # Group KDE Connect apps per device for cleaner speech
                pc_items = [p for p in dev_players if p.get("source") == "PC"]
                kde_grouped: Dict[str, list] = {}
                for p in dev_players:
                    if p.get("source") != "PC":
                        kde_grouped.setdefault(p["source"], []).append(p["player"])

                for p in pc_items:
                    title = p.get("title") or ""
                    status = p.get("status") or ""
                    if title:
                        spoken_parts.append(f"{p['player']} on PC ({title}, {status})")
                    else:
                        spoken_parts.append(f"{p['player']} on PC ({status})")

                for dev_name, apps in kde_grouped.items():
                    spoken_parts.append(f"{', '.join(apps)} on {dev_name}")
            except Exception:
                pass

        if spoken_parts:
            msg = "Available media players: " + "; ".join(spoken_parts) + "."
            return {"success": True, "players": entries, "message": msg}

        return {
            "success": True,
            "players": [],
            "message": "No active media players are currently detected on the speaker, PC, or KDE Connect."
        }
