"""
Live Interactive Visual CLI with Dynamic ASCII Art Rotation & Telemetry.
Provides a real-time, non-blocking 15-FPS animated terminal dashboard:
- Live rotating needle dial gauge (0° - 180°)
- Real-time animated servo stepping and smooth sweeps
- Live ESP32 RTOS telemetry stream (battery, current, fault codes)
- Non-blocking keyboard input prompt
"""

import os
import sys
import time
import math
import select
import argparse
from pathlib import Path
from typing import Dict, Any, Optional

# Add project root to sys.path
PROJECT_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT_ROOT))

from src.robot import load_robot, BaseRobot, RobotGuiViewer
from src.router.engine import HybridRouter


def render_ascii_dial(angle_deg: float, channel: int = 0, width: int = 33, height: int = 9) -> str:
    """Renders a high-resolution ASCII semi-circular dial gauge with needle."""
    grid = [[" " for _ in range(width)] for _ in range(height)]
    cx = width // 2
    cy = height - 2
    rx = width // 2 - 4
    ry = height - 3

    # Draw semi-circular arc
    for deg in range(0, 181, 2):
        rad = math.radians(deg)
        x = int(round(cx - rx * math.cos(rad)))
        y = int(round(cy - ry * math.sin(rad)))
        if 0 <= y < height and 0 <= x < width:
            grid[y][x] = "·"

    def put_text(y: int, x: int, s: str):
        for i, ch in enumerate(s):
            if 0 <= y < height and 0 <= x + i < width:
                grid[y][x + i] = ch

    # Axis labels
    put_text(cy - ry - 1, cx - 1, "90°")
    put_text(cy, max(0, cx - rx - 3), "0°")
    put_text(cy, min(width - 4, cx + rx + 1), "180°")

    # Needle
    rad = math.radians(max(0.0, min(180.0, angle_deg)))
    needle_steps = int(ry * 2.2)
    for s in range(needle_steps):
        dist = s / 2.2
        x = int(round(cx - dist * (rx / ry) * math.cos(rad)))
        y = int(round(cy - dist * math.sin(rad)))
        if 0 <= y < height and 0 <= x < width:
            grid[y][x] = "█"

    grid[cy][cx] = "●"

    # Angular progress bar
    pct = max(0.0, min(1.0, angle_deg / 180.0))
    bar_width = 18
    filled = int(round(pct * bar_width))
    bar = "█" * filled + "░" * (bar_width - filled)

    lines = ["".join(row) for row in grid]
    lines.append(f"    [0° {bar} 180°] {angle_deg:5.1f}° ({pct * 100:4.1f}%)")
    return "\n".join(lines)


class LiveDashboard:
    def __init__(self, robot: BaseRobot, router: HybridRouter):
        self.robot = robot
        self.router = router
        self.selected_channel = 0
        self.last_ctx = None
        self.input_buffer = ""
        self.status_msg = "Ready"
        self.start_time = time.time()

        # Wire up live update callback so physical/mock actions animate immediately
        if hasattr(self.robot, "animate_live"):
            self.robot.animate_live = True
        if hasattr(self.robot, "on_update_callback"):
            self.robot.on_update_callback = self.on_servo_update

    def on_servo_update(self, channel: int, angle: float):
        """Called automatically during intermediate stepping and sweeps."""
        self.render()

    def render(self):
        """Draws the entire dashboard at cursor home (\\033[H) for smooth, flicker-free refresh."""
        state = self.robot.get_state()
        channels = state.get("pwm_channels", {})
        current_angle = channels.get(self.selected_channel, 90.0)
        is_estop = state.get("emergency_stop", False)

        telemetry = self.robot.get_telemetry()
        bat_pct = telemetry.get("battery_percent", 0)
        current_a = telemetry.get("motor_current_a", 0.0)
        temp_c = telemetry.get("mcu_temp_c", 38.0)
        fault = telemetry.get("fault_code", "0x00")

        uptime = int(time.time() - self.start_time)
        status_tag = "🔴 [EMERGENCY HALTED]" if is_estop else "🟢 [LIVE / NOMINAL]"

        buf = []
        # \033[H moves cursor to top-left; \033[K clears to end of line
        buf.append("\033[H")
        buf.append("╔═════════════════════════════════════════════════════════════════════════════════╗\033[K")
        buf.append("║            LIVE ACTUATOR VISUALIZER & SERVO ROTATION DASHBOARD                  ║\033[K")
        buf.append("╚═════════════════════════════════════════════════════════════════════════════════╝\033[K")
        buf.append(f"  Status: {status_tag} | Bat: {bat_pct}% | I: {current_a:.2f}A | Temp: {temp_c:.1f}°C | Uptime: {uptime}s\033[K")
        buf.append("───────────────────────────────────────────────────────────────────────────────────\033[K")

        # Primary Needle Dial
        buf.append(f"  [ INSPECTING CHANNEL {self.selected_channel} ]\033[K")
        dial_str = render_ascii_dial(current_angle, channel=self.selected_channel)
        for line in dial_str.split("\n"):
            buf.append(f"{line}\033[K")
        buf.append("\033[K")

        # Multi-Channel Bars
        buf.append("  SERVO CHANNELS:\033[K")
        for ch, ang in sorted(channels.items()):
            pct = max(0.0, min(1.0, ang / 180.0))
            bar_len = 16
            filled = int(round(pct * bar_len))
            mini_bar = "█" * filled + "░" * (bar_len - filled)
            active_mark = "▶" if ch == self.selected_channel else " "
            buf.append(f"  {active_mark} CH {ch}: [0° {mini_bar} 180°] {ang:5.1f}° ({pct * 100:4.1f}%)\033[K")

        # Last Query & Status
        buf.append("───────────────────────────────────────────────────────────────────────────────────\033[K")
        if self.last_ctx:
            buf.append(f"  • Last Query: \"{self.last_ctx.transcription}\" [{self.last_ctx.selected_tier}]\033[K")
            buf.append(f"  • Latency:    {self.last_ctx.total_latency_ms:.1f}ms (Decision: {self.last_ctx.routing_latency_ms:.2f}ms | Exec: {self.last_ctx.inference_latency_ms:.1f}ms)\033[K")
            if self.last_ctx.action_dispatched and self.last_ctx.action_dispatched != "NONE":
                buf.append(f"  • Action:     {self.last_ctx.action_dispatched}\033[K")
            buf.append(f"  • Response:   \"{self.last_ctx.response_text}\"\033[K")
        else:
            buf.append(f"  • System State: {self.status_msg}\033[K")

        buf.append("───────────────────────────────────────────────────────────────────────────────────\033[K")
        buf.append("  Try: 'turn servo in steps of 10 to 162' | 'turn servo 45' | 'stop' | 'ch <0-3>'\033[K")
        buf.append(f"🎮 Live CLI > {self.input_buffer}\033[K")

        sys.stdout.write("\n".join(buf))
        sys.stdout.flush()

    def handle_command(self, cmd: str):
        cmd = cmd.strip()
        if not cmd:
            return True

        if cmd.lower() in ("exit", "quit", "q"):
            return False

        # Channel selection shortcut
        if cmd.lower().startswith("ch"):
            parts = cmd.split()
            if len(parts) > 1 and parts[1].isdigit():
                self.selected_channel = int(parts[1])
            return True

        # Direct number angle entry (e.g. "45" or "120")
        try:
            numeric_angle = float(cmd)
            self.status_msg = f"Sweeping Channel {self.selected_channel} to {numeric_angle}°..."
            self.render()
            self.robot.set_pwm(self.selected_channel, numeric_angle, animate=True)
            self.status_msg = f"Position set to {numeric_angle}°"
            return True
        except ValueError:
            pass

        # Natural Language Voice Query through HybridRouter
        self.status_msg = "Routing & Executing Query..."
        self.render()
        ctx = self.router.process_query(cmd)
        self.last_ctx = ctx
        self.status_msg = "Ready"
        return True

    def run_live(self):
        # Clear screen once on startup
        sys.stdout.write("\033[2J\033[H")
        sys.stdout.flush()

        # Check if stdin is a real TTY
        is_tty = sys.stdin.isatty()

        if not is_tty:
            # Fallback for piped inputs / automated scripts
            for line in sys.stdin:
                line = line.strip()
                if not line:
                    continue
                if not self.handle_command(line):
                    break
                self.render()
                print()
            return

        import termios
        import tty

        fd = sys.stdin.fileno()
        old_settings = termios.tcgetattr(fd)
        try:
            tty.setcbreak(fd)
            running = True
            last_frame = 0

            while running:
                now = time.time()
                # 15 FPS live redraw for telemetry and animations
                if now - last_frame >= 0.066:
                    self.render()
                    last_frame = now

                # Non-blocking check for user keystrokes (up to 40ms wait)
                rlist, _, _ = select.select([sys.stdin], [], [], 0.04)
                if rlist:
                    ch = sys.stdin.read(1)
                    if ch in ("\r", "\n"):
                        cmd = self.input_buffer
                        self.input_buffer = ""
                        running = self.handle_command(cmd)
                    elif ch in ("\x7f", "\x08", "\b"):  # Backspace
                        self.input_buffer = self.input_buffer[:-1]
                    elif ch == "\x03":  # Ctrl+C
                        running = False
                    elif ord(ch) >= 32:  # Printable character
                        self.input_buffer += ch

        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, old_settings)
            print("\n👋 Live session terminated cleanly.")


def main():
    parser = argparse.ArgumentParser(description="Live Interactive Visual CLI with Needle Dial & Telemetry")
    parser.add_argument("--robot", type=str, default="arm", choices=["arm", "mobile", "default"],
                        help="Robot platform profile (arm, mobile, default)")
    parser.add_argument("--gui", action="store_true", help="Launch native 2D desktop Tkinter visualization window")
    args = parser.parse_args()

    robot = load_robot(args.robot)

    if args.gui:
        viewer = RobotGuiViewer(robot)
        viewer.start()

    router = HybridRouter(
        robot=robot,
        lan_ollama_host="http://localhost:11434",
        lan_model="qwen2.5-coder:3b",
        lan_timeout_s=3.5
    )

    dashboard = LiveDashboard(robot, router)
    dashboard.run_live()


if __name__ == "__main__":
    main()
