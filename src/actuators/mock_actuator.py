"""
Headless Mock Actuator Driver.
Simulates servo motors and physical robot actions with realistic execution latency.
Used for headless testing and benchmark generation without physical hardware.
"""

import time
import logging
from typing import Dict, Any, Optional, Callable
from .base import BaseActuator

logger = logging.getLogger("MockActuator")


class MockActuator(BaseActuator):
    """Headless simulator for servo motors and robot end-effectors."""

    def __init__(self, simulated_delay_ms: float = 20.0):
        self.simulated_delay_s = simulated_delay_ms / 1000.0
        # Channels 0 to 3 initialized to neutral (90 degrees)
        self.channels: Dict[int, float] = {0: 90.0, 1: 90.0, 2: 90.0, 3: 90.0}
        self.is_emergency_stopped = False
        self.on_update_callback: Optional[Callable[[int, float], None]] = None
        self.animate_live: bool = False
        logger.info(f"Initialized MockActuator with simulated delay {simulated_delay_ms} ms")

    def set_servo_angle(self, channel: int, angle: float, animate: Optional[bool] = None) -> Dict[str, Any]:
        start = time.perf_counter()
        
        # Clamp angle between 0.0 and 180.0 degrees
        target_angle = max(0.0, min(180.0, float(angle)))
        previous_angle = self.channels.get(channel, 90.0)
        
        should_animate = self.animate_live if animate is None else animate

        if should_animate and self.on_update_callback and abs(target_angle - previous_angle) > 2.0:
            # Smooth visual sweep in 4° increments
            direction = 1.0 if target_angle >= previous_angle else -1.0
            cur = previous_angle
            while (direction > 0 and cur < target_angle) or (direction < 0 and cur > target_angle):
                cur += direction * 4.0
                if (direction > 0 and cur > target_angle) or (direction < 0 and cur < target_angle):
                    cur = target_angle
                self.channels[channel] = round(cur, 1)
                self.on_update_callback(channel, round(cur, 1))
                time.sleep(0.02)
        else:
            if self.simulated_delay_s > 0:
                time.sleep(self.simulated_delay_s)
            self.channels[channel] = target_angle
            if self.on_update_callback:
                self.on_update_callback(channel, target_angle)
            
        self.is_emergency_stopped = False
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        
        return {
            "success": True,
            "channel": channel,
            "previous_angle": previous_angle,
            "current_angle": target_angle,
            "elapsed_ms": elapsed_ms,
            "message": f"Channel {channel} set to {target_angle}°"
        }

    def emergency_stop(self) -> Dict[str, Any]:
        start = time.perf_counter()
        self.is_emergency_stopped = True
        if self.on_update_callback:
            self.on_update_callback(0, self.channels.get(0, 90.0))
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        
        return {
            "success": True,
            "emergency_stop": True,
            "elapsed_ms": elapsed_ms,
            "message": "EMERGENCY STOP ACTIVATED: Actuator power cut."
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
            self.channels[channel] = round(val, 1)
            trajectory.append(round(val, 1))
            
            # Live visual update callback
            if self.on_update_callback:
                self.on_update_callback(channel, round(val, 1))

            # Sleep between steps for live visual progression
            if delay_seconds > 0:
                if self.animate_live:
                    total_steps = abs(target_angle - current) / step
                    if total_steps > 25:
                        step_pause = min(delay_seconds, 1.5 / total_steps)
                    else:
                        step_pause = min(delay_seconds, 1.0)
                else:
                    step_pause = min(delay_seconds, 0.05)
                time.sleep(step_pause)

        self.is_emergency_stopped = False
        elapsed_ms = (time.perf_counter() - start) * 1000.0

        return {
            "success": True,
            "channel": channel,
            "start_angle": current,
            "final_angle": target_angle,
            "trajectory": trajectory,
            "elapsed_ms": elapsed_ms,
            "message": f"Channel {channel} stepped from {current}° to {target_angle}° across {len(trajectory)} steps."
        }

    def get_state(self) -> Dict[str, Any]:
        return {
            "channels": dict(self.channels),
            "emergency_stop": self.is_emergency_stopped,
            "hardware_mode": "MOCK"
        }

    def get_state_summary(self) -> str:
        positions = " | ".join([f"Ch{ch}: {ang:.1f}°" for ch, ang in sorted(self.channels.items())])
        status = " [HALTED/ESTOP]" if self.is_emergency_stopped else " [ACTIVE]"
        return f"{positions}{status}"
