"""
Device & PC Control Service for Autonomous Intelligent Speaker.
Integrates KDE Connect and Linux MPRIS (playerctl) across local and LAN nodes.
Allows controlling PC workstation, finding/ringing paired phones/tablets,
locking screens, sending desktop notifications, and routing media playback.
"""

import os
import re
import shutil
import socket
import subprocess
import logging
import threading
import time
from typing import Dict, Any, List, Optional

logger = logging.getLogger("device_control")


class DeviceControlService:
    """
    Manages local and remote PC/device actions via KDE Connect, playerctl, and systemd.
    Auto-detects whether running on PC or Raspberry Pi, using direct execution or LAN SSH.
    """

    def __init__(
        self,
        pc_host: str = "192.168.50.210",
        pc_user: str = "melgvor",
        pc_dbus_uid: int = 1000,
    ):
        self.pc_host = pc_host
        self.pc_user = pc_user
        self.pc_dbus_uid = pc_dbus_uid

        # Determine if we are running locally on the PC or remotely on Raspberry Pi
        self.is_pc = self._detect_if_running_on_pc()

        self._cached_devices: List[Dict[str, Any]] = []
        self._last_device_scan: float = 0.0

    def _detect_if_running_on_pc(self) -> bool:
        """Checks if current node is the main PC workstation."""
        hostname = socket.gethostname().lower()
        if "pi" in hostname:
            return False
        # Check local IPs
        try:
            res = subprocess.run(["hostname", "-I"], capture_output=True, text=True, timeout=1.0)
            if self.pc_host in res.stdout:
                return True
        except Exception:
            pass
        return "jarvis-pi" not in hostname

    def _execute_cmd(self, cmd_list: List[str], on_pc: bool = True, timeout: float = 2.0) -> subprocess.CompletedProcess:
        """
        Executes command either locally or via SSH to the PC workstation with D-Bus environment.
        """
        dbus_env = f"DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/{self.pc_dbus_uid}/bus"

        if on_pc and not self.is_pc:
            # Running on Raspberry Pi -> execute on PC via SSH
            cmd_str = " ".join(cmd_list)
            remote_cmd = f"{dbus_env} {cmd_str}"
            ssh_cmd = [
                "ssh",
                "-o", "BatchMode=yes",
                "-o", "ConnectTimeout=2",
                f"{self.pc_user}@{self.pc_host}",
                remote_cmd
            ]
            return subprocess.run(ssh_cmd, capture_output=True, text=True, timeout=timeout)
        else:
            # Running on PC directly
            env = os.environ.copy()
            if "DBUS_SESSION_BUS_ADDRESS" not in env:
                env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path=/run/user/{self.pc_dbus_uid}/bus"
            return subprocess.run(cmd_list, env=env, capture_output=True, text=True, timeout=timeout)

    # =========================================================================
    # KDE Connect Device Integrations
    # =========================================================================

    def list_devices(self, force_refresh: bool = False) -> List[Dict[str, Any]]:
        """
        Returns list of all paired and available devices discovered by KDE Connect (cached 30s).
        """
        now = time.time()
        if not force_refresh and (now - self._last_device_scan < 30.0) and self._cached_devices:
            return self._cached_devices

        devices = []
        try:
            res = self._execute_cmd(["kdeconnect-cli", "-l"], timeout=1.5)
            if res.returncode == 0:
                for line in res.stdout.strip().splitlines():
                    line = line.strip()
                    if not line.startswith("-"):
                        continue
                    # Format: - DeviceName: device_id (status)
                    match = re.match(r"^-\s+(.*?):\s+([a-zA-Z0-9_\-]+)\s*(.*)$", line)
                    if match:
                        name, dev_id, status = match.groups()
                        is_reachable = "reachable" in status.lower() or "via" in status.lower()
                        devices.append({
                            "name": name.strip(),
                            "id": dev_id.strip(),
                            "status": status.strip("() "),
                            "reachable": is_reachable
                        })
                self._cached_devices = devices
                self._last_device_scan = now
        except Exception as e:
            logger.debug(f"Failed to list KDE Connect devices: {e}")
        return devices if devices else self._cached_devices

    def ring_device(self, target: str = "phone") -> Dict[str, Any]:
        """
        Rings a paired mobile device or tablet to help locate it.
        """
        devices = self.list_devices()
        if not devices:
            return {"success": False, "message": "No paired KDE Connect devices found."}

        target_lower = target.lower()
        matched = None

        # Look for device matching target (e.g. "phone", "iphone", "tablet", "s9", or exact name)
        for dev in devices:
            d_name = dev["name"].lower()
            if target_lower in d_name:
                matched = dev
                break

        # Fallback to first reachable device
        if not matched:
            for dev in devices:
                if dev["reachable"]:
                    matched = dev
                    break

        if not matched:
            matched = devices[0]

        try:
            res = self._execute_cmd(["kdeconnect-cli", "-d", matched["id"], "--ring"])
            if res.returncode == 0:
                return {
                    "success": True,
                    "device": matched["name"],
                    "message": f"Ringing {matched['name']} now."
                }
        except Exception as e:
            logger.warning(f"Error ringing device: {e}")

        return {"success": False, "message": f"Could not reach {matched['name']}."}

    def ping_device(self, message: str, target: Optional[str] = None) -> Dict[str, Any]:
        """
        Sends a notification ping to a paired device.
        """
        devices = self.list_devices()
        if not devices:
            return {"success": False, "message": "No paired KDE Connect devices found."}

        dev_id = devices[0]["id"]
        dev_name = devices[0]["name"]
        if target:
            t_lower = target.lower()
            for d in devices:
                if t_lower in d["name"].lower():
                    dev_id = d["id"]
                    dev_name = d["name"]
                    break

        try:
            res = self._execute_cmd(["kdeconnect-cli", "-d", dev_id, "--ping-msg", message])
            if res.returncode == 0:
                return {"success": True, "device": dev_name, "message": f"Notification sent to {dev_name}."}
        except Exception as e:
            logger.warning(f"Error pinging device: {e}")

        return {"success": False, "message": f"Failed to send notification to {dev_name}."}

    def lock_pc(self) -> Dict[str, Any]:
        """
        Locks the PC workstation desktop session for privacy/security.
        """
        try:
            # 1. Try loginctl lock-session
            res = self._execute_cmd(["loginctl", "lock-session"])
            if res.returncode == 0:
                return {"success": True, "message": "Workstation locked."}
        except Exception:
            pass

        try:
            # 2. Try kdeconnect-cli lock
            res = self._execute_cmd(["kdeconnect-cli", "--lock"])
            if res.returncode == 0:
                return {"success": True, "message": "Workstation locked."}
        except Exception:
            pass

        return {"success": False, "message": "Unable to lock PC session."}

    # =========================================================================
    # PC Workstation Media Controls (playerctl & KDE Connect mprisremote)
    # =========================================================================

    def kdeconnect_media_action(self, action: str, device_id: Optional[str] = None) -> Dict[str, Any]:
        """
        Dispatches media playback action to paired KDE Connect devices (phones/tablets).
        Action: Play, Pause, PlayPause, Stop, Next, Previous
        """
        action_map = {
            "play": "Play",
            "pause": "Pause",
            "play-pause": "PlayPause",
            "playpause": "PlayPause",
            "stop": "Stop",
            "next": "Next",
            "previous": "Previous",
            "prev": "Previous",
        }
        act_dbus = action_map.get(action.lower(), "PlayPause")

        devices = self.list_devices()
        target_devices = [d for d in devices if d.get("reachable")] if not device_id else [d for d in devices if d.get("id") == device_id]

        dispatched = []
        for dev in target_devices:
            dev_id = dev["id"]
            dbus_path = f"/modules/kdeconnect/devices/{dev_id}/mprisremote"
            dbus_cmd = [
                "busctl", "--user", "call",
                "org.kde.kdeconnect",
                dbus_path,
                "org.kde.kdeconnect.device.mprisremote",
                "sendAction", "s", act_dbus
            ]
            try:
                res = self._execute_cmd(dbus_cmd)
                if res.returncode == 0:
                    dispatched.append(dev.get("name", dev_id))
            except Exception as e:
                logger.debug(f"Failed to send KDE Connect media action to {dev_id}: {e}")

        if dispatched:
            return {"success": True, "action": act_dbus, "devices": dispatched, "message": f"{act_dbus} sent to {', '.join(dispatched)} via KDE Connect."}
        return {"success": False, "message": "No reachable KDE Connect devices with media controls."}

    def get_pc_media_info(self) -> Dict[str, Any]:
        """
        Retrieves live telemetry of players running on the PC workstation (Spotify, browsers, VLC).
        """
        try:
            res = self._execute_cmd([
                "playerctl", "metadata", "--format", "{{ playerName }}|||{{ artist }}|||{{ title }}|||{{ status }}"
            ])
            if res.returncode == 0 and res.stdout.strip():
                parts = res.stdout.strip().split("|||")
                if len(parts) >= 4:
                    player, artist, title, status = parts[0], parts[1], parts[2], parts[3]
                    is_playing = status.lower() == "playing"
                    return {
                        "is_playing": is_playing,
                        "player": player,
                        "artist": artist if artist else "Unknown Artist",
                        "track": title if title else "Unknown Track",
                        "status": "PLAYING" if is_playing else "PAUSED",
                        "message": f"Currently playing '{title}' by {artist} on PC ({player})." if is_playing else f"Playback is paused on '{title}' by {artist} on PC ({player})."
                    }
        except Exception as e:
            logger.debug(f"Failed to query PC media info: {e}")

        return {"is_playing": False, "status": "STOPPED", "track": None, "artist": None, "player": None}

    def pc_media_action(self, action: str, player: Optional[str] = None) -> Dict[str, Any]:
        """
        Dispatches media commands across PC workstation players (Spotify, browser videos, VLC)
        and paired KDE Connect devices.
        Actions: play, pause, play-pause, next, previous, stop
        """
        act = action.lower()
        if act not in ("play", "pause", "play-pause", "next", "previous", "stop"):
            act = "play-pause"

        # 1. Asynchronously dispatch to paired KDE Connect devices (phone/tablet)
        try:
            threading.Thread(target=self.kdeconnect_media_action, args=(act,), daemon=True).start()
        except Exception:
            pass

        # 2. Universal pause/stop across ALL PC players (stops videos, Spotify, YouTube, etc.)
        if act in ("pause", "stop") and (player is None or player == "all"):
            try:
                res = self._execute_cmd(["playerctl", "-a", act], timeout=0.4)
                if res.returncode == 0:
                    return {
                        "success": True,
                        "action": act,
                        "player": "all",
                        "message": "Paused media across all PC players and connected devices." if act == "pause" else "Stopped media across all PC players and connected devices."
                    }
            except Exception as e:
                logger.warning(f"Failed to execute universal PC playerctl {act}: {e}")

        # 3. Targeted or active player control
        try:
            if player:
                cmd = ["playerctl", "-p", player, "play-pause" if act == "play" else act]
            else:
                # Prioritize Spotify on PC if present, otherwise active player
                cmd = ["playerctl", "-p", "spotify", "play-pause" if act == "play" else act]
                res = self._execute_cmd(cmd, timeout=0.4)
                if res.returncode == 0:
                    info = self.get_pc_media_info()
                    track = info.get("track")
                    artist = info.get("artist")
                    msg = f"{act.capitalize()} dispatched to PC Spotify: '{track}' by {artist}." if track else f"{act.capitalize()} dispatched to PC Spotify."
                    return {"success": True, "action": act, "player": "spotify", "track": track, "artist": artist, "message": msg}

                # Fallback to general playerctl
                cmd = ["playerctl", "play-pause" if act == "play" else act]

            res = self._execute_cmd(cmd, timeout=0.4)
            if res.returncode == 0:
                info = self.get_pc_media_info()
                track = info.get("track")
                artist = info.get("artist")
                p_name = info.get("player") or player or "PC"
                msg = f"{act.capitalize()} dispatched to {p_name}: '{track}' by {artist}." if track else f"{act.capitalize()} dispatched to {p_name}."
                return {"success": True, "action": act, "player": p_name, "track": track, "artist": artist, "message": msg}
        except Exception as e:
            logger.warning(f"PC media action failed: {e}")

        return {"success": False, "message": f"Could not control media on PC or connected devices."}

    def pc_set_volume(self, level: int) -> Dict[str, Any]:
        """
        Sets PC master audio volume (0-100%).
        """
        lvl = max(0, min(100, int(level)))
        try:
            # Using wpctl or amixer
            res = self._execute_cmd(["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", f"{lvl}%"])
            if res.returncode == 0:
                return {"success": True, "volume": lvl, "message": f"PC volume set to {lvl}%."}
        except Exception:
            pass

        try:
            res = self._execute_cmd(["amixer", "-D", "pulse", "sset", "Master", f"{lvl}%"])
            if res.returncode == 0:
                return {"success": True, "volume": lvl, "message": f"PC volume set to {lvl}%."}
        except Exception:
            pass

        return {"success": False, "message": "Failed to adjust PC volume."}
