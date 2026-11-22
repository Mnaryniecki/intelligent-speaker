"""
Webots Franka Emika Panda Robot Driver for Raspberry Pi 5.
Connects over LAN to the Webots Bridge server running on the PC workstation (192.168.50.210:9090).
Fulfills the polymorphic BaseRobot contract used by MCP tools, CLI, and HybridRouter.
"""

import time
import math
import logging
import urllib.request
import json
from typing import Dict, Any, Optional
from .base import BaseRobot

logger = logging.getLogger("webots_robot_driver")


class WebotsRobot(BaseRobot):
    def __init__(self, host: str = "192.168.50.210", port: int = 9090, timeout_s: float = 2.0):
        self.host = host
        self.port = port
        self.base_url = f"http://{host}:{port}"
        self.timeout_s = timeout_s
        self.robot_type = "webots_panda"
        self._last_state: Dict[str, Any] = {}
        self._cached_pose: Dict[str, float] = {"x": 20.0, "y": 15.0, "z": 10.0}
        self._last_offline_time: float = 0.0
        self._offline_cache: Optional[Dict[str, Any]] = None
        self.emergency_stop_latched = False
        logger.info(f"Initialized WebotsRobot connecting to {self.base_url}")

    def _post(self, endpoint: str, payload: dict) -> Dict[str, Any]:
        url = f"{self.base_url}{endpoint}"
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=2.0) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as e:
            logger.debug(f"Failed to communicate with Webots bridge at {url}: {e}")
            return {"success": False, "error": str(e), "simulated_fallback": True}

    def _get(self, endpoint: str) -> Dict[str, Any]:
        now = time.time()
        if (now - self._last_offline_time) < 5.0 and self._offline_cache:
            return self._offline_cache

        url = f"{self.base_url}{endpoint}"
        try:
            with urllib.request.urlopen(url, timeout=1.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                self._last_offline_time = 0.0
                return data
        except Exception as e:
            self._last_offline_time = now
            self._offline_cache = {
                "robot_type": "franka_panda_webots",
                "status": "OFFLINE",
                "pose": self._cached_pose,
                "telemetry": {"battery_percent": 99, "motor_current_a": 0.0, "mcu_temp_c": 35.0, "status": "OFFLINE"}
            }
            logger.debug(f"Webots bridge offline at {url}: {e}")
            return self._offline_cache

    def set_pwm(self, channel: int, value: float) -> Dict[str, Any]:
        """Maps channel (0-6) and angle (0-180 deg) to that Webots Panda joint while preserving other joints."""
        joint_limits = [
            (-2.8973, 2.8973),
            (-1.7628, 1.7628),
            (-2.8973, 2.8973),
            (-3.0718, -0.4000),
            (-2.8973, 2.8973),
            (-0.0175, 3.7525),
            (-2.8973, 2.8973),
        ]
        idx = max(0, min(6, int(channel)))
        lo, hi = joint_limits[idx]
        # Map 0-180 degrees smoothly across the joint's physical radian range
        frac = max(0.0, min(1.0, float(value) / 180.0))
        rad = lo + frac * (hi - lo)
        # Preserve the other 6 joints from live state (clamped to valid Panda PROTO limits)
        cur_joints = self._get("/state").get("joints_rad", [])
        if isinstance(cur_joints, list) and len(cur_joints) == 7:
            joints_payload = [float(j) for j in cur_joints]
        else:
            joints_payload = [0.0, -0.45, 0.0, -2.20, -1.6, 1.5792, 0.79]
        joints_payload[idx] = rad
        joints_payload = [
            max(joint_limits[i][0], min(joint_limits[i][1], joints_payload[i]))
            for i in range(7)
        ]
        res = self._post("/set_joints", {"joints": joints_payload})
        return {"channel": idx, "angle": value, "angle_rad": round(rad, 4), "result": res}

    def step_pwm(self, channel: int, target: float, step_size: float = 10.0, delay_seconds: float = 0.5) -> Dict[str, Any]:
        return self.set_pwm(channel, target)

    def set_digital_pin(self, channel: int, state: bool) -> Dict[str, Any]:
        """Channel 0 is mapped to the gripper (True=Open, False=Close)."""
        action = "open" if state else "close"
        res = self._post("/gripper", {"action": action})
        return {"channel": channel, "state": state, "gripper": action, "result": res}

    def emergency_stop(self) -> Dict[str, Any]:
        self.emergency_stop_latched = True
        res = self._post("/stop", {})
        return {"status": "EMERGENCY_STOP", "latched": True, "result": res}

    def move_cartesian(
        self,
        x: Optional[float] = None,
        y: Optional[float] = None,
        z: Optional[float] = None,
        relative: bool = False,
        pitch_deg: Optional[float] = None,
        linear: bool = False,
    ) -> Dict[str, Any]:
        """Task-space Cartesian setpoint (absolute or relative cm; omitted axes preserve current coordinate)."""
        payload: Dict[str, Any] = {
            "relative": bool(relative),
            "linear": bool(linear),
        }
        if x is not None:
            payload["x"] = float(x)
        if y is not None:
            payload["y"] = float(y)
        if z is not None:
            payload["z"] = float(z)
        if pitch_deg is not None:
            payload["pitch_deg"] = float(pitch_deg)
        endpoint = "/move_linear" if linear else "/move_cartesian"
        res = self._post(endpoint, payload)
        ach = res.get("target_pose", {"x": x, "y": y, "z": z})
        self._cached_pose = dict(ach)
        g_dir = res.get("gripper_direction", "DOWN")
        g_elev = res.get("gripper_elevation_deg", -90.0)
        mode_desc = "in a straight line " if linear else ""
        return {
            "status": "MOVING",
            "motion": "LIN" if linear else "PTP",
            "target": ach,
            "gripper_direction": g_dir,
            "gripper_elevation_deg": g_elev,
            "message": f"Moved arm {mode_desc}to X={ach.get('x')}cm, Y={ach.get('y')}cm, Z={ach.get('z')}cm with gripper pointing {g_dir} ({g_elev}°).",
            "result": res,
        }

    def move_linear(
        self,
        x: Optional[float] = None,
        y: Optional[float] = None,
        z: Optional[float] = None,
        relative: bool = False,
        pitch_deg: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Explicit Cartesian Linear (LIN) straight-line move keeping height/path strictly linear without downward arcs."""
        return self.move_cartesian(x, y, z, relative=relative, pitch_deg=pitch_deg, linear=True)

    def orient_gripper(self, direction: Optional[str] = "down", pitch_deg: Optional[float] = None) -> Dict[str, Any]:
        """Orients the Panda gripper to a cardinal direction ('down', 'forward', 'up', 'left', 'right') or pitch_deg (-90..+90)."""
        payload: Dict[str, Any] = {}
        if direction is not None:
            payload["direction"] = str(direction)
        if pitch_deg is not None:
            payload["pitch_deg"] = float(pitch_deg)
        res = self._post("/orient_gripper", payload)
        ach = res.get("target_pose", self._cached_pose)
        g_dir = res.get("gripper_direction", str(direction or "DOWN").upper())
        g_elev = res.get("gripper_elevation_deg", pitch_deg if pitch_deg is not None else -90.0)
        return {
            "status": "ORIENTED",
            "gripper_direction": g_dir,
            "gripper_elevation_deg": g_elev,
            "target": ach,
            "message": f"Oriented gripper {g_dir} (elevation {g_elev}°) at X={ach.get('x')}cm, Y={ach.get('y')}cm, Z={ach.get('z')}cm.",
            "result": res,
        }

    def drive(self, distance_cm: float, angle_deg: float = 0.0) -> Dict[str, Any]:
        # Arm platform relative translation
        new_x = self._cached_pose.get("x", 20.0) + distance_cm
        return self.move_cartesian(new_x, self._cached_pose.get("y", 15.0), self._cached_pose.get("z", 10.0))

    def trace_circle(self, radius_cm: float = 4.0, steps: int = 10) -> Dict[str, Any]:
        for i in range(steps):
            theta = 2.0 * math.pi * i / steps
            x = 20.0 + radius_cm * math.cos(theta)
            y = 15.0 + radius_cm * math.sin(theta)
            self.move_cartesian(x, y, 10.0)
            time.sleep(0.05)
        return {"status": "CIRCLE_COMPLETE", "radius_cm": radius_cm}

    def get_pose(self) -> Dict[str, Any]:
        state_data = self._get("/state")
        return state_data.get("pose", self._cached_pose)

    def get_telemetry(self) -> Dict[str, Any]:
        state_data = self._get("/state")
        return state_data.get("telemetry", {"battery_percent": 95, "motor_current_a": 0.5, "mcu_temp_c": 36.0, "status": "NOMINAL"})

    def get_health_summary(self) -> str:
        data = self.get_telemetry()
        return f"Franka Panda robot in Webots is {data.get('status', 'NOMINAL')}. Motor current is {data.get('motor_current_a', 0.0)} amps, MCU temperature is {data.get('mcu_temp_c', 35)} degrees."

    def get_state(self) -> Dict[str, Any]:
        data = self._get("/state")
        return {
            "robot_type": "franka_panda_webots",
            "pose": data.get("pose", self._cached_pose),
            "emergency_stop": data.get("emergency_stop", self.emergency_stop_latched),
            "gripper_state": data.get("gripper_state", "OPEN"),
            "joints_rad": data.get("joints_rad", []),
            "telemetry": data.get("telemetry", {})
        }

    def reset_simulation(self) -> Dict[str, Any]:
        """Triggers a full Webots simulation + physics reset (restores all tabletop blocks & Panda home pose)."""
        res = self._post("/reset_simulation", {})
        self._cached_pose = {"x": 41.0, "y": 0.0, "z": 52.2}
        return {
            "success": bool(res.get("success", False)),
            "supervisor_reset": bool(res.get("supervisor_reset", False)),
            "message": res.get("message", "Webots simulation reset."),
            "result": res,
        }

    def undo_last_move(self) -> Dict[str, Any]:
        """Reverts the Panda arm to its previous recorded movement history pose."""
        res = self._post("/undo_move", {})
        reverted = res.get("reverted_to", {})
        if isinstance(reverted, dict) and "pose" in reverted:
            self._cached_pose = dict(reverted["pose"])
        return {
            "success": bool(res.get("success", False)),
            "reverted_to": reverted,
            "message": res.get("message", "Reverted arm to its previous position."),
            "result": res,
        }

    def get_movement_history(self, limit: int = 6) -> list:
        """Returns the most recent recorded arm movements from the Webots bridge."""
        data = self._get("/state")
        hist = data.get("movement_history", [])
        if isinstance(hist, list):
            return hist[-max(1, int(limit)):]
        return []

    def get_movement_history_summary(self, limit: int = 5) -> str:
        """Formats recent arm movement history compactly for LLM spatial memory."""
        hist = self.get_movement_history(limit=limit)
        if not hist:
            return ""
        parts = []
        for h in hist:
            p = h.get("pose", {})
            parts.append(
                f"#{h.get('step', 0)} {h.get('action', 'move')}->({p.get('x', 0)},{p.get('y', 0)},{p.get('z', 0)})cm {h.get('gripper_direction', 'DOWN')}"
            )
        return " | ".join(parts)

    def get_state_summary(self) -> str:
        data = self._get("/state")
        p = data.get("pose", self._cached_pose)
        g_dir = data.get("gripper_direction", "DOWN")
        g_elev = data.get("gripper_elevation_deg", -90.0)
        g_claw = data.get("gripper_state", "OPEN")
        status = data.get("status", "NOMINAL")
        return (
            f"Panda Arm in Webots: Position (X={p.get('x', 30.7):.1f}, Y={p.get('y', 0.0):.1f}, Z={p.get('z', 48.7):.1f}) cm, "
            f"Gripper pointing {g_dir} (elevation={g_elev:.1f}°), Claw {g_claw} [{status}]"
        )
