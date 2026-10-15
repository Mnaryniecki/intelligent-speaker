"""
Interactive Headless Console for the Autonomous Intelligent Speaker.
Allows real-time command entry, telemetry inspection, and routing evaluation in terminal.
"""

import sys
import time
from pathlib import Path

# Add project root to sys.path
PROJECT_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT_ROOT))

from src.actuators.mock_actuator import MockActuator
from src.diagnostics.mock_serial import MockSerialMonitor
from src.router.engine import HybridRouter


def print_banner():
    print("""
╔══════════════════════════════════════════════════════════════════════╗
║             AUTONOMOUS INTELLIGENT SPEAKER (HRI CORE)                ║
║           Edge AI & IoT Human-Robot Interaction Assistant            ║
╚══════════════════════════════════════════════════════════════════════╝
Commands to try:
  • "turn servo to 90 degrees"  --> [Tier 1: Edge Actuator]
  • "check robot status"        --> [Tier 1: Edge Diagnostics]
  • "emergency stop"            --> [Tier 1: Edge Safety Cut]
  • "explain motor jitter"      --> [Tier 2/3: LAN / Cloud Reasoning]
  • "exit" or "quit"            --> Terminate interactive session
════════════════════════════════════════════════════════════════════════
""")


def main():
    print_banner()

    # Initialize headless mock environment
    actuator = MockActuator(simulated_delay_ms=15.0)
    diagnostics = MockSerialMonitor(simulate_latency_ms=10.0)
    router = HybridRouter(
        actuator=actuator,
        diagnostics=diagnostics,
        lan_ollama_host="http://localhost:11434",
        lan_model="qwen2.5-coder:3b",
        lan_timeout_s=3.5
    )

    print(f"🕹️  Initial Actuator State:  {actuator.get_state_summary()}\n")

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
