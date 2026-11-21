"""
AirPlay (Shairport-Sync) Service.
Integrates with shairport-sync via system D-Bus / MPRIS (org.mpris.MediaPlayer2.ShairportSync)
and native D-Bus (org.gnome.ShairportSync).
Provides real-time playback state query, track metadata, hardware media control (play, pause, next, prev),
and instantaneous zero-latency acoustic muting (eliminating the 2.5-3.5s AirPlay protocol buffer lag).
"""

import logging
import re
import shutil
import subprocess
from typing import Dict, Any, Optional

logger = logging.getLogger(__name__)


class AirPlayService:
    """Manages Shairport-Sync AirPlay streaming on Linux."""

    def __init__(self):
        self._busctl_bin = shutil.which("busctl")
        self._last_active_volume: float = -12.0
        self._is_paused: bool = False
        self._cached_metadata: Dict[str, Optional[str]] = {"track": None, "artist": None, "album": None, "art_url": None}

    def is_available(self) -> bool:
        """Returns True if busctl and shairport-sync MPRIS service are accessible."""
        if not self._busctl_bin:
            return False
        try:
            res = subprocess.run(
                ["busctl", "--system", "status", "org.mpris.MediaPlayer2.ShairportSync"],
                capture_output=True,
                text=True,
                timeout=0.3
            )
            return res.returncode == 0
        except Exception:
            return False

    def has_stream(self) -> bool:
        """Returns True if Shairport-Sync has an active track or client connected."""
        if not self.is_available():
            return False
        meta = self.get_metadata()
        return bool(meta.get("track"))

    def get_status(self) -> str:
        """Returns 'PLAYING', 'PAUSED', or 'STOPPED'."""
        if not self._busctl_bin:
            return "STOPPED"
        try:
            res = subprocess.run(
                [
                    "busctl", "--system", "get-property",
                    "org.mpris.MediaPlayer2.ShairportSync",
                    "/org/mpris/MediaPlayer2",
                    "org.mpris.MediaPlayer2.Player",
                    "PlaybackStatus"
                ],
                capture_output=True,
                text=True,
                timeout=0.4
            )
            out = res.stdout.strip()
            if "Playing" in out:
                self._is_paused = False
                return "PLAYING"
            # In AirPlay, MPRIS only reports "Playing" or "Stopped".
            # If a track is present, "Stopped" corresponds to PAUSED state.
            if self._is_paused or self.has_stream():
                return "PAUSED"
            return "STOPPED"
        except Exception:
            return "STOPPED"

    def is_playing(self) -> bool:
        if not self._busctl_bin:
            return False
        try:
            res = subprocess.run(
                [
                    "busctl", "--system", "get-property",
                    "org.mpris.MediaPlayer2.ShairportSync",
                    "/org/mpris/MediaPlayer2",
                    "org.mpris.MediaPlayer2.Player",
                    "PlaybackStatus"
                ],
                capture_output=True,
                text=True,
                timeout=0.4
            )
            return "Playing" in res.stdout
        except Exception:
            return False

    def get_volume_db(self) -> float:
        """Retrieves current volume in dB from ShairportSync (e.g. 0.0 down to -144.0 dB)."""
        if not self._busctl_bin:
            return self._last_active_volume
        try:
            res = subprocess.run(
                [
                    "busctl", "--system", "get-property",
                    "org.gnome.ShairportSync",
                    "/org/gnome/ShairportSync",
                    "org.gnome.ShairportSync",
                    "Volume"
                ],
                capture_output=True,
                text=True,
                timeout=0.3
            )
            val_str = res.stdout.strip().replace("d", "").strip()
            val = float(val_str)
            if val > -140.0:
                self._last_active_volume = val
            return val
        except Exception:
            return self._last_active_volume

    def set_volume_db(self, vol_db: float) -> bool:
        """Directly sets Shairport-Sync software volume in dB (-144.0 dB represents hardware mute)."""
        if not self._busctl_bin:
            return False
        try:
            subprocess.run(
                [
                    "busctl", "--system", "set-property",
                    "org.gnome.ShairportSync",
                    "/org/gnome/ShairportSync",
                    "org.gnome.ShairportSync",
                    "Volume", "d", "--", str(float(vol_db))
                ],
                capture_output=True,
                text=True,
                timeout=0.4
            )
            return True
        except Exception as e:
            logger.debug(f"Failed to set Shairport-Sync volume: {e}")
            return False

    def set_volume_percent(self, percent: int) -> bool:
        """Maps 0-100% volume onto AirPlay's standard dB range (-30.0 dB to 0.0 dB, -144.0 dB mute)."""
        lvl = max(0, min(100, int(percent)))
        if lvl == 0:
            return self.set_volume_db(-144.0)
        vol_db = round(-30.0 + (lvl / 100.0) * 30.0, 2)
        self._last_active_volume = vol_db
        return self.set_volume_db(vol_db)

    def get_metadata(self) -> Dict[str, Optional[str]]:
        """Extracts current AirPlay track, artist, album, and art URL."""
        if not self._busctl_bin:
            return self._cached_metadata
        try:
            res = subprocess.run(
                [
                    "busctl", "--system", "get-property",
                    "org.mpris.MediaPlayer2.ShairportSync",
                    "/org/mpris/MediaPlayer2",
                    "org.mpris.MediaPlayer2.Player",
                    "Metadata"
                ],
                capture_output=True,
                text=True,
                timeout=0.5
            )
            raw = res.stdout
            title_m = re.search(r'\"xesam:title\"\s+s\s+\"([^\"]+)\"', raw)
            artist_m = re.search(r'\"xesam:artist\"\s+as\s+\d+\s+\"([^\"]+)\"', raw)
            album_m = re.search(r'\"xesam:album\"\s+s\s+\"([^\"]+)\"', raw)
            art_m = re.search(r'\"mpris:artUrl\"\s+s\s+\"([^\"]+)\"', raw)

            if title_m:
                meta = {
                    "track": title_m.group(1),
                    "artist": artist_m.group(1) if artist_m else "Apple Device",
                    "album": album_m.group(1) if album_m else None,
                    "art_url": art_m.group(1) if art_m else None,
                }
                self._cached_metadata = meta
                return meta
            return self._cached_metadata
        except Exception:
            return self._cached_metadata

    def pause(self) -> Dict[str, Any]:
        """
        Instantly silences AirPlay playback (0ms latency) and dispatches pause to sender.
        Eliminates the standard 2.5-3.5s AirPlay protocol buffer drain delay.
        Restores volume after buffer drain so subsequent playback from device is audible.
        """
        if not self._busctl_bin:
            return {"success": False, "message": "AirPlay service unavailable."}
        try:
            self._is_paused = True

            # 1. Capture current unmuted volume
            curr_vol = self.get_volume_db()
            if curr_vol > -140.0:
                self._last_active_volume = curr_vol

            # 2. INSTANT MUTE: Zero out software volume immediately (-144.0 dB)
            self.set_volume_db(-144.0)

            # 3. Dispatches pause commands to MPRIS and DACP
            subprocess.run(
                [
                    "busctl", "--system", "call",
                    "org.mpris.MediaPlayer2.ShairportSync",
                    "/org/mpris/MediaPlayer2",
                    "org.mpris.MediaPlayer2.Player",
                    "Pause"
                ],
                capture_output=True,
                text=True,
                timeout=0.4
            )
            subprocess.run(
                [
                    "busctl", "--system", "call",
                    "org.gnome.ShairportSync",
                    "/org/gnome/ShairportSync",
                    "org.gnome.ShairportSync",
                    "RemoteCommand", "s", "pause"
                ],
                capture_output=True,
                text=True,
                timeout=0.4
            )

            # 4. Safely restore volume after buffer drain (1.2s) so subsequent user play on phone is audible
            target_vol = self._last_active_volume if self._last_active_volume > -140.0 else -12.0
            import threading
            threading.Timer(1.2, lambda: self.set_volume_db(target_vol)).start()

            return {"success": True, "message": "AirPlay playback paused instantly."}
        except Exception as e:
            return {"success": False, "message": f"Failed to pause AirPlay: {e}"}

    def resume(self) -> Dict[str, Any]:
        """
        Resumes AirPlay stream and restores pre-pause active volume.
        """
        if not self._busctl_bin:
            return {"success": False, "message": "AirPlay service unavailable."}
        try:
            self._is_paused = False

            # 1. Restore previous volume
            target_vol = self._last_active_volume if self._last_active_volume > -140.0 else -12.0
            self.set_volume_db(target_vol)

            # 2. Dispatch resume commands to MPRIS and DACP
            subprocess.run(
                [
                    "busctl", "--system", "call",
                    "org.mpris.MediaPlayer2.ShairportSync",
                    "/org/mpris/MediaPlayer2",
                    "org.mpris.MediaPlayer2.Player",
                    "Play"
                ],
                capture_output=True,
                text=True,
                timeout=0.4
            )
            subprocess.run(
                [
                    "busctl", "--system", "call",
                    "org.gnome.ShairportSync",
                    "/org/gnome/ShairportSync",
                    "org.gnome.ShairportSync",
                    "RemoteCommand", "s", "playpause"
                ],
                capture_output=True,
                text=True,
                timeout=0.4
            )
            return {"success": True, "message": "AirPlay playback resumed."}
        except Exception as e:
            return {"success": False, "message": f"Failed to resume AirPlay: {e}"}

    def stop(self) -> Dict[str, Any]:
        """Stops AirPlay stream and silences output instantly."""
        if not self._busctl_bin:
            return {"success": False, "message": "AirPlay service unavailable."}
        try:
            self._is_paused = True
            curr_vol = self.get_volume_db()
            if curr_vol > -140.0:
                self._last_active_volume = curr_vol
            self.set_volume_db(-144.0)

            subprocess.run(
                [
                    "busctl", "--system", "call",
                    "org.mpris.MediaPlayer2.ShairportSync",
                    "/org/mpris/MediaPlayer2",
                    "org.mpris.MediaPlayer2.Player",
                    "Stop"
                ],
                capture_output=True,
                text=True,
                timeout=0.4
            )

            # Safely restore listening volume after 0.6s buffer drain so subsequent play is audible
            target_vol = self._last_active_volume if self._last_active_volume > -140.0 else -12.0
            import threading
            threading.Timer(0.6, lambda: self.set_volume_db(target_vol)).start()

            return {"success": True, "message": "AirPlay playback stopped."}
        except Exception as e:
            return {"success": False, "message": f"Failed to stop AirPlay: {e}"}

    def next_track(self) -> Dict[str, Any]:
        """Skips to next track on AirPlay device and ensures volume is unmuted."""
        if not self._busctl_bin:
            return {"success": False, "message": "AirPlay service unavailable."}
        try:
            self._is_paused = False
            # Ensure unmuted
            target_vol = self._last_active_volume if self._last_active_volume > -140.0 else -12.0
            self.set_volume_db(target_vol)

            subprocess.run(
                [
                    "busctl", "--system", "call",
                    "org.mpris.MediaPlayer2.ShairportSync",
                    "/org/mpris/MediaPlayer2",
                    "org.mpris.MediaPlayer2.Player",
                    "Next"
                ],
                capture_output=True,
                text=True,
                timeout=0.4
            )
            subprocess.run(
                [
                    "busctl", "--system", "call",
                    "org.gnome.ShairportSync",
                    "/org/gnome/ShairportSync",
                    "org.gnome.ShairportSync",
                    "RemoteCommand", "s", "nextitem"
                ],
                capture_output=True,
                text=True,
                timeout=0.4
            )
            return {"success": True, "message": "Skipped to next AirPlay track."}
        except Exception as e:
            return {"success": False, "message": f"Failed to skip track: {e}"}

    def previous_track(self) -> Dict[str, Any]:
        """Returns to previous track on AirPlay device and ensures volume is unmuted."""
        if not self._busctl_bin:
            return {"success": False, "message": "AirPlay service unavailable."}
        try:
            self._is_paused = False
            target_vol = self._last_active_volume if self._last_active_volume > -140.0 else -12.0
            self.set_volume_db(target_vol)

            subprocess.run(
                [
                    "busctl", "--system", "call",
                    "org.mpris.MediaPlayer2.ShairportSync",
                    "/org/mpris/MediaPlayer2",
                    "org.mpris.MediaPlayer2.Player",
                    "Previous"
                ],
                capture_output=True,
                text=True,
                timeout=0.4
            )
            subprocess.run(
                [
                    "busctl", "--system", "call",
                    "org.gnome.ShairportSync",
                    "/org/gnome/ShairportSync",
                    "org.gnome.ShairportSync",
                    "RemoteCommand", "s", "previtem"
                ],
                capture_output=True,
                text=True,
                timeout=0.4
            )
            return {"success": True, "message": "Returned to previous AirPlay track."}
        except Exception as e:
            return {"success": False, "message": f"Failed to go back: {e}"}
