"""
Unit & Integration Tests for the 3-Tier Hybrid Router and Mock Abstractions.
Executes headlessly without requiring physical hardware or running servers.
"""

import pytest
from src.schema import QueryContext
from src.robot import load_robot, MockRobot
from src.router.classifier import DeterministicClassifier
from src.router.engine import HybridRouter


def test_deterministic_classifier():
    classifier = DeterministicClassifier()

    # Test servo matching
    m1 = classifier.classify("turn servo 90 degrees")
    assert m1 is not None
    assert m1.intent == "SET_SERVO_ANGLE"
    assert m1.params["angle"] == 90.0

    # Test emergency stop
    m2 = classifier.classify("emergency stop now!")
    assert m2 is not None
    assert m2.intent == "EMERGENCY_STOP"

    # Test health check
    m3 = classifier.classify("how is the battery level?")
    assert m3 is not None
    assert m3.intent == "QUERY_HEALTH"

    # Test complex reasoning query (should not match Tier 1)
    m4 = classifier.classify("explain the difference between brushless and stepper motors")
    assert m4 is None


def test_mock_robot():
    robot = MockRobot({
        "name": "test_robot",
        "hardware": {
            "pwm_channels": {"count": 4, "min_val": 0.0, "max_val": 180.0, "default_val": 90.0},
            "adc_channels": {"count": 2, "max_voltage": 12.6},
            "digital_pins": {"count": 2}
        }
    })

    # Test set_pwm
    res = robot.set_pwm(channel=0, value=45.0)
    assert res["success"] is True
    assert res["current_value"] == 45.0

    # Test out of bounds clamping
    clamp_res = robot.set_pwm(channel=0, value=250.0)
    assert clamp_res["current_value"] == 180.0

    # Test state
    state = robot.get_state()
    assert state["pwm_channels"][0] == 180.0
    assert state["emergency_stop"] is False

    # Test stepping
    step_res = robot.step_pwm(channel=0, target=90.0, step_size=30.0, delay_seconds=0.0)
    assert step_res["success"] is True
    assert step_res["final_value"] == 90.0

    # Test digital pin
    pin_res = robot.set_digital_pin(channel=1, state=True)
    assert pin_res["success"] is True
    assert robot.digital_pins[1] is True

    # Test telemetry & health
    telemetry = robot.get_telemetry()
    assert "battery_voltage" in telemetry
    assert "battery_percent" in telemetry
    assert telemetry["status"] == "NOMINAL"
    assert "battery is at" in robot.get_health_summary().lower()

    # Test fault injection
    robot.inject_fault("0x4B")
    assert "0x4B" in robot.get_health_summary()
    robot.clear_fault()
    assert "0x4B" not in robot.get_health_summary()

    # Test emergency stop
    stop_res = robot.emergency_stop()
    assert stop_res["success"] is True
    assert robot.get_state()["emergency_stop"] is True


def test_load_robot_factory():
    robot_default = load_robot("default")
    assert isinstance(robot_default, MockRobot)
    assert robot_default.pwm_count == 4

    robot_arm = load_robot("arm")
    assert robot_arm.robot_type == "arm"
    assert hasattr(robot_arm, "link1")
    assert hasattr(robot_arm, "link2")

    robot_mobile = load_robot("mobile")
    assert robot_mobile.robot_type == "mobile"
    assert hasattr(robot_mobile, "track_width")


def test_arm_inverse_kinematics():
    arm = load_robot("arm")
    res = arm.move_cartesian(16.0, 12.0)
    assert res["success"] is True
    assert res["robot_type"] == "arm"
    assert arm.cartesian_pose["x"] == 16.0
    assert arm.cartesian_pose["y"] == 12.0
    # Shoulder & elbow PWM channels should be updated with valid angles
    assert 0.0 <= arm.pwm_channels[1] <= 180.0
    assert 0.0 <= arm.pwm_channels[2] <= 180.0

    # Test reach clamping on out-of-workspace target
    unreachable_res = arm.move_cartesian(100.0, 100.0)
    assert unreachable_res["success"] is True
    # Clamped within max reach of link1 (15) + link2 (12) = 27
    clamped_x = unreachable_res["pose"]["x"]
    clamped_y = unreachable_res["pose"]["y"]
    assert (clamped_x**2 + clamped_y**2)**0.5 < 27.0


def test_mobile_differential_drive():
    mobile = load_robot("mobile")
    assert mobile.mobile_pose == {"x": 0.0, "y": 0.0, "theta_deg": 0.0}

    # Turn 90° and drive 50 cm
    res = mobile.drive(distance_cm=50.0, angle_deg=90.0)
    assert res["success"] is True
    assert mobile.mobile_pose["theta_deg"] == 90.0
    assert abs(mobile.mobile_pose["x"]) < 0.1  # cos(90) ~ 0
    assert round(mobile.mobile_pose["y"], 1) == 50.0  # sin(90) = 1

    # Turn back 90° (heading 0°) and drive 20 cm
    res2 = mobile.drive(distance_cm=20.0, angle_deg=-90.0)
    assert mobile.mobile_pose["theta_deg"] == 0.0
    assert round(mobile.mobile_pose["x"], 1) == 20.0
    assert round(mobile.mobile_pose["y"], 1) == 50.0


def test_hybrid_router_tier1_execution():
    robot = load_robot()
    router = HybridRouter(robot=robot)

    # 1. Servo command -> Tier 1 Edge execution
    ctx = router.process_query("move servo to 120 degrees")
    assert ctx.selected_tier == "EDGE"
    assert ctx.routing_reason == "DETERMINISTIC_INTENT"
    assert ctx.execution_success is True
    assert ctx.total_latency_ms < 150.0  # Well within the <150ms budget!
    assert ctx.ram_mb > 0

    # 2. Health check -> Tier 1 Edge execution
    ctx2 = router.process_query("check robot status")
    assert ctx2.selected_tier == "EDGE"
    assert "battery is at" in ctx2.response_text.lower()
    assert ctx2.total_latency_ms < 150.0

    # 3. Emergency stop -> Tier 1 Edge execution
    ctx3 = router.process_query("emergency stop now!")
    assert ctx3.selected_tier == "EDGE"
    assert ctx3.execution_success is True
    assert robot.is_emergency_stopped is True


def test_hybrid_router_fallback():
    robot = load_robot()
    # Point to an unreachable port to test fallback logic
    router = HybridRouter(
        robot=robot,
        lan_ollama_host="http://localhost:99999",
        lan_timeout_s=0.2
    )

    ctx = router.process_query("what is the capital of Poland?")
    assert ctx.selected_tier == "CLOUD"
    assert ctx.routing_reason == "FALLBACK"
    assert ctx.execution_success is True


def test_router_kinematics_tool_execution():
    # Test arm Cartesian execution via router tool executor
    arm = load_robot("arm")
    router_arm = HybridRouter(robot=arm)
    ctx_arm = QueryContext(query_id="TEST_ARM", transcription="reach point x 15 y 10")
    res_arm = router_arm._execute_tool("move_cartesian", {"x": 15.0, "y": 10.0}, ctx_arm)
    assert "Cartesian" in res_arm
    assert arm.cartesian_pose["x"] == 15.0

    # Test mobile differential drive execution via router tool executor
    mobile = load_robot("mobile")
    router_mobile = HybridRouter(robot=mobile)
    ctx_mobile = QueryContext(query_id="TEST_MOBILE", transcription="drive forward 30 cm")
    res_mobile = router_mobile._execute_tool("drive", {"distance_cm": 30.0, "angle_deg": 0.0}, ctx_mobile)
    assert "turned" in res_mobile or "drove" in res_mobile
    assert mobile.mobile_pose["x"] == 30.0


def test_tool_argument_sanitization():
    from src.router.engine import _clean_str_arg, _clean_bool_arg, _clean_int_arg, _clean_float_arg

    # Schema dictionary extraction
    assert _clean_str_arg({"type": "string", "description": "Bohemian Rhapsody"}) == "Bohemian Rhapsody"
    assert _clean_str_arg({"type": "string"}) == ""
    assert _clean_str_arg("Miles Davis") == "Miles Davis"

    # Boolean parsing
    assert _clean_bool_arg({"type": "boolean", "description": "False"}) is False
    assert _clean_bool_arg("false") is False
    assert _clean_bool_arg("true") is True
    assert _clean_bool_arg(True) is True

    # Numeric parsing
    assert _clean_int_arg("80%") == 80
    assert _clean_int_arg({"value": 45}) == 45
    assert _clean_float_arg("15.5 cm") == 15.5
    assert _clean_float_arg({"value": 90.0}) == 90.0


def test_tool_hallucination_gating():
    router = HybridRouter()

    # Conversational prompts must NOT enable tool specs
    assert router._should_enable_tools("This is a test, please give me a long sentence so I can test your capabilities and how fast you generate the voice.") is False
    assert router._should_enable_tools("What is the capital of Poland?") is False
    assert router._should_enable_tools("Why is the sky blue?") is False

    # Action prompts must enable tool specs
    assert router._should_enable_tools("Play Bohemian Rhapsody") is True
    assert router._should_enable_tools("Move arm to 15, 10") is True
    assert router._should_enable_tools("Set timer for 5 minutes") is True

    # Hallucination validation
    assert router._is_tool_call_valid("play_music", {"query": "Test song"}, "give me a sentence") is False
    assert router._is_tool_call_valid("play_music", {"query": "Queen"}, "play Queen on speaker") is True


def test_execute_tool_with_malformed_arguments():
    router = HybridRouter()
    ctx = QueryContext(query_id="TEST_MALFORMED", transcription="test query")

    # Malformed play_music schema dict argument must not raise AttributeError
    res = router._execute_tool(
        "play_music",
        {"query": {"type": "string", "description": "Bohemian Rhapsody"}, "radio": {"type": "boolean", "description": "false"}},
        ctx
    )
    assert "Bohemian Rhapsody" in res

    # Malformed volume argument with formatted text
    res_vol = router._execute_tool("set_volume", {"level": "85%"}, ctx)
    assert "85%" in res_vol


def test_lan_tool_result_feedback_loop(monkeypatch):
    """Ensure Tier 2 LAN feeds actual tool execution results back to the LLM before replying."""
    import ollama
    from src.services.spotify_service import SpotifyService
    from src.services.media import MediaService
    from src.services import SpeakerServices

    calls = []

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def chat(self, **kwargs):
            calls.append(kwargs)
            if len(calls) == 1:
                # Turn 1: model decides to call get_current_song tool
                return {
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {"function": {"name": "get_current_song", "arguments": {}}}
                        ]
                    }
                }
            # Turn 2: verify the actual tool output was fed back to the LLM
            joined = " ".join(m.get("content", "") for m in kwargs.get("messages", []))
            assert "Cold Hard Bitch" in joined
            assert "tools" not in kwargs
            return {
                "message": {
                    "role": "assistant",
                    "content": "No, it is playing Cold Hard Bitch on your PC, not your phone."
                }
            }

    monkeypatch.setattr(ollama, "Client", FakeClient)

    mock_sp = SpotifyService(use_mpris=False)
    media = MediaService(spotify=mock_sp)
    monkeypatch.setattr(
        media,
        "get_current_playback_info",
        lambda: {"is_playing": True, "track": "Cold Hard Bitch", "artist": "Jet", "device": "PC", "status": "PLAYING", "message": "Currently playing 'Cold Hard Bitch' by Jet on PC."}
    )
    router = HybridRouter(services=SpeakerServices(media=media))
    ctx = router.process_query("Is the music playing on my phone?")

    assert len(calls) == 2
    assert ctx.selected_tier == "LAN"
    assert ctx.action_dispatched == "get_current_song"
    assert "Cold Hard Bitch" in ctx.response_text
    assert "not your phone" in ctx.response_text


def test_toggle_lan_reasoning_command_and_routing(monkeypatch):
    """Ensure LAN reasoning can be turned off/on by voice command or tool action and bypasses Tier 2 when off."""
    from src.services.device_control import DeviceControlService
    from src.services import SpeakerServices

    dev = DeviceControlService()
    host_calls = []

    def fake_host_ctrl(enabled, stop_all=False):
        host_calls.append((enabled, stop_all))
        return {"success": True, "enabled": enabled, "stop_all": stop_all, "message": f"host enabled={enabled} stop_all={stop_all}"}

    monkeypatch.setattr(dev, "control_host_reasoning", fake_host_ctrl)
    router = HybridRouter(services=SpeakerServices(device=dev))
    assert router.lan_enabled is True

    # 1. Turn off LAN reasoning (stops Ollama only, keeps Cloud Relay)
    ctx_off = router.process_query("turn off LAN reasoning")
    assert ctx_off.selected_tier == "EDGE"
    assert ctx_off.action_dispatched == "SET_LAN_REASONING"
    assert router.lan_enabled is False
    assert host_calls[-1] == (False, False)

    # 2. Verify reasoning query skips Tier 2 LAN when lan_enabled=False
    lan_called = []
    monkeypatch.setattr(router, "_execute_tier2_lan", lambda q, c: (lan_called.append(q), True)[1])
    monkeypatch.setattr(router, "_execute_tier3_cloud", lambda q, c: (setattr(c, "selected_tier", "CLOUD"), setattr(c, "response_text", "Cloud reply"), True)[2])
    ctx_q = router.process_query("Explain quantum entanglement briefly")
    assert len(lan_called) == 0
    assert ctx_q.selected_tier == "CLOUD"

    # 3. Stop entire host server
    ctx_host_off = router.process_query("stop the host server")
    assert ctx_host_off.selected_tier == "EDGE"
    assert ctx_host_off.action_dispatched == "SET_LAN_REASONING"
    assert host_calls[-1] == (False, True)

    # 4. Turn LAN reasoning back on
    ctx_on = router.process_query("turn on LAN reasoning")
    assert ctx_on.selected_tier == "EDGE"
    assert ctx_on.action_dispatched == "SET_LAN_REASONING"
    assert router.lan_enabled is True
    assert host_calls[-1] == (True, False)
