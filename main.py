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
  • "what time is it"           --> [Tier 1: Speaker Clock (<1ms)]
  • "pause music"               --> [Tier 1: Speaker Media (<1ms)]
  • "play some synthwave music" --> [Tier 2: LAN Media Dispatch]
  • "add meeting tomorrow at 10"--> [Tier 2: LAN Calendar Scheduling]
  • "set a timer for 15 minutes"--> [Tier 2: LAN Timer Setting]
  • "turn servo to 90 degrees"  --> [Tier 1: Edge PWM Actuation]
  • "reach coordinate x 16 y 12"--> [Tier 2: Task-Space Inverse Kinematics]
  • "drive forward 40 cm"       --> [Tier 2: Differential Drive Navigation]
  • "check robot status"        --> [Tier 1: Edge Diagnostics]
  • "emergency stop"            --> [Tier 1: Safety E-Stop]
  • "exit" or "quit"            --> Terminate interactive session
════════════════════════════════════════════════════════════════════════
""")


def main():
    parser = argparse.ArgumentParser(description="Autonomous Intelligent Speaker HRI")
    parser.add_argument("--robot", type=str, default="webots", choices=["arm", "mobile", "default", "webots"],
                        help="Robot platform profile to load (arm: 3-DOF manipulator, mobile: 2-wheel differential drive, webots: Franka Panda Webots bridge)")
    parser.add_argument("--gui", action="store_true", help="Launch native 2D desktop Tkinter visualization window")
    parser.add_argument("--web", action="store_true", help="Launch J.A.R.V.I.S. Web Dashboard on http://localhost:8000")
    parser.add_argument("--port", type=int, default=8000, help="Port for Web Dashboard (default: 8000)")
    parser.add_argument("--speak", action="store_true", help="Speak assistant responses out loud using neural voice (Piper / Qwen)")
    parser.add_argument("--voice", action="store_true", help="Continuous hands-free voice loop activated by 'Hey Jarvis' wake-word")
    parser.add_argument("--tier", type=str, default="auto", choices=["auto", "lan", "cloud"],
                        help="Arbitration tier preference (auto: Edge -> LAN -> Cloud fallback, lan: LAN only, cloud: direct Cloud)")
    args = parser.parse_args()

    # Initialize robot interface based on flag
    robot = load_robot(args.robot)
    print_banner(getattr(robot, "robot_type", "generic"))

    router = HybridRouter(robot=robot, tier_preference=args.tier)

    # Launch Web Dashboard if requested
    if args.web:
        import os
        import uvicorn
        os.environ["ROBOT_TYPE"] = args.robot
        import src.web.app as web_app
        web_app.router = router

        # Check for HTTPS SSL certificates for mobile browser microphone access
        ssl_cert = PROJECT_ROOT / "config" / "ssl" / "cert.pem"
        ssl_key = PROJECT_ROOT / "config" / "ssl" / "key.pem"
        https_enabled = ssl_cert.is_file() and ssl_key.is_file()

        if not args.voice:
            if https_enabled:
                import threading
                https_thread = threading.Thread(
                    target=uvicorn.run,
                    args=(web_app.app,),
                    kwargs={"host": "0.0.0.0", "port": 8443, "ssl_certfile": str(ssl_cert), "ssl_keyfile": str(ssl_key), "log_level": "warning"},
                    daemon=True
                )
                https_thread.start()
                print(f"🔒 HTTPS Companion (Device Mic Unlocked) on https://0.0.0.0:8443")
            print(f"🌐 Launching J.A.R.V.I.S. Web Dashboard ({args.robot.upper()}) on http://0.0.0.0:{args.port} (Press Ctrl+C to stop)...")
            uvicorn.run(web_app.app, host="0.0.0.0", port=args.port)
            return
        else:
            import threading
            web_thread = threading.Thread(
                target=uvicorn.run,
                args=(web_app.app,),
                kwargs={"host": "0.0.0.0", "port": args.port, "log_level": "warning"},
                daemon=True
            )
            web_thread.start()
            print(f"🌐 J.A.R.V.I.S. Web Dashboard active on http://0.0.0.0:{args.port}")

            if https_enabled:
                https_thread = threading.Thread(
                    target=uvicorn.run,
                    args=(web_app.app,),
                    kwargs={"host": "0.0.0.0", "port": 8443, "ssl_certfile": str(ssl_cert), "ssl_keyfile": str(ssl_key), "log_level": "warning"},
                    daemon=True
                )
                https_thread.start()
                print(f"🔒 HTTPS Companion (Device Mic Unlocked) on https://0.0.0.0:8443\n")
            else:
                print()

    # Launch GUI viewer if flag is passed
    if args.gui:
        robot.animate_live = True
        viewer = RobotGuiViewer(robot)
        viewer.start()
        print("🖥️  Desktop GUI viewer launched in background thread.\n")

    print(f"🕹️  Initial Robot State:  {robot.get_state_summary()}\n")

    # If --voice is enabled, launch the autonomous hands-free loop
    if args.voice:
        from src.audio.voice_loop import run_voice_loop
        run_voice_loop(router=router, speak=args.speak or True)
        return

    while True:
        try:
            from src.audio.tts import stop_speaking, is_speaking
            user_input = input("🗣️  User Query > ").strip()
            # If previous speech is still playing when user enters new input, stop it immediately
            if is_speaking():
                stop_speaking()

            if not user_input:
                continue

            if user_input.lower() in ("exit", "quit", "q"):
                stop_speaking()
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
            if ctx.response_text:
                print(f"🤖 Response:      \"{ctx.response_text}\"\n")

            if args.speak and ctx.response_text:
                try:
                    from src.audio.tts import get_tts_engine
                    tts = get_tts_engine()
                    print(f"🔊 Synthesizing speech with {getattr(tts, 'model_name', 'TTS')}...")
                    samples, sr = tts.synthesize(ctx.response_text)
                    tts.play(samples, sr, blocking=False)
                except Exception as tts_err:
                    print(f"⚠️ TTS playback warning: {tts_err}")

        except KeyboardInterrupt:
            from src.audio.tts import stop_speaking, is_speaking
            if is_speaking():
                stop_speaking()
                print("\n🛑 Speech stopped.")
                continue
            print("\nSession closed. Exiting...")
            break
        except EOFError:
            print("\nSession closed. Exiting...")
            break
        except Exception as e:
            print(f"❌ Error: {e}")


if __name__ == "__main__":
    main()
