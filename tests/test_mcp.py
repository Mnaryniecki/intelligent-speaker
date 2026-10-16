"""
Unit and Integration Tests for the Robot HRI Model Context Protocol (MCP) Server.
Verifies tool registration, execution, resource retrieval, and kinematics integration.
"""

import json
import pytest
from src.robot import load_robot
from src.mcp_server import create_mcp_server


@pytest.mark.anyio
async def test_mcp_server_arm_tools():
    robot = load_robot("arm")
    server = create_mcp_server(robot)

    # 1. Test move_cartesian tool
    res = await server.call_tool("move_cartesian", {"x": 16.0, "y": 10.0})
    assert not res.is_error
    assert len(res.content) > 0
    assert "Arm reached Cartesian" in res.content[0].text
    assert robot.cartesian_pose["x"] == 16.0
    assert robot.cartesian_pose["y"] == 10.0

    # 2. Test trace_circle tool
    circle_res = await server.call_tool("trace_circle", {"radius_cm": 3.0, "steps": 6})
    assert not circle_res.is_error
    assert "traced circle" in circle_res.content[0].text.lower()

    # 3. Test step_servo tool
    step_res = await server.call_tool("step_servo", {"channel": 0, "target_angle": 120.0, "step_size": 20.0})
    assert not step_res.is_error
    assert "channel 0 stepped" in step_res.content[0].text.lower()

    # 4. Test emergency_stop tool
    estop_res = await server.call_tool("emergency_stop", {})
    assert not estop_res.is_error
    assert "EMERGENCY STOP" in estop_res.content[0].text
    assert robot.is_emergency_stopped is True


@pytest.mark.anyio
async def test_mcp_server_mobile_tools():
    robot = load_robot("mobile")
    server = create_mcp_server(robot)

    # Test drive navigation tool
    drive_res = await server.call_tool("drive", {"distance_cm": 35.0, "angle_deg": 90.0})
    assert not drive_res.is_error
    assert "turned 90.0° and drove 35.0cm" in drive_res.content[0].text
    assert robot.mobile_pose["theta_deg"] == 90.0
    assert round(robot.mobile_pose["y"], 1) == 35.0


@pytest.mark.anyio
async def test_mcp_server_resources():
    robot = load_robot("arm")
    server = create_mcp_server(robot)

    # 1. Read telemetry resource
    telemetry_data = await server.read_resource("robot://telemetry")
    assert len(telemetry_data) > 0
    parsed_tel = json.loads(telemetry_data[0].content)
    assert "battery_percent" in parsed_tel
    assert "motor_current_a" in parsed_tel
    assert "fault_code" in parsed_tel

    # 2. Read state resource
    state_data = await server.read_resource("robot://state")
    assert len(state_data) > 0
    parsed_state = json.loads(state_data[0].content)
    assert "robot_type" in parsed_state
    assert "pose" in parsed_state
    assert "pwm_channels" in parsed_state
