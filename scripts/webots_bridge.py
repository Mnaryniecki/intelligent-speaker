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
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from typing import Dict, Any, Optional

# Ensure Webots Python controller is discoverable
WEBOTS_HOME = os.environ.get("WEBOTS_HOME", "/usr/local/webots")
os.environ["WEBOTS_HOME"] = WEBOTS_HOME
sys.path.append(os.path.join(WEBOTS_HOME, "lib", "controller", "python"))

try:
    from controller import Supervisor as WebotsRobotBase
except ImportError:
    try:
        from controller import Robot as WebotsRobotBase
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
        # Default ready pose in radians for Webots Panda PROTO (q5=-1.6 is untwisted neutral; gripper straight DOWN)
        self.target_joints = [0.0, -0.45, 0.0, -2.20, -1.6, 1.5792, 0.79]
        self.actual_joints = list(self.target_joints)
        self.target_gripper = 0.04  # Open (0.04m = 4cm)
        self.actual_gripper = 0.04
        self.target_pose = {"x": 38.0, "y": 0.0, "z": 52.0}
        self.actual_pose = {"x": 38.0, "y": 0.0, "z": 52.0}
        self.emergency_stop = False
        self.reset_requested = False
        self.is_supervisor = False
        self.status = "NOMINAL"
        self.trajectory_queue = []
        self.battery_pct = 98
        self.current_a = 0.42
        self.temp_c = 34.5
        self.last_update = time.time()
        self.move_seq = 0
        self.movement_history = [
            {
                "step": 0,
                "timestamp": round(self.last_update, 1),
                "action": "home",
                "pose": {"x": 41.0, "y": 0.0, "z": 52.2},
                "gripper_direction": "DOWN",
                "gripper_elevation_deg": -90.0,
                "gripper_state": "OPEN",
                "joints_rad": list(self.target_joints),
            }
        ]

    def record_move(self, action: str, joints: list, pose: dict, orient: dict, gripper_m: Optional[float] = None):
        """Appends a movement snapshot to the bounded ring buffer (must be called under self.lock)."""
        self.move_seq += 1
        g_val = self.target_gripper if gripper_m is None else float(gripper_m)
        self.movement_history.append(
            {
                "step": self.move_seq,
                "timestamp": round(time.time(), 1),
                "action": action,
                "pose": dict(pose),
                "gripper_direction": orient.get("direction", "DOWN"),
                "gripper_elevation_deg": orient.get("elevation_deg", -90.0),
                "gripper_state": "OPEN" if g_val > 0.025 else "CLOSED",
                "joints_rad": [round(float(j), 4) for j in joints],
            }
        )
        if len(self.movement_history) > 20:
            self.movement_history = self.movement_history[-20:]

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

# Exact Webots R2025a Panda.proto HingeJoint kinematic chain:
# (axis, anchor, proto_initial_position_q0, endPoint_translation, endPoint_rotation_aa)
# NOTE: In Cyberbotics Panda.proto, panda_joint5 has initial position -1.6 with untwisted link5 visual,
# so q5 = -1.6 (NOT 0.0!) is the untwisted planar wrist neutral, and q6_down = q2 - q4 - 0.1708.
PANDA_Q5_NEUTRAL = -1.6
PANDA_Q6_DOWN_OFFSET = 0.1708  # exact q4_0 (-1.7708) + q6_0 (+1.6) residual in Panda.proto
PANDA_HOME_JOINTS = [0.0, -0.45, 0.0, -2.20, PANDA_Q5_NEUTRAL, -0.45 - (-2.20) - PANDA_Q6_DOWN_OFFSET, 0.79]

WEBOTS_PANDA_JOINTS = [
    ((0.0, 0.0, 1.0),  (0.0, 0.0, 0.14),       0.0,       (0.0, 0.0, 0.333),        None),
    ((0.0, 1.0, 0.0),  (0.0, 0.0, 0.0),        0.0,       (0.0, 0.0, 0.0),          (-1.0, 0.0, 0.0, 1.570796)),
    ((0.0, -1.0, 0.0), (0.0, -0.195, 0.0),     0.0,       (0.0, -0.316, 0.0),       (1.0, 0.0, 0.0, 1.570796)),
    ((0.0, -1.0, 0.0), (0.0825, 0.0, 0.0),    -1.770800,  (0.0825, 0.0, 0.0),       (0.5661098628752397, 0.5828891661867001, -0.5828892202619214, 2.1113368158463413)),
    ((0.0, 1.0, 0.0),  (-0.0825, 0.125, 0.0), -1.6,       (-0.0825, 0.384, 0.0),    (-1.0, 0.0, 0.0, 1.570796)),
    ((0.0, -1.0, 0.0), (0.0, 0.0, 0.0),        1.6,       (0.0, 0.0, 0.0),          (0.566110229574146, -0.5828891103953294, 0.582888919910174, 2.111336936951227)),
    ((0.0, -1.0, 0.0), (0.088, -0.058, 0.0),   0.79,      (0.088, 0.0, 0.0),        (0.8614190923211578, -0.3591359294777342, 0.3591358121139644, 1.7194199439154274)),
]
PANDA_FLANGE_AND_HAND_Z = 0.2104  # 0.107m panda_link8 + 0.1034m PandaHand TCP


def _rot_aa(ax, ang: float) -> np.ndarray:
    ax = np.asarray(ax, dtype=np.float64)
    n = float(np.linalg.norm(ax))
    if n < 1e-12 or abs(ang) < 1e-12:
        return np.eye(3, dtype=np.float64)
    x, y, z = ax / n
    c, s, C = math.cos(ang), math.sin(ang), 1.0 - math.cos(ang)
    return np.array(
        [
            [x * x * C + c,     x * y * C - z * s, x * z * C + y * s],
            [y * x * C + z * s, y * y * C + c,     y * z * C - x * s],
            [z * x * C - y * s, z * y * C + x * s, z * z * C + c],
        ],
        dtype=np.float64,
    )


def _tf(trans=(0.0, 0.0, 0.0), rot=None) -> np.ndarray:
    T = np.eye(4, dtype=np.float64)
    T[:3, 3] = trans
    if rot is not None:
        T[:3, :3] = _rot_aa(rot[:3], rot[3])
    return T


def panda_fk(joints: list):
    """
    Exact 7-DOF Webots Panda.proto Scene-Graph Forward Kinematics.
    Matches Webots 3D rendering identically (including Panda.proto initial joint offsets).
    Returns:
      pos_m: np.ndarray [x, y, z] in meters in robot base frame (+X forward, +Y left, +Z up)
      tool_z: np.ndarray [tx, ty, tz] unit vector along gripper finger pointing axis
    """
    T = np.eye(4, dtype=np.float64)
    for (axis, anchor, q0, ep_trans, ep_rot), qi in zip(WEBOTS_PANDA_JOINTS, joints):
        dq = float(qi) - q0
        T_r = np.eye(4, dtype=np.float64)
        T_r[:3, :3] = _rot_aa(axis, dq)
        T = T @ _tf(anchor) @ T_r @ _tf((-anchor[0], -anchor[1], -anchor[2])) @ _tf(ep_trans, ep_rot)
    T = T @ _tf((0.0, 0.0, PANDA_FLANGE_AND_HAND_Z))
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


def clamp_workspace_target(x_cm: float, y_cm: float, z_cm: float) -> tuple:
    """
    Clamps Cartesian targets into the Franka Panda's safe reachable workspace envelope
    so out-of-range LLM coordinates (e.g. 100, 200, 300) never lock the arm in a singularity.
    """
    x = float(x_cm)
    y = float(y_cm)
    z = max(2.0, min(85.0, float(z_cm)))

    # Clamp 3D distance from shoulder (0, 0, 33.3 cm) to safe reach <= 72 cm
    dz_s = z - 33.3
    d3 = math.sqrt(x * x + y * y + dz_s * dz_s)
    if d3 > 72.0:
        scale = 72.0 / d3
        x *= scale
        y *= scale
        z = max(2.0, min(85.0, 33.3 + dz_s * scale))

    # Keep horizontal radius inside [12, 66] cm to avoid base-column singularity
    r_xy = math.sqrt(x * x + y * y)
    if r_xy > 66.0:
        s = 66.0 / r_xy
        x *= s
        y *= s
    elif r_xy < 12.0:
        if r_xy < 1e-4:
            x, y = 12.0, 0.0
        else:
            s = 12.0 / r_xy
            x *= s
            y *= s
    return x, y, z


def _solve_ik_from_seed(
    target_p: np.ndarray,
    target_z: np.ndarray,
    az: float,
    pitch_deg: float,
    seed: list,
    pos_weight: float,
    orient_weight: float,
    max_iters: int,
) -> tuple:
    """Runs Damped Least-Squares IK from a single joint seed and returns (q_clamped, total_cost, pos_err_m, orient_err)."""
    q = np.array(clamp_panda_joints(seed), dtype=np.float64)
    q[0] = max(PANDA_JOINT_LIMITS[0][0] + 1e-3, min(PANDA_JOINT_LIMITS[0][1] - 1e-3, az))
    q[2] = 0.0
    q[4] = PANDA_Q5_NEUTRAL
    q[6] = 0.79

    # Pick the better of +/- delta wrist pitch seed using exact FK
    delta = math.radians(float(pitch_deg) + 90.0)
    lo6, hi6 = PANDA_JOINT_LIMITS[5]
    best_q6 = q[5]
    best_tz_err = 999.0
    for cand_q6 in (
        q[1] - q[3] - PANDA_Q6_DOWN_OFFSET + delta,
        q[1] - q[3] - PANDA_Q6_DOWN_OFFSET - delta,
    ):
        q_chk = q.copy()
        q_chk[5] = max(lo6 + 1e-3, min(hi6 - 1e-3, cand_q6))
        _, tz_chk = panda_fk(q_chk)
        e_chk = float(np.linalg.norm(target_z - tz_chk))
        if e_chk < best_tz_err:
            best_tz_err = e_chk
            best_q6 = q_chk[5]
    q[5] = best_q6

    active = [0, 1, 3, 5]
    eps = 1e-4
    for _ in range(max_iters):
        p, tz = panda_fk(q)
        ep = target_p - p
        ez = target_z - tz
        if np.linalg.norm(ep) < 0.002 and np.linalg.norm(ez) < 0.015:
            break
        err = np.concatenate([ep * pos_weight, ez * orient_weight])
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

    q_out = clamp_panda_joints(q.tolist())
    p_fin, tz_fin = panda_fk(q_out)
    pos_err = float(np.linalg.norm(target_p - p_fin))
    ori_err = float(np.linalg.norm(target_z - tz_fin))
    cost = pos_err * pos_weight + ori_err * orient_weight
    return q_out, cost, pos_err, ori_err


def solve_panda_ik(
    x_cm: float,
    y_cm: float,
    z_cm: float,
    pitch_deg: float = -90.0,
    seed_q: Optional[list] = None,
    pos_weight: float = 2.0,
    orient_weight: float = 0.75,
    max_iters: int = 45,
) -> list:
    """
    Multi-Start Damped Least-Squares (Levenberg-Marquardt) Inverse Kinematics solver for 7-DOF Franka Panda.
    Clamps out-of-workspace targets, solves from seed_q first, and automatically retries from clean
    elbow-up seeds if trapped in a singular/inverted local minimum.
    """
    cx, cy, cz = clamp_workspace_target(x_cm, y_cm, z_cm)
    target_p = np.array([cx / 100.0, cy / 100.0, cz / 100.0], dtype=np.float64)
    az = math.atan2(cy, cx) if (abs(cx) + abs(cy) > 1e-3) else 0.0
    elev = math.radians(max(-90.0, min(90.0, float(pitch_deg))))
    target_z = np.array(
        [math.cos(elev) * math.cos(az), math.cos(elev) * math.sin(az), math.sin(elev)],
        dtype=np.float64,
    )

    primary_seed = seed_q if (seed_q is not None and len(seed_q) == 7) else PANDA_HOME_JOINTS
    best_q, best_cost, pos_err, ori_err = _solve_ik_from_seed(
        target_p, target_z, az, pitch_deg, primary_seed, pos_weight, orient_weight, max_iters
    )

    # Escape any elbow-locked/singular local minimum via canonical elbow-up seeds
    if pos_err > 0.015 or ori_err > 0.12:
        fallback_seeds = [
            PANDA_HOME_JOINTS,
            [az, 0.45, 0.0, -2.40, PANDA_Q5_NEUTRAL, 2.68, 0.79],
            [az, -0.15, 0.0, -1.75, PANDA_Q5_NEUTRAL, 1.43, 0.79],
        ]
        for fb in fallback_seeds:
            cand_q, cand_cost, c_pos, c_ori = _solve_ik_from_seed(
                target_p, target_z, az, pitch_deg, fb, pos_weight, orient_weight, max_iters
            )
            if cand_cost < best_cost:
                best_q, best_cost, pos_err, ori_err = cand_q, cand_cost, c_pos, c_ori
            if pos_err < 0.008 and ori_err < 0.06:
                break

    return best_q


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
    q = list(clamp_panda_joints(current_q if len(current_q) == 7 else PANDA_HOME_JOINTS))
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

    # Keep untwisted Webots Panda.proto planar wrist (q3=0, q5=-1.6)
    q[2] = 0.0
    q[4] = PANDA_Q5_NEUTRAL
    target_pitch = max(-90.0, min(90.0, float(pitch_deg)))
    # In Webots Panda.proto (q5=-1.6): increasing q6 pitches the gripper forward->up (+pitch),
    # and q6 = q2 - q4 - 0.1708 points straight DOWN (-90 deg).
    delta = math.radians(target_pitch + 90.0)
    # Test both +delta and -delta via exact FK to pick the exact sign that matches Webots's joint6 axis!
    lo6, hi6 = PANDA_JOINT_LIMITS[5]
    cand_plus = q[1] - q[3] - PANDA_Q6_DOWN_OFFSET + delta
    cand_minus = q[1] - q[3] - PANDA_Q6_DOWN_OFFSET - delta
    az = q[0]
    elev = math.radians(target_pitch)
    target_tz = np.array([math.cos(elev) * math.cos(az), math.cos(elev) * math.sin(az), math.sin(elev)])

    best_q = None
    best_err = 999.0
    for sign_delta in (+delta, -delta):
        q_try = list(q)
        desired_q6 = q_try[1] - q_try[3] - PANDA_Q6_DOWN_OFFSET + sign_delta
        if (lo6 + 0.02) <= desired_q6 <= (hi6 - 0.02):
            q_try[5] = desired_q6
        else:
            # Adjust elbow/shoulder analytically so q6 stays inside [lo6, hi6]
            if desired_q6 > (hi6 - 0.02):
                max_diff = (hi6 - 0.05) + PANDA_Q6_DOWN_OFFSET - sign_delta
                q4_new = max(PANDA_JOINT_LIMITS[3][0] + 0.02, min(-0.45, q_try[1] - max_diff))
                q2_new = max(PANDA_JOINT_LIMITS[1][0] + 0.02, min(PANDA_JOINT_LIMITS[1][1] - 0.02, q4_new + max_diff))
            else:
                min_diff = (lo6 + 0.05) + PANDA_Q6_DOWN_OFFSET - sign_delta
                q4_new = max(PANDA_JOINT_LIMITS[3][0] + 0.02, min(-0.45, q_try[1] - min_diff))
                q2_new = max(PANDA_JOINT_LIMITS[1][0] + 0.02, min(PANDA_JOINT_LIMITS[1][1] - 0.02, q4_new + min_diff))
            q_try[1] = q2_new
            q_try[3] = q4_new
            q_try[5] = q_try[1] - q_try[3] - PANDA_Q6_DOWN_OFFSET + sign_delta
        q_try = clamp_panda_joints(q_try)
        _, tz = panda_fk(q_try)
        err = float(np.linalg.norm(tz - target_tz))
        if err < best_err:
            best_err = err
            best_q = q_try
    return best_q if best_q is not None else clamp_panda_joints(q)


def plan_cartesian_linear_trajectory(
    q_start: list,
    x_end: float,
    y_end: float,
    z_end: float,
    pitch_end: float,
    step_cm: float = 2.0,
    steps_per_waypoint: int = 2,
) -> list:
    """
    Plans a Cartesian Linear (LIN) interpolated trajectory in 3D space from current FK pose
    to (x_end, y_end, z_end, pitch_end). Prevents joint-space PTP downward arcs from clipping
    tabletop blocks by stepping every ~2 cm along an exact straight 3D line.
    """
    p0_m, tz0 = panda_fk(q_start)
    x0, y0, z0 = float(p0_m[0]) * 100.0, float(p0_m[1]) * 100.0, float(p0_m[2]) * 100.0
    pitch0 = describe_gripper_orientation(tz0)["elevation_deg"]

    cx, cy, cz = clamp_workspace_target(x_end, y_end, z_end)
    dist_cm = math.sqrt((cx - x0) ** 2 + (cy - y0) ** 2 + (cz - z0) ** 2)
    dpitch = abs(float(pitch_end) - pitch0)
    n_steps = max(1, min(18, int(math.ceil(max(dist_cm / max(1.0, step_cm), dpitch / 10.0)))))

    waypoints = []
    prev_q = list(q_start)
    for k in range(1, n_steps + 1):
        t = float(k) / float(n_steps)
        xk = x0 + t * (cx - x0)
        yk = y0 + t * (cy - y0)
        zk = z0 + t * (cz - z0)
        pk = pitch0 + t * (float(pitch_end) - pitch0)
        qk = solve_panda_ik(xk, yk, zk, pitch_deg=pk, seed_q=prev_q, max_iters=22)
        prev_q = qk
        hold_steps = steps_per_waypoint if k < n_steps else max(steps_per_waypoint, 4)
        waypoints.append(({"joints": qk, "gripper": None, "desc": f"LIN {k}/{n_steps}"}, hold_steps))
    return waypoints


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
                    "movement_history": list(state.movement_history[-8:]),
                    "telemetry": {
                        "battery_percent": state.battery_pct,
                        "motor_current_a": state.current_a,
                        "mcu_temp_c": state.temp_c,
                        "status": "NOMINAL" if not state.emergency_stop else "FAULT_ESTOP"
                    }
                }
            self._send_json(data)
        elif self.path in ("/history", "/api/history"):
            with state.lock:
                hist = list(state.movement_history)
            self._send_json({"success": True, "count": len(hist), "movement_history": hist})
        else:
            self._send_json({"error": "Not Found", "path": self.path}, status_code=404)

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        raw_body = self.rfile.read(length).decode("utf-8") if length > 0 else "{}"
        try:
            req = json.loads(raw_body)
        except Exception:
            req = {}

        if self.path in ("/move_cartesian", "/api/move_cartesian", "/move_linear", "/api/move_linear"):
            relative = bool(req.get("relative", False))
            linear = bool(req.get("linear", False)) or self.path in ("/move_linear", "/api/move_linear")
            with state.lock:
                q_seed = list(state.actual_joints) if any(abs(v) > 1e-6 for v in state.actual_joints) else list(state.target_joints)
                cur_pos_m, cur_tz = panda_fk(q_seed)
            if relative:
                x = float(cur_pos_m[0]) * 100.0 + float(req.get("x") or 0.0)
                y = float(cur_pos_m[1]) * 100.0 + float(req.get("y") or 0.0)
                z = float(cur_pos_m[2]) * 100.0 + float(req.get("z") or 0.0)
            else:
                x = float(cur_pos_m[0]) * 100.0 if req.get("x") is None else float(req["x"])
                y = float(cur_pos_m[1]) * 100.0 if req.get("y") is None else float(req["y"])
                z = float(cur_pos_m[2]) * 100.0 if req.get("z") is None else float(req["z"])

            pitch_req = req.get("pitch_deg")
            if pitch_req is None:
                # Default to straight down (-90 deg), or preserve current pitch for relative offsets
                if relative:
                    pitch_deg = describe_gripper_orientation(cur_tz)["elevation_deg"]
                else:
                    pitch_deg = -90.0
            else:
                pitch_deg = float(pitch_req)

            if linear:
                lin_waypoints = plan_cartesian_linear_trajectory(q_seed, x, y, z, pitch_deg)
                new_joints = lin_waypoints[-1][0]["joints"]
            else:
                lin_waypoints = []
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
                state.trajectory_queue = lin_waypoints
                state.target_joints = new_joints
                state.emergency_stop = False
                state.status = "MOVING"
                state.record_move("move_linear" if linear else "move_cartesian_ptp", new_joints, ach_pose, ach_orient)
            mode_tag = f"LIN ({len(lin_waypoints)} pts)" if linear else "PTP"
            logger.info(
                f"Target Cartesian {mode_tag} Goal (rel={relative}): ({x:.1f}, {y:.1f}, {z:.1f})cm pitch={pitch_deg:.1f}° "
                f"-> Achieved: ({ach_pose['x']}, {ach_pose['y']}, {ach_pose['z']})cm, gripper={ach_orient['direction']} ({ach_orient['elevation_deg']}°)"
            )
            self._send_json({
                "success": True,
                "motion": "LIN" if linear else "PTP",
                "waypoints": len(lin_waypoints) if linear else 1,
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
                state.trajectory_queue = []
                state.target_pose = ach_pose
                state.target_joints = new_joints
                state.emergency_stop = False
                state.status = "MOVING"
                state.record_move(f"orient_gripper({direction or pitch_deg})", new_joints, ach_pose, ach_orient)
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
                    ach_p, ach_tz = panda_fk(clamped)
                    ach_orient = describe_gripper_orientation(ach_tz)
                    ach_pose = {
                        "x": round(float(ach_p[0]) * 100.0, 1),
                        "y": round(float(ach_p[1]) * 100.0, 1),
                        "z": round(float(ach_p[2]) * 100.0, 1),
                    }
                    state.trajectory_queue = []
                    state.target_pose = ach_pose
                    state.target_joints = clamped
                    state.emergency_stop = False
                    state.status = "MOVING"
                    state.record_move("set_joints", clamped, ach_pose, ach_orient)
                self._send_json({"success": True, "joints": clamped, "target_pose": ach_pose})
            else:
                self._send_json({"success": False, "error": "Expected 7 joint angles in radians"}, status_code=400)

        elif self.path in ("/undo_move", "/api/undo_move", "/return_previous"):
            with state.lock:
                if len(state.movement_history) <= 1:
                    prev = state.movement_history[0]
                    msg = "Already at the initial home position — no earlier moves to undo."
                else:
                    state.movement_history.pop()  # discard current move
                    prev = state.movement_history[-1]
                    msg = (
                        f"Reverted arm to previous step #{prev['step']} ({prev['action']}): "
                        f"({prev['pose']['x']}, {prev['pose']['y']}, {prev['pose']['z']}) cm, "
                        f"gripper {prev['gripper_direction']} ({prev['gripper_elevation_deg']}°)."
                    )
                state.trajectory_queue = []
                state.target_joints = clamp_panda_joints(prev["joints_rad"])
                state.target_pose = dict(prev["pose"])
                state.target_gripper = 0.04 if prev.get("gripper_state", "OPEN") == "OPEN" else 0.005
                state.emergency_stop = False
                state.status = "MOVING"
            logger.info(f"Undo Move: {msg}")
            self._send_json({"success": True, "reverted_to": prev, "message": msg})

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
                return [0.0, float(joint_triple[0]), 0.0, float(joint_triple[1]), PANDA_Q5_NEUTRAL, float(joint_triple[2]), 0.79]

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
                ({"joints": list(PANDA_HOME_JOINTS), "gripper": 0.04, "desc": "Return home"}, 40),
            ]
            with state.lock:
                state.trajectory_queue = waypoints
                state.emergency_stop = False
                state.status = f"STACKING_BLOCK_{src+1}_ON_{dst+1}"
            logger.info(f"Queued block stacking routine: Block {src+1} -> Block {dst+1} ({len(waypoints)} waypoints)")
            self._send_json({"success": True, "source": src + 1, "target": dst + 1, "waypoints": len(waypoints)})

        elif self.path in ("/reset_simulation", "/api/reset_simulation", "/reset"):
            with state.lock:
                is_sup = state.is_supervisor
                state.trajectory_queue = []
                state.emergency_stop = False
                state.target_joints = list(PANDA_HOME_JOINTS)
                state.target_gripper = 0.04
                state.target_pose = {"x": 41.0, "y": 0.0, "z": 52.2}
                state.move_seq = 0
                state.movement_history = [
                    {
                        "step": 0,
                        "timestamp": round(time.time(), 1),
                        "action": "simulation_reset",
                        "pose": {"x": 41.0, "y": 0.0, "z": 52.2},
                        "gripper_direction": "DOWN",
                        "gripper_elevation_deg": -90.0,
                        "gripper_state": "OPEN",
                        "joints_rad": list(PANDA_HOME_JOINTS),
                    }
                ]
                if is_sup:
                    state.reset_requested = True
                    state.status = "RESETTING"
                else:
                    state.status = "MOVING"
            if is_sup:
                logger.info("Full Webots Simulation Reset requested via Supervisor API!")
                self._send_json({"success": True, "supervisor_reset": True, "message": "Webots simulation reset to initial state."})
            else:
                logger.warning("Reset requested but Panda node does not have supervisor TRUE yet; returned arm to home pose.")
                self._send_json({
                    "success": True,
                    "supervisor_reset": False,
                    "message": "Returned arm to home pose. Reload jarvis_panda.wbt once in Webots to enable full block and physics reset."
                })

        elif self.path in ("/stop", "/emergency_stop", "/api/stop"):
            with state.lock:
                state.trajectory_queue = []
                state.emergency_stop = True
                state.status = "EMERGENCY_STOP"
            logger.warning("EMERGENCY STOP TRIGGERED!")
            self._send_json({"success": True, "emergency_stop": True})

        else:
            self._send_json({"error": "Unknown Endpoint", "path": self.path}, status_code=404)

    def log_message(self, format, *args):
        # Suppress noisy standard HTTP access logs
        pass


class _ReusableThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def run_http_server(port: int = 9090):
    server = _ReusableThreadingHTTPServer(("0.0.0.0", port), BridgeHTTPHandler)
    logger.info(f"Panda Bridge HTTP Server listening on http://0.0.0.0:{port}")
    server.serve_forever()


def main():
    logger.info("Initializing Webots Robot/Supervisor instance...")
    robot = WebotsRobotBase()
    is_sup = bool(getattr(robot, "getSupervisor", lambda: False)())
    with state.lock:
        state.is_supervisor = is_sup
    logger.info(f"Webots Supervisor capability: {'ENABLED' if is_sup else 'DISABLED (reload jarvis_panda.wbt to enable full reset)'}")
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
            logger.info("Webots simulation reset or disconnected — restarting bridge worker for auto-reconnect...")
            return

        with state.lock:
            do_reset = state.reset_requested
            if do_reset:
                state.reset_requested = False
            estop = state.emergency_stop
            if state.trajectory_queue and not estop:
                current_target, steps_left = state.trajectory_queue[0]
                state.target_joints = current_target["joints"]
                if current_target.get("gripper") is not None:
                    state.target_gripper = current_target["gripper"]
                state.status = "EXEC_TRAJECTORY"
                if steps_left <= 1:
                    state.trajectory_queue.pop(0)
                else:
                    state.trajectory_queue[0] = (current_target, steps_left - 1)
            target_q = list(state.target_joints)
            target_grip = state.target_gripper

        if do_reset and is_sup:
            try:
                logger.info("Executing Webots Supervisor simulationReset() + simulationResetPhysics()...")
                robot.simulationReset()
                robot.simulationResetPhysics()
            except Exception as reset_err:
                logger.error(f"Supervisor simulationReset failed: {reset_err}")
            continue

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


def supervise_bridge():
    """
    Lightweight auto-reconnect supervisor for the Webots <extern> controller.
    Whenever the user clicks Reset Simulation in Webots (causing libController to exit or
    robot.step() to return -1), respawns a fresh worker so Webots reconnects in <1s.
    """
    import signal
    import subprocess

    stop_requested = False
    active_proc = None

    def _handle_stop(signum, frame):
        nonlocal stop_requested
        stop_requested = True
        if active_proc is not None and active_proc.poll() is None:
            try:
                active_proc.terminate()
            except Exception:
                pass

    signal.signal(signal.SIGTERM, _handle_stop)
    signal.signal(signal.SIGINT, _handle_stop)

    logger.info("Webots Panda Bridge Supervisor active (auto-reconnect on Webots simulation reset enabled).")
    while not stop_requested:
        t0 = time.time()
        active_proc = subprocess.Popen([sys.executable, os.path.abspath(__file__), "--worker"])
        rc = active_proc.wait()
        if stop_requested:
            break
        ran_for = time.time() - t0
        # Brief pause before reconnecting (longer backoff if Webots itself is not open yet)
        wait_s = 0.8 if ran_for > 3.0 else 2.0
        logger.info(f"Bridge worker exited (code={rc}, uptime={ran_for:.1f}s). Auto-reconnecting in {wait_s:.1f}s...")
        deadline = time.time() + wait_s
        while not stop_requested and time.time() < deadline:
            time.sleep(0.1)


if __name__ == "__main__":
    if "--worker" in sys.argv:
        main()
    else:
        supervise_bridge()
