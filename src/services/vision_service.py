"""
Kinect Continuous 3D Vision & Multimodal Scene Analysis Service for J.A.R.V.I.S.
Connects over LAN to the workstation's `kinect_vision_bridge.py` (:9091) for real-time
YOLO11 + Kinect registered metric depth detections, motorized tilt control, and on-demand
multimodal Gemini Vision analysis of live camera snapshots.
"""

from __future__ import annotations

import base64
import json
import logging
import time
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional

import yaml

logger = logging.getLogger("vision_service")

DEFAULT_SETTINGS_PATH = Path(__file__).resolve().parent.parent.parent / "config" / "settings.yaml"


class VisionService:
    """LAN client for the workstation Kinect 3D Vision Bridge (:9091) + Gemini Vision VLM."""

    def __init__(self, bridge_url: Optional[str] = None, timeout: float = 0.5):
        if bridge_url is None:
            bridge_url = self._load_bridge_url()
        self.bridge_url = bridge_url.rstrip("/")
        self.timeout = float(timeout)
        self._cached_scene: Dict[str, Any] = {
            "online": False,
            "fps": 0.0,
            "tilt_deg": 0,
            "object_count": 0,
            "object_counts": {},
            "objects": [],
            "summary": "Kinect vision bridge offline.",
            "updated_at": 0.0,
        }
        self._last_poll_ts: float = 0.0
        self._last_offline_ts: float = 0.0

    @staticmethod
    def _load_bridge_url() -> str:
        if DEFAULT_SETTINGS_PATH.is_file():
            try:
                cfg = yaml.safe_load(DEFAULT_SETTINGS_PATH.read_text(encoding="utf-8")) or {}
                v_url = cfg.get("vision", {}).get("bridge_url")
                if v_url:
                    return str(v_url)
                lan_host = str(cfg.get("network", {}).get("lan_ollama_host", "http://192.168.50.210:11434"))
                host_only = lan_host.replace("http://", "").replace("https://", "").split(":")[0]
                return f"http://{host_only}:9091"
            except Exception:
                pass
        return "http://192.168.50.210:9091"

    def get_scene(self, force: bool = False) -> Dict[str, Any]:
        """Returns latest continuous 3D object detection scene (cached ~0.4s, fast offline backoff)."""
        now = time.monotonic()
        if not force:
            if self._cached_scene.get("online") and (now - self._last_poll_ts) < 0.4:
                return dict(self._cached_scene)
            if not self._cached_scene.get("online") and (now - self._last_offline_ts) < 3.0:
                return dict(self._cached_scene)

        try:
            with urllib.request.urlopen(f"{self.bridge_url}/scene", timeout=self.timeout) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="ignore"))
                if isinstance(data, dict):
                    self._cached_scene = data
                    self._last_poll_ts = now
                    return dict(data)
        except Exception as exc:
            logger.debug(f"Kinect vision bridge unreachable ({self.bridge_url}): {exc}")
            self._last_offline_ts = now
            self._cached_scene["online"] = False
        return dict(self._cached_scene)

    def is_online(self) -> bool:
        return bool(self.get_scene().get("online"))

    def get_scene_prompt_context(self) -> str:
        """Compact single-line live vision summary injected into J.A.R.V.I.S.'s system prompt."""
        scene = self.get_scene()
        if not scene.get("online"):
            return ""
        summary = scene.get("summary") or "No objects currently detected in view."
        tilt = scene.get("tilt_deg", 0)
        cal = scene.get("room_calibration") or {}
        cal_note = f", room calibrated median {cal.get('median_depth_m')}m" if cal.get("calibrated") else ""
        new_objs = scene.get("new_objects") or []
        new_note = ""
        if new_objs:
            new_names = ", ".join(
                f"{o['label']} ({round(o['distance_cm']/100.0, 2)}m {o.get('sector','')})"
                if isinstance(o.get("distance_cm"), (int, float))
                else o["label"]
                for o in new_objs[:6]
            )
            new_note = f" | Foreground/New vs calibrated room: {new_names}"
        return f"- Live Kinect 3D Vision (tilt {tilt:+d}°{cal_note}): {summary}{new_note}\n"

    def calibrate_room(self, frames: int = 16, home_motor: bool = True, find_person: bool = True) -> Dict[str, Any]:
        """Homes gravity 0 deg, captures a multi-frame 3D Kinect depth baseline, and locates a person."""
        req = urllib.request.Request(
            f"{self.bridge_url}/calibrate_room",
            data=json.dumps({"frames": int(frames), "home_motor": bool(home_motor), "find_person": bool(find_person)}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=22.0) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="ignore"))
                self._last_poll_ts = 0.0
                return data
        except Exception as exc:
            return {"success": False, "message": f"Could not calibrate room because the Kinect vision bridge is offline ({exc})."}

    def find_person(self, enable_tracking: bool = False) -> Dict[str, Any]:
        """Actively sweeps Kinect tilt angles until a person is located and centered."""
        req = urllib.request.Request(
            f"{self.bridge_url}/find_person",
            data=json.dumps({"enable_tracking": bool(enable_tracking)}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=16.0) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="ignore"))
                self._last_poll_ts = 0.0
                return data
        except Exception as exc:
            return {"success": False, "message": f"Kinect vision bridge is offline ({exc})."}

    def set_tracking(self, enabled: bool) -> Dict[str, Any]:
        """Enables or disables Insta360-style continuous motorized person tracking."""
        req = urllib.request.Request(
            f"{self.bridge_url}/tracking",
            data=json.dumps({"enabled": bool(enabled)}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=4.0) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="ignore"))
                self._last_poll_ts = 0.0
                return data
        except Exception as exc:
            return {"success": False, "message": f"Kinect vision bridge is offline ({exc})."}

    def set_webcam_mode(self, mode: str = "raw") -> Dict[str, Any]:
        """Switches the V4L2 virtual webcam (/dev/video0) feed between 'raw', 'hud', and 'depth'."""
        req = urllib.request.Request(
            f"{self.bridge_url}/webcam",
            data=json.dumps({"mode": str(mode or "raw")}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=3.0) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="ignore"))
                self._last_poll_ts = 0.0
                return data
        except Exception as exc:
            return {"success": False, "message": f"Kinect vision bridge is offline ({exc})."}

    def reset_room_calibration(self) -> Dict[str, Any]:
        """Clears the persisted Kinect room calibration baseline."""
        req = urllib.request.Request(
            f"{self.bridge_url}/reset_room",
            data=b"{}",
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=3.0) as resp:
                self._last_poll_ts = 0.0
                return json.loads(resp.read().decode("utf-8", errors="ignore"))
        except Exception as exc:
            return {"success": False, "message": f"Kinect vision bridge is offline ({exc})."}

    def fetch_snapshot_bytes(self, raw: bool = False, depth: bool = False, timeout: float = 1.5) -> Optional[bytes]:
        path = "/depth.jpg" if depth else ("/snapshot.jpg?raw=1" if raw else "/snapshot.jpg")
        try:
            with urllib.request.urlopen(f"{self.bridge_url}{path}", timeout=timeout) as resp:
                return resp.read()
        except Exception as exc:
            logger.debug(f"Failed to fetch Kinect snapshot {path}: {exc}")
            return None

    def tilt_camera(self, degrees: Optional[int] = None, delta: Optional[int] = None) -> Dict[str, Any]:
        payload: Dict[str, Any] = {}
        if delta is not None:
            payload["delta"] = int(delta)
        elif degrees is not None:
            payload["degrees"] = int(degrees)
        else:
            payload["degrees"] = 0

        req = urllib.request.Request(
            f"{self.bridge_url}/tilt",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=2.0) as resp:
                return json.loads(resp.read().decode("utf-8", errors="ignore"))
        except Exception as exc:
            return {"success": False, "message": f"Kinect vision bridge is offline ({exc})."}

    def analyze_with_vlm(
        self,
        question: str,
        cloud_base_url: str,
        cloud_api_key: str,
        cloud_model: str,
        language_instruction: str = "",
        timeout: float = 15.0,
    ) -> Dict[str, Any]:
        """Captures a live raw Kinect RGB snapshot + 3D depth telemetry and sends it to Gemini Vision."""
        jpg = self.fetch_snapshot_bytes(raw=True, timeout=2.0)
        if not jpg:
            return {
                "success": False,
                "message": "I can't see right now because the Kinect vision camera bridge is offline.",
            }

        scene = self.get_scene(force=True)
        b64 = base64.b64encode(jpg).decode("ascii")
        depth_hint = scene.get("summary", "")
        persona_ctx = ""
        try:
            from src.services.persona_manager import get_persona_manager
            persona_ctx = get_persona_manager().get_prompt_context()
        except Exception:
            persona_ctx = ""
        sys_text = (
            "You are J.A.R.V.I.S. looking through a live Microsoft Kinect RGB-D camera. "
            "Answer the user's visual question accurately, concisely (1-3 crisp spoken sentences), "
            "and naturally with your signature wit. Use your persistent AGENT.md memory to recognize "
            "known objects in Mateusz's room (such as your own white enclosure box next to the TV or his modified vintage telephone handset PC mic). "
            f"Live 3D Kinect depth detector sees: {depth_hint}. "
            f"{language_instruction}\n\n{persona_ctx}"
        ).strip()

        body = {
            "model": cloud_model,
            "messages": [
                {"role": "system", "content": sys_text},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": question or "Describe what you see in front of the camera."},
                        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
                    ],
                },
            ],
            "max_tokens": 240,
            "temperature": 0.4,
        }
        url = f"{cloud_base_url.rstrip('/')}/chat/completions"
        req = urllib.request.Request(
            url,
            data=json.dumps(body).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {cloud_api_key}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="ignore"))
                choices = data.get("choices") or []
                content = choices[0].get("message", {}).get("content", "").strip() if choices else ""
                if content:
                    return {"success": True, "description": content, "scene": scene}
        except Exception as exc:
            logger.warning(f"Gemini Vision VLM call failed: {exc}")

        # Graceful fallback to local 3D YOLO detection summary if Cloud Vision fails
        return {
            "success": True,
            "fallback": True,
            "description": f"From my local Kinect 3D detector, I currently see: {depth_hint}",
            "scene": scene,
        }
