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
from .gui_viewer import RobotGuiViewer
from .webots_robot import WebotsRobot


def load_robot(config_source: Union[str, Path, Dict[str, Any]] = None) -> BaseRobot:
    """Factory function to instantiate the correct robot interface (Mock, Webots, or Physical Serial)."""
    if isinstance(config_source, str) and config_source.lower() in ("webots", "panda", "webots_panda"):
        return WebotsRobot()

    robots_dir = Path(__file__).resolve().parent.parent.parent / "config" / "robots"

    if config_source is None or config_source == "default":
        target_path = robots_dir / "arm_robot.yaml"
        if target_path.exists():
            with open(target_path, "r", encoding="utf-8") as f:
                config = yaml.safe_load(f).get("robot", {})
        else:
            config = {}
    elif isinstance(config_source, str) and config_source.lower() in ("arm", "robotic_arm", "manipulator"):
        target_path = robots_dir / "arm_robot.yaml"
        with open(target_path, "r", encoding="utf-8") as f:
            config = yaml.safe_load(f).get("robot", {})
    elif isinstance(config_source, str) and config_source.lower() in ("mobile", "diff", "wheeled", "differential"):
        target_path = robots_dir / "mobile_robot.yaml"
        with open(target_path, "r", encoding="utf-8") as f:
            config = yaml.safe_load(f).get("robot", {})
    elif isinstance(config_source, (str, Path)):
        p = Path(config_source)
        if not p.is_file() and (robots_dir / f"{config_source}.yaml").is_file():
            p = robots_dir / f"{config_source}.yaml"
        with open(p, "r", encoding="utf-8") as f:
            config = yaml.safe_load(f).get("robot", {})
    else:
        config = config_source

    comm_mode = config.get("communication", {}).get("mode", "mock")

    if comm_mode == "mock":
        return MockRobot(config)
    elif comm_mode == "webots":
        host = config.get("communication", {}).get("host", "192.168.50.210")
        port = int(config.get("communication", {}).get("port", 9090))
        return WebotsRobot(host=host, port=port)
    else:
        return SerialRobot(config)


__all__ = ["BaseRobot", "MockRobot", "SerialRobot", "WebotsRobot", "RobotGuiViewer", "load_robot"]
