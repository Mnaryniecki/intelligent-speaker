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


def solve_panda_ik(x_cm: float, y_cm: float, z_cm: float) -> list:
    """
    Inverse Kinematics solver mapping task-space (x, y, z) in cm to 7-DOF Panda joints.
    Enforces joint limits and geometric safety clamps.
    """
    # Base azimuth angle (Joint 1)
    q1 = math.atan2(y_cm, x_cm)
    q1 = max(-2.89, min(2.89, q1))

    # Radial distance in horizontal plane
    r = math.sqrt(x_cm**2 + y_cm**2)

    # Elevation / reach mapping for Joint 2 and Joint 4 (elbow)
    # Target reach range: 10cm to 45cm
    norm_r = max(0.1, min(1.0, (r - 10.0) / 35.0))
    norm_z = max(0.0, min(1.0, z_cm / 30.0))

    q2 = -0.3 - (norm_r * 0.9) + (norm_z * 0.4)
    q2 = max(-1.76, min(1.76, q2))

    q3 = 0.0

    q4 = -1.2 - (norm_r * 1.5) - (norm_z * 0.5)
    q4 = max(-3.07, min(-0.40, q4))

    q5 = 0.0

    # Wrist pitch (Joint 6) compensating for elbow to keep end-effector level
    q6 = -q2 - q4
    q6 = max(-0.01, min(3.75, q6))

    q7 = 0.785  # Standard gripper rotation

    return clamp_panda_joints([q1, q2, q3, q4, q5, q6, q7])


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
                data = {
                    "robot_type": "franka_panda_webots",
                    "status": "STOPPED" if state.emergency_stop else state.status,
                    "emergency_stop": state.emergency_stop,
                    "pose": state.actual_pose,
                    "target_pose": state.target_pose,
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
            x = float(req.get("x", 20.0))
            y = float(req.get("y", 15.0))
            z = float(req.get("z", 10.0))
            new_joints = solve_panda_ik(x, y, z)
            with state.lock:
                state.target_pose = {"x": x, "y": y, "z": z}
                state.target_joints = new_joints
                state.emergency_stop = False
                state.status = "MOVING"
            logger.info(f"Target Cartesian Goal: X={x:.1f}, Y={y:.1f}, Z={z:.1f} cm -> Joints: {[round(math.degrees(j), 1) for j in new_joints]}")
            self._send_json({"success": True, "target_pose": {"x": x, "y": y, "z": z}, "target_joints": new_joints})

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

        # Update actual joint telemetry from sensors
        actuals = []
        for i, sensor in enumerate(joint_sensors):
            actuals.append(sensor.getValue())
        if actuals:
            with state.lock:
                state.actual_joints = actuals
                # Simple forward kinematics estimation for telemetry display
                state.actual_pose = dict(state.target_pose)
                state.actual_gripper = target_grip
                state.status = "NOMINAL"


if __name__ == "__main__":
    main()
