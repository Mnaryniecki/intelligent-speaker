"""
Mock Robot Interface for Headless Simulation and Benchmarking.
Dynamically configures channels, limits, and telemetry based on the robot YAML profile.
Simulates realistic hardware latency, smooth stepping animations, and fault injection.
"""

import time
import random
import logging
from typing import Dict, Any, List, Optional, Callable
from .base import BaseRobot

logger = logging.getLogger("MockRobot")


class MockRobot(BaseRobot):
    """Dynamic virtual twin simulating any robot platform headlessly on PC."""

    def __init__(self, config: Optional[Dict[str, Any]] = None):
        self.config = config or {}
        hw = self.config.get("hardware", {})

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

        # 4. State & Telemetry
        self.is_emergency_stopped = False
        self.simulated_fault_code: str = "0x00"
        self._log_history: List[str] = []
        self.on_update_callback: Optional[Callable[[int, float], None]] = None
        self.animate_live: bool = False

        self._generate_initial_logs()
        logger.info(f"Initialized MockRobot '{self.config.get('name', 'generic')}' with {self.pwm_count} PWM channels and {self.adc_count} ADC channels.")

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

    def get_state(self) -> Dict[str, Any]:
        return {
            "pwm_channels": dict(self.pwm_channels),
            "digital_pins": dict(self.digital_pins),
            "emergency_stop": self.is_emergency_stopped,
            "hardware_mode": "MOCK_ROBOT"
        }

    def get_state_summary(self) -> str:
        positions = " | ".join([f"Ch{ch}: {val:.1f}" for ch, val in sorted(self.pwm_channels.items())])
        status = " [HALTED/ESTOP]" if self.is_emergency_stopped else " [ACTIVE]"
        return f"{positions}{status}"
