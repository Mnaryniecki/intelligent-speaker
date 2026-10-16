"""
Interactive Headless Console for the Autonomous Intelligent Speaker.
Allows real-time command entry, telemetry inspection, and routing evaluation in terminal.
"""

import sys
import time
import argparse
from pathlib import Path

# Add project root to sys.path
PROJECT_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT_ROOT))

from src.robot import load_robot, RobotGuiViewer
from src.router.engine import HybridRouter


def print_banner(robot_type: str = "generic"):
    print(f"""
╔══════════════════════════════════════════════════════════════════════╗
║             AUTONOMOUS INTELLIGENT SPEAKER (HRI CORE)                ║
║           Edge AI & IoT Human-Robot Interaction Assistant            ║
╚══════════════════════════════════════════════════════════════════════╝
Active Platform: [{robot_type.upper()}]
Commands to try:
  • "turn servo to 90 degrees"  --> [Tier 1: Edge PWM Actuation]
  • "reach coordinate x 16 y 12"--> [Tier 2: Task-Space Inverse Kinematics]
  • "drive forward 40 cm"       --> [Tier 2: Differential Drive Navigation]
  • "check robot status"        --> [Tier 1: Edge Diagnostics]
  • "emergency stop"            --> [Tier 1: Safety E-Stop]
  • "explain motor jitter"      --> [Tier 2/3: LAN / Cloud Reasoning]
  • "exit" or "quit"            --> Terminate interactive session
════════════════════════════════════════════════════════════════════════
""")


def main():
    parser = argparse.ArgumentParser(description="Autonomous Intelligent Speaker HRI")
    parser.add_argument("--robot", type=str, default="arm", choices=["arm", "mobile", "default"],
                        help="Robot platform profile to load (arm: 3-DOF manipulator, mobile: 2-wheel parallel |--| differential drive, default: generic PWM)")
    parser.add_argument("--gui", action="store_true", help="Launch native 2D desktop Tkinter visualization window")
    args = parser.parse_args()

    # Initialize robot interface based on flag
    robot = load_robot(args.robot)
    print_banner(getattr(robot, "robot_type", "generic"))

    # Launch GUI viewer if flag is passed
    if args.gui:
        robot.animate_live = True
        viewer = RobotGuiViewer(robot)
        viewer.start()
        print("🖥️  Desktop GUI viewer launched in background thread.\n")

    router = HybridRouter(
        robot=robot,
        lan_ollama_host="http://localhost:11434",
        lan_model="qwen2.5-coder:3b",
        lan_timeout_s=3.5
    )

    print(f"🕹️  Initial Robot State:  {robot.get_state_summary()}\n")

    while True:
        try:
            user_input = input("🗣️  User Query > ").strip()
            if not user_input:
                continue

            if user_input.lower() in ("exit", "quit", "q"):
                print("👋 Shutting down intelligent speaker session. Goodbye!")
                break

            # Process query
            ctx = router.process_query(user_input)

            # Display formatted output
            tier_badge = f"[{ctx.selected_tier}]"
            print(f"\n⚡ Router Tier:   {tier_badge:<8} (Reason: {ctx.routing_reason})")
            print(f"⏱️  Latency:       Total: {ctx.total_latency_ms:.2f} ms | "
                  f"Decision: {ctx.routing_latency_ms:.3f} ms | "
                  f"Execution: {ctx.inference_latency_ms:.2f} ms")
            print(f"🧠 RAM Usage:     {ctx.ram_mb:.1f} MB (Process RSS)")
            if ctx.action_dispatched and ctx.action_dispatched != "NONE":
                print(f"⚙️  Action Executed: {ctx.action_dispatched}")
            if ctx.actuator_state:
                print(f"🕹️  Actuator State:  {ctx.actuator_state}")
            print(f"🤖 Response:      \"{ctx.response_text}\"\n")

        except KeyboardInterrupt:
            print("\nSession interrupted. Exiting...")
            break
        except Exception as e:
            print(f"❌ Error: {e}")


if __name__ == "__main__":
    main()
