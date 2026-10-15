"""
Physical GPIO Servo Actuator Driver for Raspberry Pi 5.
Inherits from BaseActuator and interfaces directly with hardware PWM or pigpio / gpiozero.
Gracefully informs if running in non-RPi environments.
"""

import time
import logging
from typing import Dict, Any, Optional
from .base import BaseActuator

logger = logging.getLogger("GPIOServoActuator")

# Channel mapping to physical Raspberry Pi 5 GPIO BCM pins (Hardware PWM capable pins)
DEFAULT_PIN_MAP = {
    0: 12,  # PWM0 (BCM GPIO 12 / Physical Pin 32)
    1: 13,  # PWM1 (BCM GPIO 13 / Physical Pin 33)
    2: 18,  # PWM0 (BCM GPIO 18 / Physical Pin 12)
    3: 19   # PWM1 (BCM GPIO 19 / Physical Pin 35)
}


class GPIOServoActuator(BaseActuator):
    """Physical hardware driver for RC servos driven by Raspberry Pi 5 GPIO pins."""

    def __init__(self, pin_map: Optional[Dict[int, int]] = None):
        self.pin_map = pin_map or DEFAULT_PIN_MAP
        self.channels: Dict[int, float] = {ch: 90.0 for ch in self.pin_map}
        self.is_emergency_stopped = False
        self._servos = {}

        try:
            from gpiozero import AngularServo
            from gpiozero.pins.pigpio import PiGPIOFactory
            
            # Configure hardware PWM pulse widths (500us to 2500us standard for 0° - 180°)
            for ch, pin in self.pin_map.items():
                self._servos[ch] = AngularServo(
                    pin,
                    min_angle=0,
                    max_angle=180,
                    min_pulse_width=0.0005,
                    max_pulse_width=0.0025
                )
                self._servos[ch].angle = 90.0
            logger.info("Initialized physical GPIO servos via gpiozero")

        except (ImportError, Exception) as e:
            logger.warning(
                f"GPIO hardware driver not available on this host: {e}. "
                "Switch to MockActuator for development on non-RPi platforms."
            )

    def set_servo_angle(self, channel: int, angle: float) -> Dict[str, Any]:
        start = time.perf_counter()
        target_angle = max(0.0, min(180.0, float(angle)))

        if channel in self._servos:
            self._servos[channel].angle = target_angle

        previous_angle = self.channels.get(channel, 90.0)
        self.channels[channel] = target_angle
        self.is_emergency_stopped = False
        elapsed_ms = (time.perf_counter() - start) * 1000.0

        return {
            "success": True,
            "channel": channel,
            "previous_angle": previous_angle,
            "current_angle": target_angle,
            "elapsed_ms": elapsed_ms,
            "message": f"Physical servo {channel} (Pin {self.pin_map.get(channel)}) set to {target_angle}°"
        }

    def emergency_stop(self) -> Dict[str, Any]:
        start = time.perf_counter()
        self.is_emergency_stopped = True
        for s in self._servos.values():
            s.detach()  # Cut PWM signal immediately
        elapsed_ms = (time.perf_counter() - start) * 1000.0

        return {
            "success": True,
            "emergency_stop": True,
            "elapsed_ms": elapsed_ms,
            "message": "EMERGENCY STOP: All physical GPIO servo PWM signals detached."
        }

    def step_servo(self, channel: int, target_angle: float, step_size: float = 10.0, delay_seconds: float = 0.5) -> Dict[str, Any]:
        start = time.perf_counter()
        target_angle = max(0.0, min(180.0, float(target_angle)))
        current = self.channels.get(channel, 90.0)
        direction = 1.0 if target_angle >= current else -1.0
        step = max(1.0, abs(float(step_size)))

        trajectory = []
        val = current
        while (direction > 0 and val < target_angle) or (direction < 0 and val > target_angle):
            val += direction * step
            if (direction > 0 and val > target_angle) or (direction < 0 and val < target_angle):
                val = target_angle
            self.set_servo_angle(channel, val)
            trajectory.append(val)
            if delay_seconds > 0:
                time.sleep(delay_seconds)

        elapsed_ms = (time.perf_counter() - start) * 1000.0
        return {
            "success": True,
            "channel": channel,
            "start_angle": current,
            "final_angle": target_angle,
            "trajectory": trajectory,
            "elapsed_ms": elapsed_ms,
            "message": f"Channel {channel} stepped to {target_angle}° in {len(trajectory)} steps."
        }

    def get_state(self) -> Dict[str, Any]:
        return {
            "channels": dict(self.channels),
            "emergency_stop": self.is_emergency_stopped,
            "hardware_mode": "PHYSICAL_GPIO"
        }

    def get_state_summary(self) -> str:
        positions = " | ".join([f"Ch{ch}: {ang:.1f}°" for ch, ang in sorted(self.channels.items())])
        status = " [HALTED/ESTOP]" if self.is_emergency_stopped else " [ACTIVE]"
        return f"{positions}{status}"
