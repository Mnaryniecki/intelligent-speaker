"""
Physical Serial Robot Interface.
Communicates with any external robot microcontroller (ESP32-C3 / STM32 / Arduino)
over wired GPIO UART (/dev/serial0), USB-CDC (/dev/ttyUSB0), or wireless serial.
"""

import time
import re
import logging
from typing import Dict, Any, List, Optional
from .base import BaseRobot

logger = logging.getLogger("SerialRobot")


class SerialRobot(BaseRobot):
    """Physical hardware interface communicating with a robot over serial protocol."""

    def __init__(self, config: Optional[Dict[str, Any]] = None):
        self.config = config or {}
        comm = self.config.get("communication", {})
        hw = self.config.get("hardware", {})

        self.mode = comm.get("mode", "gpio_uart")
        self.baudrate = int(comm.get("baudrate", 115200))
        self.timeout = float(comm.get("timeout_s", 0.5))

        # Select target port based on mode
        if self.mode == "gpio_uart":
            self.port = comm.get("gpio_port", "/dev/serial0")
        elif self.mode == "usb_serial":
            self.port = comm.get("usb_port", "/dev/ttyUSB0")
        else:
            self.port = comm.get("usb_port", "/dev/ttyUSB0")

        # Hardware capabilities
        pwm_cfg = hw.get("pwm_channels", {})
        self.pwm_count = int(pwm_cfg.get("count", 4))
        self.pwm_min = float(pwm_cfg.get("min_val", 0.0))
        self.pwm_max = float(pwm_cfg.get("max_val", 180.0))
        self.pwm_default = float(pwm_cfg.get("default_val", 90.0))
        self.pwm_channels = {i: self.pwm_default for i in range(self.pwm_count)}

        dio_cfg = hw.get("digital_pins", {})
        self.dio_count = int(dio_cfg.get("count", 2))
        self.digital_pins = {i: False for i in range(self.dio_count)}

        self.is_emergency_stopped = False
        self.serial_conn = None
        self._latest_telemetry = {
            "battery_voltage": 0.0,
            "battery_percent": 0,
            "motor_current_a": 0.0,
            "mcu_temp_c": 0.0,
            "fault_code": "0x00",
            "status": "DISCONNECTED",
            "timestamp": time.time()
        }

        self._connect()

    def _connect(self):
        try:
            import serial
            self.serial_conn = serial.Serial(self.port, self.baudrate, timeout=self.timeout)
            logger.info(f"Connected to physical robot via {self.mode} on {self.port} @ {self.baudrate} baud")
        except (ImportError, Exception) as e:
            logger.warning(
                f"Could not open robot serial port {self.port} ({self.mode}): {e}. "
                "Ensure robot is connected or use MockRobot."
            )
            self.serial_conn = None

    def _send_command(self, cmd_line: str) -> bool:
        if self.serial_conn and self.serial_conn.is_open:
            try:
                self.serial_conn.write(f"{cmd_line.strip()}\n".encode("utf-8"))
                self.serial_conn.flush()
                return True
            except Exception as e:
                logger.error(f"Serial transmission error: {e}")
                return False
        return False

    def _read_incoming_telemetry(self):
        if self.serial_conn and self.serial_conn.is_open:
            try:
                while self.serial_conn.in_waiting > 0:
                    line = self.serial_conn.readline().decode("utf-8", errors="ignore").strip()
                    if line:
                        self._parse_telemetry_line(line)
            except Exception as e:
                logger.error(f"Error reading robot serial stream: {e}")

    def _parse_telemetry_line(self, line: str):
        # Format e.g.: TELEMETRY: Bat=8.1V (82%) I=0.45A Temp=38.2C Fault=0x00
        v_match = re.search(r"Bat=([0-9.]+)V", line)
        pct_match = re.search(r"\((\d+)%\)", line)
        i_match = re.search(r"I=([0-9.]+)A", line)
        temp_match = re.search(r"Temp=([0-9.]+)C", line)
        fault_match = re.search(r"Fault=(0x[0-9A-Fa-f]+)", line)

        if v_match:
            self._latest_telemetry["battery_voltage"] = float(v_match.group(1))
        if pct_match:
            self._latest_telemetry["battery_percent"] = int(pct_match.group(1))
        if i_match:
            self._latest_telemetry["motor_current_a"] = float(i_match.group(1))
        if temp_match:
            self._latest_telemetry["mcu_temp_c"] = float(temp_match.group(1))
        if fault_match:
            code = fault_match.group(1)
            self._latest_telemetry["fault_code"] = code
            self._latest_telemetry["status"] = "NOMINAL" if code in ("0x00", "0x0") else "FAULT"

        self._latest_telemetry["timestamp"] = time.time()

    def set_pwm(self, channel: int, value: float) -> Dict[str, Any]:
        start = time.perf_counter()
        target = max(self.pwm_min, min(self.pwm_max, float(value)))
        self.pwm_channels[channel] = target
        self.is_emergency_stopped = False

        sent = self._send_command(f"CMD:PWM {channel} {target:.1f}")
        elapsed_ms = (time.perf_counter() - start) * 1000.0

        return {
            "success": sent,
            "channel": channel,
            "value": target,
            "elapsed_ms": elapsed_ms,
            "message": f"Sent PWM {channel} -> {target:.1f} to robot via {self.port}"
        }

    def step_pwm(self, channel: int, target: float, step_size: float = 10.0, delay_seconds: float = 0.5) -> Dict[str, Any]:
        start = time.perf_counter()
        target_val = max(self.pwm_min, min(self.pwm_max, float(target)))
        self.pwm_channels[channel] = target_val
        self.is_emergency_stopped = False

        sent = self._send_command(f"CMD:STEP {channel} {target_val:.1f} {step_size:.1f} {delay_seconds:.2f}")
        elapsed_ms = (time.perf_counter() - start) * 1000.0

        return {
            "success": sent,
            "channel": channel,
            "target": target_val,
            "elapsed_ms": elapsed_ms,
            "message": f"Instructed robot to step PWM {channel} to {target_val:.1f}"
        }

    def set_digital_pin(self, channel: int, state: bool) -> Dict[str, Any]:
        sent = self._send_command(f"CMD:DIO {channel} {1 if state else 0}")
        self.digital_pins[channel] = bool(state)
        return {"success": sent, "channel": channel, "state": state}

    def emergency_stop(self) -> Dict[str, Any]:
        start = time.perf_counter()
        self.is_emergency_stopped = True
        sent = self._send_command("CMD:ESTOP")
        elapsed_ms = (time.perf_counter() - start) * 1000.0

        return {
            "success": sent,
            "emergency_stop": True,
            "elapsed_ms": elapsed_ms,
            "message": "EMERGENCY STOP command transmitted over serial."
        }

    def move_cartesian(self, x: float, y: float, z: Optional[float] = None) -> Dict[str, Any]:
        start = time.perf_counter()
        cmd = f"CMD:ARM_MOVE {x:.1f} {y:.1f} {z if z is not None else 0.0:.1f}"
        sent = self._send_command(cmd)
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        return {
            "success": sent,
            "target": {"x": x, "y": y, "z": z},
            "elapsed_ms": elapsed_ms,
            "message": f"Transmitted Cartesian move ({x:.1f}, {y:.1f}) to robot MCU"
        }

    def drive(self, distance_cm: float, angle_deg: float = 0.0) -> Dict[str, Any]:
        start = time.perf_counter()
        cmd = f"CMD:NAV_DRIVE {distance_cm:.1f} {angle_deg:.1f}"
        sent = self._send_command(cmd)
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        return {
            "success": sent,
            "distance_cm": distance_cm,
            "angle_deg": angle_deg,
            "elapsed_ms": elapsed_ms,
            "message": f"Transmitted differential drive command (dist={distance_cm:.1f}cm, turn={angle_deg:.1f}°) to robot MCU"
        }

    def trace_circle(self, radius_cm: float = 4.0, steps: int = 10) -> Dict[str, Any]:
        start = time.perf_counter()
        sent = self._send_command(f"CMD:TRAJ_CIRCLE {radius_cm:.1f} {steps}")
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        return {
            "success": sent,
            "radius_cm": radius_cm,
            "steps": steps,
            "elapsed_ms": elapsed_ms,
            "message": f"Transmitted circular trajectory command (R={radius_cm:.1f}cm, steps={steps}) to robot MCU"
        }

    def get_pose(self) -> Dict[str, Any]:
        return {"x": 0.0, "y": 0.0}

    def get_telemetry(self) -> Dict[str, Any]:
        self._read_incoming_telemetry()
        return dict(self._latest_telemetry)

    def get_health_summary(self) -> str:
        telemetry = self.get_telemetry()
        if telemetry["status"] == "DISCONNECTED":
            return f"Robot serial interface ({self.port}) is disconnected."
        elif telemetry["status"] == "NOMINAL":
            return (
                f"Robot battery is at {telemetry['battery_percent']} percent, "
                f"current draw is {telemetry['motor_current_a']} amps, "
                f"and serial link on {self.port} is operating nominally."
            )
        else:
            return f"Warning: Robot fault code {telemetry['fault_code']} detected on serial interface."

    def get_state(self) -> Dict[str, Any]:
        return {
            "pwm_channels": dict(self.pwm_channels),
            "digital_pins": dict(self.digital_pins),
            "emergency_stop": self.is_emergency_stopped,
            "hardware_mode": f"SERIAL_{self.mode.upper()}"
        }

    def get_state_summary(self) -> str:
        positions = " | ".join([f"Ch{ch}: {val:.1f}" for ch, val in sorted(self.pwm_channels.items())])
        status = " [HALTED/ESTOP]" if self.is_emergency_stopped else " [ACTIVE]"
        return f"{positions}{status}"
