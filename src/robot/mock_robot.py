"""
Mock Robot Interface for Headless Simulation and Benchmarking.
Dynamically configures channels, limits, and telemetry based on the robot YAML profile.
Simulates realistic hardware latency, smooth stepping animations, and fault injection.
"""

import time
import math
import random
import logging
from typing import Dict, Any, List, Optional, Callable
from .base import BaseRobot

logger = logging.getLogger("MockRobot")


class MockRobot(BaseRobot):
    """Dynamic virtual twin simulating any robot platform headlessly on PC."""

    def __init__(self, config: Optional[Dict[str, Any]] = None):
        self.config = config or {}
        self.robot_type = self.config.get("type", "generic")
        hw = self.config.get("hardware", {})
        kin = self.config.get("kinematics", {})

        # 1. Dynamic PWM Channels setup
        pwm_cfg = hw.get("pwm_channels", {})
        self.pwm_count = int(pwm_cfg.get("count", 4))
        self.pwm_min = float(pwm_cfg.get("min_val", 0.0))
        self.pwm_max = float(pwm_cfg.get("max_val", 180.0))
        self.pwm_default = float(pwm_cfg.get("default_val", 90.0))
        self.pwm_channels: Dict[int, float] = {i: self.pwm_default for i in range(self.pwm_count)}

        # 2. Dynamic Digital I/O setup
        dio_cfg = hw.get("digital_pins", {})
        self.dio_count = int(dio_cfg.get("count", 2))
        self.digital_pins: Dict[int, bool] = {i: False for i in range(self.dio_count)}

        # 3. Dynamic ADC setup
        adc_cfg = hw.get("adc_channels", {})
        self.adc_count = int(adc_cfg.get("count", 2))
        self.adc_max_v = float(adc_cfg.get("max_voltage", 12.6))

        # 4. Kinematics parameters
        if self.robot_type == "arm":
            self.link1 = float(kin.get("link1_length_cm", 15.0))
            self.link2 = float(kin.get("link2_length_cm", 12.0))
            self.cartesian_pose: Dict[str, float] = {"x": 15.0, "y": 12.0, "z": 0.0}
        elif self.robot_type == "mobile":
            self.track_width = float(kin.get("track_width_cm", 20.0))
            self.wheel_radius = float(kin.get("wheel_radius_cm", 3.5))
            self.mobile_pose: Dict[str, float] = {"x": 0.0, "y": 0.0, "theta_deg": 0.0}
        else:
            self.cartesian_pose = {"x": 0.0, "y": 0.0, "z": 0.0}
            self.mobile_pose = {"x": 0.0, "y": 0.0, "theta_deg": 0.0}

        # 5. State & Telemetry
        self.is_emergency_stopped = False
        self.simulated_fault_code: str = "0x00"
        self._log_history: List[str] = []
        self.on_update_callback: Optional[Callable[..., None]] = None
        self.animate_live: bool = False

        self._generate_initial_logs()
        logger.info(f"Initialized MockRobot '{self.config.get('name', 'generic')}' [{self.robot_type}] with {self.pwm_count} PWM channels.")

    def _generate_initial_logs(self):
        t = time.strftime("%H:%M:%S")
        self._log_history = [
            f"[{t}] [RTOS] Scheduler initialized (TickRate=1000Hz)",
            f"[{t}] [HAL] Dynamic hardware manifest loaded: {self.pwm_count} PWM, {self.adc_count} ADC",
            f"[{t}] [STATUS] State: NOMINAL | Fault: 0x00"
        ]

    def set_pwm(self, channel: int, value: float, animate: Optional[bool] = None) -> Dict[str, Any]:
        start = time.perf_counter()
        if channel < 0 or channel >= self.pwm_count:
            return {"success": False, "message": f"Invalid PWM channel {channel} (max {self.pwm_count - 1})"}

        # Clamping to configured physical bounds
        target_val = max(self.pwm_min, min(self.pwm_max, float(value)))
        previous_val = self.pwm_channels.get(channel, self.pwm_default)
        should_animate = self.animate_live if animate is None else animate

        if should_animate and self.on_update_callback and abs(target_val - previous_val) > 2.0:
            # Smooth visual sweep in 4° increments
            direction = 1.0 if target_val >= previous_val else -1.0
            cur = previous_val
            while (direction > 0 and cur < target_val) or (direction < 0 and cur > target_val):
                cur += direction * 4.0
                if (direction > 0 and cur > target_val) or (direction < 0 and cur < target_val):
                    cur = target_val
                self.pwm_channels[channel] = round(cur, 1)
                self.on_update_callback(channel, round(cur, 1))
                time.sleep(0.02)
        else:
            self.pwm_channels[channel] = target_val
            if self.on_update_callback:
                self.on_update_callback(channel, target_val)

        self.is_emergency_stopped = False
        elapsed_ms = (time.perf_counter() - start) * 1000.0

        return {
            "success": True,
            "channel": channel,
            "previous_value": previous_val,
            "current_value": target_val,
            "elapsed_ms": elapsed_ms,
            "message": f"PWM channel {channel} set to {target_val}"
        }

    def step_pwm(self, channel: int, target: float, step_size: float = 10.0, delay_seconds: float = 0.5) -> Dict[str, Any]:
        start = time.perf_counter()
        if channel < 0 or channel >= self.pwm_count:
            return {"success": False, "message": f"Invalid PWM channel {channel}"}

        target_val = max(self.pwm_min, min(self.pwm_max, float(target)))
        current_val = self.pwm_channels.get(channel, self.pwm_default)
        direction = 1.0 if target_val >= current_val else -1.0
        step = max(0.5, abs(float(step_size)))

        trajectory = []
        val = current_val
        while (direction > 0 and val < target_val) or (direction < 0 and val > target_val):
            val += direction * step
            if (direction > 0 and val > target_val) or (direction < 0 and val < target_val):
                val = target_val
            self.pwm_channels[channel] = round(val, 1)
            trajectory.append(round(val, 1))

            if self.on_update_callback:
                self.on_update_callback(channel, round(val, 1))

            if delay_seconds > 0:
                if self.animate_live:
                    total_steps = abs(target_val - current_val) / step
                    step_pause = min(delay_seconds, 1.5 / total_steps) if total_steps > 25 else min(delay_seconds, 1.0)
                else:
                    step_pause = min(delay_seconds, 0.05)
                time.sleep(step_pause)

        self.is_emergency_stopped = False
        elapsed_ms = (time.perf_counter() - start) * 1000.0

        return {
            "success": True,
            "channel": channel,
            "start_value": current_val,
            "final_value": target_val,
            "trajectory": trajectory,
            "elapsed_ms": elapsed_ms,
            "message": f"PWM channel {channel} stepped from {current_val} to {target_val} across {len(trajectory)} steps."
        }

    def set_digital_pin(self, channel: int, state: bool) -> Dict[str, Any]:
        if channel < 0 or channel >= self.dio_count:
            return {"success": False, "message": f"Invalid digital pin {channel}"}
        self.digital_pins[channel] = bool(state)
        return {"success": True, "channel": channel, "state": self.digital_pins[channel]}

    def emergency_stop(self) -> Dict[str, Any]:
        start = time.perf_counter()
        self.is_emergency_stopped = True
        for ch in self.digital_pins:
            self.digital_pins[ch] = False
        if self.on_update_callback:
            self.on_update_callback(0, self.pwm_channels.get(0, self.pwm_default))
        elapsed_ms = (time.perf_counter() - start) * 1000.0

        return {
            "success": True,
            "emergency_stop": True,
            "elapsed_ms": elapsed_ms,
            "message": "EMERGENCY STOP ACTIVATED: All robot actuators detached and halted."
        }

    def inject_fault(self, fault_code: str):
        self.simulated_fault_code = fault_code
        t = time.strftime("%H:%M:%S")
        self._log_history.append(f"[{t}] [ALERT] Injected fault: code={fault_code}")

    def clear_fault(self):
        self.simulated_fault_code = "0x00"

    def get_telemetry(self) -> Dict[str, Any]:
        voltage = round(random.uniform(7.8, 8.2), 2)
        current = round(random.uniform(0.35, 0.75), 2)
        temp_c = round(random.uniform(36.0, 42.5), 1)
        bat_pct = int(((voltage - 7.0) / 1.4) * 100)
        bat_pct = max(0, min(100, bat_pct))

        return {
            "battery_voltage": voltage,
            "battery_percent": bat_pct,
            "motor_current_a": current,
            "mcu_temp_c": temp_c,
            "fault_code": self.simulated_fault_code,
            "status": "NOMINAL" if self.simulated_fault_code == "0x00" else "FAULT",
            "timestamp": time.time()
        }

    def get_health_summary(self) -> str:
        telemetry = self.get_telemetry()
        if telemetry["status"] == "NOMINAL":
            return (
                f"Robot battery is at {telemetry['battery_percent']} percent, "
                f"current draw is {telemetry['motor_current_a']} amps, "
                f"and all subsystems are operating nominally."
            )
        else:
            return (
                f"Warning: Robot fault code {telemetry['fault_code']} detected! "
                f"Battery is at {telemetry['battery_percent']} percent."
            )

    def _solve_arm_ik(self, x: float, y: float) -> tuple:
        """Calculates 2-link planar IK and returns (clamped_x, clamped_y, theta1_deg, theta2_deg)."""
        r = math.hypot(x, y)
        max_reach = self.link1 + self.link2
        min_reach = abs(self.link1 - self.link2)

        if r > max_reach:
            scale = (max_reach - 0.2) / max(0.001, r)
            x, y = x * scale, y * scale
            r = math.hypot(x, y)
        elif r < min_reach:
            scale = (min_reach + 0.2) / max(0.001, r)
            x, y = x * scale, y * scale
            r = math.hypot(x, y)

        cos_theta2 = (r**2 - self.link1**2 - self.link2**2) / (2.0 * self.link1 * self.link2)
        cos_theta2 = max(-1.0, min(1.0, cos_theta2))
        theta2_rad = math.acos(cos_theta2)

        alpha = math.atan2(y, x)
        beta = math.atan2(self.link2 * math.sin(theta2_rad), self.link1 + self.link2 * math.cos(theta2_rad))
        theta1_rad = alpha - beta

        theta1_deg = round(math.degrees(theta1_rad) % 180.0, 1)
        theta2_deg = round(math.degrees(theta2_rad) % 180.0, 1)
        return x, y, theta1_deg, theta2_deg

    def move_cartesian(self, x: float, y: float, z: Optional[float] = None, animate: Optional[bool] = None) -> Dict[str, Any]:
        """Task-space Cartesian positioning (solved via Inverse Kinematics on arm or waypoint target on mobile)."""
        start = time.perf_counter()
        x, y = float(x), float(y)
        z = float(z) if z is not None else 0.0

        if self.robot_type == "arm":
            start_x = self.cartesian_pose.get("x", 15.0)
            start_y = self.cartesian_pose.get("y", 12.0)
            should_animate = self.animate_live if animate is None else animate

            steps = 8 if (should_animate and math.hypot(x - start_x, y - start_y) > 1.5) else 1
            final_th1, final_th2 = 90.0, 90.0
            actual_x, actual_y = x, y

            for s in range(1, steps + 1):
                interp = s / float(steps)
                cur_x = start_x + (x - start_x) * interp
                cur_y = start_y + (y - start_y) * interp
                actual_x, actual_y, final_th1, final_th2 = self._solve_arm_ik(cur_x, cur_y)

                if 1 in self.pwm_channels:
                    self.pwm_channels[1] = final_th1
                if 2 in self.pwm_channels:
                    self.pwm_channels[2] = final_th2
                self.cartesian_pose = {"x": round(actual_x, 1), "y": round(actual_y, 1), "z": round(z, 1)}

                if self.on_update_callback:
                    self.on_update_callback(1, final_th1)
                if should_animate and steps > 1:
                    time.sleep(0.03)

            elapsed_ms = (time.perf_counter() - start) * 1000.0
            return {
                "success": True,
                "robot_type": "arm",
                "target": {"x": x, "y": y, "z": z},
                "pose": self.cartesian_pose,
                "joint_angles": {"shoulder_deg": final_th1, "elbow_deg": final_th2},
                "elapsed_ms": elapsed_ms,
                "message": f"Arm reached Cartesian (X={actual_x:.1f}, Y={actual_y:.1f}) | Joints: Shoulder={final_th1}°, Elbow={final_th2}°"
            }

        elif self.robot_type == "mobile":
            # Mobile waypoint navigation
            dx = x - self.mobile_pose["x"]
            dy = y - self.mobile_pose["y"]
            dist = math.hypot(dx, dy)
            target_heading = math.degrees(math.atan2(dy, dx))
            turn_angle = target_heading - self.mobile_pose["theta_deg"]
            return self.drive(distance_cm=dist, angle_deg=turn_angle)

        else:
            self.cartesian_pose = {"x": x, "y": y, "z": z}
            elapsed_ms = (time.perf_counter() - start) * 1000.0
            return {"success": True, "pose": self.cartesian_pose, "elapsed_ms": elapsed_ms, "message": f"Set Cartesian pose to ({x}, {y})"}

    def trace_circle(self, radius_cm: float = 4.0, steps: int = 10) -> Dict[str, Any]:
        """Trajectory generation: moves arm or mobile robot in a circular path in discrete steps."""
        start = time.perf_counter()
        steps = max(4, min(36, int(steps)))
        radius = float(radius_cm)

        if self.robot_type == "arm":
            cx = self.cartesian_pose.get("x", 16.0)
            cy = self.cartesian_pose.get("y", 12.0)
            if cx < 8.0: cx = 16.0
            if cy < 6.0: cy = 12.0

            trajectory = []
            for k in range(steps + 1):
                angle = (2.0 * math.pi * k) / steps
                tx = cx + radius * math.cos(angle)
                ty = cy + radius * math.sin(angle)
                res = self.move_cartesian(tx, ty, animate=False)
                trajectory.append(res.get("pose"))
                if self.animate_live:
                    time.sleep(0.06)

            elapsed_ms = (time.perf_counter() - start) * 1000.0
            return {
                "success": True,
                "robot_type": "arm",
                "shape": "circle",
                "center": {"x": cx, "y": cy},
                "radius_cm": radius,
                "steps": steps,
                "elapsed_ms": elapsed_ms,
                "message": f"Arm traced circle of radius {radius:.1f}cm across {steps} steps around (X={cx:.1f}, Y={cy:.1f})."
            }

        elif self.robot_type == "mobile":
            turn_step = 360.0 / steps
            arc_step = (2.0 * math.pi * radius) / steps
            for _ in range(steps):
                self.drive(distance_cm=arc_step, angle_deg=turn_step)
                if self.animate_live:
                    time.sleep(0.06)

            elapsed_ms = (time.perf_counter() - start) * 1000.0
            return {
                "success": True,
                "robot_type": "mobile",
                "shape": "circle",
                "radius_cm": radius,
                "steps": steps,
                "pose": self.mobile_pose,
                "elapsed_ms": elapsed_ms,
                "message": f"Mobile |--| robot completed circular path of radius {radius:.1f}cm in {steps} steps."
            }
        else:
            elapsed_ms = (time.perf_counter() - start) * 1000.0
            return {"success": True, "shape": "circle", "elapsed_ms": elapsed_ms, "message": "Traced circle."}

    def drive(self, distance_cm: float, angle_deg: float = 0.0) -> Dict[str, Any]:
        """High-level mobile navigation: translates distance (cm) and rotates relative angle (deg)."""
        start = time.perf_counter()
        dist = float(distance_cm)
        turn = float(angle_deg)

        if self.robot_type == "mobile":
            # 1. Rotate in place (|--| parallel wheels in opposite directions)
            new_theta = (self.mobile_pose["theta_deg"] + turn) % 360.0
            # 2. Drive straight (parallel wheels in same direction)
            rad = math.radians(new_theta)
            new_x = self.mobile_pose["x"] + dist * math.cos(rad)
            new_y = self.mobile_pose["y"] + dist * math.sin(rad)

            # Update simulated wheel PWMs
            if 0 in self.pwm_channels:
                self.pwm_channels[0] = round(max(-100.0, min(100.0, dist)), 1)
            if 1 in self.pwm_channels:
                self.pwm_channels[1] = round(max(-100.0, min(100.0, dist)), 1)

            self.mobile_pose = {"x": round(new_x, 1), "y": round(new_y, 1), "theta_deg": round(new_theta, 1)}

            if self.on_update_callback:
                self.on_update_callback(0, self.pwm_channels.get(0, 0.0))

            elapsed_ms = (time.perf_counter() - start) * 1000.0
            return {
                "success": True,
                "robot_type": "mobile",
                "distance_cm": dist,
                "angle_deg": turn,
                "pose": self.mobile_pose,
                "elapsed_ms": elapsed_ms,
                "message": f"Mobile |--| robot turned {turn:.1f}° and drove {dist:.1f}cm. New pose: (X={new_x:.1f}cm, Y={new_y:.1f}cm, θ={new_theta:.1f}°)"
            }
        else:
            elapsed_ms = (time.perf_counter() - start) * 1000.0
            return {"success": True, "distance_cm": dist, "angle_deg": turn, "elapsed_ms": elapsed_ms, "message": f"Drove {dist}cm, turned {turn}°"}

    def get_pose(self) -> Dict[str, Any]:
        if self.robot_type == "arm":
            return dict(self.cartesian_pose)
        elif self.robot_type == "mobile":
            return dict(self.mobile_pose)
        return {"x": 0.0, "y": 0.0}

    def get_state(self) -> Dict[str, Any]:
        return {
            "robot_type": self.robot_type,
            "pose": self.get_pose(),
            "pwm_channels": dict(self.pwm_channels),
            "digital_pins": dict(self.digital_pins),
            "emergency_stop": self.is_emergency_stopped,
            "hardware_mode": "MOCK_ROBOT"
        }

    def get_state_summary(self) -> str:
        positions = " | ".join([f"Ch{ch}: {val:.1f}" for ch, val in sorted(self.pwm_channels.items())])
        status = " [HALTED/ESTOP]" if self.is_emergency_stopped else " [ACTIVE]"
        if self.robot_type == "arm":
            return f"Arm Cartesian: (X={self.cartesian_pose['x']:.1f}, Y={self.cartesian_pose['y']:.1f}) | Joints: {positions}{status}"
        elif self.robot_type == "mobile":
            return f"Mobile |--| Pose: (X={self.mobile_pose['x']:.1f}cm, Y={self.mobile_pose['y']:.1f}cm, θ={self.mobile_pose['theta_deg']:.1f}°) | Wheels: L={self.pwm_channels.get(0, 0.0):.1f} R={self.pwm_channels.get(1, 0.0):.1f}{status}"
        return f"{positions}{status}"
