"""
Unit & Integration Tests for the 3-Tier Hybrid Router and Mock Abstractions.
Executes headlessly without requiring physical hardware or running servers.
"""

import pytest
from src.schema import QueryContext
from src.actuators.mock_actuator import MockActuator
from src.diagnostics.mock_serial import MockSerialMonitor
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


def test_mock_actuator():
    actuator = MockActuator(simulated_delay_ms=5.0)
    res = actuator.set_servo_angle(channel=0, angle=45.0)
    assert res["success"] is True
    assert res["current_angle"] == 45.0

    state = actuator.get_state()
    assert state["channels"][0] == 45.0
    assert state["emergency_stop"] is False

    stop_res = actuator.emergency_stop()
    assert stop_res["success"] is True
    assert actuator.get_state()["emergency_stop"] is True


def test_mock_diagnostics():
    diag = MockSerialMonitor(simulate_latency_ms=5.0)
    telemetry = diag.read_telemetry()
    assert "battery_voltage" in telemetry
    assert "battery_percent" in telemetry
    assert telemetry["status"] == "NOMINAL"

    summary = diag.get_health_summary()
    assert "battery is at" in summary.lower()

    # Fault injection test
    diag.inject_fault("0x4B")
    fault_summary = diag.get_health_summary()
    assert "0x4B" in fault_summary


def test_hybrid_router_tier1_execution():
    actuator = MockActuator(simulated_delay_ms=10.0)
    diagnostics = MockSerialMonitor(simulate_latency_ms=10.0)
    router = HybridRouter(actuator=actuator, diagnostics=diagnostics)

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


def test_hybrid_router_fallback():
    actuator = MockActuator(simulated_delay_ms=0.0)
    diagnostics = MockSerialMonitor(simulate_latency_ms=0.0)
    # Point to an unreachable port to test fallback logic
    router = HybridRouter(
        actuator=actuator,
        diagnostics=diagnostics,
        lan_ollama_host="http://localhost:99999",
        lan_timeout_s=0.2
    )

    ctx = router.process_query("what is the capital of Poland?")
    assert ctx.selected_tier == "CLOUD"
    assert ctx.routing_reason == "FALLBACK"
    assert ctx.execution_success is True
