"""
Device & PC Control Service for Autonomous Intelligent Speaker.
Integrates KDE Connect and Linux MPRIS (playerctl) across local and LAN nodes.
Allows controlling PC workstation, finding/ringing paired phones/tablets,
locking screens, sending desktop notifications, and routing media playback.
"""

import os
import re
import shlex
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
        self._pre_sleep_audio_output: Optional[str] = None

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
            # Running on Raspberry Pi -> execute on PC via SSH (properly shell-quoted)
            cmd_str = shlex.join(cmd_list)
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
            res = self._execute_cmd(["kdeconnect-cli", "-l"], timeout=2.0 if self.is_pc else 5.0)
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

    def control_host_reasoning(self, enabled: bool, stop_all: bool = False) -> Dict[str, Any]:
        """
        Starts or stops the workstation LAN reasoning services (Ollama / OmniRoute) asynchronously.
        - enabled=False, stop_all=False -> stops Ollama only (frees GPU VRAM, keeps Cloud Relay)
        - enabled=False, stop_all=True  -> stops entire host server (Ollama + OmniRoute + Relay)
        - enabled=True                  -> starts host services via start-jarvis
        """
        if enabled:
            cmd = ["/home/melgvor/.local/bin/start-jarvis"]
            msg = "LAN reasoning enabled. Starting workstation host services."
        elif stop_all:
            cmd = ["/home/melgvor/.local/bin/stop-jarvis"]
            msg = "LAN reasoning disabled and workstation host server stopped."
        else:
            cmd = ["/home/melgvor/.local/bin/jarvis-host", "stop-lan"]
            msg = "LAN reasoning disabled and Ollama stopped to free GPU memory."

        def _dispatch():
            try:
                self._execute_cmd(cmd, on_pc=True, timeout=15.0)
            except Exception as e:
                logger.debug(f"Host reasoning command failed ({cmd}): {e}")

        try:
            threading.Thread(target=_dispatch, daemon=True).start()
        except Exception:
            pass

        return {"success": True, "enabled": enabled, "stop_all": stop_all, "message": msg}

    # =========================================================================
    # PC Workstation Media Controls (playerctl & KDE Connect mprisremote)
    # =========================================================================

    def _match_kdeconnect_devices(
        self,
        devices: List[Dict[str, Any]],
        device_id: Optional[str] = None,
        target: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Filters KDE Connect devices by explicit ID or friendly target ('tablet', 'phone', 's9')."""
        if device_id:
            return [d for d in devices if d.get("id") == device_id]

        reachable = [d for d in devices if d.get("reachable")]
        if not target:
            return reachable

        t = target.strip().lower()
        tablet_aliases = ("tablet", "tab", "s9", "galaxy tab", "ipad")
        phone_aliases = ("phone", "mobile", "iphone", "pixel", "smartphone")

        matched = []
        for dev in reachable:
            d_name = dev.get("name", "").lower()
            if t in d_name:
                matched.append(dev)
            elif any(a in t for a in tablet_aliases) and any(k in d_name for k in ("tab", "ipad", "s9", "s8", "s10")):
                matched.append(dev)
            elif any(a in t for a in phone_aliases) and any(k in d_name for k in ("phone", "pixel", "oneplus", "xiaomi")):
                matched.append(dev)

        return matched if matched else reachable

    def _select_kdeconnect_player(self, dev_id: str, media_hint: Optional[str] = None) -> Optional[str]:
        """Refreshes mprisremote playerList on a KDE Connect device and selects the best matching player."""
        dbus_path = f"/modules/kdeconnect/devices/{dev_id}/mprisremote"
        iface = "org.kde.kdeconnect.device.mprisremote"
        cmd_timeout = 1.0 if self.is_pc else 3.0
        try:
            self._execute_cmd(
                ["busctl", "--user", "call", "org.kde.kdeconnect", dbus_path, iface, "requestPlayerList"],
                timeout=cmd_timeout,
            )
            res = self._execute_cmd(
                ["busctl", "--user", "get-property", "org.kde.kdeconnect", dbus_path, iface, "playerList"],
                timeout=cmd_timeout,
            )
            if res.returncode != 0 or not res.stdout.strip():
                return None
            # Format: as 2 "Spotify" "YouTube ReVanced"
            players = re.findall(r'"([^"]+)"', res.stdout)
            if not players:
                return None

            chosen = None
            hint = (media_hint or "").lower()
            if hint in ("video", "youtube", "movie", "show", "episode"):
                for p in players:
                    if any(k in p.lower() for k in ("youtube", "revanced", "vlc", "netflix", "twitch", "chrome", "firefox", "video", "plex", "mpv")):
                        chosen = p
                        break
            elif hint in ("music", "song", "track", "spotify"):
                for p in players:
                    if any(k in p.lower() for k in ("spotify", "music", "tidal", "apple", "soundcloud", "deezer")):
                        chosen = p
                        break

            if chosen:
                self._execute_cmd(
                    ["busctl", "--user", "set-property", "org.kde.kdeconnect", dbus_path, iface, "player", "s", chosen],
                    timeout=cmd_timeout,
                )
                return chosen
            return players[0]
        except Exception as e:
            logger.debug(f"Could not select KDE Connect player on {dev_id}: {e}")
            return None

    def kdeconnect_media_action(
        self,
        action: str,
        device_id: Optional[str] = None,
        target: Optional[str] = None,
        media_hint: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Dispatches media playback action to paired KDE Connect devices (phones/tablets).
        Action: Play, Pause, PlayPause, Stop, Next, Previous
        """
        action_map = {
            "play": "Play",
            "resume": "Play",
            "continue": "Play",
            "unpause": "Play",
            "pause": "Pause",
            "play-pause": "PlayPause",
            "playpause": "PlayPause",
            "stop": "Stop",
            "next": "Next",
            "skip": "Next",
            "previous": "Previous",
            "prev": "Previous",
            "back": "Previous",
        }
        act_dbus = action_map.get(action.lower(), "PlayPause")

        devices = self.list_devices()
        target_devices = self._match_kdeconnect_devices(devices, device_id=device_id, target=target)

        dispatched = []
        selected_player = None
        for dev in target_devices:
            dev_id = dev["id"]
            if media_hint or target:
                selected_player = self._select_kdeconnect_player(dev_id, media_hint=media_hint)

            dbus_path = f"/modules/kdeconnect/devices/{dev_id}/mprisremote"
            dbus_cmd = [
                "busctl", "--user", "call",
                "org.kde.kdeconnect",
                dbus_path,
                "org.kde.kdeconnect.device.mprisremote",
                "sendAction", "s", act_dbus
            ]
            try:
                res = self._execute_cmd(dbus_cmd, timeout=1.5 if self.is_pc else 3.0)
                if res.returncode == 0:
                    dispatched.append(dev.get("name", dev_id))
            except Exception as e:
                logger.debug(f"Failed to send KDE Connect media action to {dev_id}: {e}")

        if dispatched:
            verb_map = {
                "Play": "Resumed",
                "Pause": "Paused",
                "Stop": "Stopped",
                "Next": "Skipped to next on",
                "Previous": "Returned to previous on",
                "PlayPause": "Toggled playback on",
            }
            verb = verb_map.get(act_dbus, f"{act_dbus} sent to")
            player_suffix = f" ({selected_player})" if selected_player else ""
            if act_dbus in ("Play", "Pause", "Stop"):
                msg = f"{verb} playback{player_suffix} on {', '.join(dispatched)}."
            else:
                msg = f"{verb} {', '.join(dispatched)}{player_suffix}."
            return {
                "success": True,
                "action": act_dbus,
                "devices": dispatched,
                "player": selected_player,
                "message": msg,
            }
        target_desc = target or "connected devices"
        return {"success": False, "message": f"No reachable KDE Connect device found for {target_desc}."}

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

    def list_media_players(self) -> List[Dict[str, Any]]:
        """
        Lists all active media players across PC workstation (playerctl MPRIS)
        and reachable KDE Connect devices (mprisremote playerList).
        """
        players: List[Dict[str, Any]] = []
        cmd_timeout = 0.6 if self.is_pc else 2.5

        # 1. PC workstation MPRIS players (Firefox, Chrome, Spotify, VLC, etc.)
        try:
            res = self._execute_cmd(
                ["playerctl", "-a", "metadata", "--format", "{{ playerName }}|||{{ status }}|||{{ title }}|||{{ artist }}"],
                timeout=cmd_timeout,
            )
            if res.returncode == 0 and res.stdout.strip():
                for line in res.stdout.strip().splitlines():
                    parts = line.split("|||")
                    if len(parts) < 3:
                        continue
                    p_name = parts[0].strip()
                    p_status = parts[1].strip() or "Unknown"
                    p_title = parts[2].strip()
                    p_artist = parts[3].strip() if len(parts) > 3 else ""
                    if p_name.lower().startswith("kdeconnect"):
                        # Reported with device name & full app list in step 2 below
                        continue
                    players.append({
                        "source": "PC",
                        "player": p_name,
                        "status": p_status,
                        "title": p_title,
                        "artist": p_artist,
                    })
        except Exception as e:
            logger.debug(f"Failed to list PC playerctl players: {e}")

        # 2. Reachable KDE Connect mobile/tablet devices (e.g. Galaxy Tab S9: YouTube ReVanced, Spotify)
        try:
            bus_timeout = 1.0 if self.is_pc else 3.0
            for dev in self.list_devices():
                if not dev.get("reachable"):
                    continue
                dev_id = dev["id"]
                dev_name = dev.get("name", dev_id)
                dbus_path = f"/modules/kdeconnect/devices/{dev_id}/mprisremote"
                iface = "org.kde.kdeconnect.device.mprisremote"
                self._execute_cmd(
                    ["busctl", "--user", "call", "org.kde.kdeconnect", dbus_path, iface, "requestPlayerList"],
                    timeout=bus_timeout,
                )
                p_res = self._execute_cmd(
                    ["busctl", "--user", "get-property", "org.kde.kdeconnect", dbus_path, iface, "playerList"],
                    timeout=bus_timeout,
                )
                if p_res.returncode == 0 and p_res.stdout.strip():
                    app_names = re.findall(r'"([^"]+)"', p_res.stdout)
                    for app in app_names:
                        players.append({
                            "source": dev_name,
                            "player": app,
                            "status": "Available",
                            "title": "",
                            "artist": "",
                        })
        except Exception as e:
            logger.debug(f"Failed to list KDE Connect media players: {e}")

        return players

    def pc_media_action(self, action: str, player: Optional[str] = None) -> Dict[str, Any]:
        """
        Dispatches media commands across PC workstation players (Firefox/browser videos, KDE Connect, Spotify, VLC)
        and paired KDE Connect devices.
        Actions: play, pause, play-pause, next, previous, stop
        """
        act = action.lower()
        if act not in ("play", "pause", "play-pause", "next", "previous", "stop"):
            act = "play-pause"

        cmd_timeout = 0.5 if self.is_pc else 2.5

        # 1. On pause/stop, also asynchronously pause/stop paired KDE Connect devices (phone/tablet)
        if act in ("pause", "stop") and (player is None or player == "all"):
            try:
                threading.Thread(target=self.kdeconnect_media_action, args=(act,), daemon=True).start()
            except Exception:
                pass

        # 2. Universal pause/stop across ALL PC players (stops videos, Spotify, YouTube, etc.)
        if act in ("pause", "stop") and (player is None or player == "all"):
            try:
                res = self._execute_cmd(["playerctl", "-a", act], timeout=cmd_timeout)
                if res.returncode == 0:
                    return {
                        "success": True,
                        "action": act,
                        "player": "all",
                        "message": "Paused media across all PC players and connected devices." if act == "pause" else "Stopped media across all PC players and connected devices."
                    }
            except Exception as e:
                logger.warning(f"Failed to execute universal PC playerctl {act}: {e}")

        # 3. Targeted or most-recently-active player control
        try:
            if player:
                p_act = "play-pause" if (act == "play" and player == "spotify") else act
                cmd = ["playerctl", "-p", player, p_act]
            else:
                # Use active MRU player (firefox video, kdeconnect tablet, or spotify)
                cmd = ["playerctl", act]

            res = self._execute_cmd(cmd, timeout=cmd_timeout)
            if res.returncode == 0:
                info = self.get_pc_media_info()
                track = info.get("track")
                artist = info.get("artist")
                p_name = info.get("player") or player or "PC"
                if track and artist and artist != "Unknown Artist":
                    msg = f"{act.capitalize()} dispatched to {p_name}: '{track}' by {artist}."
                elif track:
                    msg = f"{act.capitalize()} dispatched to {p_name}: '{track}'."
                else:
                    msg = f"{act.capitalize()} dispatched to {p_name}."
                return {"success": True, "action": act, "player": p_name, "track": track, "artist": artist, "message": msg}
        except Exception as e:
            logger.warning(f"PC media action failed: {e}")

        return {"success": False, "message": "Could not control media on PC or connected devices."}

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

    @staticmethod
    def is_raspberry_pi() -> bool:
        """Returns True only when running natively on Raspberry Pi hardware (protects PC workstation/tests)."""
        from pathlib import Path
        model_path = Path("/proc/device-tree/model")
        if model_path.is_file():
            try:
                return "raspberry pi" in model_path.read_text(encoding="utf-8", errors="ignore").lower()
            except Exception:
                return False
        return False

    def _ensure_cec_playback(
        self,
        cec_dev: str = "/dev/cec0",
        osd_name: str = "J.A.R.V.I.S.",
        wait_edid_s: float = 2.0,
    ) -> Optional[str]:
        """
        Waits for a valid HDMI-CEC Physical Address (not f.f.f.f) and allocates a Playback
        logical address on /dev/cec0 with OSD name 'J.A.R.V.I.S.'. Returns physical address (e.g. '2.0.0.0').
        """
        import re
        import shutil
        from pathlib import Path

        if not (Path(cec_dev).exists() and shutil.which("cec-ctl")):
            return None

        deadline = time.time() + max(0.0, float(wait_edid_s))
        phys_addr = None
        while True:
            try:
                res = subprocess.run(
                    ["sudo", "-n", "cec-ctl", "-d", cec_dev, "--playback", "--osd-name", osd_name],
                    capture_output=True, text=True, timeout=3.0, check=False,
                )
                out = (res.stdout or "") + "\n" + (res.stderr or "")
                m = re.search(r"Physical Address\s*:\s*([0-9a-fA-F]+\.[0-9a-fA-F]+\.[0-9a-fA-F]+\.[0-9a-fA-F]+)", out)
                if m and m.group(1).lower() != "f.f.f.f":
                    phys_addr = m.group(1)
                    break
            except Exception as exc:
                logger.debug(f"CEC playback registration attempt failed: {exc}")
                break
            if time.time() >= deadline:
                break
            time.sleep(0.35)
        return phys_addr

    def control_hdmi_display(self, enabled: bool) -> Dict[str, Any]:
        """
        Shuts down or wakes up the Raspberry Pi 5 HDMI output (HDMI-CEC + kiosk HUD + DRM connector).
        When shutting down HDMI, sends CEC standby while physical address is still valid, then drops DRM
        and falls back TTS audio output to built-in speaker if it was routed to TV.
        """
        import glob

        if not self.is_raspberry_pi():
            action = "wake" if enabled else "shut down"
            return {
                "success": True,
                "simulated": True,
                "enabled": enabled,
                "message": f"Simulated HDMI output {action} (not running on Raspberry Pi hardware)."
            }

        drm_statuses = sorted(glob.glob("/sys/class/drm/card*-HDMI-A-*/status"))

        if not enabled:
            # 1. Send HDMI-CEC standby FIRST while EDID/physical address (e.g. 2.0.0.0) is still valid
            phys_addr = self._ensure_cec_playback(wait_edid_s=0.5)
            if phys_addr:
                try:
                    subprocess.run(
                        ["sudo", "-n", "cec-ctl", "-d", "/dev/cec0", "--to", "0", "--standby"],
                        capture_output=True, text=True, timeout=3.0, check=False,
                    )
                except Exception as exc:
                    logger.debug(f"HDMI-CEC standby skipped: {exc}")

            # 2. Stop Wayland kiosk compositor so DRM master is released cleanly
            try:
                subprocess.run(
                    ["sudo", "-n", "systemctl", "stop", "jarvis-kiosk.service"],
                    capture_output=True, text=True, timeout=5.0, check=False,
                )
            except Exception as exc:
                logger.warning(f"Failed stopping jarvis-kiosk.service: {exc}")

            # 3. Force DRM HDMI transmitter completely off (drops TMDS signal)
            for st_path in drm_statuses:
                try:
                    subprocess.run(
                        ["sudo", "-n", "tee", st_path],
                        input="off\n", text=True, capture_output=True, timeout=2.0, check=False,
                    )
                except Exception as exc:
                    logger.warning(f"Failed forcing {st_path} off: {exc}")

            # 4. Route Jarvis audio back to built-in I2S speaker so Jarvis stays audible with HDMI off
            try:
                from src.audio.tts import get_audio_output, set_audio_output
                if get_audio_output() == "tv":
                    set_audio_output("speaker")
            except Exception:
                pass

            return {"success": True, "enabled": False, "message": "HDMI output shut down."}

        # Enable / wake HDMI output:
        # 1. Restore DRM connector hotplug detection & restart kiosk so vc4 re-probes EDID
        for st_path in drm_statuses:
            try:
                subprocess.run(
                    ["sudo", "-n", "tee", st_path],
                    input="detect\n", text=True, capture_output=True, timeout=2.0, check=False,
                )
            except Exception as exc:
                logger.warning(f"Failed restoring {st_path}: {exc}")

        try:
            subprocess.run(
                ["sudo", "-n", "systemctl", "start", "jarvis-kiosk.service"],
                capture_output=True, text=True, timeout=5.0, check=False,
            )
        except Exception as exc:
            logger.warning(f"Failed starting jarvis-kiosk.service: {exc}")

        # 2. Always transmit CEC IMAGE_VIEW_ON (works even when TV drops EDID in standby -> phys_addr f.f.f.f!)
        try:
            subprocess.run(
                ["sudo", "-n", "cec-ctl", "-d", "/dev/cec0", "--to", "0", "--image-view-on"],
                capture_output=True, text=True, timeout=3.0, check=False,
            )
        except Exception as exc:
            logger.debug(f"Initial HDMI-CEC wake skipped: {exc}")

        # 3. Once TV wakes and exposes EDID Physical Address (e.g. 2.0.0.0), register J.A.R.V.I.S. and claim active source
        phys_addr = self._ensure_cec_playback(wait_edid_s=2.5)
        if phys_addr:
            try:
                subprocess.run(
                    ["sudo", "-n", "cec-ctl", "-d", "/dev/cec0", "--to", "0", "--image-view-on"],
                    capture_output=True, text=True, timeout=3.0, check=False,
                )
                subprocess.run(
                    ["sudo", "-n", "cec-ctl", "-d", "/dev/cec0", "--active-source", f"phys-addr={phys_addr}"],
                    capture_output=True, text=True, timeout=3.0, check=False,
                )
            except Exception as exc:
                logger.debug(f"HDMI-CEC active-source skipped: {exc}")

        return {"success": True, "enabled": True, "phys_addr": phys_addr, "message": "HDMI output turned back on."}

    def control_tv_power(self, on: bool, switch_audio_to_speaker: bool = True) -> Dict[str, Any]:
        """
        Controls the connected TV's power state over HDMI-CEC (--image-view-on + --active-source / --standby).
        Keeps DRM HDMI detection active on standby so 'turn on the TV' can wake it back up over CEC.
        """
        import glob

        if not self.is_raspberry_pi():
            return {
                "success": True,
                "simulated": True,
                "on": on,
                "message": f"Simulated TV power {'ON' if on else 'OFF'} via HDMI-CEC (not running on Raspberry Pi)."
            }

        drm_statuses = sorted(glob.glob("/sys/class/drm/card*-HDMI-A-*/status"))
        # Ensure DRM connector isn't forced off so CEC physical address is reachable
        for st_path in drm_statuses:
            try:
                subprocess.run(
                    ["sudo", "-n", "tee", st_path],
                    input="detect\n", text=True, capture_output=True, timeout=2.0, check=False,
                )
            except Exception:
                pass

        if on:
            subprocess.run(
                ["sudo", "-n", "systemctl", "start", "jarvis-kiosk.service"],
                capture_output=True, text=True, timeout=5.0, check=False,
            )
            # Send IMAGE_VIEW_ON unconditionally first so a sleeping TV that drops EDID still wakes up
            subprocess.run(
                ["sudo", "-n", "cec-ctl", "-d", "/dev/cec0", "--to", "0", "--image-view-on"],
                capture_output=True, text=True, timeout=3.0, check=False,
            )
            phys_addr = self._ensure_cec_playback(wait_edid_s=2.5)
            if phys_addr:
                subprocess.run(
                    ["sudo", "-n", "cec-ctl", "-d", "/dev/cec0", "--to", "0", "--image-view-on"],
                    capture_output=True, text=True, timeout=3.0, check=False,
                )
                subprocess.run(
                    ["sudo", "-n", "cec-ctl", "-d", "/dev/cec0", "--active-source", f"phys-addr={phys_addr}"],
                    capture_output=True, text=True, timeout=3.0, check=False,
                )
            return {"success": True, "on": True, "phys_addr": phys_addr, "message": "TV turned on and switched to Jarvis."}

        # Standby / Power OFF TV
        phys_addr = self._ensure_cec_playback(wait_edid_s=1.0)
        subprocess.run(
            ["sudo", "-n", "cec-ctl", "-d", "/dev/cec0", "--to", "0", "--standby"],
            capture_output=True, text=True, timeout=3.0, check=False,
        )
        if switch_audio_to_speaker:
            try:
                from src.audio.tts import get_audio_output, set_audio_output
                if get_audio_output() == "tv":
                    set_audio_output("speaker")
            except Exception:
                pass
        return {"success": True, "on": False, "phys_addr": phys_addr, "message": "TV put into standby via HDMI-CEC."}

    def switch_tv_input_to_jarvis(self) -> Dict[str, Any]:
        """Switches the TV's active HDMI input straight to J.A.R.V.I.S. (HDMI 2) over HDMI-CEC."""
        return self.control_tv_power(on=True)

    def switch_tv_hdmi_input(self, port: int, label: Optional[str] = None) -> Dict[str, Any]:
        """
        Switches the connected TV to a specific HDMI input port (1-4) via HDMI-CEC
        using --active-source and --set-stream-path (e.g. HDMI 1 -> 1.0.0.0 [Xbox One], HDMI 2 -> 2.0.0.0 [Jarvis]).
        """
        port_num = max(1, min(4, int(port)))
        target_phys = f"{port_num}.0.0.0"
        friendly = label or (f"HDMI {port_num}")

        if not self.is_raspberry_pi():
            return {
                "success": True,
                "simulated": True,
                "port": port_num,
                "phys_addr": target_phys,
                "message": f"Simulated switching TV to {friendly} (HDMI {port_num})."
            }

        own_phys = self._ensure_cec_playback(wait_edid_s=1.5)
        # If switching to the Pi's own HDMI port, also ensure kiosk & TV wake
        if own_phys and own_phys.startswith(f"{port_num}."):
            return self.control_tv_power(on=True)

        # Wake TV if asleep, then route to target HDMI port
        subprocess.run(
            ["sudo", "-n", "cec-ctl", "-d", "/dev/cec0", "--to", "0", "--image-view-on"],
            capture_output=True, text=True, timeout=3.0, check=False,
        )
        subprocess.run(
            ["sudo", "-n", "cec-ctl", "-d", "/dev/cec0", "--active-source", f"phys-addr={target_phys}"],
            capture_output=True, text=True, timeout=3.0, check=False,
        )
        subprocess.run(
            ["sudo", "-n", "cec-ctl", "-d", "/dev/cec0", "--set-stream-path", f"phys-addr={target_phys}"],
            capture_output=True, text=True, timeout=3.0, check=False,
        )
        return {
            "success": True,
            "port": port_num,
            "phys_addr": target_phys,
            "message": f"Switched the TV input to {friendly}."
        }

    def control_tv_volume(self, action: str = "up", steps: int = 3) -> Dict[str, Any]:
        """
        Adjusts the connected TV's hardware speaker volume or mute toggle over HDMI-CEC
        using USER_CONTROL_PRESSED (volume-up / volume-down / mute).
        """
        act = str(action or "up").strip().lower()
        if act in ("up", "raise", "increase", "louder"):
            ui_cmd = "volume-up"
            norm = "up"
        elif act in ("down", "lower", "decrease", "quieter"):
            ui_cmd = "volume-down"
            norm = "down"
        elif act in ("mute", "unmute", "toggle_mute"):
            ui_cmd = "mute"
            norm = "mute"
        else:
            return {"success": False, "message": f"Unknown TV volume action '{action}'."}

        n_steps = 1 if norm == "mute" else max(1, min(15, int(steps)))
        if not self.is_raspberry_pi():
            return {
                "success": True,
                "simulated": True,
                "action": norm,
                "steps": n_steps,
                "message": "Toggled TV mute." if norm == "mute" else f"Adjusted TV volume {norm} by {n_steps} steps."
            }

        self._ensure_cec_playback(wait_edid_s=1.0)
        for _ in range(n_steps):
            subprocess.run(
                ["sudo", "-n", "cec-ctl", "-d", "/dev/cec0", "--to", "0", "--user-control-pressed", f"ui-cmd={ui_cmd}"],
                capture_output=True, text=True, timeout=2.0, check=False,
            )
            subprocess.run(
                ["sudo", "-n", "cec-ctl", "-d", "/dev/cec0", "--to", "0", "--user-control-released"],
                capture_output=True, text=True, timeout=2.0, check=False,
            )
            if n_steps > 1:
                time.sleep(0.08)

        msg = "Toggled TV mute." if norm == "mute" else f"Turned the TV volume {norm} by {n_steps}."
        return {"success": True, "action": norm, "steps": n_steps, "message": msg}

    def shutdown_raspberry_pi(self, turn_off_tv: bool = True) -> Dict[str, Any]:
        """Gracefully turns off the connected HDMI-CEC TV (best-effort) and powers off the Raspberry Pi 5."""
        if not self.is_raspberry_pi():
            return {
                "success": True,
                "simulated": True,
                "tv_standby": bool(turn_off_tv),
                "message": "Simulated TV standby and Raspberry Pi shutdown (not running on Raspberry Pi hardware)."
            }
        tv_turned_off = False
        if turn_off_tv:
            try:
                # Put TV into standby via HDMI-CEC without overwriting persisted 'tv' audio output preference
                self.control_tv_power(on=False, switch_audio_to_speaker=False)
                tv_turned_off = True
                time.sleep(0.35)
            except Exception as tv_exc:
                logger.warning(f"TV CEC standby before Pi shutdown skipped: {tv_exc}")
        try:
            subprocess.Popen(["sudo", "-n", "systemctl", "poweroff"])
            return {
                "success": True,
                "tv_standby": tv_turned_off,
                "message": "TV standby sent and Raspberry Pi poweroff initiated." if tv_turned_off else "Raspberry Pi poweroff initiated.",
            }
        except Exception as exc:
            logger.error(f"Failed to power off Raspberry Pi: {exc}")
            return {"success": False, "tv_standby": tv_turned_off, "message": f"Failed to power off Raspberry Pi: {exc}"}

    def reboot_raspberry_pi(self) -> Dict[str, Any]:
        """Gracefully reboots the Raspberry Pi 5 (no-op safeguard on non-Pi hosts)."""
        if not self.is_raspberry_pi():
            return {
                "success": True,
                "simulated": True,
                "message": "Simulated Raspberry Pi reboot (not running on Raspberry Pi hardware)."
            }
        try:
            subprocess.Popen(["sudo", "-n", "systemctl", "reboot"])
            return {"success": True, "message": "Raspberry Pi reboot initiated."}
        except Exception as exc:
            logger.error(f"Failed to reboot Raspberry Pi: {exc}")
            return {"success": False, "message": f"Failed to reboot Raspberry Pi: {exc}"}

    def enter_sleep_mode(self) -> Dict[str, Any]:
        """
        Enters deep low-power Sleep Mode:
        - Saves current audio output preference and switches to built-in I2S speaker while TV is off
        - Puts connected TV into standby over HDMI-CEC
        - Stops Raspberry Pi auxiliary services (`jarvis-kiosk.service`, `jarvis-spotify.service`)
        - Stops all Workstation Host PC services (`stop-jarvis`: Ollama, OmniRoute, Relay, Kinect 3D Vision, Webots)
        - Leaves ONLY the wake-word listener running so saying 'Hey Jarvis' spins everything back up.
        """
        try:
            from src.audio.tts import get_audio_output, set_audio_output
            cur_out = get_audio_output()
            self._pre_sleep_audio_output = cur_out
            if cur_out == "tv":
                set_audio_output("speaker")
        except Exception as exc:
            logger.debug(f"Could not switch audio output for sleep mode: {exc}")

        # 1. Stop all Workstation Host PC services asynchronously
        self.control_host_reasoning(enabled=False, stop_all=True)

        # 2. On Raspberry Pi 5, put TV into standby and stop kiosk + headless Spotify services
        if self.is_raspberry_pi():
            try:
                self.control_tv_power(on=False, switch_audio_to_speaker=False)
            except Exception as exc:
                logger.debug(f"TV standby on sleep skipped: {exc}")
            try:
                subprocess.run(
                    ["sudo", "-n", "systemctl", "stop", "jarvis-kiosk.service"],
                    capture_output=True, text=True, timeout=5.0, check=False,
                )
            except Exception as exc:
                logger.debug(f"Stopping jarvis-kiosk.service on sleep skipped: {exc}")
            try:
                subprocess.run(
                    ["systemctl", "--user", "stop", "jarvis-spotify.service"],
                    capture_output=True, text=True, timeout=5.0, check=False,
                )
            except Exception as exc:
                logger.debug(f"Stopping jarvis-spotify.service on sleep skipped: {exc}")

        return {
            "success": True,
            "sleeping": True,
            "message": "Sleep mode active. Stopped all Host PC and auxiliary Pi services; only wake-word detection is running.",
        }

    def wake_from_sleep_mode(self, async_services: bool = True) -> Dict[str, Any]:
        """
        Wakes J.A.R.V.I.S. from Sleep Mode:
        - Spins up all Workstation Host PC services (`start-jarvis`: Ollama, OmniRoute, Relay, Kinect 3D Vision)
        - Starts Raspberry Pi `jarvis-spotify.service`, `jarvis-kiosk.service`, and wakes the TV via HDMI-CEC
        - Restores pre-sleep audio output (e.g. 'tv') once the TV has woken up.
        """
        # 1. Immediately kick off Workstation Host PC services
        self.control_host_reasoning(enabled=True, stop_all=False)

        target_audio = self._pre_sleep_audio_output or "tv"

        def _spin_up_pi_services():
            if self.is_raspberry_pi():
                try:
                    subprocess.run(
                        ["systemctl", "--user", "start", "jarvis-spotify.service"],
                        capture_output=True, text=True, timeout=5.0, check=False,
                    )
                except Exception as exc:
                    logger.debug(f"Starting jarvis-spotify.service on wake skipped: {exc}")
                try:
                    self.control_tv_power(on=True)
                except Exception as exc:
                    logger.debug(f"TV wake on sleep exit skipped: {exc}")
            try:
                from src.audio.tts import set_audio_output
                set_audio_output(target_audio)
            except Exception as exc:
                logger.debug(f"Restoring audio output on wake skipped: {exc}")

        if async_services:
            threading.Thread(target=_spin_up_pi_services, daemon=True).start()
        else:
            _spin_up_pi_services()

        return {
            "success": True,
            "sleeping": False,
            "message": "Waking up and spinning up all Raspberry Pi and workstation host services.",
        }

    def repair_system_service(self, service: str = "auto", vision_service: Any = None) -> Dict[str, Any]:
        """
        Self-healing diagnostic & repair routine for J.A.R.V.I.S. hardware and LAN services.
        Can target a specific service ('kinect', 'camera', 'vision', 'ollama', 'omniroute',
        'webots', 'spotify', 'tv', 'kiosk', 'audio') or 'auto' to inspect and restart any unhealthy services.
        """
        norm = str(service or "auto").strip().lower()
        repaired: List[str] = []

        # 1. Kinect 3D Vision Bridge (:9091 on Workstation Host PC)
        want_kinect = norm in ("kinect", "camera", "vision", "vision_bridge", "3d", "webcam")
        if not want_kinect and norm in ("auto", "all", "host", "services"):
            if vision_service is not None:
                try:
                    sc = vision_service.get_scene(force=True)
                    if not sc.get("online"):
                        want_kinect = True
                except Exception:
                    want_kinect = True

        if want_kinect:
            try:
                self._execute_cmd(
                    ["/home/melgvor/.local/bin/jarvis-host", "restart-kinect"],
                    on_pc=True,
                    timeout=18.0,
                )
                repaired.append("Kinect 3D Vision Bridge")
                if vision_service is not None:
                    deadline = time.time() + 12.0
                    while time.time() < deadline:
                        sc = vision_service.get_scene(force=True)
                        if sc.get("online"):
                            break
                        time.sleep(1.0)
            except Exception as exc:
                logger.warning(f"Failed restarting Kinect bridge: {exc}")

        # 2. Workstation Host PC LLM & Cloud Relay services (Ollama :11434, OmniRoute :20128/:20129, Webots :9090)
        if norm in ("ollama", "lan", "omniroute", "cloud", "relay", "host", "pc", "auto", "all", "services"):
            try:
                self._execute_cmd(
                    ["/home/melgvor/.local/bin/start-jarvis"],
                    on_pc=True,
                    timeout=20.0,
                )
                if "Host PC Services (Ollama & OmniRoute)" not in repaired:
                    repaired.append("Host PC Services (Ollama & OmniRoute)")
            except Exception as exc:
                logger.warning(f"Failed starting Host PC services: {exc}")

        if norm in ("webots", "robot", "panda", "simulation"):
            try:
                self._execute_cmd(
                    ["/home/melgvor/.local/bin/start-jarvis", "--webots"],
                    on_pc=True,
                    timeout=20.0,
                )
                repaired.append("Webots Panda Bridge")
            except Exception as exc:
                logger.warning(f"Failed starting Webots bridge: {exc}")

        # 3. Raspberry Pi 5 local services (Spotify Web Player, HDMI Kiosk/TV, Audio Router)
        if self.is_raspberry_pi():
            if norm in ("spotify", "music", "media", "player", "auto", "all", "services"):
                try:
                    subprocess.run(
                        ["systemctl", "--user", "restart", "jarvis-spotify.service"],
                        capture_output=True, text=True, timeout=6.0, check=False,
                    )
                    repaired.append("Pi Spotify Web Player")
                except Exception as exc:
                    logger.debug(f"Restarting jarvis-spotify.service skipped: {exc}")

            if norm in ("tv", "kiosk", "display", "hud", "hdmi"):
                try:
                    self.control_tv_power(on=True)
                    repaired.append("TV & HUD Kiosk Display")
                except Exception as exc:
                    logger.debug(f"Repairing TV/kiosk skipped: {exc}")

            if norm in ("audio", "sound", "speaker", "mixer", "auto", "all"):
                try:
                    subprocess.run(
                        ["sudo", "-n", "systemctl", "restart", "jarvis-hdmi-mixer.service"],
                        capture_output=True, text=True, timeout=5.0, check=False,
                    )
                    repaired.append("HDMI/I2S Audio Router")
                except Exception as exc:
                    logger.debug(f"Restarting jarvis-hdmi-mixer.service skipped: {exc}")

        if not repaired:
            repaired.append(norm)

        return {
            "success": True,
            "repaired": repaired,
            "message": f"Diagnosed and restarted: {', '.join(repaired)}.",
        }

    def diagnose_system_issues(
        self,
        router: Any = None,
        focus: str = "all",
        auto_repair: bool = False,
    ) -> Dict[str, Any]:
        """
        Comprehensive diagnostic routine that reads `config/config.yaml`, live microphone/AEC/vision
        telemetry, active Raspberry Pi & Host PC service states, and recent `journalctl` / host logs
        so J.A.R.V.I.S. can identify the root cause of wake-word, audio, vision, or service issues.
        """
        from src.services.tuning_config import get_tuning_config
        from src.audio.tts import get_audio_output
        from src.audio.aec import load_aec_calibration

        tuning = get_tuning_config()
        cfg = tuning.get_all()
        findings: List[str] = []
        service_health: Dict[str, Any] = {}

        # 1. Inspect microphone, wake-word, and AEC configuration vs live telemetry
        ww_cfg = cfg.get("wake_word", {})
        aec_cfg = cfg.get("barge_in_and_aec", {})
        mic_tel = getattr(router, "mic_telemetry", {}) if router is not None else {}
        aec_cal = load_aec_calibration()
        cur_out = get_audio_output()
        cal_out = aec_cal.get(cur_out, {})

        raw_rms = float(mic_tel.get("raw_rms", 0.0) or 0.0)
        recent_score = float(mic_tel.get("recent_wake_score", 0.0) or 0.0)
        thr = float(ww_cfg.get("threshold", 0.25))
        sleep_thr = float(ww_cfg.get("sleep_wake_threshold", 0.55))
        sleep_rms = float(ww_cfg.get("sleep_min_raw_rms", 0.0018))

        if cal_out:
            lag_ms = cal_out.get("lag_ms")
            conf = float(cal_out.get("confidence", 0.0) or 0.0)
            if conf < 0.35:
                findings.append(
                    f"AEC calibration confidence for '{cur_out}' is low ({conf:.2f} at {lag_ms}ms); "
                    f"re-running 'calibrate the {cur_out} audio delay' is recommended."
                )
        else:
            findings.append(f"No AEC delay calibration found for active audio output '{cur_out}'.")

        # 2. Inspect Kinect 3D Vision Bridge (:9091)
        vis_srv = getattr(getattr(router, "services", None), "vision", None) if router is not None else None
        if vis_srv is not None:
            sc = vis_srv.get_scene(force=True)
            vis_online = bool(sc.get("online"))
            service_health["kinect_vision_bridge"] = {
                "online": vis_online,
                "fps": sc.get("fps", 0.0),
                "frame_count": sc.get("frame_count", 0),
                "webcam_active": sc.get("webcam_active", False),
                "room_calibrated": bool(sc.get("room_calibration", {}).get("calibrated")),
            }
            if not vis_online:
                findings.append("Kinect 3D Vision Bridge (:9091) is currently OFFLINE or returning 0 frames.")
                try:
                    res_klog = self._execute_cmd(
                        ["tail", "-n", "15", "/tmp/jarvis-host/kinect_vision_bridge.log"],
                        on_pc=True,
                        timeout=3.0,
                    )
                    if res_klog.returncode == 0 and res_klog.stdout.strip():
                        service_health["kinect_log_tail"] = res_klog.stdout.strip().splitlines()[-8:]
                except Exception:
                    pass

        # 3. Inspect Raspberry Pi 5 local services & recent journalctl events
        recent_journal_events: List[str] = []
        if self.is_raspberry_pi():
            for unit, sys_scope in (
                ("jarvis-spotify.service", "--user"),
                ("jarvis-kiosk.service", "system"),
                ("jarvis-hdmi-mixer.service", "system"),
            ):
                try:
                    cmd = ["systemctl", "--user", "is-active", unit] if sys_scope == "--user" else ["systemctl", "is-active", unit]
                    r_u = subprocess.run(cmd, capture_output=True, text=True, timeout=2.0, check=False)
                    st = (r_u.stdout or "").strip() or "unknown"
                    service_health[unit] = st
                    if st != "active" and not getattr(router, "is_sleeping", False):
                        findings.append(f"Raspberry Pi service '{unit}' is '{st}' (expected 'active').")
                except Exception:
                    pass

            try:
                r_j = subprocess.run(
                    ["sudo", "-n", "journalctl", "_SYSTEMD_USER_UNIT=jarvis.service", "-n", "55", "--no-pager"],
                    capture_output=True, text=True, timeout=3.0, check=False,
                )
                if r_j.returncode == 0 and r_j.stdout:
                    for ln in r_j.stdout.splitlines():
                        if any(
                            k in ln
                            for k in (
                                "WAKE-WORD",
                                "Wake-word near-miss",
                                "Sleep Guard",
                                "WAKING J.A.R.V.I.S.",
                                "BARGE-IN",
                                "User Query:",
                                "Action Executed:",
                                "Response:",
                                "⚠️",
                                "ERROR",
                            )
                        ):
                            # Strip leading hostname/pid prefix for concise LLM reading
                            parts = ln.split("]: ", 1)
                            ts_prefix = " ".join(ln.split()[:3])
                            body = parts[1].strip() if len(parts) == 2 else ln.strip()
                            recent_journal_events.append(f"[{ts_prefix}] {body}")
            except Exception as exc:
                logger.debug(f"Could not read jarvis.service journal: {exc}")

        # 4. Optional auto-repair if offline services were found
        repair_report = None
        if auto_repair and findings:
            if not service_health.get("kinect_vision_bridge", {}).get("online", True):
                repair_report = self.repair_system_service(service="kinect", vision_service=vis_srv)
            elif any("jarvis-spotify.service" in f for f in findings):
                repair_report = self.repair_system_service(service="spotify", vision_service=vis_srv)

        if not findings:
            findings.append("All active services, AEC calibration, and Kinect 3D Vision Bridge are healthy.")

        report = {
            "success": True,
            "audio_output": cur_out,
            "sleeping": bool(getattr(router, "is_sleeping", False)) if router is not None else False,
            "config_thresholds": {
                "wake_word": ww_cfg,
                "barge_in_and_aec": aec_cfg,
                "vad_and_conversation": cfg.get("vad_and_conversation", {}),
            },
            "live_mic_telemetry": {
                "raw_rms": raw_rms,
                "recent_wake_score": recent_score,
                "active_threshold": thr,
                "sleep_wake_threshold": sleep_thr,
                "sleep_min_raw_rms": sleep_rms,
            },
            "aec_calibration": cal_out,
            "service_health": service_health,
            "findings": findings,
            "recent_journal_events": recent_journal_events[-18:],
            "repair_executed": repair_report,
        }
        return report
