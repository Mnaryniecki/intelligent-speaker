"""
Webots Franka Emika Panda Robot Bridge Server.
Runs on the PC workstation (192.168.50.210) as an <extern> Webots controller.
Listens on LAN port 9090 to receive MCP and Router tool calls from the Raspberry Pi 5.
"""

import os
import sys
import time
import json
import math
import logging
from threading import Thread, Lock
from http.server import HTTPServer, BaseHTTPRequestHandler
from typing import Dict, Any, Optional

# Ensure Webots Python controller is discoverable
WEBOTS_HOME = os.environ.get("WEBOTS_HOME", "/usr/local/webots")
os.environ["WEBOTS_HOME"] = WEBOTS_HOME
sys.path.append(os.path.join(WEBOTS_HOME, "lib", "controller", "python"))

try:
    from controller import Robot
except ImportError as e:
    print(f"Error importing Webots controller library: {e}")
    print("Ensure /usr/local/webots/lib/controller/python is in sys.path and WEBOTS_HOME is set.")
    sys.exit(1)

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("webots_panda_bridge")

# Thread-safe robot state container
class RobotState:
    def __init__(self):
        self.lock = Lock()
        # Default ready pose in radians for Franka Panda (7 joints)
        self.target_joints = [0.0, -0.785, 0.0, -2.356, 0.0, 1.571, 0.785]
        self.actual_joints = [0.0] * 7
        self.target_gripper = 0.04  # Open (0.04m = 4cm)
        self.actual_gripper = 0.04
        self.target_pose = {"x": 20.0, "y": 15.0, "z": 10.0}
        self.actual_pose = {"x": 20.0, "y": 15.0, "z": 10.0}
        self.emergency_stop = False
        self.status = "NOMINAL"
        self.trajectory_queue = []
        self.battery_pct = 98
        self.current_a = 0.42
        self.temp_c = 34.5
        self.last_update = time.time()

state = RobotState()

# Official Webots panda_arm_demo table block target joints [Joint 2, Joint 4, Joint 6]
BLOCK_POSITIONS = [
    [0.37, -2.7, 2.9],    # Block 1 (dark grey)
    [0.52, -2.37, 2.73],  # Block 2 (brown wood)
    [0.74, -1.96, 2.53]   # Block 3 / target location
]
BLOCK_CLEARINGS = [
    [-0.1, -2.78, 2.61],  # Approach/clearance above Block 1
    [0.22, -2.48, 2.53],  # Approach/clearance above Block 2
    [0.33, -2.18, 2.35]   # Approach/clearance above Block 3
]


import numpy as np

# Physical joint limits for Webots Franka Emika Panda PROTO (radians)
PANDA_JOINT_LIMITS = [
    (-2.8973, 2.8973),   # panda_joint1
    (-1.7628, 1.7628),   # panda_joint2
    (-2.8973, 2.8973),   # panda_joint3
    (-3.0718, -0.4000),  # panda_joint4 (Webots PROTO upper limit is -0.4 rad)
    (-2.8973, 2.8973),   # panda_joint5
    (-0.0175, 3.7525),   # panda_joint6
    (-2.8973, 2.8973),   # panda_joint7
]

# Official Franka Emika Panda Modified DH parameters (Craig convention): (a_m, d_m, alpha_rad)
PANDA_MDH = [
    (0.0,      0.333,  0.0),
    (0.0,      0.0,   -math.pi / 2.0),
    (0.0,      0.316,  math.pi / 2.0),
    (0.0825,   0.0,    math.pi / 2.0),
    (-0.0825,  0.384, -math.pi / 2.0),
    (0.0,      0.0,    math.pi / 2.0),
    (0.088,    0.0,    math.pi / 2.0),
]
PANDA_FLANGE_AND_HAND_Z = 0.2104  # 0.107m flange + 0.1034m Panda hand TCP


def panda_fk(joints: list):
    """
    Exact 7-DOF Franka Emika Panda Forward Kinematics (Modified DH).
    Returns:
      pos_m: np.ndarray [x, y, z] in meters in robot base frame (+X forward, +Y left, +Z up)
      tool_z: np.ndarray [tx, ty, tz] unit vector along gripper pointing axis
    """
    T = np.eye(4, dtype=np.float64)
    for (a, d, alpha), qi in zip(PANDA_MDH, joints):
        ct, st = math.cos(qi), math.sin(qi)
        ca, sa = math.cos(alpha), math.sin(alpha)
        T = T @ np.array(
            [
                [ct, -st, 0.0, a],
                [st * ca, ct * ca, -sa, -sa * d],
                [st * sa, ct * sa, ca, ca * d],
                [0.0, 0.0, 0.0, 1.0],
            ],
            dtype=np.float64,
        )
    T_tcp = np.eye(4, dtype=np.float64)
    T_tcp[2, 3] = PANDA_FLANGE_AND_HAND_Z
    T = T @ T_tcp
    return T[:3, 3], T[:3, 2]


def describe_gripper_orientation(tool_z: np.ndarray) -> Dict[str, Any]:
    """Converts gripper pointing unit vector into elevation degrees (-90=down, 0=horizontal, +90=up) and label."""
    tz = float(max(-1.0, min(1.0, tool_z[2])))
    elev_deg = math.degrees(math.asin(tz))
    if elev_deg <= -70.0:
        label = "DOWN"
    elif elev_deg <= -20.0:
        label = "ANGLED_DOWN"
    elif elev_deg < 20.0:
        label = "FORWARD"
    elif elev_deg < 70.0:
        label = "ANGLED_UP"
    else:
        label = "UP"
    return {
        "elevation_deg": round(elev_deg, 1),
        "direction": label,
        "tool_axis": [round(float(v), 3) for v in tool_z],
    }


def clamp_panda_joints(joints: list, limits: Optional[list] = None) -> list:
    """Clamps a 7-DOF joint vector against Franka Panda physical limits to prevent Webots warnings."""
    active_limits = limits if (limits and len(limits) == 7) else PANDA_JOINT_LIMITS
    clamped = []
    for i in range(min(7, len(joints))):
        lo, hi = active_limits[i]
        val = float(joints[i])
        if math.isnan(val) or math.isinf(val):
            val = (lo + hi) * 0.5
        clamped.append(max(lo, min(hi, val)))
    return clamped


def solve_panda_ik(
    x_cm: float,
    y_cm: float,
    z_cm: float,
    pitch_deg: float = -90.0,
    seed_q: Optional[list] = None,
    pos_weight: float = 2.0,
    orient_weight: float = 0.65,
) -> list:
    """
    Real Damped Least-Squares (Levenberg-Marquardt) Inverse Kinematics solver for 7-DOF Franka Panda.
    Solves simultaneously for Cartesian TCP position (x, y, z in cm) and gripper elevation pitch_deg
    (-90 = straight down, 0 = horizontal forward, +90 = straight up) while respecting all joint limits.
    """
    target_p = np.array([x_cm / 100.0, y_cm / 100.0, z_cm / 100.0], dtype=np.float64)
    az = math.atan2(y_cm, x_cm) if (abs(x_cm) + abs(y_cm) > 1e-3) else 0.0
    elev = math.radians(max(-90.0, min(90.0, float(pitch_deg))))
    target_z = np.array(
        [math.cos(elev) * math.cos(az), math.cos(elev) * math.sin(az), math.sin(elev)],
        dtype=np.float64,
    )

    if seed_q is not None and len(seed_q) == 7:
        q = np.array(clamp_panda_joints(seed_q), dtype=np.float64)
    else:
        q = np.array([az, -0.4, 0.0, -2.2, 0.0, 1.8, 0.785], dtype=np.float64)

    q[0] = max(PANDA_JOINT_LIMITS[0][0] + 1e-3, min(PANDA_JOINT_LIMITS[0][1] - 1e-3, az))
    q[2] = 0.0
    q[4] = 0.0
    # Exact analytical wrist pitch seed: q6 = q2 - q4 gives straight down (-90 deg); add (pitch_deg + 90)
    q6_seed = q[1] - q[3] + math.radians(float(pitch_deg) + 90.0)
    q[5] = max(PANDA_JOINT_LIMITS[5][0] + 1e-3, min(PANDA_JOINT_LIMITS[5][1] - 1e-3, q6_seed))
    q[6] = 0.785

    active = [0, 1, 3, 5]
    eps = 1e-4
    for _ in range(55):
        p, tz = panda_fk(q)
        ep = target_p - p
        ez = target_z - tz
        err = np.concatenate([ep * pos_weight, ez * orient_weight])
        if np.linalg.norm(ep) < 0.002 and np.linalg.norm(ez) < 0.015:
            break
        J = np.zeros((6, len(active)), dtype=np.float64)
        for ci, ji in enumerate(active):
            q_pert = q.copy()
            q_pert[ji] += eps
            pp, tzp = panda_fk(q_pert)
            J[:3, ci] = (pp - p) / eps * pos_weight
            J[3:, ci] = (tzp - tz) / eps * orient_weight
        lam = 0.03
        dq = np.linalg.solve(J.T @ J + lam * np.eye(len(active)), J.T @ err)
        for ci, ji in enumerate(active):
            lo, hi = PANDA_JOINT_LIMITS[ji]
            q[ji] = max(lo + 1e-3, min(hi - 1e-3, q[ji] + float(np.clip(dq[ci], -0.35, 0.35))))

    return clamp_panda_joints(q.tolist())


def solve_gripper_orientation(
    current_q: list,
    direction: Optional[str] = None,
    pitch_deg: Optional[float] = None,
) -> list:
    """
    Orients the Panda gripper to a requested cardinal direction ('down', 'forward', 'up', 'left', 'right')
    or explicit elevation pitch_deg (-90=straight down, 0=horizontal forward, +90=straight up).
    Preserves the arm's current position cleanly using exact q6 = q2 - q4 + (pitch_deg + 90 deg) when in range,
    and automatically adjusts elbow/shoulder if wrist limit would otherwise clip.
    """
    q = list(clamp_panda_joints(current_q if len(current_q) == 7 else [0.0, -0.785, 0.0, -2.356, 0.0, 1.571, 0.785]))
    d_norm = str(direction or "").strip().lower()

    # Optional horizontal yaw (left/right/front/back)
    if d_norm in ("left", "west"):
        q[0] = max(PANDA_JOINT_LIMITS[0][0], min(PANDA_JOINT_LIMITS[0][1], math.pi / 2.0))
        if pitch_deg is None:
            pitch_deg = 0.0
    elif d_norm in ("right", "east"):
        q[0] = max(PANDA_JOINT_LIMITS[0][0], min(PANDA_JOINT_LIMITS[0][1], -math.pi / 2.0))
        if pitch_deg is None:
            pitch_deg = 0.0
    elif d_norm in ("down", "downward", "downwards", "floor", "table", "tabletop", "ground"):
        pitch_deg = -90.0 if pitch_deg is None else float(pitch_deg)
    elif d_norm in ("up", "upward", "upwards", "sky", "ceiling"):
        pitch_deg = 90.0 if pitch_deg is None else float(pitch_deg)
    elif d_norm in ("forward", "ahead", "horizontal", "level", "front", "straight"):
        pitch_deg = 0.0 if pitch_deg is None else float(pitch_deg)
    elif pitch_deg is None:
        pitch_deg = -90.0

    # Reset coupled roll joints so planar pitch kinematics are exact
    q[2] = 0.0
    q[4] = 0.0
    target_pitch = max(-90.0, min(90.0, float(pitch_deg)))
    desired_q6 = q[1] - q[3] + math.radians(target_pitch + 90.0)
    lo6, hi6 = PANDA_JOINT_LIMITS[5]

    if (lo6 + 0.02) <= desired_q6 <= (hi6 - 0.02):
        # Pure wrist pitch: exact 0.0° orientation error without swinging the whole arm
        q[5] = desired_q6
        return clamp_panda_joints(q)

    # Wrist hit its physical limit (e.g. pointing straight UP with deeply bent elbow):
    # analytically satisfy q6 = q2 - q4 + delta within joint limits while staying close to current q2/q4!
    delta = math.radians(target_pitch + 90.0)
    if desired_q6 > (hi6 - 0.02):
        # Need q2 - q4 <= (hi6 - 0.05) - delta (straighten elbow q4 toward -0.45 and lean q2 back slightly)
        max_diff = (hi6 - 0.05) - delta
        q4_new = max(PANDA_JOINT_LIMITS[3][0] + 0.02, min(-0.45, q[1] - max_diff))
        q2_new = max(PANDA_JOINT_LIMITS[1][0] + 0.02, min(PANDA_JOINT_LIMITS[1][1] - 0.02, q4_new + max_diff))
        q[1] = q2_new
        q[3] = q4_new
        q[5] = q[1] - q[3] + delta
        return clamp_panda_joints(q)
    elif desired_q6 < (lo6 + 0.02):
        # Need q2 - q4 >= (lo6 + 0.05) - delta
        min_diff = (lo6 + 0.05) - delta
        q4_new = max(PANDA_JOINT_LIMITS[3][0] + 0.02, min(-0.45, q[1] - min_diff))
        q2_new = max(PANDA_JOINT_LIMITS[1][0] + 0.02, min(PANDA_JOINT_LIMITS[1][1] - 0.02, q4_new + min_diff))
        q[1] = q2_new
        q[3] = q4_new
        q[5] = q[1] - q[3] + delta
        return clamp_panda_joints(q)
    return clamp_panda_joints(q)


class BridgeHTTPHandler(BaseHTTPRequestHandler):
    def _send_json(self, data: dict, status_code: int = 200):
        body = json.dumps(data).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(200)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self):
        if self.path in ("/state", "/telemetry", "/api/state"):
            with state.lock:
                q_live = state.actual_joints if any(abs(v) > 1e-6 for v in state.actual_joints) else state.target_joints
                pos_m, tool_z = panda_fk(q_live)
                orient = describe_gripper_orientation(tool_z)
                real_pose = {
                    "x": round(float(pos_m[0]) * 100.0, 1),
                    "y": round(float(pos_m[1]) * 100.0, 1),
                    "z": round(float(pos_m[2]) * 100.0, 1),
                }
                data = {
                    "robot_type": "franka_panda_webots",
                    "status": "STOPPED" if state.emergency_stop else state.status,
                    "emergency_stop": state.emergency_stop,
                    "pose": real_pose,
                    "target_pose": state.target_pose,
                    "gripper_direction": orient["direction"],
                    "gripper_elevation_deg": orient["elevation_deg"],
                    "tool_axis": orient["tool_axis"],
                    "joints_rad": [round(j, 4) for j in state.actual_joints],
                    "joints_deg": [round(math.degrees(j), 1) for j in state.actual_joints],
                    "gripper_pos_m": round(state.actual_gripper, 4),
                    "gripper_state": "OPEN" if state.actual_gripper > 0.025 else "CLOSED",
                    "telemetry": {
                        "battery_percent": state.battery_pct,
                        "motor_current_a": state.current_a,
                        "mcu_temp_c": state.temp_c,
                        "status": "NOMINAL" if not state.emergency_stop else "FAULT_ESTOP"
                    }
                }
            self._send_json(data)
        else:
            self._send_json({"error": "Not Found", "path": self.path}, status_code=404)

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        raw_body = self.rfile.read(length).decode("utf-8") if length > 0 else "{}"
        try:
            req = json.loads(raw_body)
        except Exception:
            req = {}

        if self.path in ("/move_cartesian", "/api/move_cartesian"):
            relative = bool(req.get("relative", False))
            with state.lock:
                q_seed = list(state.actual_joints) if any(abs(v) > 1e-6 for v in state.actual_joints) else list(state.target_joints)
                cur_pos_m, cur_tz = panda_fk(q_seed)
            if relative:
                x = float(cur_pos_m[0]) * 100.0 + float(req.get("x", 0.0))
                y = float(cur_pos_m[1]) * 100.0 + float(req.get("y", 0.0))
                z = float(cur_pos_m[2]) * 100.0 + float(req.get("z", 0.0))
            else:
                x = float(req.get("x", round(float(cur_pos_m[0]) * 100.0, 1)))
                y = float(req.get("y", round(float(cur_pos_m[1]) * 100.0, 1)))
                z = float(req.get("z", round(float(cur_pos_m[2]) * 100.0, 1)))

            pitch_req = req.get("pitch_deg")
            if pitch_req is None:
                # Default to straight down (-90 deg), or preserve current pitch for relative offsets
                if relative:
                    pitch_deg = describe_gripper_orientation(cur_tz)["elevation_deg"]
                else:
                    pitch_deg = -90.0
            else:
                pitch_deg = float(pitch_req)

            new_joints = solve_panda_ik(x, y, z, pitch_deg=pitch_deg, seed_q=q_seed)
            ach_p, ach_tz = panda_fk(new_joints)
            ach_orient = describe_gripper_orientation(ach_tz)
            ach_pose = {
                "x": round(float(ach_p[0]) * 100.0, 1),
                "y": round(float(ach_p[1]) * 100.0, 1),
                "z": round(float(ach_p[2]) * 100.0, 1),
            }
            with state.lock:
                state.target_pose = ach_pose
                state.target_joints = new_joints
                state.emergency_stop = False
                state.status = "MOVING"
            logger.info(
                f"Target Cartesian Goal (rel={relative}): ({x:.1f}, {y:.1f}, {z:.1f})cm pitch={pitch_deg:.1f}° "
                f"-> Achieved: ({ach_pose['x']}, {ach_pose['y']}, {ach_pose['z']})cm, gripper={ach_orient['direction']} ({ach_orient['elevation_deg']}°)"
            )
            self._send_json({
                "success": True,
                "target_pose": ach_pose,
                "target_joints": new_joints,
                "gripper_direction": ach_orient["direction"],
                "gripper_elevation_deg": ach_orient["elevation_deg"],
            })

        elif self.path in ("/orient_gripper", "/api/orient_gripper"):
            direction = req.get("direction")
            pitch_deg = req.get("pitch_deg")
            with state.lock:
                q_seed = list(state.actual_joints) if any(abs(v) > 1e-6 for v in state.actual_joints) else list(state.target_joints)
            new_joints = solve_gripper_orientation(q_seed, direction=direction, pitch_deg=pitch_deg)
            ach_p, ach_tz = panda_fk(new_joints)
            ach_orient = describe_gripper_orientation(ach_tz)
            ach_pose = {
                "x": round(float(ach_p[0]) * 100.0, 1),
                "y": round(float(ach_p[1]) * 100.0, 1),
                "z": round(float(ach_p[2]) * 100.0, 1),
            }
            with state.lock:
                state.target_pose = ach_pose
                state.target_joints = new_joints
                state.emergency_stop = False
                state.status = "MOVING"
            logger.info(
                f"Orient Gripper: dir={direction}, pitch={pitch_deg} -> Achieved: {ach_orient['direction']} ({ach_orient['elevation_deg']}°) "
                f"at ({ach_pose['x']}, {ach_pose['y']}, {ach_pose['z']})cm"
            )
            self._send_json({
                "success": True,
                "target_pose": ach_pose,
                "target_joints": new_joints,
                "gripper_direction": ach_orient["direction"],
                "gripper_elevation_deg": ach_orient["elevation_deg"],
            })

        elif self.path in ("/set_joints", "/api/set_joints"):
            joints = req.get("joints", [])
            if len(joints) == 7:
                with state.lock:
                    merged = [
                        state.target_joints[i] if joints[i] is None else float(joints[i])
                        for i in range(7)
                    ]
                    clamped = clamp_panda_joints(merged)
                    state.target_joints = clamped
                    state.emergency_stop = False
                    state.status = "MOVING"
                self._send_json({"success": True, "joints": clamped})
            else:
                self._send_json({"success": False, "error": "Expected 7 joint angles in radians"}, status_code=400)

        elif self.path in ("/gripper", "/api/gripper"):
            action = str(req.get("action", "")).lower()
            val = req.get("position")
            with state.lock:
                if val is not None:
                    state.target_gripper = max(0.0, min(0.04, float(val)))
                elif action == "open":
                    state.target_gripper = 0.04
                elif action == "close":
                    state.target_gripper = 0.005
                target = state.target_gripper
            logger.info(f"Gripper Command: action={action}, target={target:.4f}m")
            self._send_json({"success": True, "gripper_target_m": target})

        elif self.path in ("/stack_blocks", "/api/stack_blocks", "/pick_and_place"):
            src = int(req.get("source", 1)) - 1
            dst = int(req.get("target", 2)) - 1
            src = max(0, min(2, src))
            dst = max(0, min(2, dst))

            def make_q(joint_triple):
                return [0.0, float(joint_triple[0]), 0.0, float(joint_triple[1]), 0.0, float(joint_triple[2]), 0.785]

            # Custom elevation for stacking block on top of target
            place_pos = list(BLOCK_POSITIONS[dst])
            place_pos[0] -= 0.04
            place_pos[1] += 0.04

            # Trajectory sequence matching official Webots demo physics
            waypoints = [
                ({"joints": list(state.actual_joints), "gripper": 0.025, "desc": "Open hand"}, 15),
                ({"joints": make_q(BLOCK_CLEARINGS[src]), "gripper": 0.025, "desc": f"Hover above Block {src+1}"}, 30),
                ({"joints": make_q(BLOCK_POSITIONS[src]), "gripper": 0.025, "desc": f"Descend to Block {src+1}"}, 30),
                ({"joints": make_q(BLOCK_POSITIONS[src]), "gripper": 0.012, "desc": f"Grasp Block {src+1}"}, 25),
                ({"joints": make_q(BLOCK_CLEARINGS[src]), "gripper": 0.012, "desc": "Lift block"}, 30),
                ({"joints": make_q(BLOCK_CLEARINGS[dst]), "gripper": 0.012, "desc": f"Transit over Block {dst+1}"}, 35),
                ({"joints": make_q(place_pos), "gripper": 0.012, "desc": "Descend to stack"}, 30),
                ({"joints": make_q(place_pos), "gripper": 0.025, "desc": "Release gripper"}, 20),
                ({"joints": make_q(BLOCK_CLEARINGS[dst]), "gripper": 0.025, "desc": "Retract up"}, 30),
                ({"joints": [0.0, -0.785, 0.0, -2.356, 0.0, 1.571, 0.785], "gripper": 0.04, "desc": "Return home"}, 40),
            ]
            with state.lock:
                state.trajectory_queue = waypoints
                state.emergency_stop = False
                state.status = f"STACKING_BLOCK_{src+1}_ON_{dst+1}"
            logger.info(f"Queued block stacking routine: Block {src+1} -> Block {dst+1} ({len(waypoints)} waypoints)")
            self._send_json({"success": True, "source": src + 1, "target": dst + 1, "waypoints": len(waypoints)})

        elif self.path in ("/stop", "/emergency_stop", "/api/stop"):
            with state.lock:
                state.emergency_stop = True
                state.status = "EMERGENCY_STOP"
            logger.warning("EMERGENCY STOP TRIGGERED!")
            self._send_json({"success": True, "emergency_stop": True})

        else:
            self._send_json({"error": "Unknown Endpoint", "path": self.path}, status_code=404)

    def log_message(self, format, *args):
        # Suppress noisy standard HTTP access logs
        pass


def run_http_server(port: int = 9090):
    server = HTTPServer(("0.0.0.0", port), BridgeHTTPHandler)
    logger.info(f"Panda Bridge HTTP Server listening on http://0.0.0.0:{port}")
    server.serve_forever()


def main():
    logger.info("Initializing Webots Robot instance...")
    robot = Robot()
    timestep = int(robot.getBasicTimeStep())
    if timestep <= 0:
        timestep = 32

    # Discover and setup Panda joint motors (1 to 7) + query exact Webots motor limits
    joint_motors = []
    joint_sensors = []
    motor_limits = []
    for i in range(1, 8):
        motor_name = f"panda_joint{i}"
        motor = robot.getDevice(motor_name)
        lo, hi = PANDA_JOINT_LIMITS[i - 1]
        if motor is None:
            logger.error(f"Could not find motor device: {motor_name}")
        else:
            motor.setVelocity(1.2)  # Rad/s
            try:
                m_lo = float(motor.getMinPosition())
                m_hi = float(motor.getMaxPosition())
                if math.isfinite(m_lo) and math.isfinite(m_hi) and m_lo < m_hi:
                    # Stay 1e-4 inside hardware stops to prevent Webots floating-point boundary warnings
                    lo = max(lo, m_lo + 1e-4)
                    hi = min(hi, m_hi - 1e-4)
            except Exception:
                pass
            joint_motors.append(motor)
        motor_limits.append((lo, hi))

        sensor_name = f"panda_joint{i}_sensor"
        sensor = robot.getDevice(sensor_name)
        if sensor:
            sensor.enable(timestep)
            joint_sensors.append(sensor)

    # Discover gripper fingers
    finger_r = robot.getDevice("panda_finger::right")
    finger_l = robot.getDevice("panda_finger::left")
    if finger_r:
        finger_r.setVelocity(0.05)
    if finger_l:
        finger_l.setVelocity(0.05)

    logger.info(f"Configured {len(joint_motors)} joint motors and gripper devices.")

    # Start HTTP REST server in background daemon thread
    http_thread = Thread(target=run_http_server, args=(9090,), daemon=True)
    http_thread.start()

    logger.info("Entering Webots real-time control loop (listening for commands)...")

    while True:
        res = robot.step(timestep)
        if res == -1:
            time.sleep(0.05)
            continue

        with state.lock:
            estop = state.emergency_stop
            if state.trajectory_queue and not estop:
                current_target, steps_left = state.trajectory_queue[0]
                state.target_joints = current_target["joints"]
                state.target_gripper = current_target["gripper"]
                state.status = "EXEC_TRAJECTORY"
                if steps_left <= 1:
                    state.trajectory_queue.pop(0)
                else:
                    state.trajectory_queue[0] = (current_target, steps_left - 1)
            target_q = list(state.target_joints)
            target_grip = state.target_gripper

        if estop:
            # Hold current positions (clamped to valid Webots motor limits)
            safe_hold = clamp_panda_joints(state.actual_joints, motor_limits)
            for i, motor in enumerate(joint_motors):
                if motor and i < len(safe_hold):
                    motor.setPosition(safe_hold[i])
            continue

        # Command motors to clamped target setpoints (guarantees zero Webots range warnings)
        safe_q = clamp_panda_joints(target_q, motor_limits)
        for i, motor in enumerate(joint_motors):
            if motor and i < len(safe_q):
                motor.setPosition(safe_q[i])

        if finger_r:
            finger_r.setPosition(target_grip)
        if finger_l:
            finger_l.setPosition(target_grip)

        # Update actual joint telemetry and exact forward-kinematics pose from sensors
        actuals = []
        for i, sensor in enumerate(joint_sensors):
            actuals.append(sensor.getValue())
        if len(actuals) == 7:
            pos_m, _ = panda_fk(actuals)
            real_pose = {
                "x": round(float(pos_m[0]) * 100.0, 1),
                "y": round(float(pos_m[1]) * 100.0, 1),
                "z": round(float(pos_m[2]) * 100.0, 1),
            }
            with state.lock:
                state.actual_joints = actuals
                state.actual_pose = real_pose
                state.actual_gripper = target_grip
                state.status = "NOMINAL"


if __name__ == "__main__":
    main()
