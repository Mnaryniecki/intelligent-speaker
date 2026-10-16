"""
Hybrid Adaptive Query Router Engine.
Executes the 3-Tier Arbitration State Machine:
- Tier 1: Local Edge Node (<150 ms target) via deterministic intent matching & direct actuation.
- Tier 2: Local LAN Server (400-900 ms target) via Ollama LLM offloading over HTTP.
- Tier 3: Cloud Fallback (>1200 ms target) when LAN times out or internet knowledge is needed.
"""

import time
import os
from pathlib import Path
import psutil
from typing import Optional, Dict, Any, Union
from ..schema import QueryContext
from .classifier import DeterministicClassifier, IntentMatch
from ..robot.base import BaseRobot
from ..robot import load_robot

try:
    import ollama
    HAS_OLLAMA = True
except ImportError:
    HAS_OLLAMA = False


class HybridRouter:
    """Core decision engine that routes queries to the optimal tier based on latency & reasoning needs."""

    def __init__(
        self,
        robot: Optional[BaseRobot] = None,
        config_path: Optional[Union[str, Path]] = None,
        lan_ollama_host: Optional[str] = None,
        lan_model: Optional[str] = None,
        lan_timeout_s: Optional[float] = None,
        **kwargs  # Accept legacy kwargs if provided
    ):
        if robot is not None:
            self.robot = robot
        else:
            self.robot = load_robot()

        # Load network & model settings from config/settings.yaml by default
        if config_path is None:
            config_path = Path(__file__).resolve().parent.parent.parent / "config" / "settings.yaml"

        settings = {}
        if Path(config_path).is_file():
            import yaml
            with open(config_path, "r", encoding="utf-8") as f:
                settings = yaml.safe_load(f) or {}

        net_cfg = settings.get("network", {})
        self.lan_ollama_host = lan_ollama_host or net_cfg.get("lan_ollama_host", "http://localhost:11434")
        self.lan_model = lan_model or net_cfg.get("lan_model", "qwen2.5-coder:3b")
        self.lan_timeout_s = lan_timeout_s if lan_timeout_s is not None else float(net_cfg.get("lan_timeout_s", 3.5))

        self.classifier = DeterministicClassifier()
        self.process = psutil.Process(os.getpid())

    def _get_tools_spec(self):
        """Standard JSON schema of callable robot actuation and diagnostic functions for Ollama."""
        return [
            {
                "type": "function",
                "function": {
                    "name": "set_servo_angle",
                    "description": "Set the angle of a specific servo channel (0 to 180 degrees)",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "channel": {"type": "integer", "description": "Channel index (0 to 3)", "default": 0},
                            "angle": {"type": "number", "description": "Target angle in degrees (0.0 to 180.0)"}
                        },
                        "required": ["angle"]
                    }
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "step_servo",
                    "description": "Step a servo gradually to a target angle in increments with delays between steps",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "channel": {"type": "integer", "description": "Channel index (0 to 3)", "default": 0},
                            "target_angle": {"type": "number", "description": "Target angle in degrees (0.0 to 180.0)"},
                            "step_size": {"type": "number", "description": "Step increment in degrees", "default": 10.0},
                            "delay_seconds": {"type": "number", "description": "Pause between steps in seconds", "default": 0.5}
                        },
                        "required": ["target_angle"]
                    }
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "move_cartesian",
                    "description": "Move robotic arm end-effector to Cartesian coordinates (X, Y in cm) using Inverse Kinematics",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "x": {"type": "number", "description": "Target X coordinate in cm"},
                            "y": {"type": "number", "description": "Target Y coordinate in cm"}
                        },
                        "required": ["x", "y"]
                    }
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "drive",
                    "description": "Navigate 2-wheel differential drive robot by translating distance (cm) and rotating relative heading angle (deg)",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "distance_cm": {"type": "number", "description": "Forward/backward translation distance in cm"},
                            "angle_deg": {"type": "number", "description": "Relative rotation angle in degrees", "default": 0.0}
                        },
                        "required": ["distance_cm"]
                    }
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "trace_circle",
                    "description": "Generate and execute a circular trajectory (circle motion) in discrete steps for the robot",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "steps": {"type": "integer", "description": "Number of trajectory waypoints/steps around the circle", "default": 10},
                            "radius_cm": {"type": "number", "description": "Radius of the circle in cm", "default": 4.0}
                        }
                    }
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "emergency_stop",
                    "description": "Emergency stop: cut power immediately to all motors and actuators",
                    "parameters": {"type": "object", "properties": {}}
                }
            }
        ]

    def _execute_tool(self, name: str, args: Dict[str, Any], ctx: QueryContext) -> str:
        """Execute tool call on robot interface and return a user-facing confirmation."""
        ctx.action_dispatched = name
        if name in ("set_servo_angle", "set_pwm"):
            ch = int(args.get("channel", 0))
            angle = float(args.get("angle", args.get("value", 90.0)))
            res = self.robot.set_pwm(ch, angle)
            return res.get("message", f"Set PWM channel {ch} to {angle}.")
        elif name in ("step_servo", "step_pwm"):
            ch = int(args.get("channel", 0))
            target = float(args.get("target_angle", args.get("target", 90.0)))
            step = float(args.get("step_size", 10.0))
            delay = float(args.get("delay_seconds", 0.5))
            res = self.robot.step_pwm(ch, target, step, delay)
            return res.get("message", f"Stepped channel {ch} to {target}.")
        elif name in ("move_cartesian", "arm_move"):
            x = float(args.get("x", 15.0))
            y = float(args.get("y", 12.0))
            z = float(args.get("z", 0.0))
            res = self.robot.move_cartesian(x, y, z)
            return res.get("message", f"Moved arm to Cartesian (X={x}, Y={y})")
        elif name in ("drive", "nav_to", "move_robot"):
            dist = float(args.get("distance_cm", args.get("distance", 0.0)))
            angle = float(args.get("angle_deg", args.get("angle", 0.0)))
            res = self.robot.drive(dist, angle)
            return res.get("message", f"Drove robot {dist} cm, turned {angle}°")
        elif name in ("trace_circle", "circle_move", "draw_circle"):
            steps = int(args.get("steps", 10))
            radius = float(args.get("radius_cm", args.get("radius", 4.0)))
            res = self.robot.trace_circle(radius_cm=radius, steps=steps)
            return res.get("message", f"Traced circle of radius {radius}cm across {steps} steps.")
        elif name == "emergency_stop":
            self.robot.emergency_stop()
            return "Emergency stop activated. All robot actuators halted."
        return f"Executed action: {name}"

    def _execute_tier1(self, match: IntentMatch, ctx: QueryContext) -> QueryContext:
        """Execute deterministic command immediately on-device."""
        action_name = match.intent
        ctx.selected_tier = "EDGE"
        ctx.routing_reason = "DETERMINISTIC_INTENT"
        ctx.action_dispatched = action_name

        inference_start = time.perf_counter()

        if match.intent == "SET_SERVO_ANGLE":
            channel = match.params.get("channel", 0)
            angle = match.params.get("angle", 90.0)
            res = self.robot.set_pwm(channel=channel, value=angle)
            ctx.response_text = res.get("message", f"Moving channel {channel} to {angle}.")
            ctx.execution_success = res.get("success", False)

        elif match.intent == "EMERGENCY_STOP":
            res = self.robot.emergency_stop()
            ctx.response_text = "Emergency stop activated. All robot actuators halted."
            ctx.execution_success = res.get("success", False)

        elif match.intent == "QUERY_HEALTH":
            summary = self.robot.get_health_summary()
            ctx.response_text = summary
            ctx.execution_success = True

        elif match.intent == "QUERY_LOGS":
            telemetry = self.robot.get_telemetry()
            ctx.response_text = f"Telemetry: Bat={telemetry.get('battery_percent')}% | I={telemetry.get('motor_current_a')}A | Fault={telemetry.get('fault_code')}"
            ctx.execution_success = True

        ctx.actuator_state = self.robot.get_state_summary()
        ctx.inference_latency_ms = (time.perf_counter() - inference_start) * 1000.0
        return ctx

    def _execute_tier2_lan(self, prompt: str, ctx: QueryContext) -> bool:
        """Attempt to offload reasoning query to local LAN Ollama instance with tool execution."""
        if not HAS_OLLAMA:
            return False

        inference_start = time.perf_counter()
        try:
            import json
            import re
            client = ollama.Client(host=self.lan_ollama_host, timeout=self.lan_timeout_s)
            
            # Fetch recent diagnostics & actuator state as live context
            telemetry = self.robot.get_telemetry()
            current_act_state = self.robot.get_state_summary()
            system_msg = (
                "You are an intelligent voice assistant controlling an autonomous robot. "
                "Keep answers very short, concise, and direct for text-to-speech. "
                f"Platform: {getattr(self.robot, 'robot_type', 'generic').upper()}. "
                f"Current telemetry: Bat={telemetry.get('battery_percent')}% Fault={telemetry.get('fault_code')}. "
                f"Current robot state: {current_act_state}. "
                "Tool instructions: "
                "- If user asks to move in a circle or trace circles/paths: call trace_circle(steps, radius_cm). "
                "- If user asks to move to / reach coordinates: call move_cartesian(x, y). "
                "- If user asks to drive or turn: call drive(distance_cm, angle_deg). "
                "- If user asks to move or step a joint: call step_servo(channel, target_angle) or set_servo_angle. "
                "- If user asks for emergency stop: call emergency_stop()."
            )

            tools = self._get_tools_spec()

            resp = client.chat(
                model=self.lan_model,
                messages=[
                    {"role": "system", "content": system_msg},
                    {"role": "user", "content": prompt}
                ],
                tools=tools,
                options={"temperature": 0.2}
            )

            msg = resp.get("message", {})
            tool_calls = msg.get("tool_calls")
            content = msg.get("content", "").strip()

            parsed_actions = []

            # 1. Standard Ollama tool_calls
            if tool_calls:
                for tc in tool_calls:
                    fn = tc.get("function", {})
                    fn_name = fn.get("name")
                    fn_args = fn.get("arguments", {})
                    if fn_name:
                        parsed_actions.append((fn_name, fn_args))

            # 2. Extract JSON tool calls from content (including multi-line sequential JSON)
            if not parsed_actions and any(t in content for t in ("step_servo", "set_servo_angle", "set_pwm", "step_pwm", "move_cartesian", "drive", "trace_circle", "emergency_stop")):
                cleaned = re.sub(r"```json\s*", "", content)
                cleaned = re.sub(r"```\s*", "", cleaned)

                # Line-by-line JSON
                for line in cleaned.split("\n"):
                    line = line.strip()
                    if line.startswith("{") and line.endswith("}"):
                        try:
                            obj = json.loads(line)
                            if "name" in obj:
                                parsed_actions.append((obj["name"], obj.get("arguments", {})))
                        except Exception:
                            pass

                # If still empty, check JSON array
                if not parsed_actions:
                    arr_match = re.search(r"\[\s*\{.*\}\s*\]", cleaned, re.DOTALL)
                    if arr_match:
                        try:
                            arr = json.loads(arr_match.group(0))
                            if isinstance(arr, list):
                                for item in arr:
                                    if isinstance(item, dict) and "name" in item:
                                        parsed_actions.append((item["name"], item.get("arguments", {})))
                        except Exception:
                            pass

                # If still empty, regex match single objects
                if not parsed_actions:
                    for m in re.finditer(r"\{[^{}]*\}", cleaned):
                        try:
                            obj = json.loads(m.group(0))
                            if "name" in obj:
                                parsed_actions.append((obj["name"], obj.get("arguments", {})))
                        except Exception:
                            pass

            # 3. Execute all parsed actions sequentially
            if parsed_actions:
                messages = []
                for fn_name, fn_args in parsed_actions:
                    action_msg = self._execute_tool(fn_name, fn_args, ctx)
                    messages.append(action_msg)
                
                if len(messages) > 1:
                    ctx.response_text = f"Executed {len(messages)}-step sequence: " + " -> ".join(messages)
                else:
                    ctx.response_text = messages[0]
            else:
                ctx.response_text = content

            ctx.actuator_state = self.robot.get_state_summary()
            ctx.selected_tier = "LAN"
            ctx.routing_reason = "REASONING_REQUIRED"
            ctx.execution_success = True
            ctx.inference_latency_ms = (time.perf_counter() - inference_start) * 1000.0
            return True

        except Exception as e:
            # Server unreachable or timeout exceeded
            ctx.inference_latency_ms = (time.perf_counter() - inference_start) * 1000.0
            return False

    def _execute_tier3_cloud_fallback(self, prompt: str, ctx: QueryContext):
        """Fallback when LAN is unreachable or query needs open-domain knowledge."""
        inference_start = time.perf_counter()
        
        # Simulated Cloud API response latency if no live API key is set
        time.sleep(0.15)  # Simulated cloud RTT
        ctx.selected_tier = "CLOUD"
        ctx.routing_reason = "FALLBACK"
        ctx.response_text = (
            f"LAN reasoning server was unreachable. Executing cloud fallback for: '{prompt}'."
        )
        ctx.actuator_state = self.robot.get_state_summary()
        ctx.execution_success = True
        ctx.inference_latency_ms = (time.perf_counter() - inference_start) * 1000.0

    def process_query(self, query: str, raw_audio_path: Optional[str] = None) -> QueryContext:
        """
        Process user speech transcription through the 3-Tier Router.
        Records granular microsecond metrics for thesis evaluation.
        """
        total_start = time.perf_counter()
        ctx = QueryContext.create(transcription=query, raw_audio_path=raw_audio_path)

        # 1. Routing & Classification Stage
        routing_start = time.perf_counter()
        match = self.classifier.classify(query)
        ctx.routing_latency_ms = (time.perf_counter() - routing_start) * 1000.0

        # 2. Execution Stage (Tier 1 vs Tier 2 vs Tier 3)
        if match is not None:
            ctx = self._execute_tier1(match, ctx)
        else:
            # Query requires reasoning: Try Tier 2 (LAN) first
            lan_success = self._execute_tier2_lan(query, ctx)
            if not lan_success:
                # If LAN timed out or failed, fall back to Tier 3
                self._execute_tier3_cloud_fallback(query, ctx)

        # 3. Final metrics calculation
        if not ctx.actuator_state:
            ctx.actuator_state = self.robot.get_state_summary()
        ctx.total_latency_ms = (time.perf_counter() - total_start) * 1000.0
        ctx.cpu_percent = psutil.cpu_percent(interval=None)
        ctx.ram_mb = round(self.process.memory_info().rss / (1024 * 1024), 2)

        return ctx
