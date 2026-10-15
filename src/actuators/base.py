"""
Abstract Base Class for Robot Actuators.
Defines the contract for both physical drivers (RPi.GPIO / pigpio) and headless mock simulators.
"""

from abc import ABC, abstractmethod
from typing import Dict, Any


class BaseActuator(ABC):
    """Abstract interface for robotic actuators and servo controls."""

    @abstractmethod
    def set_servo_angle(self, channel: int, angle: float) -> Dict[str, Any]:
        """
        Move a servo on a specified channel to a target angle (0 - 180 degrees).
        Returns execution status and simulated or real latency.
        """
        pass

    @abstractmethod
    def emergency_stop(self) -> Dict[str, Any]:
        """Immediately cut power / halt all active actuators for safety."""
        pass

    @abstractmethod
    def step_servo(self, channel: int, target_angle: float, step_size: float = 10.0, delay_seconds: float = 0.5) -> Dict[str, Any]:
        """Step a servo gradually toward target_angle in increments with delays."""
        pass

    @abstractmethod
    def get_state(self) -> Dict[str, Any]:
        """Return the current angular positions, speed, and status of actuators."""
        pass

    @abstractmethod
    def get_state_summary(self) -> str:
        """Return a compact human-readable status string of current servo angles."""
        pass
