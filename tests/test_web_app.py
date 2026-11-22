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


def test_post_query_test_and_greetings(client):
    # 'test' must resolve to SYSTEM_PING at EDGE, not music
    res_test = client.post("/api/query", json={"query": "test"})
    assert res_test.status_code == 200
    data_test = res_test.json()
    assert data_test["selected_tier"] == "EDGE"
    assert data_test["action_dispatched"] == "SYSTEM_PING"
    assert "operational" in data_test["response_text"].lower()

    # 'hello' must resolve to SYSTEM_GREETING at EDGE
    res_hello = client.post("/api/query", json={"query": "hello"})
    assert res_hello.status_code == 200
    data_hello = res_hello.json()
    assert data_hello["selected_tier"] == "EDGE"
    assert data_hello["action_dispatched"] == "SYSTEM_GREETING"
    assert "assist" in data_hello["response_text"].lower()


def test_query_audio_endpoint(client, monkeypatch):
    import io

    # Mock transcriber for test isolation
    class MockTranscriber:
        def transcribe(self, audio_data, **kwargs):
            return "what time is it"

    monkeypatch.setattr("src.web.app.get_whisper_transcriber", lambda: MockTranscriber())

    dummy_audio = io.BytesIO(b"RIFF\x24\x00\x00\x00WAVEfmt \x10\x00\x00\x00")
    response = client.post(
        "/api/query_audio",
        files={"file": ("speech.webm", dummy_audio, "audio/webm")}
    )
    assert response.status_code == 200
    data = response.json()
    assert data["query"] == "what time is it"
    assert data["selected_tier"] == "EDGE"
    assert "The time is" in data["response_text"]


def test_query_audio_empty(client, monkeypatch):
    import io

    class MockEmptyTranscriber:
        def transcribe(self, audio_data, **kwargs):
            return ""

    monkeypatch.setattr("src.web.app.get_whisper_transcriber", lambda: MockEmptyTranscriber())

    dummy_audio = io.BytesIO(b"empty")
    response = client.post(
        "/api/query_audio",
        files={"file": ("speech.webm", dummy_audio, "audio/webm")}
    )
    assert response.status_code == 200
    data = response.json()
    assert data["query"] == ""
    assert "didn't catch that" in data["response_text"]


def test_get_tts_endpoint(client, monkeypatch):
    class MockTTS:
        def synthesize_to_wav_bytes(self, text, speaker=None):
            return b"RIFF\x24\x00\x00\x00WAVEfmt \x10\x00\x00\x00data\x00\x00\x00\x00"

    monkeypatch.setattr("src.web.app.get_qwen_tts", lambda: MockTTS())

    response = client.get("/api/tts?text=All+systems+operational")
    assert response.status_code == 200
    assert response.headers["content-type"] == "audio/wav"
    assert "x-tts-latency-ms" in response.headers
    assert response.content.startswith(b"RIFF")


def test_lyrics_parser_and_endpoint(client, monkeypatch):
    from src.services.lyrics_service import parse_lrc_lyrics, LyricsService

    parsed = parse_lrc_lyrics("[00:08.35] Line one\n[00:15.5] Line two\n[01:02.125] Line three")
    assert parsed == [
        {"time_ms": 8350, "text": "Line one"},
        {"time_ms": 15500, "text": "Line two"},
        {"time_ms": 62125, "text": "Line three"},
    ]

    svc = LyricsService()
    monkeypatch.setattr(
        svc,
        "_http_get_json",
        lambda path, params: {
            "trackName": "Test Song",
            "artistName": "Test Artist",
            "syncedLyrics": "[00:01.00] First line\n[00:05.00] Second line",
        },
    )
    monkeypatch.setattr("src.services.lyrics_service.get_lyrics_service", lambda: svc)

    res = client.get("/api/lyrics?track=Test+Song&artist=Test+Artist&duration_s=180")
    assert res.status_code == 200
    data = res.json()
    assert data["found"] is True
    assert data["synced"] is True
    assert len(data["lines"]) == 2
    assert data["lines"][0] == {"time_ms": 1000, "text": "First line"}

