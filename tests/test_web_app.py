"""
Unit & Integration Tests for the FastAPI Web Companion App.
Tests endpoints headlessly using FastAPI TestClient:
- Root HTML serving
- System state query
- Query execution and routing JSON
- Media playback toggle and volume adjustment
"""

import pytest
from fastapi.testclient import TestClient
from src.web.app import app


@pytest.fixture
def client():
    return TestClient(app)


def test_get_index(client):
    response = client.get("/")
    assert response.status_code == 200
    assert "J.A.R.V.I.S." in response.text
    assert "canvas-container" in response.text


def test_get_system_state(client):
    response = client.get("/api/state")
    assert response.status_code == 200
    data = response.json()
    assert "state" in data
    assert "telemetry" in data
    assert "media" in data
    assert "robot_type" in data


def test_post_query(client):
    # Test Tier 1 Edge fast path
    response = client.post("/api/query", json={"query": "what time is it"})
    assert response.status_code == 200
    data = response.json()
    assert data["query"] == "what time is it"
    assert data["selected_tier"] == "EDGE"
    assert "The time is" in data["response_text"]
    assert "total_latency_ms" in data
    assert data["total_latency_ms"] < 20.0


def test_media_controls(client):
    # Toggle playback
    res_toggle = client.post("/api/media/toggle")
    assert res_toggle.status_code == 200
    assert res_toggle.json()["success"] is True

    # Adjust volume
    res_vol = client.post("/api/media/volume", json={"level": 82})
    assert res_vol.status_code == 200
    assert res_vol.json()["success"] is True
    assert res_vol.json()["volume"] == 82
