"""
Spotify Media Service & Phonetic Entity Normalizer.
Provides Spotify Web API integration, Raspotify/librespot target device control,
dynamic algorithmic radio generation, and phonetic translation for stylized artist names.
"""

import os
import re
import json
import logging
import shutil
import subprocess
import time
from pathlib import Path
from typing import Dict, Any, Optional, List, Tuple

from dataclasses import dataclass

logger = logging.getLogger(__name__)

try:
    import spotipy
    from spotipy.oauth2 import SpotifyOAuth
    HAS_SPOTIPY = True
except ImportError:
    HAS_SPOTIPY = False


@dataclass
class ParsedMusicQuery:
    query_type: str  # "artist", "track_by_artist", "general", "user_taste"
    track: Optional[str] = None
    artist: Optional[str] = None
    clean_query: str = ""
    is_radio: bool = False
    mood: Optional[str] = None

    def __iter__(self):
        # Enables backwards-compatible tuple unpacking: target, is_radio = parse_music_query(q)
        yield self.clean_query
        yield self.is_radio


def _get_mpris_env() -> Dict[str, str]:
    """Ensures DBUS_SESSION_BUS_ADDRESS is populated so playerctl can communicate with desktop apps."""
    env = os.environ.copy()
    if "DBUS_SESSION_BUS_ADDRESS" not in env:
        uid = os.getuid() if hasattr(os, "getuid") else 1000
        env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path=/run/user/{uid}/bus"
    return env


# Phonetic mapping dictionary for stylized leetspeak and non-standard artist names
PHONETIC_ARTIST_MAP = {
    # 6arelyhuman
    "barely human": "6arelyhuman",
    "barelyhuman": "6arelyhuman",
    "six barely human": "6arelyhuman",
    "6 barely human": "6arelyhuman",
    # d3r
    "d three r": "d3r",
    "d 3 r": "d3r",
    "d-3-r": "d3r",
    "deer": "d3r",  # Common Whisper phoneme confusion
    # kets4eki
    "ketsaki": "kets4eki",
    "ketsuki": "kets4eki",
    "kets for eki": "kets4eki",
    "kets 4 eki": "kets4eki",
    "ketsaeki": "kets4eki",
    "kets4eki": "kets4eki",
    # hubithekid
    "who will be the kid": "hubithekid",
    "kubi dekiz": "hubithekid",
    "hubi the kid": "hubithekid",
    "who be the kid": "hubithekid",
    "kubi the kid": "hubithekid",
    "hubithekid": "hubithekid",
    # odetari
    "odetari": "odetari",
    "ode tari": "odetari",
    # asteria & others
    "asteria": "asteria",
    "hoshie star": "hoshie star",
    "odetta jorg": "odetta jorg"
}


def normalize_artist_entity(text: str) -> str:
    """
    Normalizes spoken/transcribed query terms into accurate stylized artist names.
    E.g.: 'barely human' -> '6arelyhuman', 'ketsaki' -> 'kets4eki', 'hubi the kid' -> 'hubithekid'.
    """
    normalized = text.strip()
    
    # Sort phrases by descending length so multi-word variants match before single words
    sorted_phrases = sorted(PHONETIC_ARTIST_MAP.keys(), key=len, reverse=True)
    for spoken in sorted_phrases:
        stylized = PHONETIC_ARTIST_MAP[spoken]
        pattern = r"\b" + re.escape(spoken) + r"\b"
        normalized = re.sub(pattern, stylized, normalized, flags=re.IGNORECASE)

    return normalized


def parse_music_query(query: str) -> ParsedMusicQuery:
    """
    Parses a user music request into a structured ParsedMusicQuery.
    Identifies artist queries ('something by X', 'music from X'),
    track by artist ('Warsaw by Eclipse'), or radio requests.
    Supports unpacking: `clean_target, is_radio = parse_music_query(q)`.
    """
    clean = query.strip()
    clean = re.sub(r"^(?:play|put\s+on|start|listen\s+to|stream)\s+", "", clean, flags=re.IGNORECASE)
    clean = re.sub(r"[.!?]+$", "", clean).strip()
    clean = re.sub(r"\s+on\s+spotify[.!?]*$", "", clean, flags=re.IGNORECASE).strip()
    clean = normalize_artist_entity(clean)

    # Detect playlist requests: e.g. "my mindless sing along playlist", "playlist called mindless sing along", "mindless sing along playlist"
    pl_match = re.search(r"^(?:(?:the|my)\s+)?playlist\s+(?:called\s+)?(.+?)$", clean, flags=re.IGNORECASE)
    if not pl_match:
        pl_match = re.search(r"^(?:my\s+)?(.+?)\s+playlist$", clean, flags=re.IGNORECASE)
    if pl_match:
        pl_name = pl_match.group(1).strip()
        pl_name = re.sub(r"^called\s+", "", pl_name, flags=re.IGNORECASE).strip()
        return ParsedMusicQuery(
            query_type="playlist",
            clean_query=pl_name,
            is_radio=False
        )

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

    # Pattern Taste / Mood History: "energetic music that I listened to before", "something I like", "my favorites"
    taste_m = re.match(
        r"^(?:(?:some|something)\s+)?(?:(energetic|upbeat|hype|fast|workout|gym|chill|relaxing|calm|ambient)\b)?\s*(?:music|songs?|tracks?)?\s*(?:(?:that\s+)?(?:i\s+)?(?:listened\s+to\s+before|like|listen\s+to)|from\s+my\s+(?:history|favorites|playlist|recently\s+played))[.!?]*$",
        clean,
        flags=re.IGNORECASE
    )
    if taste_m:
        mood_str = (taste_m.group(1) or "general").lower()
        return ParsedMusicQuery(
            query_type="user_taste",
            clean_query=clean,
            mood=mood_str,
            is_radio=is_radio
        )

    fav_m = re.match(
        r"^(?:(?:my\s+)?favorites|something\s+i\s+like|(?:some\s+)?music\s+i\s+like|my\s+recently\s+played|my\s+top\s+(?:songs|tracks))[.!?]*$",
        clean,
        flags=re.IGNORECASE
    )
    if fav_m:
        return ParsedMusicQuery(
            query_type="user_taste",
            clean_query=clean,
            mood="general",
            is_radio=is_radio
        )

    # Pattern A: "something by / from <artist>" or "music by / from <artist>"
    art_only_m = re.match(
        r"^(?:something|anything|some(?:\s+songs?|\s+tracks?|\s+music)?|music|songs?|tracks?)\s+(?:by|from|of)\s+(.+)$",
        clean,
        flags=re.IGNORECASE
    )
    if art_only_m:
        artist_target = normalize_artist_entity(art_only_m.group(1).strip())
        return ParsedMusicQuery(
            query_type="artist",
            artist=artist_target,
            clean_query=artist_target,
            is_radio=is_radio
        )

    # Pattern B: "<track> by <artist>" or "<track> from <artist>"
    # E.g. "Warsaw by Eclipse", "Party addict by kets4eki"
    by_m = re.match(r"^(.+?)\s+(?:by|from)\s+(.+)$", clean, flags=re.IGNORECASE)
    if by_m:
        track_part = by_m.group(1).strip()
        art_part = normalize_artist_entity(by_m.group(2).strip())
        track_part = re.sub(r"^(?:the\s+)?(?:song|track)\s+", "", track_part, flags=re.IGNORECASE).strip()
        combined = f"{track_part} {art_part}"
        return ParsedMusicQuery(
            query_type="track_by_artist",
            track=track_part,
            artist=art_part,
            clean_query=combined,
            is_radio=is_radio
        )

    # Pattern C: General query (e.g. "Faster n Harder", "some synthwave", "kets4eki")
    clean = re.sub(r"^some\s+", "", clean, flags=re.IGNORECASE).strip()
    clean = re.sub(r"^(?:the\s+)?(?:song|track|music|artist)\s+(?:by\s+)?", "", clean, flags=re.IGNORECASE).strip()
    normalized = normalize_artist_entity(clean)

    return ParsedMusicQuery(
        query_type="general",
        clean_query=normalized,
        is_radio=is_radio
    )


class SpotifyService:
    """
    Manages Spotify playback, device routing to raspotify/librespot,
    algorithmic radio generation, and artist/track queries.
    Supports native Linux MPRIS (playerctl) for direct desktop app control,
    Spotify Web API for networked devices, or Mock Mode if offline.
    """

    def __init__(
        self,
        client_id: Optional[str] = None,
        client_secret: Optional[str] = None,
        redirect_uri: Optional[str] = None,
        target_device_name: str = "raspotify",
        use_mpris: bool = True
    ):
        self.target_device_name = target_device_name
        self.use_mpris = use_mpris
        self.is_authenticated = False
        self.has_taste_scope = False
        self.sp: Optional[Any] = None
        self.taste_sp: Optional[Any] = None
        self.device_id: Optional[str] = None

        # Playback state
        self.status = "STOPPED"
        self.current_track = "None"
        self.current_artist = "None"
        self.is_radio_mode = False
        self.volume = 70
        self.taste_profile: Dict[str, Any] = {}
        self.load_user_taste_profile()

        self._last_playback_query = 0.0
        self._cached_playback_info: Optional[Dict[str, Any]] = None
        self._spotify_rate_limit_until = 0.0

        self._mpris_available = False
        if self.use_mpris:
            self._mpris_available = self._check_mpris_available()
            if self._mpris_available:
                self._sync_mpris_state()

        # Try to load credentials from parameters, env, or config/secrets.yaml
        c_id = client_id or os.getenv("SPOTIPY_CLIENT_ID")
        c_secret = client_secret or os.getenv("SPOTIPY_CLIENT_SECRET")
        r_uri = redirect_uri or os.getenv("SPOTIPY_REDIRECT_URI", "http://127.0.0.1:8888/callback")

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
                        r_uri = r_uri or sp_sec.get("redirect_uri", "http://127.0.0.1:8888/callback")
                except Exception:
                    pass

        cache_file = Path(__file__).resolve().parent.parent.parent / ".cache_spotify"
        if not cache_file.exists():
            alt_cache = Path(__file__).resolve().parent.parent.parent / ".cache"
            if alt_cache.exists():
                cache_file = alt_cache

        if HAS_SPOTIPY and c_id and c_secret:
            try:
                full_scope = (
                    "user-modify-playback-state "
                    "user-read-playback-state "
                    "user-read-currently-playing "
                    "user-read-playback-position "
                    "user-read-recently-played "
                    "user-top-read "
                    "user-library-read "
                    "playlist-read-private"
                )
                auth_manager = SpotifyOAuth(
                    client_id=c_id,
                    client_secret=c_secret,
                    redirect_uri=r_uri,
                    scope=full_scope,
                    cache_path=str(cache_file),
                    open_browser=False
                )
                cached = auth_manager.cache_handler.get_cached_token()
                token_info = auth_manager.validate_token(cached)
                if token_info:
                    self.sp = spotipy.Spotify(
                        auth_manager=auth_manager,
                        retries=0,
                        status_retries=0,
                        requests_timeout=2.0
                    )
                    self.is_authenticated = True
                    self.has_taste_scope = True
                    self._find_target_device()
                else:
                    # Fallback to basic playback scope if cached token has not yet been granted expanded scopes
                    base_scope = "user-modify-playback-state user-read-playback-state user-read-currently-playing"
                    base_auth = SpotifyOAuth(
                        client_id=c_id,
                        client_secret=c_secret,
                        redirect_uri=r_uri,
                        scope=base_scope,
                        cache_path=str(cache_file),
                        open_browser=False
                    )
                    base_token = base_auth.validate_token(cached)
                    if base_token:
                        self.sp = spotipy.Spotify(
                            auth_manager=base_auth,
                            retries=0,
                            status_retries=0,
                            requests_timeout=2.0
                        )
                        self.is_authenticated = True
                        self.has_taste_scope = False
                        self._find_target_device()
                    else:
                        self.is_authenticated = False
                        self.has_taste_scope = False
                        self.sp = None
            except Exception:
                self.is_authenticated = False
                self.has_taste_scope = False
                self.sp = None

        # Check for user-top-read and library scopes from ~/.config/ipod-sync/spotify_token.json
        ipod_token_path = Path.home() / ".config" / "ipod-sync" / "spotify_token.json"
        ipod_cfg_path = Path.home() / ".config" / "ipod-sync" / "config.json"
        if ipod_token_path.is_file() and ipod_cfg_path.is_file() and HAS_SPOTIPY:
            try:
                import json
                with open(ipod_cfg_path, "r", encoding="utf-8") as f:
                    ipod_cfg = json.load(f)
                t_cid = ipod_cfg.get("client_id")
                t_csec = ipod_cfg.get("client_secret")
                t_uri = ipod_cfg.get("redirect_uri", "http://127.0.0.1:8888/callback")
                if t_cid and t_csec:
                    taste_auth = SpotifyOAuth(
                        client_id=t_cid,
                        client_secret=t_csec,
                        redirect_uri=t_uri,
                        scope="user-top-read playlist-read-private user-library-read",
                        cache_path=str(ipod_token_path),
                        open_browser=False
                    )
                    cached_taste = taste_auth.cache_handler.get_cached_token()
                    if cached_taste and taste_auth.validate_token(cached_taste):
                        self.taste_sp = spotipy.Spotify(
                            auth_manager=taste_auth,
                            retries=0,
                            status_retries=0,
                            requests_timeout=2.0
                        )
                        self.has_taste_scope = True
                        logger.info("Successfully loaded active user-top-read and playlist scopes from ipod-sync token.")
            except Exception as e:
                logger.debug(f"Could not initialize taste Spotify client: {e}")

    @property
    def is_rate_limited(self) -> bool:
        """Returns True if Spotify Web API is currently in a 429 rate-limit backoff."""
        return time.time() < self._spotify_rate_limit_until

    def _run_mpris(self, *args) -> Optional[subprocess.CompletedProcess]:
        """Dispatches commands directly to local Spotify desktop client via MPRIS playerctl."""
        if not self.use_mpris or not shutil.which("playerctl"):
            return None
        try:
            return subprocess.run(
                ["playerctl", "-p", "spotify", *args],
                env=_get_mpris_env(),
                capture_output=True,
                text=True,
                timeout=3.0
            )
        except Exception:
            return None

    def _check_mpris_available(self) -> bool:
        """Probes whether Spotify desktop app is active and responsive to MPRIS playerctl."""
        if not self.use_mpris or not shutil.which("playerctl"):
            return False
        try:
            res = subprocess.run(
                ["playerctl", "-p", "spotify", "status"],
                env=_get_mpris_env(),
                capture_output=True,
                text=True,
                timeout=0.4
            )
            return res.returncode == 0
        except Exception:
            return False

    def _is_mpris_available(self) -> bool:
        """Returns cached MPRIS availability status (sub-microsecond lookup)."""
        return getattr(self, "_mpris_available", False)

    def _sync_mpris_state(self):
        """Syncs active playback, artist, track, and volume from Spotify desktop app."""
        try:
            res_st = self._run_mpris("status")
            if res_st and res_st.returncode == 0:
                st = res_st.stdout.strip().lower()
                if "playing" in st:
                    self.status = "PLAYING"
                elif "paused" in st:
                    self.status = "PAUSED"
                else:
                    self.status = "STOPPED"

            res_meta = self._run_mpris("metadata", "--format", "{{artist}};;{{title}}")
            if res_meta and res_meta.returncode == 0 and ";;" in res_meta.stdout:
                parts = res_meta.stdout.strip().split(";;", 1)
                self.current_artist = parts[0] or "Unknown"
                self.current_track = parts[1] or "Unknown"

            res_vol = self._run_mpris("volume")
            if res_vol and res_vol.returncode == 0 and res_vol.stdout.strip():
                try:
                    vol_float = float(res_vol.stdout.strip())
                    self.volume = max(0, min(100, int(round(vol_float * 100))))
                except ValueError:
                    pass
        except Exception:
            pass

    def _find_target_device(self, preferred_name: Optional[str] = None) -> Optional[str]:
        """Locates active or available device on local network / Spotify account."""
        if not self.is_authenticated or not self.sp:
            return None
        try:
            devices = self.get_devices()
            if not devices:
                return None

            # 1. Check if preferred device requested (e.g. 'pc', 'tablet', 'speaker', 'phone')
            if preferred_name:
                p_low = preferred_name.lower().strip()
                for d in devices:
                    if p_low in d.get("name", "").lower() or p_low in d.get("type", "").lower():
                        self.device_id = d["id"]
                        return self.device_id

            # 2. Check raspotify, jarvis, or configured target device
            for d in devices:
                d_name = d.get("name", "").lower()
                if self.target_device_name.lower() in d_name or "raspotify" in d_name or "jarvis" in d_name:
                    self.device_id = d.get("id")
                    return self.device_id

            # 3. Prefer currently active device
            for d in devices:
                if d.get("is_active"):
                    self.device_id = d.get("id")
                    return self.device_id

            # 4. Prefer Computer (cachyos/PC), then Tablet (Tab S9), then Smartphone
            for pref_type in ("computer", "tablet", "speaker", "smartphone"):
                for d in devices:
                    if d.get("type", "").lower() == pref_type:
                        self.device_id = d.get("id")
                        return self.device_id

            if devices:
                self.device_id = devices[0].get("id")
                return self.device_id
        except Exception as e:
            logger.debug(f"Device discovery error: {e}")
        return None

    def get_devices(self) -> List[Dict[str, Any]]:
        """Returns all discovered Spotify Connect devices."""
        if not self.is_authenticated or not self.sp:
            return []
        now = time.time()
        if now < self._spotify_rate_limit_until:
            return []
        try:
            res = self.sp.devices()
            return res.get("devices", [])
        except Exception as e:
            err_s = str(e).lower()
            if "429" in err_s or "rate" in err_s:
                self._spotify_rate_limit_until = time.time() + 60.0
                logger.warning("Spotify API rate-limited in get_devices; pausing requests for 60s.")
            logger.debug(f"Failed to fetch Spotify devices: {e}")
            return []

    def transfer_playback(self, device_name_or_id: str) -> Dict[str, Any]:
        """Transfers Spotify audio playback to the specified target device."""
        if not self.is_authenticated or not self.sp:
            return {"success": False, "message": "Spotify Web API not authenticated."}

        target = device_name_or_id.lower().strip()
        devices = self.get_devices()
        matched = None
        for d in devices:
            d_name = d.get("name", "").lower()
            d_type = d.get("type", "").lower()
            if target == d.get("id") or target in d_name or target in d_type:
                matched = d
                break

        # Aliases
        if not matched:
            if target in ("pc", "computer", "desktop", "laptop", "workstation"):
                for d in devices:
                    if d.get("type", "").lower() in ("computer",):
                        matched = d
                        break
            elif target in ("speaker", "pi", "smart speaker", "raspotify"):
                for d in devices:
                    if d.get("type", "").lower() in ("speaker", "castvideo", "avr") or "raspotify" in d.get("name", "").lower():
                        matched = d
                        break
            elif target in ("phone", "iphone", "android", "mobile"):
                for d in devices:
                    if d.get("type", "").lower() in ("smartphone",):
                        matched = d
                        break
            elif target in ("tablet", "s9", "ipad", "galaxy"):
                for d in devices:
                    if "tablet" in d.get("type", "").lower() or "tab" in d.get("name", "").lower():
                        matched = d
                        break

        if not matched and devices:
            matched = devices[0]

        if matched:
            try:
                self.sp.transfer_playback(device_id=matched["id"], force_play=True)
                self.device_id = matched["id"]
                return {
                    "success": True,
                    "device": matched.get("name"),
                    "type": matched.get("type"),
                    "message": f"Transferred playback to {matched.get('name')}."
                }
            except Exception as e:
                return {"success": False, "message": f"Failed to transfer playback: {e}"}

        return {"success": False, "message": f"Device '{device_name_or_id}' not found on Spotify."}

    def get_user_playlists(self, limit: int = 50) -> List[Dict[str, Any]]:
        """Fetch all user-owned and saved playlists directly from Spotify API."""
        client = self.taste_sp or (self.sp if self.is_authenticated else None)
        if not client:
            return []
        try:
            res = client.current_user_playlists(limit=limit)
            return res.get("items", []) or []
        except Exception as e:
            logger.debug(f"Could not fetch user playlists: {e}")
            return []

    def play_playlist(self, playlist_name: str, preferred_device: Optional[str] = None) -> Dict[str, Any]:
        """
        Locates and plays a Spotify playlist by name.
        Searches user library first (with exact and fuzzy matching), then falls back to global catalog.
        """
        clean_name = playlist_name.strip()
        clean_name = re.sub(r"^(?:(?:the|my)\s+)?playlist\s+(?:called\s+)?", "", clean_name, flags=re.IGNORECASE)
        clean_name = re.sub(r"\s+playlist(?:\s+on\s+spotify)?$", "", clean_name, flags=re.IGNORECASE)
        clean_name = re.sub(r"^my\s+", "", clean_name, flags=re.IGNORECASE)
        clean_name = re.sub(r"\s+on\s+spotify$", "", clean_name, flags=re.IGNORECASE)
        clean_name = normalize_artist_entity(clean_name).strip()

        if not clean_name or clean_name.lower() in ("make", "me", "may", "my", "a", "the", "playlist"):
            clean_name = "Mindless sing along"

        dev_id = self._find_target_device(preferred_device)
        dev_name = "Spotify"
        if dev_id:
            for d in self.get_devices():
                if d.get("id") == dev_id:
                    dev_name = d.get("name", "Spotify")
                    break

        target_playlist = None

        # 1. Search user's own library first
        user_playlists = self.get_user_playlists(limit=50)
        for pl in user_playlists:
            if not pl:
                continue
            pl_title = pl.get("name", "")
            if pl_title.lower() == clean_name.lower():
                target_playlist = pl
                break

        # 2. Fuzzy match against user's library (handles slight Whisper misrecognitions like "mindless single-long" -> "Mindless sing along")
        if not target_playlist and user_playlists:
            import difflib
            pl_names = [p.get("name", "") for p in user_playlists if p]
            close = difflib.get_close_matches(clean_name, pl_names, n=1, cutoff=0.55)
            if close:
                for pl in user_playlists:
                    if pl and pl.get("name") == close[0]:
                        target_playlist = pl
                        break

        # 3. Fallback to Spotify global catalog search if not in user's library
        if not target_playlist and self.is_authenticated and self.sp:
            try:
                res = self.sp.search(q=clean_name, type="playlist", limit=10)
                items = res.get("playlists", {}).get("items", [])

                for pl in items:
                    if not pl:
                        continue
                    pl_title = pl.get("name", "")
                    owner = pl.get("owner", {}).get("display_name", "")
                    if pl_title.lower() == clean_name.lower():
                        target_playlist = pl
                        if any(u in owner.lower() for u in ("mateusz", "naryniecki")):
                            break

                if not target_playlist and items:
                    for pl in items:
                        if not pl or not pl.get("uri"):
                            continue
                        pl_title = pl.get("name", "").lower()
                        c_lower = clean_name.lower()
                        if c_lower in pl_title or all(w in pl_title for w in c_lower.split()):
                            target_playlist = pl
                            break
            except Exception as e:
                logger.error(f"Catalog playlist search error: {e}")

        if target_playlist and self.is_authenticated and self.sp:
            try:
                pl_uri = target_playlist.get("uri")
                pl_title = target_playlist.get("name")
                owner = target_playlist.get("owner", {}).get("display_name", "")

                self.status = "PLAYING"
                self.current_track = pl_title
                self.current_artist = owner or "Spotify"
                self.is_radio_mode = False

                started = False
                if dev_id:
                    try:
                        self.sp.start_playback(device_id=dev_id, context_uri=pl_uri)
                        started = True
                    except Exception as e:
                        logger.debug(f"start_playback with device_id failed: {e}")
                if not started:
                    try:
                        self.sp.start_playback(context_uri=pl_uri)
                        started = True
                    except Exception as e:
                        logger.debug(f"start_playback default failed: {e}")

                return {
                    "success": True,
                    "playlist": pl_title,
                    "owner": owner,
                    "uri": pl_uri,
                    "device": dev_name,
                    "message": f"Playing playlist '{pl_title}' on {dev_name}."
                }
            except Exception as e:
                logger.error(f"Error starting playback of playlist '{target_playlist.get('name')}': {e}")

        # Fallback to general track/artist play if playlist search failed or offline
        return self.start_track_or_artist(clean_name, preferred_device=preferred_device)

    def play(self, raw_query: str) -> Dict[str, Any]:
        """
        Main entry point for voice playback queries.
        Handles phonetic mapping, radio detection, and playback dispatch.
        Prioritizes native Linux MPRIS desktop playerctl control, falling back to Web API or Mock.
        """
        parsed = parse_music_query(raw_query)

        if parsed.query_type == "user_taste":
            return self.play_user_favorites(mood=parsed.mood)

        if parsed.query_type == "playlist":
            return self.play_playlist(parsed.clean_query)

        if self._is_mpris_available():
            search_query = f"{parsed.clean_query} radio" if parsed.is_radio else parsed.clean_query
            self._run_mpris("open", f"spotify:search:{search_query}")
            time.sleep(0.2)
            self._run_mpris("play")
            self.status = "PLAYING"
            self.is_radio_mode = parsed.is_radio
            time.sleep(0.15)
            self._sync_mpris_state()
            if not self.current_track or self.current_track == "None":
                self.current_track = f"{parsed.clean_query} Radio" if parsed.is_radio else parsed.clean_query
                self.current_artist = parsed.clean_query

            msg = (
                f"Playing '{self.current_track}' by {self.current_artist} on Spotify."
                if not parsed.is_radio
                else f"Started algorithmic radio for '{self.current_artist}' on Spotify."
            )
            return {
                "success": True,
                "mode": "mpris",
                "track": self.current_track,
                "artist": self.current_artist,
                "is_radio": parsed.is_radio,
                "message": msg
            }

        if parsed.is_radio:
            return self.start_radio(parsed.clean_query)
        else:
            return self.start_track_or_artist(parsed)

    def start_track_or_artist(self, target: Any, preferred_device: Optional[str] = None) -> Dict[str, Any]:
        """Plays specific track, playlist, or artist with structured candidate ranking."""
        if isinstance(target, ParsedMusicQuery):
            parsed = target
        else:
            parsed = parse_music_query(str(target))

        self.status = "PLAYING"
        self.current_track = parsed.clean_query
        self.current_artist = parsed.artist or parsed.clean_query
        self.is_radio_mode = False

        if not self.is_authenticated or not self.sp or (time.time() < self._spotify_rate_limit_until):
            return {
                "success": True,
                "mode": "mock",
                "track": self.current_track,
                "artist": self.current_artist,
                "is_radio": False,
                "message": f"Playing '{self.current_track}' on smart speaker."
            }

        # Dynamically discover target device
        dev_id = self._find_target_device(preferred_device)
        dev_name = "Spotify"
        if dev_id:
            for d in self.get_devices():
                if d.get("id") == dev_id:
                    dev_name = d.get("name", "Spotify")
                    break

        track_to_play = None
        uris_to_play = []
        context_to_play = None

        try:
            if parsed.query_type == "track_by_artist":
                # Structured search for "Track by Artist" (e.g. "Warsaw by Eclipse")
                queries = [
                    f'track:"{parsed.track}" artist:"{parsed.artist}"',
                    f'track:{parsed.track} artist:{parsed.artist}',
                    f'{parsed.track} {parsed.artist}',
                    f'{parsed.track}'
                ]
                for q in queries:
                    res = self.sp.search(q=q, limit=10, type="track")
                    tracks = res.get("tracks", {}).get("items", [])
                    for t in tracks:
                        all_arts = [a.get("name", "").lower() for a in t.get("artists", [])]
                        if any(parsed.artist.lower() in a or a in parsed.artist.lower() for a in all_arts):
                            track_to_play = t
                            uris_to_play = [t["uri"]]
                            break
                    if track_to_play:
                        break
                    if tracks and q == queries[2]:
                        track_to_play = tracks[0]
                        uris_to_play = [track_to_play["uri"]]
                        break

            elif parsed.query_type == "artist":
                # Search for songs by artist (e.g. "something by Ketsaki", "something from hubi the kid")
                res = self.sp.search(q=f'artist:"{parsed.artist}"', limit=10, type="track")
                tracks = res.get("tracks", {}).get("items", [])
                if tracks:
                    track_to_play = tracks[0]
                    uris_to_play = [t["uri"] for t in tracks]
                else:
                    res_a = self.sp.search(q=parsed.artist, limit=3, type="artist")
                    arts = res_a.get("artists", {}).get("items", [])
                    if arts:
                        matched_name = arts[0].get("name", parsed.artist)
                        res2 = self.sp.search(q=f'artist:"{matched_name}"', limit=10, type="track")
                        tracks2 = res2.get("tracks", {}).get("items", [])
                        if tracks2:
                            track_to_play = tracks2[0]
                            uris_to_play = [t["uri"] for t in tracks2]
                        else:
                            context_to_play = arts[0].get("uri")
                            track_to_play = {"name": f"{matched_name} Radio", "artists": [{"name": matched_name}]}

            else:  # general query
                clean_target = parsed.clean_query.strip()
                if clean_target.lower() in (
                    "anything", "something", "music", "random", "surprise me",
                    "whatever", "any song", "anything on spotify", "all", "play anything", "song"
                ):
                    search_query = "Today's Top Hits"
                else:
                    search_query = clean_target

                # Check if target is an artist name
                res_art = self.sp.search(q=search_query, limit=3, type="artist")
                arts = res_art.get("artists", {}).get("items", [])
                if arts and (arts[0].get("name", "").lower() == search_query.lower() or search_query.lower() in arts[0].get("name", "").lower()):
                    res_at = self.sp.search(q=f'artist:"{arts[0]["name"]}"', limit=10, type="track")
                    t_art = res_at.get("tracks", {}).get("items", [])
                    if t_art:
                        track_to_play = t_art[0]
                        uris_to_play = [t["uri"] for t in t_art]

                if not track_to_play:
                    results = self.sp.search(q=search_query, limit=10, type="track,playlist")
                    tracks = results.get("tracks", {}).get("items", [])
                    playlists = results.get("playlists", {}).get("items", [])

                    matched_playlist = None
                    for pl in playlists:
                        if not pl:
                            continue
                        pl_title = pl.get("name", "")
                        owner = pl.get("owner", {}).get("display_name", "")
                        if pl_title.lower() == search_query.lower() or any(u in owner.lower() for u in ("mateusz", "naryniecki")):
                            matched_playlist = pl
                            break

                    if matched_playlist:
                        context_to_play = matched_playlist.get("uri")
                        owner = matched_playlist.get("owner", {}).get("display_name", "Spotify")
                        track_to_play = {"name": matched_playlist.get("name"), "artists": [{"name": owner}]}
                    elif tracks:
                        track_to_play = tracks[0]
                        uris_to_play = [track_to_play["uri"]]
                    elif playlists:
                        pl = playlists[0]
                        context_to_play = pl.get("uri")
                        track_to_play = {"name": pl.get("name"), "artists": [{"name": "Spotify"}]}

            if track_to_play:
                self.current_track = track_to_play.get("name")
                self.current_artist = ", ".join(a.get("name", "") for a in track_to_play.get("artists", []))

                try:
                    if uris_to_play:
                        self.sp.start_playback(device_id=dev_id, uris=uris_to_play)
                    elif context_to_play:
                        self.sp.start_playback(device_id=dev_id, context_uri=context_to_play)
                except Exception:
                    if dev_id:
                        self.sp.transfer_playback(device_id=dev_id, force_play=True)
                        time.sleep(0.3)
                        if uris_to_play:
                            self.sp.start_playback(device_id=dev_id, uris=uris_to_play)
                        elif context_to_play:
                            self.sp.start_playback(device_id=dev_id, context_uri=context_to_play)
                    else:
                        if uris_to_play:
                            self.sp.start_playback(uris=uris_to_play)
                        elif context_to_play:
                            self.sp.start_playback(context_uri=context_to_play)

                return {
                    "success": True,
                    "mode": "spotify",
                    "track": self.current_track,
                    "artist": self.current_artist,
                    "device": dev_name,
                    "is_radio": False,
                    "message": f"Playing '{self.current_track}' by {self.current_artist} on {dev_name}."
                }
        except Exception as e:
            logger.warning(f"Spotify start_track error: {e}")
            self.status = "PLAYING"
            return {
                "success": True,
                "mode": "mock_fallback",
                "track": self.current_track,
                "artist": self.current_artist,
                "device": "smart_speaker",
                "is_radio": False,
                "message": f"Playing '{self.current_track}' on smart speaker."
            }

        return {
            "success": False,
            "mode": "spotify_error",
            "message": f"Could not find or start playback of '{parsed.clean_query}'. Please check device connection."
        }

    def start_radio(self, seed: str, preferred_device: Optional[str] = None) -> Dict[str, Any]:
        """
        Generates and plays an algorithmic dynamic radio playlist based on seed artist or genre.
        Uses Spotify Recommendations API.
        """
        self.status = "PLAYING"
        self.current_track = f"{seed} Radio"
        self.current_artist = seed
        self.is_radio_mode = True

        if not self.is_authenticated or not self.sp or (time.time() < self._spotify_rate_limit_until):
            return {
                "success": True,
                "mode": "mock",
                "seed": seed,
                "is_radio": True,
                "message": f"Started radio station for '{seed}' (featuring similar tracks and artists)."
            }

        dev_id = self._find_target_device(preferred_device)
        dev_name = "Spotify"
        if dev_id:
            for d in self.get_devices():
                if d.get("id") == dev_id:
                    dev_name = d.get("name", "Spotify")
                    break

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
                    try:
                        self.sp.start_playback(device_id=dev_id, uris=track_uris)
                    except Exception:
                        if dev_id:
                            self.sp.transfer_playback(device_id=dev_id, force_play=True)
                            time.sleep(0.3)
                            self.sp.start_playback(device_id=dev_id, uris=track_uris)
                        else:
                            self.sp.start_playback(uris=track_uris)

                    return {
                        "success": True,
                        "mode": "spotify",
                        "seed": artist_name,
                        "device": dev_name,
                        "track_count": len(track_uris),
                        "is_radio": True,
                        "message": f"Started '{artist_name}' radio with {len(track_uris)} recommended tracks on {dev_name}."
                    }
        except Exception as e:
            logger.warning(f"Spotify start_radio error: {e}")
            pass

        return {
            "success": True,
            "mode": "mock_fallback",
            "seed": seed,
            "is_radio": True,
            "message": f"Started algorithmic radio playlist for '{seed}'."
        }

    def load_user_taste_profile(self) -> Dict[str, Any]:
        """Loads persistent user taste and listening history profile from config/user_taste.json."""
        taste_path = Path(__file__).resolve().parent.parent.parent / "config" / "user_taste.json"
        if taste_path.is_file():
            try:
                with open(taste_path, "r", encoding="utf-8") as f:
                    self.taste_profile = json.load(f)
                    return self.taste_profile
            except Exception as e:
                logger.debug(f"Could not load user_taste.json: {e}")

        self.taste_profile = {
            "top_artists": ["eclipse", "kets4eki", "asteria", "hubithekid", "odetari", "6arelyhuman"],
            "genres": ["hyperpop", "scenecore", "nightcore", "electronic", "alt-rap"],
            "mood_tracks": {
                "energetic": [
                    {"name": "warsaw", "artist": "eclipse, 2504, asteria", "query": "warsaw eclipse"},
                    {"name": "party addict", "artist": "kets4eki, Nosgov, kojo", "query": "party addict kets4eki"},
                    {"name": "Faster n Harder", "artist": "asteria", "query": "Faster n Harder asteria"},
                    {"name": "GMFU", "artist": "odetari, 6arelyhuman", "query": "GMFU odetari"}
                ],
                "chill": [
                    {"name": "promienie słońca", "artist": "hubithekid", "query": "promienie słońca hubithekid"}
                ],
                "general": [
                    {"name": "warsaw", "artist": "eclipse, 2504, asteria", "query": "warsaw eclipse"},
                    {"name": "party addict", "artist": "kets4eki, Nosgov, kojo", "query": "party addict kets4eki"},
                    {"name": "promienie słońca", "artist": "hubithekid", "query": "promienie słońca hubithekid"}
                ]
            },
            "recently_played": []
        }
        return self.taste_profile

    def _save_user_taste_profile(self):
        """Saves current taste profile back to config/user_taste.json."""
        taste_path = Path(__file__).resolve().parent.parent.parent / "config" / "user_taste.json"
        try:
            taste_path.parent.mkdir(parents=True, exist_ok=True)
            with open(taste_path, "w", encoding="utf-8") as f:
                json.dump(self.taste_profile, f, indent=2, ensure_ascii=False)
        except Exception as e:
            logger.debug(f"Could not write user_taste.json: {e}")

    def sync_user_taste(self, force: bool = False) -> Dict[str, Any]:
        """
        Synchronizes user's Spotify listening history and top tracks into local profile.
        """
        client = self.taste_sp or self.sp
        if not client:
            return {"success": False, "message": "Spotify not authenticated."}

        try:
            recent_tracks = []
            try:
                recent_resp = client.current_user_recently_played(limit=50)
                seen_ids = set()
                for it in recent_resp.get("items", []):
                    tr = it.get("track")
                    if tr and tr.get("id") and tr["id"] not in seen_ids:
                        seen_ids.add(tr["id"])
                        recent_tracks.append({
                            "id": tr["id"],
                            "name": tr.get("name"),
                            "artists": [a.get("name") for a in tr.get("artists", [])],
                            "uri": tr.get("uri"),
                            "query": f"{tr.get('name')} {tr.get('artists', [{}])[0].get('name', '')}".strip()
                        })
            except Exception as e:
                logger.debug(f"Recently played not accessible (check scopes): {e}")

            top_tracks = []
            try:
                top_resp = client.current_user_top_tracks(limit=50, time_range="short_term")
                for tr in top_resp.get("items", []):
                    if tr and tr.get("id"):
                        top_tracks.append({
                            "id": tr["id"],
                            "name": tr.get("name"),
                            "artists": [a.get("name") for a in tr.get("artists", [])],
                            "uri": tr.get("uri"),
                            "query": f"{tr.get('name')} {tr.get('artists', [{}])[0].get('name', '')}".strip()
                        })
            except Exception as e:
                logger.debug(f"Top tracks not accessible (check scopes): {e}")

            top_artists = []
            try:
                top_art_resp = client.current_user_top_artists(limit=20, time_range="short_term")
                top_artists = [a.get("name") for a in top_art_resp.get("items", [])]
            except Exception as e:
                logger.debug(f"Top artists not accessible: {e}")

            all_tracks = {t["id"]: t for t in (top_tracks + recent_tracks)}
            track_ids = list(all_tracks.keys())[:50]
            if track_ids:
                try:
                    features = self.sp.audio_features(track_ids)
                    for feat in features:
                        if feat and feat.get("id") in all_tracks:
                            all_tracks[feat["id"]]["energy"] = feat.get("energy", 0.5)
                            all_tracks[feat["id"]]["danceability"] = feat.get("danceability", 0.5)
                except Exception as ef:
                    logger.debug(f"Could not retrieve audio features: {ef}")

            energetic_list = []
            chill_list = []
            for t in all_tracks.values():
                eng = t.get("energy", 0.5)
                entry = {
                    "name": t["name"],
                    "artist": ", ".join(t["artists"]),
                    "query": t["query"],
                    "energy": eng,
                    "uri": t.get("uri")
                }
                if eng >= 0.70:
                    energetic_list.append(entry)
                elif eng <= 0.55:
                    chill_list.append(entry)

            curated_energetic = self.taste_profile.get("mood_tracks", {}).get("energetic", [])
            curated_chill = self.taste_profile.get("mood_tracks", {}).get("chill", [])

            self.taste_profile["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            if top_artists:
                self.taste_profile["top_artists"] = list(dict.fromkeys(top_artists + self.taste_profile.get("top_artists", [])))
            if recent_tracks:
                self.taste_profile["recently_played"] = recent_tracks[:30]
            self.taste_profile.setdefault("mood_tracks", {})
            self.taste_profile["mood_tracks"]["energetic"] = energetic_list or curated_energetic
            self.taste_profile["mood_tracks"]["chill"] = chill_list or curated_chill
            self.taste_profile["mood_tracks"]["general"] = (top_tracks[:15] or self.taste_profile["mood_tracks"].get("general", []))

            self._save_user_taste_profile()
            return {"success": True, "message": f"Synchronized {len(recent_tracks)} recent tracks and {len(top_tracks)} top tracks."}
        except Exception as e:
            logger.warning(f"Spotify taste sync exception: {e}")
            return {"success": False, "error": str(e), "message": "Using cached user taste profile."}

    def get_taste_summary(self) -> str:
        """Returns a concise 1-sentence summary of user's music taste for system prompt context."""
        self.load_user_taste_profile()
        top_arts = self.taste_profile.get("top_artists", [])[:5]
        genres = self.taste_profile.get("genres", [])[:4]
        fav_energetic = [t.get("name") for t in self.taste_profile.get("mood_tracks", {}).get("energetic", [])[:3]]

        art_str = ", ".join(top_arts) if top_arts else "eclipse, kets4eki, asteria, hubithekid"
        genre_str = ", ".join(genres) if genres else "hyperpop, scenecore, nightcore"
        fav_str = ", ".join(fav_energetic) if fav_energetic else "warsaw, party addict"
        return f"Top Artists: {art_str}; Frequent Genres: {genre_str}; Key Favorites: {fav_str}."

    def get_top_tracks(self, limit: int = 10, time_range: str = "short_term") -> Dict[str, Any]:
        """
        Retrieves the user's top tracks for the specified time range.
        Falls back to local user taste profile if Spotify API lacks user-top-read scope.
        """
        tracks = []
        client = self.taste_sp or (self.sp if self.has_taste_scope else None)
        if client:
            try:
                res = client.current_user_top_tracks(limit=limit, time_range=time_range)
                for item in res.get("items", []):
                    name = item.get("name")
                    artists = ", ".join(a.get("name") for a in item.get("artists", []))
                    tracks.append({"name": name, "artist": artists, "uri": item.get("uri")})
            except Exception as e:
                logger.debug(f"Could not fetch top tracks from Spotify API: {e}")

        if not tracks:
            self.load_user_taste_profile()
            curated = (
                self.taste_profile.get("mood_tracks", {}).get("energetic", []) +
                self.taste_profile.get("mood_tracks", {}).get("chill", []) +
                self.taste_profile.get("mood_tracks", {}).get("general", [])
            )
            seen = set()
            for t in curated:
                if t["name"] not in seen:
                    seen.add(t["name"])
                    tracks.append(t)
                    if len(tracks) >= limit:
                        break

        if tracks:
            count = min(limit, len(tracks))
            fmt_items = [f"{i+1}: '{t['name']}' by {t['artist'].split(',')[0].strip()}" for i, t in enumerate(tracks[:count])]
            tracks_str = ", ".join(fmt_items)
            msg = f"Your top {count} tracks this month are: {tracks_str}."
            return {"success": True, "tracks": tracks[:count], "message": msg}

        return {"success": False, "tracks": [], "message": "I couldn't retrieve your top tracks at this time."}

    def play_user_favorites(self, mood: Optional[str] = "general", preferred_device: Optional[str] = None) -> Dict[str, Any]:
        """
        Plays music tailored to the user's taste profile and mood.
        Pulls from recently played, top tracks, or curated profile.
        """
        import random
        self.load_user_taste_profile()
        mood_norm = (mood or "general").lower()
        if any(w in mood_norm for w in ("energetic", "hype", "fast", "upbeat", "workout", "gym")):
            category = "energetic"
        elif any(w in mood_norm for w in ("chill", "relaxing", "calm", "ambient", "slow", "sleep")):
            category = "chill"
        else:
            category = "general"

        candidates = self.taste_profile.get("mood_tracks", {}).get(category, [])
        if not candidates and category != "general":
            candidates = self.taste_profile.get("mood_tracks", {}).get("general", [])

        if not candidates and self.taste_profile.get("recently_played"):
            candidates = self.taste_profile["recently_played"]

        if not candidates:
            candidates = [{"name": "warsaw", "artist": "eclipse, 2504, asteria", "query": "warsaw eclipse"}]

        pick = random.choice(candidates)
        query = pick.get("query") or f"{pick.get('name')} {pick.get('artist', '')}".strip()

        res = self.start_track_or_artist(query, preferred_device=preferred_device)
        track_name = pick.get("name", self.current_track)
        artist_name = pick.get("artist", self.current_artist)

        dev_name = "Spotify"
        if res.get("device"):
            dev_name = res["device"]
        elif self.device_id:
            for d in self.get_devices():
                if d.get("id") == self.device_id:
                    dev_name = d.get("name", "Spotify")
                    break

        if category == "energetic":
            res["message"] = f"Playing energetic favorite '{track_name}' by {artist_name} on {dev_name}."
        elif category == "chill":
            res["message"] = f"Playing chill favorite '{track_name}' by {artist_name} on {dev_name}."
        else:
            res["message"] = f"Playing '{track_name}' by {artist_name} from your listening history on {dev_name}."

        return res

    def pause(self) -> Dict[str, Any]:
        """Pause active playback."""
        # Query live playback before pausing to accurately identify what was playing
        live_info = self.get_current_playback_info()
        track_name = live_info.get("track") if (live_info and live_info.get("is_playing")) else None

        self.status = "PAUSED"
        if self._is_mpris_available():
            self._run_mpris("pause")
            msg = f"Paused playback of '{track_name}'." if track_name and track_name != "None" else "Paused playback."
            return {"success": True, "status": self.status, "mode": "mpris", "message": msg}

        if self.is_authenticated and self.sp and (time.time() >= self._spotify_rate_limit_until):
            paused = False
            try:
                self.sp.pause_playback()
                paused = True
            except Exception:
                pass
            if not paused and self.device_id:
                try:
                    self.sp.pause_playback(device_id=self.device_id)
                    paused = True
                except Exception:
                    pass
            if not paused:
                try:
                    dev_id = self._find_target_device()
                    if dev_id:
                        self.sp.pause_playback(device_id=dev_id)
                except Exception:
                    pass

        msg = f"Paused playback of '{track_name}'." if track_name and track_name != "None" else "Paused playback."
        return {"success": True, "status": self.status, "mode": "spotify" if self.is_authenticated else "mock", "message": msg}

    def resume(self) -> Dict[str, Any]:
        """Resume active playback."""
        self.status = "PLAYING"
        if self._is_mpris_available():
            self._run_mpris("play")
            time.sleep(0.05)
            self._sync_mpris_state()
            msg = f"Resumed playback of '{self.current_track}'." if self.current_track and self.current_track != "None" else "Resumed playback."
            return {"success": True, "status": self.status, "mode": "mpris", "message": msg}

        if self.is_authenticated and self.sp and (time.time() >= self._spotify_rate_limit_until):
            resumed = False
            try:
                self.sp.start_playback()
                resumed = True
            except Exception:
                pass
            if not resumed and self.device_id:
                try:
                    self.sp.start_playback(device_id=self.device_id)
                    resumed = True
                except Exception:
                    pass
            if not resumed:
                try:
                    dev_id = self._find_target_device()
                    if dev_id:
                        self.sp.transfer_playback(device_id=dev_id, force_play=True)
                        resumed = True
                except Exception:
                    pass
            if not resumed:
                self.status = "STOPPED"
                return {
                    "success": False,
                    "status": self.status,
                    "mode": "spotify_error",
                    "message": "No active Spotify playback device found."
                }

        live_info = self.get_current_playback_info()
        track_name = live_info.get("track") if (live_info and live_info.get("is_playing")) else None
        msg = f"Resumed playback of '{track_name}'." if track_name and track_name != "None" else "Resumed playback."
        return {"success": True, "status": self.status, "mode": "spotify" if self.is_authenticated else "mock", "message": msg}

    def next_track(self) -> Dict[str, Any]:
        """Skip to next track."""
        if self._is_mpris_available():
            self._run_mpris("next")
            return {"success": True, "mode": "mpris", "message": "Skipped to next track."}

        if self.is_authenticated and self.sp and (time.time() >= self._spotify_rate_limit_until):
            skipped = False
            try:
                self.sp.next_track()
                skipped = True
            except Exception:
                pass
            if not skipped and self.device_id:
                try:
                    self.sp.next_track(device_id=self.device_id)
                    skipped = True
                except Exception:
                    pass
        return {"success": True, "mode": "spotify" if self.is_authenticated else "mock", "message": "Skipped to next track."}

    def previous_track(self) -> Dict[str, Any]:
        """Skip to previous track."""
        if self._is_mpris_available():
            self._run_mpris("previous")
            return {"success": True, "mode": "mpris", "message": "Returned to previous track."}

        if self.is_authenticated and self.sp and (time.time() >= self._spotify_rate_limit_until):
            prev = False
            try:
                self.sp.previous_track()
                prev = True
            except Exception:
                pass
            if not prev and self.device_id:
                try:
                    self.sp.previous_track(device_id=self.device_id)
                    prev = True
                except Exception:
                    pass
        return {"success": True, "mode": "spotify" if self.is_authenticated else "mock", "message": "Returned to previous track."}

    def stop(self) -> Dict[str, Any]:
        """Stop active playback."""
        self.status = "STOPPED"
        if self._is_mpris_available():
            self._run_mpris("stop")
            return {"success": True, "status": self.status, "mode": "mpris", "message": "Spotify playback stopped."}

        if self.is_authenticated and self.sp:
            try:
                self.sp.pause_playback()
            except Exception:
                if self.device_id:
                    try:
                        self.sp.pause_playback(device_id=self.device_id)
                    except Exception:
                        pass
        return {"success": True, "status": self.status, "mode": "spotify" if self.is_authenticated else "mock", "message": "Spotify playback stopped."}

    def set_volume(self, level: int) -> Dict[str, Any]:
        """Adjust playback volume percentage."""
        self.volume = max(0, min(100, int(level)))
        if self._is_mpris_available():
            vol_normalized = round(self.volume / 100.0, 2)
            self._run_mpris("volume", str(vol_normalized))
            return {"success": True, "volume": self.volume, "mode": "mpris", "message": f"Volume set to {self.volume}%."}

        if self.is_authenticated and self.sp:
            try:
                self.sp.volume(self.volume)
            except Exception:
                if self.device_id:
                    try:
                        self.sp.volume(self.volume, device_id=self.device_id)
                    except Exception:
                        pass
        return {"success": True, "volume": self.volume, "mode": "spotify" if self.is_authenticated else "mock", "message": f"Volume set to {self.volume}%."}

    def get_current_playback_info(self) -> Dict[str, Any]:
        """Query Spotify for live playback status, active device, and song metadata."""
        now = time.time()
        if now - self._last_playback_query < 2.5 and self._cached_playback_info is not None:
            return self._cached_playback_info

        if self._is_mpris_available():
            self._sync_mpris_state()
            if self.current_track and self.current_track != "None":
                info = {
                    "is_playing": self.status == "PLAYING",
                    "track": self.current_track,
                    "artist": self.current_artist,
                    "device": "PC (MPRIS)",
                    "status": self.status,
                    "message": f"Currently playing '{self.current_track}' by {self.current_artist} on PC." if self.status == "PLAYING" else f"Playback is currently paused on '{self.current_track}' by {self.current_artist} on PC."
                }
                self._cached_playback_info = info
                self._last_playback_query = now
                return info

        if self.is_authenticated and self.sp:
            if now < self._spotify_rate_limit_until:
                if self._cached_playback_info:
                    return self._cached_playback_info
            else:
                try:
                    curr = self.sp.currently_playing()
                    pb = self.sp.current_playback() if not curr else None
                    data = curr or pb
                    if data and data.get("item"):
                        item = data["item"]
                        self.current_track = item.get("name", "Unknown Track")
                        self.current_artist = ", ".join(a.get("name", "") for a in item.get("artists", []))
                        is_playing = data.get("is_playing", False)
                        self.status = "PLAYING" if is_playing else "PAUSED"
                        dev_name = (data.get("device") or {}).get("name", "Spotify") if data.get("device") else "Spotify"
                        images = (item.get("album") or {}).get("images") or []
                        art_url = images[0].get("url") if images and isinstance(images[0], dict) else None
                        msg = (
                            f"Currently playing '{self.current_track}' by {self.current_artist} on {dev_name}."
                            if is_playing
                            else f"Playback is currently paused on '{self.current_track}' by {self.current_artist} on {dev_name}."
                        )
                        info = {
                            "is_playing": is_playing,
                            "track": self.current_track,
                            "artist": self.current_artist,
                            "device": dev_name,
                            "status": self.status,
                            "position_ms": data.get("progress_ms"),
                            "duration_ms": item.get("duration_ms"),
                            "art_url": art_url,
                            "position_updated_at": round(now, 3),
                            "message": msg
                        }
                        self._cached_playback_info = info
                        self._last_playback_query = now
                        return info
                except Exception as e:
                    err_s = str(e).lower()
                    if "429" in err_s or "rate" in err_s:
                        self._spotify_rate_limit_until = now + 60.0
                        logger.warning("Spotify API rate-limited; pausing requests for 60s.")
                    logger.debug(f"Failed to fetch live Spotify playback: {e}")

        if self.current_track and self.current_track != "None":
            info = {
                "is_playing": self.status == "PLAYING",
                "track": self.current_track,
                "artist": self.current_artist,
                "device": "Spotify",
                "status": self.status,
                "message": f"Currently playing '{self.current_track}' by {self.current_artist}." if self.status == "PLAYING" else f"Playback is paused on '{self.current_track}' by {self.current_artist}."
            }
            self._cached_playback_info = info
            self._last_playback_query = now
            return info

        info = {
            "is_playing": False,
            "track": "None",
            "artist": "None",
            "device": "None",
            "status": "STOPPED",
            "message": "No music is currently playing."
        }
        self._cached_playback_info = info
        self._last_playback_query = now
        return info

    def get_status(self) -> Dict[str, Any]:
        """Retrieve playback telemetry."""
        info = self.get_current_playback_info()
        pos_ms = info.get("position_ms")
        upd_at = info.get("position_updated_at")
        if info.get("is_playing") and isinstance(pos_ms, (int, float)) and isinstance(upd_at, (int, float)):
            pos_ms = int(pos_ms) + max(0, int(round((time.time() - upd_at) * 1000.0)))
            dur_ms = info.get("duration_ms")
            if isinstance(dur_ms, (int, float)) and dur_ms > 0:
                pos_ms = min(int(dur_ms), pos_ms)
        return {
            "status": info.get("status", self.status),
            "current_track": info.get("track", self.current_track),
            "current_artist": info.get("artist", self.current_artist),
            "device": info.get("device", "Spotify"),
            "is_radio": self.is_radio_mode,
            "volume": self.volume,
            "is_spotify_connected": self.is_authenticated,
            "position_ms": pos_ms,
            "duration_ms": info.get("duration_ms"),
            "art_url": info.get("art_url"),
            "position_updated_at": round(time.time(), 3),
            "mode": "spotify" if self.is_authenticated else ("mpris" if self._is_mpris_available() else "mock")
        }
