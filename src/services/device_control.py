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

    def _execute_cmd(self, cmd_list: List[str], on_pc: bool = True) -> subprocess.CompletedProcess:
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
                "-o", "ConnectTimeout=3",
                f"{self.pc_user}@{self.pc_host}",
                remote_cmd
            ]
            return subprocess.run(ssh_cmd, capture_output=True, text=True, timeout=5.0)
        else:
            # Running on PC directly
            env = os.environ.copy()
            if "DBUS_SESSION_BUS_ADDRESS" not in env:
                env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path=/run/user/{self.pc_dbus_uid}/bus"
            return subprocess.run(cmd_list, env=env, capture_output=True, text=True, timeout=5.0)

    # =========================================================================
    # KDE Connect Device Integrations
    # =========================================================================

    def list_devices(self) -> List[Dict[str, Any]]:
        """
        Returns list of all paired and available devices discovered by KDE Connect.
        """
        devices = []
        try:
            res = self._execute_cmd(["kdeconnect-cli", "-l"])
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
        except Exception as e:
            logger.warning(f"Failed to list KDE Connect devices: {e}")
        return devices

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
    # PC Workstation Media Controls (playerctl)
    # =========================================================================

    def pc_media_action(self, action: str, player: str = "spotify") -> Dict[str, Any]:
        """
        Dispatches media commands directly to PC workstation players (spotify, firefox, etc.).
        Actions: play, pause, play-pause, next, previous, stop
        """
        act = action.lower()
        if act not in ("play", "pause", "play-pause", "next", "previous", "stop"):
            act = "play-pause"

        try:
            res = self._execute_cmd(["playerctl", "-p", player, act])
            if res.returncode == 0:
                return {"success": True, "action": act, "player": player, "message": f"{act.capitalize()} dispatched to PC {player}."}
        except Exception as e:
            logger.warning(f"PC media action failed: {e}")

        return {"success": False, "message": f"Could not control PC {player}."}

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
