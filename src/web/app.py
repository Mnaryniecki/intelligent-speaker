"""
FastAPI Web Companion Server for Autonomous Intelligent Speaker.
Exposes REST APIs for browser interaction, query processing, telemetry streams,
and serves the futuristic J.A.R.V.I.S. dual-layer 3D point-cloud orb dashboard.
"""

from pathlib import Path
from typing import Dict, Any, Optional
from fastapi import FastAPI, HTTPException, UploadFile, File
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from pydantic import BaseModel

from ..router.engine import HybridRouter
from ..robot import load_robot
from ..audio.stt import get_whisper_transcriber

app = FastAPI(
    title="Autonomous Intelligent Speaker - Web Companion",
    description="Multi-modal browser interface for HRI, 3-tier routing benchmarks, and Spotify playback.",
    version="1.0.0"
)

# Shared Router instance
STATIC_DIR = Path(__file__).resolve().parent / "static"
router = HybridRouter()


class QueryRequest(BaseModel):
    query: str


class VolumeRequest(BaseModel):
    level: int


@app.get("/")
def get_index():
    """Serves the J.A.R.V.I.S. 3D point cloud dashboard."""
    index_file = STATIC_DIR / "index.html"
    if not index_file.is_file():
        raise HTTPException(status_code=404, detail="index.html not found")
    return FileResponse(index_file)


@app.post("/api/query")
def process_user_query(req: QueryRequest) -> Dict[str, Any]:
    """Processes user voice transcript or textbox query through the 3-Tier Router."""
    text = req.query.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Query cannot be empty.")

    ctx = router.process_query(text)

    return {
        "query": text,
        "response_text": ctx.response_text,
        "selected_tier": ctx.selected_tier,
        "routing_reason": ctx.routing_reason,
        "action_dispatched": ctx.action_dispatched,
        "total_latency_ms": round(ctx.total_latency_ms, 2),
        "routing_latency_ms": round(ctx.routing_latency_ms, 3),
        "inference_latency_ms": round(ctx.inference_latency_ms, 2),
        "state": router.robot.get_state() if router.robot else {},
        "telemetry": router.robot.get_telemetry() if router.robot else {},
        "media": router.services.media.get_status() if router.services else {},
    }


@app.post("/api/query_audio")
async def process_user_audio(file: UploadFile = File(...)) -> Dict[str, Any]:
    """Transcribes client voice audio using local faster-whisper and processes through HybridRouter."""
    audio_bytes = await file.read()
    if not audio_bytes:
        raise HTTPException(status_code=400, detail="Audio payload is empty.")

    transcriber = get_whisper_transcriber()
    transcription = transcriber.transcribe(audio_bytes)
    text = transcription.strip()

    if not text:
        return {
            "query": "",
            "response_text": "I didn't catch that. Please speak again or type in the textbox.",
            "selected_tier": "EDGE",
            "routing_reason": "EMPTY_AUDIO",
            "action_dispatched": None,
            "total_latency_ms": 0.0,
            "routing_latency_ms": 0.0,
            "inference_latency_ms": 0.0,
            "state": router.robot.get_state() if router.robot else {},
            "telemetry": router.robot.get_telemetry() if router.robot else {},
            "media": router.services.media.get_status() if router.services else {},
        }

    ctx = router.process_query(text)

    return {
        "query": text,
        "response_text": ctx.response_text,
        "selected_tier": ctx.selected_tier,
        "routing_reason": ctx.routing_reason,
        "action_dispatched": ctx.action_dispatched,
        "total_latency_ms": round(ctx.total_latency_ms, 2),
        "routing_latency_ms": round(ctx.routing_latency_ms, 3),
        "inference_latency_ms": round(ctx.inference_latency_ms, 2),
        "state": router.robot.get_state() if router.robot else {},
        "telemetry": router.robot.get_telemetry() if router.robot else {},
        "media": router.services.media.get_status() if router.services else {},
    }


@app.post("/api/transcribe")
async def transcribe_audio_endpoint(file: UploadFile = File(...)) -> Dict[str, str]:
    """Transcribes client audio payload to text without routing."""
    audio_bytes = await file.read()
    if not audio_bytes:
        raise HTTPException(status_code=400, detail="Audio payload is empty.")
    transcriber = get_whisper_transcriber()
    text = transcriber.transcribe(audio_bytes)
    return {"text": text.strip()}


@app.get("/api/state")
def get_system_state() -> Dict[str, Any]:
    """Returns current robot kinematics, telemetry, and media playback status."""
    return {
        "robot_type": getattr(router.robot, "robot_type", "generic") if router.robot else "none",
        "state": router.robot.get_state() if router.robot else {},
        "telemetry": router.robot.get_telemetry() if router.robot else {},
        "media": router.services.media.get_status() if router.services else {},
    }


@app.post("/api/media/toggle")
def toggle_media_playback() -> Dict[str, Any]:
    """Toggles playback between PLAYING and PAUSED."""
    status = router.services.media.status
    if status == "PLAYING":
        return router.services.media.pause()
    else:
        return router.services.media.resume()


@app.post("/api/media/volume")
def set_media_volume(req: VolumeRequest) -> Dict[str, Any]:
    """Sets volume level (0-100%)."""
    return router.services.media.set_volume(req.level)


# Mount static assets (CSS, JS, fonts)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
