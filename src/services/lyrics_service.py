"""
Time-Synced Song Lyrics Service powered by LRCLIB (free, no API key).
Fetches and caches synchronized LRC lyrics (`[mm:ss.xx] line`) with plain-text fallback
so the J.A.R.V.I.S. HUD can highlight the active lyric line in real time.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

_LRC_TIME_RE = re.compile(r"\[(\d{1,3}):(\d{2})(?:\.(\d{1,3}))?\]")


def parse_lrc_lyrics(lrc_text: str) -> List[Dict[str, Any]]:
    """Parses LRC synced lyrics into sorted `[{'time_ms': int, 'text': str}]` entries."""
    if not lrc_text:
        return []
    entries: List[Dict[str, Any]] = []
    for raw_line in lrc_text.splitlines():
        matches = list(_LRC_TIME_RE.finditer(raw_line))
        if not matches:
            continue
        lyric_text = _LRC_TIME_RE.sub("", raw_line).strip()
        for m in matches:
            mins = int(m.group(1))
            secs = int(m.group(2))
            frac = m.group(3) or "0"
            if len(frac) == 1:
                ms = int(frac) * 100
            elif len(frac) == 2:
                ms = int(frac) * 10
            else:
                ms = int(frac[:3])
            time_ms = (mins * 60 + secs) * 1000 + ms
            entries.append({"time_ms": time_ms, "text": lyric_text})

    entries.sort(key=lambda item: item["time_ms"])
    # Drop consecutive empty spacers while keeping intentional instrumental breaks
    cleaned: List[Dict[str, Any]] = []
    for item in entries:
        if not item["text"] and (not cleaned or not cleaned[-1]["text"]):
            continue
        cleaned.append(item)
    return cleaned


def _clean_track_title(title: str) -> str:
    """Strips common suffixes like '(feat. ...)', '- Remastered', '- Radio Edit' for fallback search."""
    s = re.sub(r"\s*[\(\[].*?[\)\]]", "", title or "")
    s = re.sub(r"\s*-\s*(?:remaster(?:ed)?|radio edit|single version|album version|explicit|clean|live).*$", "", s, flags=re.IGNORECASE)
    return s.strip()


def _primary_artist(artist: str) -> str:
    if not artist:
        return ""
    if artist.strip().lower() in ("spotify", "local stream", "apple device", "none", "unknown"):
        return ""
    return artist.split(",")[0].strip()


class LyricsService:
    """Thread-safe, cached LRCLIB lyrics client."""

    def __init__(self, timeout: float = 4.0, max_cache: int = 128):
        self.timeout = float(timeout)
        self.max_cache = int(max_cache)
        self._cache: Dict[Tuple[str, str], Dict[str, Any]] = {}
        self._lock = threading.Lock()

    def _http_get_json(self, path: str, params: Dict[str, Any]) -> Optional[Any]:
        clean_params = {k: str(v) for k, v in params.items() if v is not None and str(v).strip() != ""}
        url = f"https://lrclib.net{path}?{urllib.parse.urlencode(clean_params)}"
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "JARVIS-Autonomous-Speaker/1.0 (+https://github.com)"},
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                if resp.status == 200:
                    return json.loads(resp.read().decode("utf-8", errors="ignore"))
        except Exception as exc:
            logger.debug(f"LRCLIB request {path} skipped: {exc}")
        return None

    @staticmethod
    def _format_record(rec: Dict[str, Any], track: str, artist: str) -> Dict[str, Any]:
        if rec.get("instrumental"):
            return {
                "found": True,
                "synced": False,
                "instrumental": True,
                "track": rec.get("trackName") or track,
                "artist": rec.get("artistName") or artist,
                "lines": [],
                "source": "lrclib",
            }
        synced_raw = rec.get("syncedLyrics") or ""
        if synced_raw.strip():
            lines = parse_lrc_lyrics(synced_raw)
            if lines:
                return {
                    "found": True,
                    "synced": True,
                    "instrumental": False,
                    "track": rec.get("trackName") or track,
                    "artist": rec.get("artistName") or artist,
                    "lines": lines,
                    "source": "lrclib",
                }
        plain_raw = rec.get("plainLyrics") or ""
        if plain_raw.strip():
            lines = [{"time_ms": None, "text": ln.strip()} for ln in plain_raw.splitlines() if ln.strip()]
            return {
                "found": True,
                "synced": False,
                "instrumental": False,
                "track": rec.get("trackName") or track,
                "artist": rec.get("artistName") or artist,
                "lines": lines,
                "source": "lrclib",
            }
        return {
            "found": False,
            "synced": False,
            "instrumental": False,
            "track": track,
            "artist": artist,
            "lines": [],
            "source": "lrclib",
        }

    def get_lyrics(
        self,
        track: str,
        artist: str = "",
        duration_s: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Fetches synced or plain lyrics for a track with in-memory caching."""
        clean_track = (track or "").strip()
        clean_artist = (artist or "").strip()
        if not clean_track or clean_track.lower() in ("none", "daily ambient radio"):
            return {
                "found": False,
                "synced": False,
                "instrumental": False,
                "track": clean_track,
                "artist": clean_artist,
                "lines": [],
                "source": "none",
            }

        cache_key = (clean_track.lower(), clean_artist.lower())
        with self._lock:
            cached = self._cache.get(cache_key)
            if cached is not None:
                return cached

        prim_artist = _primary_artist(clean_artist)
        best_rec: Optional[Dict[str, Any]] = None

        # 1. Exact lookup when artist is known
        if prim_artist:
            params: Dict[str, Any] = {"track_name": clean_track, "artist_name": prim_artist}
            if duration_s and duration_s > 10:
                params["duration"] = int(round(duration_s))
            rec = self._http_get_json("/api/get", params)
            if isinstance(rec, dict) and (rec.get("syncedLyrics") or rec.get("plainLyrics") or rec.get("instrumental")):
                best_rec = rec

        # 2. Search fallback (handles remixes, multiple artists, slight title differences)
        if best_rec is None:
            search_queries = []
            stripped = _clean_track_title(clean_track)
            if prim_artist:
                search_queries.append({"track_name": clean_track, "artist_name": prim_artist})
                if stripped and stripped.lower() != clean_track.lower():
                    search_queries.append({"track_name": stripped, "artist_name": prim_artist})
            else:
                search_queries.append({"track_name": clean_track})
                if stripped and stripped.lower() != clean_track.lower():
                    search_queries.append({"track_name": stripped})
                search_queries.append({"q": clean_track})

            target_t_low = (stripped or clean_track).lower()
            target_a_low = prim_artist.lower()

            for q_params in search_queries:
                results = self._http_get_json("/api/search", q_params)
                if isinstance(results, list) and results:
                    # Prefer exact track title match, artist match, synced lyrics, and closest duration
                    def _score(item: Dict[str, Any]) -> Tuple[int, int, int, float]:
                        item_t = _clean_track_title(str(item.get("trackName") or "")).lower()
                        item_a = str(item.get("artistName") or "").lower()
                        title_match = 2 if item_t == target_t_low else (1 if (target_t_low in item_t or item_t in target_t_low) else 0)
                        artist_match = 1 if (not target_a_low or target_a_low in item_a or item_a in target_a_low) else 0
                        has_sync = 2 if item.get("syncedLyrics") else (1 if item.get("plainLyrics") else 0)
                        dur_pen = 0.0
                        if duration_s and item.get("duration"):
                            dur_pen = -abs(float(item["duration"]) - float(duration_s))
                        return (title_match, artist_match, has_sync, dur_pen)

                    ranked = sorted(results, key=_score, reverse=True)
                    top = ranked[0]
                    if top.get("syncedLyrics") or top.get("plainLyrics") or top.get("instrumental"):
                        best_rec = top
                        break

        result = (
            self._format_record(best_rec, clean_track, clean_artist)
            if best_rec is not None
            else {
                "found": False,
                "synced": False,
                "instrumental": False,
                "track": clean_track,
                "artist": clean_artist,
                "lines": [],
                "source": "lrclib",
            }
        )

        with self._lock:
            if len(self._cache) >= self.max_cache:
                self._cache.pop(next(iter(self._cache)))
            self._cache[cache_key] = result
        return result


_lyrics_service_singleton: Optional[LyricsService] = None


def get_lyrics_service() -> LyricsService:
    global _lyrics_service_singleton
    if _lyrics_service_singleton is None:
        _lyrics_service_singleton = LyricsService()
    return _lyrics_service_singleton
