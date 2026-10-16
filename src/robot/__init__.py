"""
Robot Hardware Interface Package.
Provides unified, capability-based interface for any robot platform.
"""

from typing import Dict, Any, Union
from pathlib import Path
import yaml

from .base import BaseRobot
from .mock_robot import MockRobot
from .serial_robot import SerialRobot


def load_robot(config_source: Union[str, Path, Dict[str, Any]] = None) -> BaseRobot:
    """Factory function to instantiate the correct robot interface (Mock or Physical Serial)."""
    if config_source is None:
        # Default robot config location
        default_path = Path(__file__).resolve().parent.parent.parent / "config" / "robots" / "default_robot.yaml"
        if default_path.exists():
            with open(default_path, "r", encoding="utf-8") as f:
                data = yaml.safe_load(f)
                config = data.get("robot", {})
        else:
            config = {}
    elif isinstance(config_source, (str, Path)):
        with open(config_source, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
            config = data.get("robot", {})
    else:
        config = config_source

    comm_mode = config.get("communication", {}).get("mode", "mock")

    if comm_mode == "mock":
        return MockRobot(config)
    else:
        return SerialRobot(config)


__all__ = ["BaseRobot", "MockRobot", "SerialRobot", "load_robot"]
