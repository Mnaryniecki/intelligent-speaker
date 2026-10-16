"""
Abstract Base Class for Robot Hardware Interface.
Defines a capability-agnostic contract for communicating with any robot platform
over serial (wired GPIO UART, USB serial, or wireless) or headless simulation.
"""

from abc import ABC, abstractmethod
from typing import Dict, Any, List, Optional


class BaseRobot(ABC):
    """Abstract interface defining standard actuation, sensing, and safety controls for any robot."""

    @abstractmethod
    def set_pwm(self, channel: int, value: float) -> Dict[str, Any]:
        """Set a PWM channel (servo angle, motor speed, duty cycle) within physical bounds."""
        pass

    @abstractmethod
    def step_pwm(self, channel: int, target: float, step_size: float = 10.0, delay_seconds: float = 0.5) -> Dict[str, Any]:
        """Step a PWM channel gradually toward target value in increments with delays."""
        pass

    @abstractmethod
    def set_digital_pin(self, channel: int, state: bool) -> Dict[str, Any]:
        """Control a binary output pin (relay, gripper solenoid, LED)."""
        pass

    @abstractmethod
    def emergency_stop(self) -> Dict[str, Any]:
        """Immediate safety cut: halts all motion, cuts PWM signals, and sets emergency latch."""
        pass

    @abstractmethod
    def get_telemetry(self) -> Dict[str, Any]:
        """Fetch latest sensor readings (ADC battery, current, fault codes, temperatures)."""
        pass

    @abstractmethod
    def get_health_summary(self) -> str:
        """Return conversational summary of robot status for speech synthesis."""
        pass

    @abstractmethod
    def move_cartesian(self, x: float, y: float, z: Optional[float] = None) -> Dict[str, Any]:
        """Task-space Cartesian positioning (solved via Inverse Kinematics on arm or waypoint target)."""
        pass

    @abstractmethod
    def drive(self, distance_cm: float, angle_deg: float = 0.0) -> Dict[str, Any]:
        """High-level mobile navigation: translates distance (cm) and rotates relative angle (deg)."""
        pass

    @abstractmethod
    def trace_circle(self, radius_cm: float = 4.0, steps: int = 10) -> Dict[str, Any]:
        """Trajectory generation: moves arm or mobile robot in a circular path in discrete steps."""
        pass

    @abstractmethod
    def get_pose(self) -> Dict[str, Any]:
        """Return current task-space pose (x, y, z for arm; x, y, theta for mobile robot)."""
        pass

    @abstractmethod
    def get_state(self) -> Dict[str, Any]:
        """Return full state dictionary (all PWM channels, digital pins, and safety status)."""
        pass

    @abstractmethod
    def get_state_summary(self) -> str:
        """Return compact single-line status string of all channels."""
        pass
