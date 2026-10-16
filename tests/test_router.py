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
    robot = load_robot()
    assert isinstance(robot, MockRobot)
    assert robot.pwm_count == 4
    assert robot.adc_count == 2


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
