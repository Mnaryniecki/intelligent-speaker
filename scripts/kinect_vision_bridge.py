#!/usr/bin/env python3
"""
Continuous 3D RGB-D Vision & Object Recognition Bridge for Microsoft Kinect v1 (libfreenect_sync).
Runs on the CUDA workstation (RTX 3060) and serves real-time YOLO11 object detections fused with
hardware-registered Kinect metric depth (X, Y, Z in cm) over LAN HTTP (:9091) to J.A.R.V.I.S.

Endpoints:
  GET  /health            -> Bridge & Kinect health telemetry
  GET  /scene             -> Live detected objects with 3D metric coordinates & room summary
  GET  /snapshot.jpg      -> Latest annotated HUD frame (?raw=1 for clean RGB)
  GET  /depth.jpg         -> Latest colorized 3D depth map
  GET  /stream.mjpg       -> Live MJPEG video stream (?mode=depth for depth stream)
  POST /tilt              -> Motorized Kinect tilt {"degrees": -30..30} or {"delta": -10..10}
  POST /led               -> Kinect LED {"mode": "off"|"green"|"red"|"yellow"|"blink_green"}
  POST /calibrate_room    -> Captures multi-frame 3D room depth baseline & static furniture map
  POST /reset_room        -> Clears persisted room calibration baseline
"""

from __future__ import annotations

import argparse
import ctypes
import json
import logging
import math
import os
import signal
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse

import cv2
import numpy as np

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("kinect_vision_bridge")

# Kinect v1 640x480 calibrated pinhole intrinsics
KINECT_W = 640
KINECT_H = 480
KINECT_FX = 594.21
KINECT_FY = 591.04
KINECT_CX = 320.0
KINECT_CY = 240.0

# libfreenect enums
FREENECT_VIDEO_RGB = 0
FREENECT_DEPTH_REGISTERED = 4

LED_MODES = {
    "off": 0,
    "green": 1,
    "red": 2,
    "yellow": 3,
    "blink_green": 4,
    "blink_red_yellow": 6,
}


class KinectSyncDriver:
    """Zero-compile ctypes wrapper around /usr/lib/libfreenect_sync.so."""

    def __init__(self, device_index: int = 0):
        self.device_index = int(device_index)
        self._lib = self._load_lib()
        self._lock = threading.Lock()
        self.tilt_deg: int = 0

    @staticmethod
    def _load_lib() -> ctypes.CDLL:
        for cand in (
            "/usr/lib/libfreenect_sync.so",
            "/usr/lib/x86_64-linux-gnu/libfreenect_sync.so",
            "libfreenect_sync.so.0",
            "libfreenect_sync.so",
        ):
            try:
                lib = ctypes.CDLL(cand)
                lib.freenect_sync_get_video.argtypes = [
                    ctypes.POINTER(ctypes.c_void_p),
                    ctypes.POINTER(ctypes.c_uint32),
                    ctypes.c_int,
                    ctypes.c_int,
                ]
                lib.freenect_sync_get_video.restype = ctypes.c_int

                lib.freenect_sync_get_depth.argtypes = [
                    ctypes.POINTER(ctypes.c_void_p),
                    ctypes.POINTER(ctypes.c_uint32),
                    ctypes.c_int,
                    ctypes.c_int,
                ]
                lib.freenect_sync_get_depth.restype = ctypes.c_int

                lib.freenect_sync_set_tilt_degs.argtypes = [ctypes.c_int, ctypes.c_int]
                lib.freenect_sync_set_tilt_degs.restype = ctypes.c_int

                lib.freenect_sync_set_led.argtypes = [ctypes.c_int, ctypes.c_int]
                lib.freenect_sync_set_led.restype = ctypes.c_int

                lib.freenect_sync_stop.argtypes = []
                lib.freenect_sync_stop.restype = None
                return lib
            except OSError:
                continue
        raise RuntimeError("libfreenect_sync.so not found on system")

    def grab_rgbd(self) -> Tuple[Optional[np.ndarray], Optional[np.ndarray]]:
        """Returns (rgb_640x480_uint8, depth_mm_640x480_uint16) copies."""
        with self._lock:
            vid_ptr = ctypes.c_void_p()
            vid_ts = ctypes.c_uint32()
            rc_v = self._lib.freenect_sync_get_video(
                ctypes.byref(vid_ptr), ctypes.byref(vid_ts), self.device_index, FREENECT_VIDEO_RGB
            )
            rgb = None
            if rc_v == 0 and vid_ptr.value:
                arr_v = np.ctypeslib.as_array(
                    (ctypes.c_uint8 * (KINECT_H * KINECT_W * 3)).from_address(vid_ptr.value)
                ).reshape((KINECT_H, KINECT_W, 3))
                rgb = arr_v.copy()

            dep_ptr = ctypes.c_void_p()
            dep_ts = ctypes.c_uint32()
            rc_d = self._lib.freenect_sync_get_depth(
                ctypes.byref(dep_ptr), ctypes.byref(dep_ts), self.device_index, FREENECT_DEPTH_REGISTERED
            )
            depth = None
            if rc_d == 0 and dep_ptr.value:
                arr_d = np.ctypeslib.as_array(
                    (ctypes.c_uint16 * (KINECT_H * KINECT_W)).from_address(dep_ptr.value)
                ).reshape((KINECT_H, KINECT_W))
                depth = arr_d.copy()

            return rgb, depth

    def set_tilt(self, degrees: int) -> int:
        clamped = max(-30, min(30, int(degrees)))
        with self._lock:
            self._lib.freenect_sync_set_tilt_degs(clamped, self.device_index)
            self.tilt_deg = clamped
        return clamped

    def set_led(self, mode: str) -> str:
        norm = str(mode or "green").strip().lower()
        code = LED_MODES.get(norm, 1)
        with self._lock:
            self._lib.freenect_sync_set_led(code, self.device_index)
        return norm

    def stop(self) -> None:
        with self._lock:
            try:
                self._lib.freenect_sync_stop()
            except Exception:
                pass


def project_bbox_to_3d(
    bbox: Tuple[int, int, int, int],
    depth_mm: Optional[np.ndarray],
    tilt_deg: float = 0.0,
    baseline_depth_mm: Optional[np.ndarray] = None,
) -> Dict[str, Any]:
    """
    Computes robust 3D metric coordinates (cm), gravity-leveled room coordinates,
    horizontal sector, and foreground/new-object flag against the calibrated room baseline.
    """
    x1, y1, x2, y2 = bbox
    cx = 0.5 * (x1 + x2)
    cy = 0.5 * (y1 + y2)

    # Horizontal sector relative to camera center
    rel_x = (cx - KINECT_CX) / KINECT_CX
    if rel_x < -0.38:
        sector = "left"
    elif rel_x < -0.14:
        sector = "center-left"
    elif rel_x <= 0.14:
        sector = "center"
    elif rel_x <= 0.38:
        sector = "center-right"
    else:
        sector = "right"

    if depth_mm is None:
        return {
            "distance_cm": None,
            "x_cm": None,
            "y_cm": None,
            "z_cm": None,
            "room_forward_cm": None,
            "room_height_cm": None,
            "is_new": None,
            "sector": sector,
        }

    # Sample the interior 45% of the bbox to avoid background pixels at corners
    bw = max(4, x2 - x1)
    bh = max(4, y2 - y1)
    px1 = max(0, min(KINECT_W - 1, int(cx - bw * 0.22)))
    px2 = max(px1 + 1, min(KINECT_W, int(cx + bw * 0.22)))
    py1 = max(0, min(KINECT_H - 1, int(cy - bh * 0.22)))
    py2 = max(py1 + 1, min(KINECT_H, int(cy + bh * 0.22)))

    patch = depth_mm[py1:py2, px1:px2]
    valid = patch[(patch >= 350) & (patch <= 6000)]
    if valid.size == 0:
        # Widen slightly to full box if center had IR shadow
        patch_full = depth_mm[max(0, y1):min(KINECT_H, y2), max(0, x1):min(KINECT_W, x2)]
        valid = patch_full[(patch_full >= 350) & (patch_full <= 6000)]
    if valid.size == 0:
        return {
            "distance_cm": None,
            "x_cm": None,
            "y_cm": None,
            "z_cm": None,
            "room_forward_cm": None,
            "room_height_cm": None,
            "is_new": None,
            "sector": sector,
        }

    # 35th percentile favors foreground object over background bleed-through
    z_mm = float(np.percentile(valid, 35))
    z_cm = z_mm / 10.0
    x_cm = ((cx - KINECT_CX) * z_cm) / KINECT_FX
    y_cm = ((KINECT_CY - cy) * z_cm) / KINECT_FY
    dist_cm = math.sqrt(x_cm * x_cm + y_cm * y_cm + z_cm * z_cm)

    # Rotate camera (y_cm, z_cm) by calibrated pitch angle into gravity-leveled room frame
    rad = math.radians(float(tilt_deg))
    cos_t = math.cos(rad)
    sin_t = math.sin(rad)
    room_forward_cm = z_cm * cos_t - y_cm * sin_t
    room_height_cm = z_cm * sin_t + y_cm * cos_t

    # Compare against calibrated empty-room depth baseline to flag foreground / new objects
    is_new: Optional[bool] = None
    if baseline_depth_mm is not None and baseline_depth_mm.shape == depth_mm.shape:
        base_patch = baseline_depth_mm[py1:py2, px1:px2]
        base_valid = base_patch[(base_patch >= 350) & (base_patch <= 6000)]
        if base_valid.size >= 8:
            base_mm = float(np.median(base_valid))
            # Object is at least 18 cm closer than the calibrated static room background
            is_new = bool((base_mm - z_mm) >= 180.0)
        else:
            # Previously empty / out-of-range IR zone now occupied
            is_new = True

    return {
        "distance_cm": round(dist_cm, 1),
        "x_cm": round(x_cm, 1),
        "y_cm": round(y_cm, 1),
        "z_cm": round(z_cm, 1),
        "room_forward_cm": round(room_forward_cm, 1),
        "room_height_cm": round(room_height_cm, 1),
        "is_new": is_new,
        "sector": sector,
    }


def render_hud_annotated_bgr(
    rgb: np.ndarray,
    objects: List[Dict[str, Any]],
    fps: float,
    tilt_deg: int,
    room_calibrated: bool = False,
) -> np.ndarray:
    """Draws sleek cyan J.A.R.V.I.S. corner-bracket detections and distance overlays on the RGB frame."""
    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    cyan = (255, 240, 0)      # #00f0ff in BGR
    amber = (0, 179, 255)     # #ffb300 in BGR
    neon_green = (136, 255, 0)  # #00ff88 in BGR (new foreground object)
    dark_bg = (22, 16, 8)

    for obj in objects:
        x1, y1, x2, y2 = [int(v) for v in obj["bbox"]]
        is_new = obj.get("is_new") is True
        color = amber if obj["label"] == "person" else (neon_green if is_new else cyan)
        # Thin box + bold sci-fi corner brackets
        cv2.rectangle(bgr, (x1, y1), (x2, y2), color, 1, cv2.LINE_AA)
        cl = max(8, min(22, (x2 - x1) // 5, (y2 - y1) // 5))
        for (px, py, dx, dy) in (
            (x1, y1, 1, 1),
            (x2, y1, -1, 1),
            (x1, y2, 1, -1),
            (x2, y2, -1, -1),
        ):
            cv2.line(bgr, (px, py), (px + dx * cl, py), color, 2, cv2.LINE_AA)
            cv2.line(bgr, (px, py), (px, py + dy * cl), color, 2, cv2.LINE_AA)

        dist_cm = obj.get("distance_cm")
        dist_txt = f" | {dist_cm / 100.0:.2f}m" if isinstance(dist_cm, (int, float)) else ""
        new_txt = " [NEW]" if is_new else ""
        tag = f"{obj['label'].upper()} {int(obj['confidence'] * 100)}%{dist_txt}{new_txt}"
        (tw, th), _ = cv2.getTextSize(tag, cv2.FONT_HERSHEY_SIMPLEX, 0.46, 1)
        ty = max(th + 8, y1 - 4)
        cv2.rectangle(bgr, (x1, ty - th - 6), (x1 + tw + 10, ty + 2), dark_bg, -1)
        cv2.rectangle(bgr, (x1, ty - th - 6), (x1 + tw + 10, ty + 2), color, 1)
        cv2.putText(bgr, tag, (x1 + 5, ty - 2), cv2.FONT_HERSHEY_SIMPLEX, 0.46, (255, 255, 255), 1, cv2.LINE_AA)

    # Top HUD strip
    overlay = bgr.copy()
    cv2.rectangle(overlay, (0, 0), (KINECT_W, 24), (18, 12, 6), -1)
    cv2.addWeighted(overlay, 0.72, bgr, 0.28, 0, bgr)
    cal_tag = "ROOM CAL" if room_calibrated else "UNCAL"
    hud_txt = f"KINECT 3D VISION  |  {fps:4.1f} FPS  |  {cal_tag}  |  TILT {tilt_deg:+d}  |  OBJ: {len(objects)}"
    cv2.putText(bgr, hud_txt, (10, 16), cv2.FONT_HERSHEY_SIMPLEX, 0.42, cyan, 1, cv2.LINE_AA)
    return bgr


def render_depth_colormap_bgr(depth_mm: Optional[np.ndarray]) -> np.ndarray:
    """Colorizes 11-bit metric depth (0.4m - 4.5m) into a glowing heatmap."""
    if depth_mm is None:
        return np.zeros((KINECT_H, KINECT_W, 3), dtype=np.uint8)
    valid = (depth_mm >= 350) & (depth_mm <= 4500)
    norm = np.zeros_like(depth_mm, dtype=np.uint8)
    # Closer objects brighter/warmer
    scaled = np.clip((4500.0 - depth_mm.astype(np.float32)) / (4500.0 - 350.0) * 255.0, 0, 255).astype(np.uint8)
    norm[valid] = scaled[valid]
    colored = cv2.applyColorMap(norm, cv2.COLORMAP_TURBO)
    colored[~valid] = (14, 10, 6)
    return colored


class KinectVisionEngine:
    """Continuous RGB-D capture + YOLO11 GPU object detector with thread-safe snapshots."""

    def __init__(
        self,
        model_name: str = "yolo11s.pt",
        conf_threshold: float = 0.40,
        target_fps: float = 15.0,
        device_index: int = 0,
    ):
        self.model_name = model_name
        self.conf_threshold = float(conf_threshold)
        self.target_fps = max(1.0, float(target_fps))
        self.driver = KinectSyncDriver(device_index=device_index)

        self._lock = threading.Lock()
        self._stop_evt = threading.Event()
        self._thread: Optional[threading.Thread] = None

        self._model = None
        self._device_str = "cpu"
        self._fps: float = 0.0
        self._objects: List[Dict[str, Any]] = []
        self._summary: str = "No objects currently detected."
        self._updated_at: float = 0.0
        self._raw_jpg: bytes = b""
        self._annot_jpg: bytes = b""
        self._depth_jpg: bytes = b""
        self._latest_depth_mm: Optional[np.ndarray] = None
        self._frame_count: int = 0
        self._online: bool = False

        # Persisted 3D room calibration baseline
        cfg_dir = Path(__file__).resolve().parent.parent / "config"
        self._room_cal_json = cfg_dir / "kinect_room_calibration.json"
        self._room_cal_npy = cfg_dir / "kinect_room_baseline_depth.npy"
        self._baseline_depth_mm: Optional[np.ndarray] = None
        self._room_calibration: Dict[str, Any] = {"calibrated": False}
        self._calibrating_frames: List[np.ndarray] = []
        self._calibrating_target: int = 0
        self._cal_done_evt = threading.Event()
        self._load_room_calibration()

    def _load_room_calibration(self) -> None:
        try:
            if self._room_cal_json.is_file() and self._room_cal_npy.is_file():
                meta = json.loads(self._room_cal_json.read_text(encoding="utf-8"))
                arr = np.load(self._room_cal_npy)
                if isinstance(meta, dict) and arr.shape == (KINECT_H, KINECT_W):
                    self._baseline_depth_mm = arr.astype(np.uint16)
                    self._room_calibration = meta
                    logger.info(
                        f"Loaded persisted Kinect room calibration (median={meta.get('median_depth_m')}m, "
                        f"tilt={meta.get('tilt_deg')} deg, static_objects={len(meta.get('static_objects', []))})"
                    )
        except Exception as exc:
            logger.warning(f"Could not load persisted room calibration: {exc}")

    def calibrate_room(self, num_frames: int = 18, timeout_s: float = 6.0) -> Dict[str, Any]:
        """Captures a multi-frame median 3D depth baseline and static furniture map of the room."""
        n = max(5, min(40, int(num_frames)))
        try:
            self.driver.set_led("blink_green")
        except Exception:
            pass

        with self._lock:
            self._calibrating_frames = []
            self._calibrating_target = n
            self._cal_done_evt.clear()

        finished = self._cal_done_evt.wait(timeout=timeout_s)
        try:
            self.driver.set_led("green")
        except Exception:
            pass

        with self._lock:
            frames = list(self._calibrating_frames)
            self._calibrating_target = 0
            self._calibrating_frames = []
            static_objs = [
                {"label": o["label"], "distance_cm": o.get("distance_cm"), "sector": o.get("sector")}
                for o in self._objects
                if o.get("label") != "person"
            ]

        if not finished or len(frames) < 3:
            return {
                "success": False,
                "message": "Room calibration timed out waiting for Kinect depth frames.",
            }

        stack = np.stack(frames, axis=0).astype(np.float32)
        # Replace invalid 0 depth with NaN so median ignores IR shadows cleanly
        stack[(stack < 350.0) | (stack > 6000.0)] = np.nan
        with np.errstate(all="ignore"):
            med = np.nanmedian(stack, axis=0)
        med = np.nan_to_num(med, nan=0.0).astype(np.uint16)
        valid = med[(med >= 350) & (med <= 6000)]
        if valid.size < 1000:
            return {"success": False, "message": "Not enough valid Kinect depth readings to calibrate the room."}

        min_m = round(float(np.percentile(valid, 5)) / 1000.0, 2)
        med_m = round(float(np.median(valid)) / 1000.0, 2)
        max_m = round(float(np.percentile(valid, 95)) / 1000.0, 2)
        coverage_pct = round(100.0 * float(valid.size) / float(KINECT_H * KINECT_W), 1)

        meta = {
            "calibrated": True,
            "frames_averaged": len(frames),
            "tilt_deg": int(self.driver.tilt_deg),
            "min_depth_m": min_m,
            "median_depth_m": med_m,
            "max_depth_m": max_m,
            "depth_coverage_pct": coverage_pct,
            "static_objects": static_objs,
            "calibrated_at": round(time.time(), 1),
        }

        try:
            self._room_cal_json.parent.mkdir(parents=True, exist_ok=True)
            np.save(self._room_cal_npy, med)
            self._room_cal_json.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
        except Exception as exc:
            logger.warning(f"Failed to persist room calibration files: {exc}")

        with self._lock:
            self._baseline_depth_mm = med
            self._room_calibration = meta

        obj_msg = f", {len(static_objs)} static background objects mapped" if static_objs else ""
        return {
            "success": True,
            "calibration": meta,
            "message": (
                f"Room calibrated from {len(frames)} depth frames. "
                f"Baseline depth spans {min_m} to {max_m} meters (median {med_m} meters, tilt {self.driver.tilt_deg} degrees{obj_msg})."
            ),
        }

    def reset_room_calibration(self) -> Dict[str, Any]:
        with self._lock:
            self._baseline_depth_mm = None
            self._room_calibration = {"calibrated": False}
        for p in (self._room_cal_json, self._room_cal_npy):
            try:
                if p.is_file():
                    p.unlink()
            except Exception:
                pass
        return {"success": True, "message": "Kinect room calibration cleared."}

    def _load_yolo(self) -> None:
        import torch
        from ultralytics import YOLO

        models_dir = Path(__file__).resolve().parent.parent / "models" / "yolo"
        models_dir.mkdir(parents=True, exist_ok=True)
        model_path = models_dir / self.model_name
        self._device_str = "cuda:0" if torch.cuda.is_available() else "cpu"
        logger.info(f"Loading YOLO model '{model_path}' on {self._device_str}...")
        self._model = YOLO(str(model_path))
        # Warm up GPU once on a dummy frame
        dummy = np.zeros((KINECT_H, KINECT_W, 3), dtype=np.uint8)
        self._model.predict(dummy, device=self._device_str, conf=self.conf_threshold, verbose=False)
        logger.info(f"YOLO model ready on {self._device_str}!")

    @staticmethod
    def _build_summary(objects: List[Dict[str, Any]]) -> str:
        if not objects:
            return "No objects currently detected in view."
        parts = []
        for obj in objects[:10]:
            dist = obj.get("distance_cm")
            sec = obj.get("sector", "center")
            if isinstance(dist, (int, float)):
                dist_s = f"{dist / 100.0:.2f}m" if dist >= 100.0 else f"{int(round(dist))}cm"
                parts.append(f"{obj['label']} ({dist_s}, {sec})")
            else:
                parts.append(f"{obj['label']} ({sec})")
        return ", ".join(parts)

    def start(self) -> None:
        self._load_yolo()
        try:
            self.driver.set_led("green")
        except Exception:
            pass
        self._stop_evt.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="kinect-yolo-loop")
        self._thread.start()

    def stop(self) -> None:
        self._stop_evt.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
        try:
            self.driver.set_led("off")
        except Exception:
            pass
        self.driver.stop()

    def _loop(self) -> None:
        min_dt = 1.0 / self.target_fps
        ema_fps = 0.0
        while not self._stop_evt.is_set():
            t0 = time.perf_counter()
            try:
                rgb, depth_mm = self.driver.grab_rgbd()
                if rgb is None:
                    self._online = False
                    time.sleep(0.25)
                    continue

                if depth_mm is not None:
                    with self._lock:
                        self._latest_depth_mm = depth_mm
                        if self._calibrating_target > 0 and len(self._calibrating_frames) < self._calibrating_target:
                            self._calibrating_frames.append(depth_mm.copy())
                            if len(self._calibrating_frames) >= self._calibrating_target:
                                self._cal_done_evt.set()
                        base_depth = self._baseline_depth_mm
                else:
                    base_depth = None

                results = self._model.predict(
                    rgb,
                    device=self._device_str,
                    conf=self.conf_threshold,
                    imgsz=640,
                    verbose=False,
                )

                detected: List[Dict[str, Any]] = []
                if results:
                    r0 = results[0]
                    names = r0.names
                    boxes = r0.boxes
                    if boxes is not None and len(boxes) > 0:
                        xyxy = boxes.xyxy.cpu().numpy()
                        confs = boxes.conf.cpu().numpy()
                        clss = boxes.cls.cpu().numpy().astype(int)
                        for box, conf, cls_id in zip(xyxy, confs, clss):
                            x1, y1, x2, y2 = [int(round(v)) for v in box]
                            label = str(names.get(int(cls_id), cls_id))
                            pos3d = project_bbox_to_3d(
                                (x1, y1, x2, y2),
                                depth_mm,
                                tilt_deg=self.driver.tilt_deg,
                                baseline_depth_mm=base_depth,
                            )
                            detected.append({
                                "label": label,
                                "confidence": round(float(conf), 3),
                                "bbox": [x1, y1, x2, y2],
                                **pos3d,
                            })

                # Sort nearest objects first (with unknown-depth objects last)
                detected.sort(key=lambda o: (o["distance_cm"] is None, o["distance_cm"] or 9999.0, -o["confidence"]))

                dt = max(1e-3, time.perf_counter() - t0)
                inst_fps = 1.0 / dt
                ema_fps = inst_fps if ema_fps == 0.0 else (0.85 * ema_fps + 0.15 * inst_fps)

                raw_bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
                annot_bgr = render_hud_annotated_bgr(
                    rgb,
                    detected,
                    ema_fps,
                    self.driver.tilt_deg,
                    room_calibrated=bool(base_depth is not None),
                )
                depth_bgr = render_depth_colormap_bgr(depth_mm)

                _, raw_enc = cv2.imencode(".jpg", raw_bgr, [cv2.IMWRITE_JPEG_QUALITY, 82])
                _, annot_enc = cv2.imencode(".jpg", annot_bgr, [cv2.IMWRITE_JPEG_QUALITY, 78])
                _, depth_enc = cv2.imencode(".jpg", depth_bgr, [cv2.IMWRITE_JPEG_QUALITY, 75])

                with self._lock:
                    self._online = True
                    self._fps = round(ema_fps, 1)
                    self._objects = detected
                    self._summary = self._build_summary(detected)
                    self._updated_at = round(time.time(), 2)
                    self._raw_jpg = raw_enc.tobytes()
                    self._annot_jpg = annot_enc.tobytes()
                    self._depth_jpg = depth_enc.tobytes()
                    self._frame_count += 1

            except Exception as exc:
                logger.warning(f"Kinect vision loop frame error: {exc}")
                self._online = False
                time.sleep(0.5)

            elapsed = time.perf_counter() - t0
            if elapsed < min_dt:
                time.sleep(min_dt - elapsed)

    def get_scene(self) -> Dict[str, Any]:
        with self._lock:
            counts: Dict[str, int] = {}
            for obj in self._objects:
                counts[obj["label"]] = counts.get(obj["label"], 0) + 1
            new_objs = [o for o in self._objects if o.get("is_new") is True]
            return {
                "online": self._online,
                "device": self._device_str,
                "model": self.model_name,
                "fps": self._fps,
                "tilt_deg": self.driver.tilt_deg,
                "frame_count": self._frame_count,
                "object_count": len(self._objects),
                "object_counts": counts,
                "objects": list(self._objects),
                "new_objects": new_objs,
                "room_calibration": dict(self._room_calibration),
                "summary": self._summary,
                "updated_at": self._updated_at,
            }

    def get_jpeg(self, kind: str = "annotated") -> bytes:
        with self._lock:
            if kind == "raw":
                return self._raw_jpg
            if kind == "depth":
                return self._depth_jpg
            return self._annot_jpg


class _ReusableThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def make_handler(engine: KinectVisionEngine):
    class VisionHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return  # Keep logs clean

        def _send_json(self, payload: Dict[str, Any], status: int = 200) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            qs = parse_qs(parsed.query)

            if parsed.path in ("/health", "/scene"):
                self._send_json(engine.get_scene())
                return

            if parsed.path == "/snapshot.jpg":
                raw = qs.get("raw", ["0"])[0] in ("1", "true", "yes")
                data = engine.get_jpeg("raw" if raw else "annotated")
                if not data:
                    self._send_json({"error": "No frame available yet"}, status=503)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(data)
                return

            if parsed.path == "/depth.jpg":
                data = engine.get_jpeg("depth")
                if not data:
                    self._send_json({"error": "No depth frame available yet"}, status=503)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(data)
                return

            if parsed.path == "/stream.mjpg":
                mode = qs.get("mode", ["annotated"])[0]
                kind = "depth" if mode == "depth" else ("raw" if mode == "raw" else "annotated")
                self.send_response(200)
                self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                try:
                    while True:
                        frame = engine.get_jpeg(kind)
                        if frame:
                            self.wfile.write(
                                b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                                + str(len(frame)).encode("ascii")
                                + b"\r\n\r\n"
                                + frame
                                + b"\r\n"
                            )
                        time.sleep(0.08)
                except (BrokenPipeError, ConnectionResetError, OSError):
                    return

            self._send_json({"error": "Not found"}, status=404)

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            length = int(self.headers.get("Content-Length", "0") or "0")
            raw_body = self.rfile.read(length) if length > 0 else b"{}"
            try:
                body = json.loads(raw_body.decode("utf-8", errors="ignore")) if raw_body else {}
            except Exception:
                body = {}

            if parsed.path == "/tilt":
                if "delta" in body and body["delta"] is not None:
                    target = engine.driver.tilt_deg + int(round(float(body["delta"])))
                else:
                    target = int(round(float(body.get("degrees", 0))))
                new_deg = engine.driver.set_tilt(target)
                self._send_json({"success": True, "tilt_deg": new_deg, "message": f"Kinect camera tilted to {new_deg} degrees."})
                return

            if parsed.path == "/led":
                mode = engine.driver.set_led(str(body.get("mode", "green")))
                self._send_json({"success": True, "mode": mode})
                return

            if parsed.path == "/calibrate_room":
                n_frames = int(body.get("frames", 18))
                res = engine.calibrate_room(num_frames=n_frames)
                self._send_json(res, status=200 if res.get("success") else 503)
                return

            if parsed.path == "/reset_room":
                res = engine.reset_room_calibration()
                self._send_json(res)
                return

            self._send_json({"error": "Not found"}, status=404)

    return VisionHandler


def main() -> int:
    parser = argparse.ArgumentParser(description="J.A.R.V.I.S. Kinect v1 Continuous 3D Vision Bridge")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=9091)
    parser.add_argument("--model", default="yolo11s.pt")
    parser.add_argument("--conf", type=float, default=0.40)
    parser.add_argument("--fps", type=float, default=15.0)
    args = parser.parse_args()

    engine = KinectVisionEngine(model_name=args.model, conf_threshold=args.conf, target_fps=args.fps)
    engine.start()

    server = _ReusableThreadingHTTPServer((args.host, args.port), make_handler(engine))
    logger.info(f"Kinect 3D Vision Bridge listening on http://{args.host}:{args.port} (model={args.model})")

    def _shutdown(signum, frame):
        logger.info("Shutting down Kinect 3D Vision Bridge...")
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)

    try:
        server.serve_forever()
    finally:
        engine.stop()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
