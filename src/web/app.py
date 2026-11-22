"""
FastAPI Web Companion Server for Autonomous Intelligent Speaker.
Exposes REST APIs for browser interaction, query processing, telemetry streams,
and serves the futuristic J.A.R.V.I.S. dual-layer 3D point-cloud orb dashboard.
"""

import time
import threading
import urllib.parse
from pathlib import Path
from typing import Dict, Any, Optional
from fastapi import FastAPI, HTTPException, UploadFile, File, Query
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, Response
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from ..router.engine import HybridRouter
from ..robot import load_robot
from ..audio.stt import get_whisper_transcriber
from ..audio.tts import get_qwen_tts, get_tts_engine, get_audio_output, set_audio_output
from ..audio.aec import calibrate_audio_delay, load_aec_calibration

app = FastAPI(
    title="Autonomous Intelligent Speaker - Web Companion",
    description="Multi-modal browser interface for HRI, 3-tier routing benchmarks, and Spotify playback.",
    version="1.0.0"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=[
        "X-TTS-Latency-Ms",
        "X-TTS-Audio-Duration-S",
        "X-TTS-Model",
        "X-TTS-Effect",
        "X-TTS-Size-Bytes",
        "X-TTS-Size-Pct",
        "X-TTS-Format"
    ],
)


@app.middleware("http")
async def add_no_cache_headers(request, call_next):
    response = await call_next(request)
    if request.url.path.startswith("/static") or request.url.path == "/" or request.url.path.startswith("/api/tts"):
        response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
    return response

# Shared Router instance
import os
import threading
_query_lock = threading.Lock()

STATIC_DIR = Path(__file__).resolve().parent / "static"
robot_name = os.getenv("ROBOT_TYPE", "webots")
try:
    _robot = load_robot(robot_name)
    router = HybridRouter(robot=_robot)
except Exception:
    router = HybridRouter()


class QueryRequest(BaseModel):
    query: str


class VolumeRequest(BaseModel):
    level: int


class LanReasoningRequest(BaseModel):
    enabled: bool
    stop_all: bool = False


class AudioOutputRequest(BaseModel):
    target: str


class AudioCalibrateRequest(BaseModel):
    target: Optional[str] = None


class LanguageRequest(BaseModel):
    language: str
    auto_install: bool = True
    force: bool = False


class CameraTiltRequest(BaseModel):
    degrees: Optional[int] = None
    delta: Optional[int] = None


class CameraTrackingRequest(BaseModel):
    enabled: bool = True


class WebcamModeRequest(BaseModel):
    mode: str = "raw"


class PersonaUpdateRequest(BaseModel):
    target: str = "agent"  # "agent" or "soul"
    content: str
    mode: str = "append"
    section: Optional[str] = None


class SleepModeRequest(BaseModel):
    sleep: bool = True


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

    with _query_lock:
        ctx = router.process_query(text)

    if isinstance(ctx.metadata, dict) and ctx.metadata.get("post_speech_action"):
        threading.Thread(
            target=router.run_post_speech_action,
            args=(ctx, 2.5),
            daemon=True,
        ).start()

    return {
        "query": text,
        "response_text": ctx.response_text,
        "selected_tier": ctx.selected_tier,
        "routing_reason": ctx.routing_reason,
        "action_dispatched": ctx.action_dispatched,
        "total_latency_ms": round(ctx.total_latency_ms, 2),
        "routing_latency_ms": round(ctx.routing_latency_ms, 3),
        "inference_latency_ms": round(ctx.inference_latency_ms, 2),
        "audio_url": f"/api/tts?text={urllib.parse.quote(ctx.response_text)}",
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
            "audio_url": None,
            "state": router.robot.get_state() if router.robot else {},
            "telemetry": router.robot.get_telemetry() if router.robot else {},
            "media": router.services.media.get_status() if router.services else {},
        }

    with _query_lock:
        ctx = router.process_query(text)

    if isinstance(ctx.metadata, dict) and ctx.metadata.get("post_speech_action"):
        threading.Thread(
            target=router.run_post_speech_action,
            args=(ctx, 2.5),
            daemon=True,
        ).start()

    return {
        "query": text,
        "response_text": ctx.response_text,
        "selected_tier": ctx.selected_tier,
        "routing_reason": ctx.routing_reason,
        "action_dispatched": ctx.action_dispatched,
        "total_latency_ms": round(ctx.total_latency_ms, 2),
        "routing_latency_ms": round(ctx.routing_latency_ms, 3),
        "inference_latency_ms": round(ctx.inference_latency_ms, 2),
        "audio_url": f"/api/tts?text={urllib.parse.quote(ctx.response_text)}",
        "state": router.robot.get_state() if router.robot else {},
        "telemetry": router.robot.get_telemetry() if router.robot else {},
        "media": router.services.media.get_status() if router.services else {},
    }


@app.get("/api/tts")
def generate_speech_endpoint(
    text: str = Query(..., description="Text to synthesize with neural TTS"),
    speaker: Optional[str] = Query(None, description="Optional neural speaker identity"),
    effect: Optional[str] = Query(None, description="Optional DSP effect ('radio', 'robot', 'studio', 'none')"),
    size_pct: Optional[float] = Query(None, description="Target audio file size as % of original (10 to 100)"),
    compression_pct: Optional[float] = Query(None, description="Alias for size_pct")
):
    """Synthesizes text using configured neural TTS engine (Piper or Qwen) and streams back PCM WAV or compressed audio."""
    clean_text = text.strip()
    if not clean_text:
        raise HTTPException(status_code=400, detail="Text cannot be empty.")

    target_pct = size_pct if size_pct is not None else compression_pct
    t0 = time.perf_counter()
    tts = get_tts_engine()
    wav_bytes = tts.synthesize_to_wav_bytes(clean_text, speaker=speaker, effect=effect, size_pct=target_pct)
    tts_latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    if not wav_bytes:
        raise HTTPException(status_code=500, detail="TTS synthesis produced empty audio.")

    # Determine media type dynamically (WAV vs MP3)
    media_type = "audio/wav"
    fmt = "wav"
    if wav_bytes.startswith(b"ID3") or (len(wav_bytes) > 2 and wav_bytes[0] == 0xFF and (wav_bytes[1] & 0xE0) == 0xE0):
        media_type = "audio/mpeg"
        fmt = "mp3"
    elif not wav_bytes.startswith(b"RIFF") and target_pct is not None and float(target_pct) < 98.0:
        media_type = "audio/mpeg"
        fmt = "mp3"

    sr = getattr(tts, "sample_rate", 22050)
    audio_duration_s = round(len(wav_bytes) / (sr * 2), 2)
    headers = {
        "X-TTS-Latency-Ms": str(tts_latency_ms),
        "X-TTS-Audio-Duration-S": str(audio_duration_s),
        "X-TTS-Model": getattr(tts, "model_name", "piper"),
        "X-TTS-Effect": effect or getattr(tts, "dsp_effect", "none"),
        "X-TTS-Size-Bytes": str(len(wav_bytes)),
        "X-TTS-Size-Pct": str(target_pct if target_pct is not None else 100.0),
        "X-TTS-Format": fmt
    }
    return Response(content=wav_bytes, media_type=media_type, headers=headers)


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
        "vision": router.services.vision.get_scene() if (router.services and hasattr(router.services, "vision")) else {"online": False},
        "voice_state": getattr(router, "voice_state", "IDLE"),
        "sleeping": bool(getattr(router, "is_sleeping", False)),
        "mic_telemetry": getattr(router, "mic_telemetry", {}),
        "lan_enabled": getattr(router, "lan_enabled", True),
        "audio_output": get_audio_output(),
        "active_language": (lambda: __import__("src.services.language_manager", fromlist=["get_language_manager"]).get_language_manager().get_active_language())(),
        "aec_calibration": load_aec_calibration(),
        "last_query": getattr(router, "last_query_text", ""),
        "last_response": getattr(router, "last_response_text", ""),
        "last_tier": getattr(router, "last_tier", "EDGE"),
        "last_latency_ms": getattr(router, "last_latency_ms", 0.0),
        "last_routing_latency_ms": getattr(router, "last_routing_latency_ms", 0.0),
        "last_inference_latency_ms": getattr(router, "last_inference_latency_ms", 0.0),
    }


@app.post("/api/media/toggle")
def toggle_media_playback() -> Dict[str, Any]:
    """Toggles playback between PLAYING and PAUSED."""
    status = router.services.media.status
    if status == "PLAYING":
        return router.services.media.pause()
    else:
        return router.services.media.resume()


@app.post("/api/media/next")
def next_media_track() -> Dict[str, Any]:
    """Skips to the next track."""
    return router.services.media.next_track()


@app.post("/api/media/prev")
def prev_media_track() -> Dict[str, Any]:
    """Returns to the previous track."""
    return router.services.media.previous_track()


@app.get("/api/lyrics")
def get_media_lyrics(
    track: str = Query(..., description="Track title"),
    artist: str = Query("", description="Artist name"),
    duration_s: Optional[float] = Query(None, description="Optional track duration in seconds"),
) -> Dict[str, Any]:
    """Fetches cached time-synced (or plain) song lyrics from LRCLIB for the HUD lyrics panel."""
    from ..services.lyrics_service import get_lyrics_service
    return get_lyrics_service().get_lyrics(track=track, artist=artist, duration_s=duration_s)


@app.post("/api/media/volume")
def set_media_volume(req: VolumeRequest) -> Dict[str, Any]:
    """Sets volume level (0-100%)."""
    return router.services.media.set_volume(req.level)


@app.post("/api/router/lan")
def set_lan_reasoning_endpoint(req: LanReasoningRequest) -> Dict[str, Any]:
    """Enables or disables Tier 2 LAN reasoning (Ollama) and optionally stops the workstation host server."""
    return router.set_lan_reasoning(enabled=req.enabled, stop_all=req.stop_all)


@app.post("/api/system/sleep")
def set_sleep_mode_endpoint(req: SleepModeRequest) -> Dict[str, Any]:
    """Enters low-power Sleep Mode (stopping Host PC & auxiliary Pi services) or wakes up and spins all services back up."""
    if req.sleep:
        return router.enter_sleep_mode()
    return router.wake_from_sleep_mode()


@app.get("/api/tuning")
def get_tuning_config_endpoint() -> Dict[str, Any]:
    """Returns J.A.R.V.I.S.'s current fine-tuning configuration from `config/tuning.yaml` (read-only)."""
    from ..services.tuning_config import get_tuning_config
    return get_tuning_config().get_all()


@app.post("/api/audio/output")
def set_audio_output_endpoint(req: AudioOutputRequest) -> Dict[str, Any]:
    """Switches hardware audio output between 'speaker' (I2S MAX98357A) and 'tv' (HDMI)."""
    return set_audio_output(req.target)


@app.post("/api/audio/calibrate")
def calibrate_audio_delay_endpoint(req: Optional[AudioCalibrateRequest] = None) -> Dict[str, Any]:
    """Runs active chirp calibration to measure exact acoustic round-trip delay for AEC."""
    target = req.target if req else None
    return calibrate_audio_delay(output_target=target)


@app.get("/api/languages")
def list_languages_endpoint() -> Dict[str, Any]:
    """Lists available and installed J.A.R.V.I.S. language packs."""
    from ..services.language_manager import get_language_manager
    mgr = get_language_manager()
    return {"active": mgr.get_active_language(), "languages": mgr.list_languages()}


@app.post("/api/languages/install")
def install_language_endpoint(req: LanguageRequest) -> Dict[str, Any]:
    """Downloads and installs a Piper ONNX voice pack for the requested language."""
    from ..services.language_manager import get_language_manager
    return get_language_manager().install_language(req.language, force=req.force)


@app.post("/api/languages/select")
def select_language_endpoint(req: LanguageRequest) -> Dict[str, Any]:
    """Switches active STT, Piper TTS, and LLM language live (auto-installing if enabled)."""
    from ..services.language_manager import get_language_manager
    return get_language_manager().set_active_language(req.language, auto_install=req.auto_install)


@app.get("/api/vision/scene")
def get_vision_scene_endpoint() -> Dict[str, Any]:
    """Returns live Kinect 3D object detection scene and room calibration state."""
    return router.services.vision.get_scene(force=True)


@app.get("/api/vision/snapshot.jpg")
def get_vision_snapshot_endpoint(raw: bool = False):
    """Proxies latest annotated (or raw) Kinect RGB JPEG from the workstation bridge."""
    data = router.services.vision.fetch_snapshot_bytes(raw=raw, depth=False)
    if not data:
        raise HTTPException(status_code=503, detail="Kinect vision bridge offline")
    return Response(content=data, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@app.get("/api/vision/depth.jpg")
def get_vision_depth_endpoint():
    """Proxies latest colorized Kinect 3D depth JPEG from the workstation bridge."""
    data = router.services.vision.fetch_snapshot_bytes(raw=False, depth=True)
    if not data:
        raise HTTPException(status_code=503, detail="Kinect vision bridge offline")
    return Response(content=data, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@app.post("/api/vision/tilt")
def tilt_vision_camera_endpoint(req: CameraTiltRequest) -> Dict[str, Any]:
    """Physically tilts the Kinect motor (-30..+30 deg or relative delta)."""
    return router.services.vision.tilt_camera(degrees=req.degrees, delta=req.delta)


@app.post("/api/vision/calibrate_room")
def calibrate_vision_room_endpoint() -> Dict[str, Any]:
    """Captures a multi-frame Kinect 3D room depth baseline & static furniture map."""
    return router.services.vision.calibrate_room()


@app.post("/api/vision/reset_room")
def reset_vision_room_endpoint() -> Dict[str, Any]:
    """Clears the persisted Kinect 3D room calibration."""
    return router.services.vision.reset_room_calibration()


@app.post("/api/vision/find_person")
def find_vision_person_endpoint() -> Dict[str, Any]:
    """Sweeps the Kinect tilt motor vertically to find and center on a person."""
    return router.services.vision.find_person(enable_tracking=False)


@app.post("/api/vision/tracking")
def set_vision_tracking_endpoint(req: CameraTrackingRequest) -> Dict[str, Any]:
    """Enables or disables continuous Insta360-style motorized person auto-tracking."""
    return router.services.vision.set_tracking(enabled=req.enabled)


@app.post("/api/vision/webcam")
def set_vision_webcam_mode_endpoint(req: WebcamModeRequest) -> Dict[str, Any]:
    """Switches the workstation V4L2 virtual webcam (/dev/video0) mode ('raw', 'hud', or 'depth')."""
    return router.services.vision.set_webcam_mode(mode=req.mode)


@app.get("/api/persona")
def get_persona_files_endpoint() -> Dict[str, Any]:
    """Returns J.A.R.V.I.S.'s current AGENT.md and SOUL.md contents."""
    from ..services.persona_manager import get_persona_manager
    mgr = get_persona_manager()
    return {"agent": mgr.read_file("agent"), "soul": mgr.read_file("soul")}


@app.post("/api/persona")
def update_persona_file_endpoint(req: PersonaUpdateRequest) -> Dict[str, Any]:
    """Updates J.A.R.V.I.S.'s AGENT.md or SOUL.md file ('append' or 'replace')."""
    from ..services.persona_manager import get_persona_manager
    return get_persona_manager().update_file(
        target=req.target,
        content=req.content,
        mode=req.mode,
        section=req.section,
    )


# Mount static assets (CSS, JS, fonts)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
