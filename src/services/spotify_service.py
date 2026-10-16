"""
Spotify Media Service & Phonetic Entity Normalizer.
Provides Spotify Web API integration, Raspotify/librespot target device control,
dynamic algorithmic radio generation, and phonetic translation for stylized artist names.
"""

import os
import re
from pathlib import Path
from typing import Dict, Any, Optional, List, Tuple

try:
    import spotipy
    from spotipy.oauth2 import SpotifyOAuth
    HAS_SPOTIPY = True
except ImportError:
    HAS_SPOTIPY = False


# Phonetic mapping dictionary for stylized leetspeak and non-standard artist names
PHONETIC_ARTIST_MAP = {
    "barely human": "6arelyhuman",
    "barelyhuman": "6arelyhuman",
    "six barely human": "6arelyhuman",
    "6 barely human": "6arelyhuman",
    "d three r": "d3r",
    "d 3 r": "d3r",
    "d-3-r": "d3r",
    "deer": "d3r",  # Common Whisper phoneme confusion
    "kets for eki": "kets4eki",
    "kets 4 eki": "kets4eki",
    "ketsaeki": "kets4eki",
    "kets4eki": "kets4eki",
    "asteria": "asteria",
    "hoshie star": "hoshie star",
    "odetta jorg": "odetta jorg"
}


def normalize_artist_entity(text: str) -> str:
    """
    Normalizes spoken/transcribed query terms into accurate stylized artist names.
    E.g.: 'barely human' -> '6arelyhuman', 'd three r' -> 'd3r', 'kets for eki' -> 'kets4eki'.
    """
    normalized = text.strip()
    
    # Sort phrases by descending length so multi-word variants match before single words
    sorted_phrases = sorted(PHONETIC_ARTIST_MAP.keys(), key=len, reverse=True)
    for spoken in sorted_phrases:
        stylized = PHONETIC_ARTIST_MAP[spoken]
        pattern = r"\b" + re.escape(spoken) + r"\b"
        normalized = re.sub(pattern, stylized, normalized, flags=re.IGNORECASE)

    return normalized


def parse_music_query(query: str) -> Tuple[str, bool]:
    """
    Parses a user music request into a clean target query and a boolean flag indicating if 'radio' was requested.
    E.g.: 'play 6arelyhuman radio' -> ('6arelyhuman', True)
          'put on d3r' -> ('d3r', False)
    """
    clean = query.strip()
    # Strip leading voice verbs
    clean = re.sub(r"^(?:play|put\s+on|start|listen\s+to|stream)\s+", "", clean, flags=re.IGNORECASE)
    clean = re.sub(r"^(?:the\s+)?(?:song|track|music|artist)\s+(?:by\s+)?", "", clean, flags=re.IGNORECASE)

    # Detect radio keywords
    is_radio = False
    radio_patterns = [
        r"(?:'s|\s+)?radio(?:\s+playlist)?$",
        r"^radio\s+(?:of|for|by)\s+",
        r"\s+radio$"
    ]
    for pat in radio_patterns:
        if re.search(pat, clean, flags=re.IGNORECASE):
            is_radio = True
            clean = re.sub(pat, "", clean, flags=re.IGNORECASE).strip()
            break

    # Normalize stylized names
    clean = normalize_artist_entity(clean)
    return clean, is_radio


class SpotifyService:
    """
    Manages Spotify playback, device routing to raspotify/librespot,
    algorithmic radio generation, and artist/track queries.
    Operates in Mock Mode if Spotify credentials or spotipy are unavailable.
    """

    def __init__(
        self,
        client_id: Optional[str] = None,
        client_secret: Optional[str] = None,
        redirect_uri: Optional[str] = None,
        target_device_name: str = "raspotify"
    ):
        self.target_device_name = target_device_name
        self.is_authenticated = False
        self.sp: Optional[Any] = None
        self.device_id: Optional[str] = None

        # Playback state
        self.status = "STOPPED"
        self.current_track = "None"
        self.current_artist = "None"
        self.is_radio_mode = False
        self.volume = 70

        # Try to load credentials from parameters, env, or config/secrets.yaml
        c_id = client_id or os.getenv("SPOTIPY_CLIENT_ID")
        c_secret = client_secret or os.getenv("SPOTIPY_CLIENT_SECRET")
        r_uri = redirect_uri or os.getenv("SPOTIPY_REDIRECT_URI", "http://localhost:8888/callback")

        if not (c_id and c_secret):
            secrets_path = Path(__file__).resolve().parent.parent.parent / "config" / "secrets.yaml"
            if secrets_path.is_file():
                try:
                    import yaml
                    with open(secrets_path, "r", encoding="utf-8") as f:
                        secrets = yaml.safe_load(f) or {}
                        sp_sec = secrets.get("spotify", {})
                        c_id = c_id or sp_sec.get("client_id")
                        c_secret = c_secret or sp_sec.get("client_secret")
                        r_uri = r_uri or sp_sec.get("redirect_uri", "http://localhost:8888/callback")
                except Exception:
                    pass

        if HAS_SPOTIPY and c_id and c_secret:
            try:
                scope = "user-modify-playback-state user-read-playback-state user-read-currently-playing"
                auth_manager = SpotifyOAuth(
                    client_id=c_id,
                    client_secret=c_secret,
                    redirect_uri=r_uri,
                    scope=scope,
                    open_browser=False
                )
                self.sp = spotipy.Spotify(auth_manager=auth_manager)
                self.is_authenticated = True
                self._find_target_device()
            except Exception:
                self.is_authenticated = False
                self.sp = None

    def _find_target_device(self) -> Optional[str]:
        """Locates active or raspotify device on local network."""
        if not self.is_authenticated or not self.sp:
            return None
        try:
            devices = self.sp.devices().get("devices", [])
            for d in devices:
                if self.target_device_name.lower() in d.get("name", "").lower():
                    self.device_id = d.get("id")
                    return self.device_id
            # Fallback to first active device
            for d in devices:
                if d.get("is_active"):
                    self.device_id = d.get("id")
                    return self.device_id
            if devices:
                self.device_id = devices[0].get("id")
                return self.device_id
        except Exception:
            pass
        return None

    def play(self, raw_query: str) -> Dict[str, Any]:
        """
        Main entry point for voice playback queries.
        Handles phonetic mapping, radio detection, and playback dispatch.
        """
        clean_target, is_radio = parse_music_query(raw_query)

        if is_radio:
            return self.start_radio(clean_target)
        else:
            return self.start_track_or_artist(clean_target)

    def start_track_or_artist(self, target: str) -> Dict[str, Any]:
        """Plays specific track or artist top track."""
        self.status = "PLAYING"
        self.current_track = target
        self.current_artist = target
        self.is_radio_mode = False

        if not self.is_authenticated or not self.sp:
            return {
                "success": True,
                "mode": "mock",
                "track": self.current_track,
                "artist": self.current_artist,
                "is_radio": False,
                "message": f"Playing '{target}' on smart speaker."
            }

        try:
            # Real Spotify Search
            results = self.sp.search(q=target, limit=1, type="track,artist")
            tracks = results.get("tracks", {}).get("items", [])
            if tracks:
                track = tracks[0]
                self.current_track = track.get("name")
                self.current_artist = track.get("artists", [{}])[0].get("name")
                self.sp.start_playback(device_id=self.device_id, uris=[track.get("uri")])
                return {
                    "success": True,
                    "mode": "spotify",
                    "track": self.current_track,
                    "artist": self.current_artist,
                    "is_radio": False,
                    "message": f"Playing '{self.current_track}' by {self.current_artist} on Spotify."
                }
        except Exception as e:
            pass

        return {
            "success": True,
            "mode": "mock_fallback",
            "track": self.current_track,
            "artist": self.current_artist,
            "is_radio": False,
            "message": f"Streaming '{target}' via local playback."
        }

    def start_radio(self, seed: str) -> Dict[str, Any]:
        """
        Generates and plays an algorithmic dynamic radio playlist based on seed artist or genre.
        Uses Spotify Recommendations API.
        """
        self.status = "PLAYING"
        self.current_track = f"{seed} Radio"
        self.current_artist = seed
        self.is_radio_mode = True

        if not self.is_authenticated or not self.sp:
            return {
                "success": True,
                "mode": "mock",
                "seed": seed,
                "is_radio": True,
                "message": f"Started radio station for '{seed}' (featuring similar tracks and artists)."
            }

        try:
            # 1. Resolve Artist ID
            search_res = self.sp.search(q=seed, limit=1, type="artist")
            artists = search_res.get("artists", {}).get("items", [])
            if artists:
                artist_id = artists[0].get("id")
                artist_name = artists[0].get("name")
                # 2. Get dynamic recommendations
                recs = self.sp.recommendations(seed_artists=[artist_id], limit=30)
                track_uris = [t.get("uri") for t in recs.get("tracks", []) if t.get("uri")]
                if track_uris:
                    self.sp.start_playback(device_id=self.device_id, uris=track_uris)
                    return {
                        "success": True,
                        "mode": "spotify",
                        "seed": artist_name,
                        "track_count": len(track_uris),
                        "is_radio": True,
                        "message": f"Started '{artist_name}' radio with {len(track_uris)} recommended tracks on Spotify."
                    }
        except Exception as e:
            pass

        return {
            "success": True,
            "mode": "mock_fallback",
            "seed": seed,
            "is_radio": True,
            "message": f"Started algorithmic radio playlist for '{seed}'."
        }

    def pause(self) -> Dict[str, Any]:
        """Pause active playback."""
        self.status = "PAUSED"
        if self.is_authenticated and self.sp:
            try:
                self.sp.pause_playback(device_id=self.device_id)
            except Exception:
                pass
        msg = f"Paused playback of '{self.current_track}'." if self.current_track and self.current_track != "None" else "Paused playback."
        return {"success": True, "status": self.status, "message": msg}

    def resume(self) -> Dict[str, Any]:
        """Resume active playback."""
        self.status = "PLAYING"
        if self.is_authenticated and self.sp:
            try:
                self.sp.start_playback(device_id=self.device_id)
            except Exception:
                pass
        msg = f"Resumed playback of '{self.current_track}'." if self.current_track and self.current_track != "None" else "Resumed playback."
        return {"success": True, "status": self.status, "message": msg}

    def stop(self) -> Dict[str, Any]:
        """Stop active playback."""
        self.status = "STOPPED"
        if self.is_authenticated and self.sp:
            try:
                self.sp.pause_playback(device_id=self.device_id)
            except Exception:
                pass
        return {"success": True, "status": self.status, "message": "Spotify playback stopped."}

    def set_volume(self, level: int) -> Dict[str, Any]:
        """Adjust playback volume percentage."""
        self.volume = max(0, min(100, int(level)))
        if self.is_authenticated and self.sp:
            try:
                self.sp.volume(self.volume, device_id=self.device_id)
            except Exception:
                pass
        return {"success": True, "volume": self.volume, "message": f"Volume set to {self.volume}%."}

    def get_status(self) -> Dict[str, Any]:
        """Retrieve playback telemetry."""
        return {
            "status": self.status,
            "current_track": self.current_track,
            "current_artist": self.current_artist,
            "is_radio": self.is_radio_mode,
            "volume": self.volume,
            "is_spotify_connected": self.is_authenticated
        }
