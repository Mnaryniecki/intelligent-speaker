"""
Model Context Protocol (MCP) Server for Human-Robot Interaction (HRI).
Provides a standardized JSON-RPC interface exposing robot actuation tools,
live sensor/telemetry resources, and diagnostic prompts over stdio transport.
"""

import sys
import json
import argparse
from pathlib import Path
from typing import Dict, Any, Optional

# Add project root to sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from mcp.server.mcpserver import MCPServer
from src.robot import load_robot, BaseRobot
from src.services import get_speaker_services


def create_mcp_server(robot: BaseRobot) -> MCPServer:
    """Factory to create and configure the Robot HRI MCP Server."""
    server = MCPServer(
        name="Robot-HRI-Server",
        version="1.0.0",
        instructions="Standardized HRI interface for robotic manipulator arm and differential drive mobile platform."
    )

    # =========================================================================
    # 1. MCP TOOLS (Active Actuation & Motion Primitives)
    # =========================================================================

    @server.tool()
    def move_cartesian(x: float, y: float, z: float = 10.0, steps: int = 8, delay_s: float = 0.08) -> str:
        """
        Move robot manipulator arm to target Cartesian coordinates (X, Y, Z in cm) in discrete, observable steps.
        Uses on-device Inverse Kinematics (IK) to compute joint angles.
        Valid workspace bounds: X in [15, 30], Y in [-20, 20], Z in [5, 25].
        """
        res = robot.move_cartesian(x=x, y=y, z=z)
        return res.get("message", f"Moved arm to Cartesian (X={x}, Y={y}, Z={z})")

    @server.tool()
    def set_gripper(state: bool) -> str:
        """
        Actuate the robot end-effector gripper claw.
        Pass state=True to open the claw, state=False to close the claw.
        """
        res = robot.set_digital_pin(channel=0, state=state)
        action_str = "opened" if state else "closed"
        return res.get("message", f"Robot gripper {action_str} successfully.")

    @server.tool()
    def drive(distance_cm: float, angle_deg: float = 0.0, steps: int = 8, delay_s: float = 0.08) -> str:
        """
        Navigate 2-wheel parallel differential drive (|--|) mobile robot.
        Translates linear distance in cm and rotates relative heading angle in degrees.
        """
        res = robot.drive(distance_cm=distance_cm, angle_deg=angle_deg)
        return res.get("message", f"Drove robot {distance_cm}cm, turned {angle_deg}°")

    @server.tool()
    def trace_circle(radius_cm: float = 4.0, steps: int = 10) -> str:
        """
        Generate and execute a circular trajectory path in discrete, observable steps.
        Traces a complete 360-degree circle around current workspace center.
        """
        res = robot.trace_circle(radius_cm=radius_cm, steps=steps)
        return res.get("message", f"Traced circle of radius {radius_cm}cm in {steps} steps.")

    @server.tool()
    def step_servo(channel: int, target_angle: float, step_size: float = 10.0, delay_seconds: float = 0.08) -> str:
        """
        Step an individual PWM/servo joint channel gradually toward target angle with observable pauses.
        """
        res = robot.step_pwm(channel=channel, target=target_angle, step_size=step_size, delay_seconds=delay_seconds)
        return res.get("message", f"Stepped channel {channel} to {target_angle}°")

    @server.tool()
    def set_pwm(channel: int, value: float) -> str:
        """
        Directly set a PWM actuator channel value within physical configured bounds.
        """
        res = robot.set_pwm(channel=channel, value=value)
        return res.get("message", f"Set PWM channel {channel} to {value}")

    @server.tool()
    def emergency_stop() -> str:
        """
        Immediate safety cut: halts all motion, cuts PWM signals, and engages the emergency stop latch.
        """
        res = robot.emergency_stop()
        return res.get("message", "EMERGENCY STOP ACTIVATED: All actuators halted.")

    # =========================================================================
    # 1b. MCP TOOLS (Spotify & Smart Speaker Media Controls)
    # =========================================================================

    services = get_speaker_services()

    @server.tool()
    def play_music(query: str) -> str:
        """
        Play a song, artist, album, or radio on Spotify with structured candidate ranking.
        Examples: 'Warsaw by Eclipse', 'something by kets4eki', '6arelyhuman radio'.
        """
        res = services.media.play(query)
        return res.get("message", f"Playing '{query}' on Spotify.")

    @server.tool()
    def pause_music() -> str:
        """Pause currently playing audio on Spotify."""
        res = services.media.pause()
        return res.get("message", "Paused playback.")

    @server.tool()
    def resume_music() -> str:
        """Resume paused audio on Spotify."""
        res = services.media.resume()
        return res.get("message", "Resumed playback.")

    @server.tool()
    def stop_music() -> str:
        """Stop Spotify audio playback."""
        res = services.media.stop()
        return res.get("message", "Spotify playback stopped.")

    @server.tool()
    def next_track() -> str:
        """Skip to the next song on Spotify."""
        res = services.media.next_track()
        return res.get("message", "Skipped to next track.")

    @server.tool()
    def previous_track() -> str:
        """Return to the previous song on Spotify."""
        res = services.media.previous_track()
        return res.get("message", "Returned to previous track.")

    @server.tool()
    def get_current_song() -> str:
        """
        Retrieve live playback status, active device, and metadata of the currently playing song on Spotify.
        """
        info = services.media.get_current_playback_info()
        return info.get("message", "No music is currently playing.")

    @server.tool()
    def set_volume(level: int) -> str:
        """Set Spotify speaker volume percentage (0 to 100)."""
        res = services.media.set_volume(level)
        return res.get("message", f"Volume set to {level}%.")

    @server.tool()
    def transfer_playback(device: str) -> str:
        """Transfer Spotify playback to a specific device ('cachyos', 'pc', 'tablet', 'phone')."""
        res = services.media.spotify.transfer_playback(device)
        return res.get("message", f"Transferred playback to {device}.")

    @server.tool()
    def play_playlist(playlist_name: str) -> str:
        """Play a specific Spotify playlist by name (e.g. 'Mindless Sing Along')."""
        res = services.media.play_playlist(playlist_name)
        return res.get("message", f"Playing playlist '{playlist_name}'.")

    @server.tool()
    def play_user_favorites(mood: str = "general") -> str:
        """
        Play music tailored to the user's taste profile and mood ('energetic', 'chill', 'general')
        pulled from listening history and top tracks.
        """
        res = services.media.play_user_favorites(mood=mood)
        return res.get("message", f"Playing {mood} music from your favorites.")

    @server.tool()
    def get_listening_history(limit: int = 10) -> str:
        """Retrieve recent tracks and top artists from Spotify taste profile."""
        return services.media.get_taste_summary()

    @server.tool()
    def get_top_tracks(limit: int = 10, time_range: str = "short_term") -> str:
        """Retrieve user's top songs listened to over the month or short term."""
        res = services.media.get_top_tracks(limit=limit, time_range=time_range)
        return res.get("message", "No top tracks found.")

    @server.tool()
    def sync_spotify_taste() -> str:
        """Force synchronization of Spotify listening history and top tracks into local profile."""
        res = services.media.sync_user_taste(force=True)
        return res.get("message", "Synchronized Spotify user taste profile.")

    # =========================================================================
    # 2. MCP RESOURCES (Passive Telemetry & Live Hardware State)
    # =========================================================================

    @server.resource("robot://telemetry")
    def get_telemetry() -> str:
        """
        Read live sensor telemetry snapshot: battery percentage, motor current draw, MCU temperature, and fault status.
        """
        telemetry = robot.get_telemetry()
        return json.dumps(telemetry, indent=2)

    @server.resource("robot://state")
    def get_state() -> str:
        """
        Read full robot state: current Cartesian pose or mobile pose, all joint PWM values, digital pins, and safety latch.
        """
        state = robot.get_state()
        return json.dumps(state, indent=2)

    @server.resource("spotify://playback")
    def get_spotify_playback() -> str:
        """
        Live playback status snapshot: currently playing song, artist, album, device, volume, and playback state.
        """
        info = services.media.get_current_playback_info()
        return json.dumps(info, indent=2)

    @server.resource("spotify://taste")
    def get_spotify_taste() -> str:
        """
        User Spotify taste profile: top artists, top genres, and recent favorite tracks.
        """
        taste = services.media.spotify.load_user_taste_profile()
        return json.dumps(taste, indent=2)

    # =========================================================================
    # 3. MCP PROMPTS (Pre-structured Workflows & Diagnostic Templates)
    # =========================================================================

    @server.prompt()
    def inspect_robot_health() -> str:
        """
        System diagnostics prompt template for evaluating robot health and fault codes.
        """
        telemetry = robot.get_telemetry()
        state = robot.get_state()
        return (
            f"You are a robotic diagnostic supervisor. Examine the current robot state:\n"
            f"- Telemetry: {json.dumps(telemetry)}\n"
            f"- Actuator State: {json.dumps(state)}\n"
            "Report any anomalies, check if battery is sufficient (>20%), verify fault codes, and propose safe action."
        )

    return server


def main():
    parser = argparse.ArgumentParser(description="Autonomous Speaker Robot HRI - MCP Server")
    parser.add_argument("--robot", type=str, default="arm", choices=["arm", "mobile", "default"],
                        help="Robot platform profile to load (arm, mobile, default)")
    args = parser.parse_args()

    # Load configured robot hardware interface
    robot = load_robot(args.robot)
    server = create_mcp_server(robot)

    # Run standard point-to-point stdio transport
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
