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
  POST /calibrate_room    -> Homes gravity 0°, sweeps room baseline, & searches for a person
  POST /reset_room        -> Clears persisted room calibration baseline
  POST /find_person       -> Actively sweeps tilt motor to locate & center on a person
  POST /tracking          -> Enables/disables Insta360-style continuous person follow mode
  POST /webcam            -> Switches V4L2 virtual webcam (/dev/video0) feed {"mode": "raw"|"hud"|"depth"}
"""

from __future__ import annotations

import argparse
import ctypes
import fcntl
import gc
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

TILT_STATUS_STOPPED = 0x00
TILT_STATUS_LIMIT = 0x01
TILT_STATUS_MOVING = 0x04

# Linux 64-bit V4L2 loopback output constants (struct v4l2_format = 208 bytes)
VIDIOC_S_FMT = 0xC0D05605
V4L2_BUF_TYPE_VIDEO_OUTPUT = 2
V4L2_FIELD_NONE = 1
V4L2_COLORSPACE_SRGB = 8
V4L2_PIX_FMT_YUYV = 0x56595559


class _V4L2PixFormat(ctypes.Structure):
    _fields_ = [
        ("width", ctypes.c_uint32),
        ("height", ctypes.c_uint32),
        ("pixelformat", ctypes.c_uint32),
        ("field", ctypes.c_uint32),
        ("bytesperline", ctypes.c_uint32),
        ("sizeimage", ctypes.c_uint32),
        ("colorspace", ctypes.c_uint32),
        ("priv", ctypes.c_uint32),
        ("flags", ctypes.c_uint32),
        ("ycbcr_enc", ctypes.c_uint32),
        ("quantization", ctypes.c_uint32),
        ("xfer_func", ctypes.c_uint32),
    ]


class _V4L2FmtUnion(ctypes.Union):
    _fields_ = [("pix", _V4L2PixFormat), ("raw_data", ctypes.c_uint8 * 200)]


class _V4L2Format(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_uint32),
        ("_pad", ctypes.c_uint32),
        ("fmt", _V4L2FmtUnion),
    ]


class V4L2WebcamSink:
    """Zero-overhead V4L2 loopback virtual webcam writer (640x480 YUYV 4:2:2)."""

    def __init__(self, device_path: str = "/dev/video0", width: int = KINECT_W, height: int = KINECT_H):
        self.device_path = device_path
        self.width = int(width)
        self.height = int(height)
        self._fd: Optional[int] = None
        self.active: bool = False
        self.mode: str = "raw"  # "raw" (clean RGB webcam), "hud" (JARVIS 3D boxes), or "depth"

    def open(self) -> bool:
        if self._fd is not None:
            return True
        if not self.device_path or not os.path.exists(self.device_path):
            return False
        try:
            fd = os.open(self.device_path, os.O_RDWR | os.O_NONBLOCK)
            fmt = _V4L2Format()
            fmt.type = V4L2_BUF_TYPE_VIDEO_OUTPUT
            fmt.fmt.pix.width = self.width
            fmt.fmt.pix.height = self.height
            fmt.fmt.pix.pixelformat = V4L2_PIX_FMT_YUYV
            fmt.fmt.pix.field = V4L2_FIELD_NONE
            fmt.fmt.pix.bytesperline = self.width * 2
            fmt.fmt.pix.sizeimage = self.width * self.height * 2
            fmt.fmt.pix.colorspace = V4L2_COLORSPACE_SRGB
            fcntl.ioctl(fd, VIDIOC_S_FMT, fmt)
            self._fd = fd
            self.active = True
            logger.info(f"V4L2 virtual webcam active on {self.device_path} (640x480 YUYV, mode={self.mode})")
            return True
        except Exception as exc:
            logger.warning(f"Could not open V4L2 loopback {self.device_path}: {exc}")
            self._fd = None
            self.active = False
            return False

    def set_mode(self, mode: str) -> str:
        norm = str(mode or "raw").strip().lower()
        if norm in ("hud", "annotated", "overlay", "jarvis"):
            self.mode = "hud"
        elif norm in ("depth", "3d", "thermal"):
            self.mode = "depth"
        else:
            self.mode = "raw"
        return self.mode

    def write_frame(
        self,
        raw_rgb: np.ndarray,
        annot_bgr: Optional[np.ndarray] = None,
        depth_bgr: Optional[np.ndarray] = None,
    ) -> None:
        if self._fd is None and not self.open():
            return
        try:
            if self.mode == "hud" and annot_bgr is not None:
                yuyv = cv2.cvtColor(annot_bgr, cv2.COLOR_BGR2YUV_YUYV)
            elif self.mode == "depth" and depth_bgr is not None:
                yuyv = cv2.cvtColor(depth_bgr, cv2.COLOR_BGR2YUV_YUYV)
            else:
                yuyv = cv2.cvtColor(raw_rgb, cv2.COLOR_RGB2YUV_YUYV)
            os.write(self._fd, yuyv.tobytes())
        except Exception as exc:
            logger.debug(f"V4L2 frame write skipped: {exc}")

    def close(self) -> None:
        if self._fd is not None:
            try:
                os.close(self._fd)
            except Exception:
                pass
            self._fd = None
        self.active = False


class _FreenectRawTiltState(ctypes.Structure):
    _fields_ = [
        ("accelerometer_x", ctypes.c_int16),
        ("accelerometer_y", ctypes.c_int16),
        ("accelerometer_z", ctypes.c_int16),
        ("tilt_angle", ctypes.c_int8),
        ("tilt_status", ctypes.c_int32),
    ]


class _FreenectFrameMode(ctypes.Structure):
    _fields_ = [
        ("reserved", ctypes.c_uint32),
        ("resolution", ctypes.c_int32),
        ("format", ctypes.c_int32),
        ("bytes", ctypes.c_int32),
        ("width", ctypes.c_int16),
        ("height", ctypes.c_int16),
        ("data_bits_per_pixel", ctypes.c_int8),
        ("padding_bits_per_pixel", ctypes.c_int8),
        ("framerate", ctypes.c_int8),
        ("is_valid", ctypes.c_int8),
    ]


class _Timeval(ctypes.Structure):
    _fields_ = [("tv_sec", ctypes.c_long), ("tv_usec", ctypes.c_long)]


_FN_CALLBACK = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32)


class KinectSyncDriver:
    """
    Zero-compile ctypes wrapper around /usr/lib/libfreenect_sync.so with automatic
    camera-only fallback (/usr/lib/libfreenect.so FREENECT_DEVICE_CAMERA=2) if the K4W
    Audio/Motor USB sibling (045e:02ad/02c2) wedges after host PC S3 suspend/resume.
    """

    def __init__(self, device_index: int = 0):
        self.device_index = int(device_index)
        self._lib = self._load_lib()
        self._lock = threading.Lock()
        self.tilt_deg: int = 0
        self.zero_offset_deg: int = 0
        self._cam_only_active: bool = False
        self._fn_lib: Optional[ctypes.CDLL] = None
        self._fn_ctx = ctypes.c_void_p()
        self._fn_dev = ctypes.c_void_p()
        self._fn_thread: Optional[threading.Thread] = None
        self._fn_stop = threading.Event()
        self._fn_rgb: Optional[np.ndarray] = None
        self._fn_depth: Optional[np.ndarray] = None
        self._fn_vid_cb = None
        self._fn_dep_cb = None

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

                lib.freenect_sync_get_tilt_state.argtypes = [
                    ctypes.POINTER(ctypes.POINTER(_FreenectRawTiltState)),
                    ctypes.c_int,
                ]
                lib.freenect_sync_get_tilt_state.restype = ctypes.c_int

                lib.freenect_sync_set_led.argtypes = [ctypes.c_int, ctypes.c_int]
                lib.freenect_sync_set_led.restype = ctypes.c_int

                lib.freenect_sync_stop.argtypes = []
                lib.freenect_sync_stop.restype = None
                return lib
            except OSError:
                continue
        raise RuntimeError("libfreenect_sync.so not found on system")

    def get_tilt_telemetry(self) -> Dict[str, Any]:
        """Reads Kinect's built-in 3-axis accelerometer and motor encoder state."""
        if self._cam_only_active:
            return {"ok": True, "tilt_deg": self.tilt_deg, "encoder_deg": float(self.tilt_deg), "accel_pitch_deg": 0.0, "status": 0}
        with self._lock:
            state_ptr = ctypes.POINTER(_FreenectRawTiltState)()
            rc = self._lib.freenect_sync_get_tilt_state(ctypes.byref(state_ptr), self.device_index)
            if rc != 0 or not state_ptr:
                return {"ok": False, "tilt_deg": self.tilt_deg, "accel_pitch_deg": 0.0, "status": 0}
            st = state_ptr.contents
            ax, ay, az = float(st.accelerometer_x), float(st.accelerometer_y), float(st.accelerometer_z)
            # Kinect accelerometer: +Y points UP along gravity (~819 counts/g), +Z points forward
            # Pitch relative to true horizontal gravity plane:
            horiz = math.sqrt(ax * ax + ay * ay)
            accel_pitch = math.degrees(math.atan2(az, max(1.0, horiz))) if ay >= 0 else -math.degrees(math.atan2(az, max(1.0, horiz)))
            # Raw tilt_angle is in half-degrees (or -64 invalid sentinel)
            enc_deg = round(float(st.tilt_angle) / 2.0, 1) if st.tilt_angle != -64 else float(self.tilt_deg)
            return {
                "ok": True,
                "ax": int(st.accelerometer_x),
                "ay": int(st.accelerometer_y),
                "az": int(st.accelerometer_z),
                "encoder_deg": enc_deg,
                "accel_pitch_deg": round(accel_pitch, 1),
                "status": int(st.tilt_status),
            }

    def wait_tilt_settled(self, timeout_s: float = 3.2) -> Dict[str, Any]:
        """Waits until the Kinect motor physically stops moving (tracked via 3-axis accelerometer pitch)."""
        deadline = time.perf_counter() + timeout_s
        time.sleep(0.30)
        last = self.get_tilt_telemetry()
        prev_pitch = float(last.get("accel_pitch_deg", 0.0))
        stable_hits = 0
        while time.perf_counter() < deadline:
            time.sleep(0.20)
            last = self.get_tilt_telemetry()
            cur_pitch = float(last.get("accel_pitch_deg", 0.0))
            if last.get("ok") and last.get("status") != TILT_STATUS_MOVING and abs(cur_pitch - prev_pitch) < 0.7:
                stable_hits += 1
                if stable_hits >= 2:
                    break
            else:
                stable_hits = 0
            prev_pitch = cur_pitch
        return last

    def recover_depth_stream(self) -> None:
        """
        Kinect for Windows (045e:02c2) disables its IR depth laser while tilting for eye safety;
        stopping libfreenect_sync lets the next grab_rgbd() cleanly re-open & re-enable the IR stream.
        """
        if self._cam_only_active:
            return
        with self._lock:
            try:
                self._lib.freenect_sync_stop()
            except Exception:
                pass
        time.sleep(0.18)

    def home_gravity_zero(self) -> Dict[str, Any]:
        """
        Physically exercises the tilt motor (-10 -> +10 -> 0), waits for true accelerometer settle,
        compensates any shelf/monitor pitch offset to reach gravity-level 0 deg, and re-enables IR depth.
        """
        self.set_tilt(-10, recover_depth=False)
        self.wait_tilt_settled(2.4)
        self.set_tilt(10, recover_depth=False)
        self.wait_tilt_settled(2.8)
        self.set_tilt(0, recover_depth=False)
        tel = self.wait_tilt_settled(2.4)
        pitch = float(tel.get("accel_pitch_deg", 0.0)) if tel.get("ok") else 0.0
        if abs(pitch) >= 2.0 and abs(pitch) <= 22.0:
            corr = max(-20, min(20, int(round(-pitch))))
            self.set_tilt(corr, recover_depth=False)
            tel = self.wait_tilt_settled(2.0)
            self.zero_offset_deg = corr
        else:
            self.zero_offset_deg = 0
        self.recover_depth_stream()
        return {
            "zero_motor_deg": self.zero_offset_deg,
            "accel_pitch_deg": tel.get("accel_pitch_deg", 0.0),
            "encoder_deg": tel.get("encoder_deg", 0.0),
        }

    def _start_camera_only_fallback(self) -> bool:
        """
        Opens libfreenect.so with FREENECT_DEVICE_CAMERA=2 only, bypassing the K4W Audio/Motor
        sibling devices when they wedge after Host PC S3 suspend/resume.
        """
        if self._cam_only_active:
            return True
        try:
            try:
                self._lib.freenect_sync_stop()
            except Exception:
                pass
            fn = ctypes.CDLL("/usr/lib/libfreenect.so")
            fn.freenect_init.argtypes = [ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
            fn.freenect_init.restype = ctypes.c_int
            fn.freenect_select_subdevices.argtypes = [ctypes.c_void_p, ctypes.c_int]
            fn.freenect_open_device.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p), ctypes.c_int]
            fn.freenect_open_device.restype = ctypes.c_int
            fn.freenect_find_video_mode.argtypes = [ctypes.c_int, ctypes.c_int]
            fn.freenect_find_video_mode.restype = _FreenectFrameMode
            fn.freenect_set_video_mode.argtypes = [ctypes.c_void_p, _FreenectFrameMode]
            fn.freenect_set_video_mode.restype = ctypes.c_int
            fn.freenect_find_depth_mode.argtypes = [ctypes.c_int, ctypes.c_int]
            fn.freenect_find_depth_mode.restype = _FreenectFrameMode
            fn.freenect_set_depth_mode.argtypes = [ctypes.c_void_p, _FreenectFrameMode]
            fn.freenect_set_depth_mode.restype = ctypes.c_int
            fn.freenect_set_video_callback.argtypes = [ctypes.c_void_p, _FN_CALLBACK]
            fn.freenect_set_depth_callback.argtypes = [ctypes.c_void_p, _FN_CALLBACK]
            fn.freenect_start_video.argtypes = [ctypes.c_void_p]
            fn.freenect_start_video.restype = ctypes.c_int
            fn.freenect_start_depth.argtypes = [ctypes.c_void_p]
            fn.freenect_start_depth.restype = ctypes.c_int
            fn.freenect_stop_video.argtypes = [ctypes.c_void_p]
            fn.freenect_stop_video.restype = ctypes.c_int
            fn.freenect_stop_depth.argtypes = [ctypes.c_void_p]
            fn.freenect_stop_depth.restype = ctypes.c_int
            fn.freenect_close_device.argtypes = [ctypes.c_void_p]
            fn.freenect_close_device.restype = ctypes.c_int
            fn.freenect_shutdown.argtypes = [ctypes.c_void_p]
            fn.freenect_shutdown.restype = ctypes.c_int
            fn.freenect_process_events_timeout.argtypes = [ctypes.c_void_p, ctypes.POINTER(_Timeval)]
            fn.freenect_process_events_timeout.restype = ctypes.c_int

            ctx = ctypes.c_void_p()
            if fn.freenect_init(ctypes.byref(ctx), None) != 0:
                return False
            fn.freenect_select_subdevices(ctx, 2)  # FREENECT_DEVICE_CAMERA only
            dev = ctypes.c_void_p()
            if fn.freenect_open_device(ctx, ctypes.byref(dev), self.device_index) != 0 or not dev.value:
                fn.freenect_shutdown(ctx)
                return False

            vmode = fn.freenect_find_video_mode(1, FREENECT_VIDEO_RGB)
            dmode = fn.freenect_find_depth_mode(1, FREENECT_DEPTH_REGISTERED)
            rc_sv = fn.freenect_set_video_mode(dev, vmode)
            rc_sd = fn.freenect_set_depth_mode(dev, dmode)

            def _on_video(_dev, data_ptr, _ts):
                try:
                    if data_ptr:
                        raw = ctypes.string_at(data_ptr, KINECT_H * KINECT_W * 3)
                        self._fn_rgb = np.frombuffer(raw, dtype=np.uint8).reshape((KINECT_H, KINECT_W, 3)).copy()
                except Exception as cb_err:
                    logger.error(f"_on_video error: {cb_err}")

            def _on_depth(_dev, data_ptr, _ts):
                try:
                    if data_ptr:
                        raw = ctypes.string_at(data_ptr, KINECT_H * KINECT_W * 2)
                        self._fn_depth = np.frombuffer(raw, dtype=np.uint16).reshape((KINECT_H, KINECT_W)).copy()
                except Exception as cb_err:
                    logger.error(f"_on_depth error: {cb_err}")

            self._fn_vid_cb = _FN_CALLBACK(_on_video)
            self._fn_dep_cb = _FN_CALLBACK(_on_depth)
            fn.freenect_set_video_callback(dev, self._fn_vid_cb)
            fn.freenect_set_depth_callback(dev, self._fn_dep_cb)
            rc_stv = fn.freenect_start_video(dev)
            rc_std = fn.freenect_start_depth(dev)
            logger.info(
                f"freenect cam-only modes: vmode.valid={vmode.is_valid} ({vmode.width}x{vmode.height}, {vmode.bytes}B) "
                f"dmode.valid={dmode.is_valid} ({dmode.width}x{dmode.height}, {dmode.bytes}B) "
                f"set_v={rc_sv} set_d={rc_sd} start_v={rc_stv} start_d={rc_std}"
            )

            self._fn_lib = fn
            self._fn_ctx = ctx
            self._fn_dev = dev
            self._fn_stop.clear()
            self._cam_only_active = True

            def _ev_loop():
                tv = _Timeval(0, 20000)
                while not self._fn_stop.is_set():
                    rc = fn.freenect_process_events_timeout(ctx, ctypes.byref(tv))
                    if rc < 0:
                        time.sleep(0.05)

            self._fn_thread = threading.Thread(target=_ev_loop, daemon=True, name="freenect-cam-only")
            self._fn_thread.start()
            logger.info("Activated libfreenect FREENECT_DEVICE_CAMERA fallback stream (bypassing wedged K4W audio/motor sibling)")
            time.sleep(0.35)
            return True
        except Exception as exc:
            logger.warning(f"Camera-only libfreenect fallback failed: {exc}")
            return False

    def grab_rgbd(self) -> Tuple[Optional[np.ndarray], Optional[np.ndarray]]:
        """Returns (rgb_640x480_uint8, depth_mm_640x480_uint16) copies."""
        if self._cam_only_active:
            return self._fn_rgb, self._fn_depth
        with self._lock:
            vid_ptr = ctypes.c_void_p()
            vid_ts = ctypes.c_uint32()
            rc_v = self._lib.freenect_sync_get_video(
                ctypes.byref(vid_ptr), ctypes.byref(vid_ts), self.device_index, FREENECT_VIDEO_RGB
            )
            if rc_v != 0:
                if self._start_camera_only_fallback():
                    return self._fn_rgb, self._fn_depth
                return None, None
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

    def set_tilt(self, degrees: int, recover_depth: bool = True) -> int:
        clamped = max(-30, min(30, int(degrees)))
        self.tilt_deg = clamped
        if self._cam_only_active:
            return clamped
        with self._lock:
            self._lib.freenect_sync_set_tilt_degs(clamped, self.device_index)
        if recover_depth:
            self.wait_tilt_settled(2.2)
            self.recover_depth_stream()
        return clamped

    def set_led(self, mode: str) -> str:
        norm = str(mode or "green").strip().lower()
        if self._cam_only_active:
            return norm
        code = LED_MODES.get(norm, 1)
        with self._lock:
            self._lib.freenect_sync_set_led(code, self.device_index)
        return norm

    def stop(self) -> None:
        if self._cam_only_active:
            self._fn_stop.set()
            if self._fn_thread is not None:
                self._fn_thread.join(timeout=1.0)
            try:
                if self._fn_lib and self._fn_dev.value:
                    self._fn_lib.freenect_stop_video(self._fn_dev)
                    self._fn_lib.freenect_stop_depth(self._fn_dev)
                    self._fn_lib.freenect_close_device(self._fn_dev)
                if self._fn_lib and self._fn_ctx.value:
                    self._fn_lib.freenect_shutdown(self._fn_ctx)
            except Exception:
                pass
            self._cam_only_active = False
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
    tracking_enabled: bool = False,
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
    trk_tag = " | FOLLOW ON" if tracking_enabled else ""
    hud_txt = f"KINECT 3D | {fps:4.1f} FPS | {cal_tag}{trk_tag} | TILT {tilt_deg:+d} | OBJ:{len(objects)}"
    cv2.putText(bgr, hud_txt, (8, 16), cv2.FONT_HERSHEY_SIMPLEX, 0.40, amber if tracking_enabled else cyan, 1, cv2.LINE_AA)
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
        v4l2_device: str = "/dev/video0",
    ):
        self.model_name = model_name
        self.conf_threshold = float(conf_threshold)
        self.target_fps = max(1.0, float(target_fps))
        self.driver = KinectSyncDriver(device_index=device_index)
        self.webcam = V4L2WebcamSink(device_path=v4l2_device)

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
        self._raw_jpg_frame: int = -1
        self._annot_jpg_frame: int = -1
        self._depth_jpg_frame: int = -1
        self._latest_rgb: Optional[np.ndarray] = None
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
        self._calibration_busy: bool = False

        # Budget Insta360-style motorized person auto-tracking ("follow me")
        self._tracking_enabled: bool = False
        self._last_track_move_ts: float = 0.0
        self._last_person_seen_ts: float = 0.0
        self._search_angles: List[int] = [0, 12, -10, 22, -20]
        self._search_idx: int = 0

        self._load_room_calibration()

    def _find_best_person(self, objects: Optional[List[Dict[str, Any]]] = None) -> Optional[Dict[str, Any]]:
        objs = objects if objects is not None else self._objects
        people = [o for o in objs if o.get("label") == "person"]
        if not people:
            return None
        # Prefer closest person with highest confidence
        people.sort(key=lambda o: (o.get("distance_cm") is None, o.get("distance_cm") or 9999.0, -o.get("confidence", 0.0)))
        return people[0]

    def _center_on_person_once(self) -> Optional[Dict[str, Any]]:
        """Adjusts Kinect tilt proportionally to frame the nearest person's head/shoulders cleanly."""
        with self._lock:
            person = self._find_best_person(list(self._objects))
        if not person:
            return None
        _, y1, _, y2 = person["bbox"]
        # Aim at upper third of person box (head & shoulders framing, like Insta360)
        target_y = y1 + 0.34 * max(20, y2 - y1)
        err_px = 215.0 - target_y  # positive -> person is high in frame -> tilt UP
        if abs(err_px) > 38.0:
            delta = max(-10, min(10, int(round(err_px * 0.065))))
            if delta != 0:
                self.driver.set_tilt(self.driver.tilt_deg + delta, recover_depth=True)
        return person

    def find_person(self, enable_tracking: bool = False) -> Dict[str, Any]:
        """Sweeps Kinect tilt angles until a person is detected, then centers on them."""
        base_zero = self.driver.zero_offset_deg
        sweep = [self.driver.tilt_deg, base_zero, base_zero + 10, base_zero - 10, base_zero + 20, base_zero - 20]
        seen_angles: List[int] = []
        found_person = None

        try:
            self.driver.set_led("yellow")
        except Exception:
            pass

        for ang in sweep:
            clamped = max(-28, min(28, int(ang)))
            if clamped in seen_angles:
                continue
            seen_angles.append(clamped)
            if clamped != self.driver.tilt_deg:
                self.driver.set_tilt(clamped, recover_depth=True)
            # Wait ~0.55s for fresh YOLO + depth frames at this angle
            time.sleep(0.55)
            with self._lock:
                person = self._find_best_person(list(self._objects))
            if person:
                found_person = self._center_on_person_once() or person
                break

        if enable_tracking:
            self._tracking_enabled = True
            self._last_person_seen_ts = time.monotonic()

        try:
            self.driver.set_led("blink_green" if self._tracking_enabled else "green")
        except Exception:
            pass

        if found_person:
            dist = found_person.get("distance_cm")
            dist_s = f"{dist / 100.0:.2f} meters" if isinstance(dist, (int, float)) else "unknown distance"
            sec = found_person.get("sector", "center")
            track_note = " Auto-tracking is now active." if self._tracking_enabled else ""
            return {
                "success": True,
                "found": True,
                "tilt_deg": self.driver.tilt_deg,
                "person": found_person,
                "tracking_enabled": self._tracking_enabled,
                "message": f"Found you at {dist_s} ({sec}), camera tilted to {self.driver.tilt_deg} degrees.{track_note}",
            }

        self.driver.set_tilt(base_zero)
        return {
            "success": True,
            "found": False,
            "tilt_deg": self.driver.tilt_deg,
            "tracking_enabled": self._tracking_enabled,
            "message": "I swept the room vertically but couldn't spot anyone in view right now.",
        }

    def set_tracking(self, enabled: bool) -> Dict[str, Any]:
        """Toggles continuous Insta360-style person auto-tracking on/off."""
        self._tracking_enabled = bool(enabled)
        self._last_person_seen_ts = time.monotonic()
        self._last_track_move_ts = 0.0
        try:
            self.driver.set_led("blink_green" if self._tracking_enabled else "green")
        except Exception:
            pass
        if self._tracking_enabled:
            with self._lock:
                person = self._find_best_person(list(self._objects))
            if not person:
                # Immediately kick off a background person search so voice response returns fast
                threading.Thread(target=self.find_person, kwargs={"enable_tracking": True}, daemon=True).start()
            return {
                "success": True,
                "tracking_enabled": True,
                "message": "Person tracking enabled. I'll keep the camera locked on you.",
            }
        return {
            "success": True,
            "tracking_enabled": False,
            "message": "Person tracking paused. Camera tilt locked in place.",
        }

    def _update_auto_tracking(self, detected: List[Dict[str, Any]]) -> None:
        """Gentle closed-loop vertical tilt tracking (like an Insta360 gimbal) when follow-me is enabled."""
        if not self._tracking_enabled or self._calibration_busy:
            return
        now = time.monotonic()
        if (now - self._last_track_move_ts) < 2.2:
            return

        person = self._find_best_person(detected)
        if person is not None:
            self._last_person_seen_ts = now
            _, y1, _, y2 = person["bbox"]
            target_y = y1 + 0.34 * max(20, y2 - y1)
            err_px = 215.0 - target_y
            # Deadband of +-45px keeps the Kinect worm gear completely silent when framed well
            if abs(err_px) > 45.0:
                delta = max(-6, min(6, int(round(err_px * 0.055))))
                if delta != 0:
                    new_deg = max(-28, min(28, self.driver.tilt_deg + delta))
                    if new_deg != self.driver.tilt_deg:
                        self._last_track_move_ts = now
                        threading.Thread(
                            target=self.driver.set_tilt,
                            args=(new_deg, True),
                            daemon=True,
                        ).start()
        elif (now - self._last_person_seen_ts) > 5.0:
            # Lost sight of person for >5s -> slowly sweep next vertical angle to reacquire
            base = self.driver.zero_offset_deg
            target_ang = max(-28, min(28, base + self._search_angles[self._search_idx % len(self._search_angles)]))
            self._search_idx += 1
            self._last_track_move_ts = now + 1.5
            threading.Thread(
                target=self.driver.set_tilt,
                args=(target_ang, True),
                daemon=True,
            ).start()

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

    def calibrate_room(
        self,
        num_frames: int = 16,
        timeout_s: float = 6.0,
        home_motor: bool = True,
        find_person: bool = True,
    ) -> Dict[str, Any]:
        """
        Full 3D room calibration sequence:
          1. Moves the Kinect motor (-10 -> +10 -> gravity 0 deg) using its 3-axis accelerometer
             so the camera knows true horizontal 0 degrees.
          2. Captures a multi-frame median 3D depth baseline & static furniture map (masking out
             any person bbox so people stay tagged as foreground [NEW]).
          3. Optionally sweeps vertically to locate and center on a person in the room.
        """
        n = max(5, min(40, int(num_frames)))
        self._calibration_busy = True
        try:
            try:
                self.driver.set_led("blink_green")
            except Exception:
                pass

            home_info = {"zero_motor_deg": self.driver.zero_offset_deg, "accel_pitch_deg": 0.0}
            if home_motor:
                try:
                    home_info = self.driver.home_gravity_zero()
                    time.sleep(0.35)
                except Exception as exc:
                    logger.warning(f"Kinect gravity-zero homing skipped: {exc}")

            with self._lock:
                self._calibrating_frames = []
                self._calibrating_target = n
                self._cal_done_evt.clear()

            finished = self._cal_done_evt.wait(timeout=timeout_s)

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
                "zero_motor_deg": int(home_info.get("zero_motor_deg", 0)),
                "accel_pitch_deg": float(home_info.get("accel_pitch_deg", 0.0)),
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

            person_note = ""
            if find_person:
                fp = self.find_person(enable_tracking=self._tracking_enabled)
                if fp.get("found"):
                    p = fp["person"]
                    d = p.get("distance_cm")
                    ds = f"{d / 100.0:.2f} meters" if isinstance(d, (int, float)) else "view"
                    person_note = f" Located you at {ds} and centered the camera at {self.driver.tilt_deg} degrees."

            obj_msg = f", {len(static_objs)} static objects mapped" if static_objs else ""
            return {
                "success": True,
                "calibration": meta,
                "message": (
                    f"Room calibrated and leveled to gravity zero (offset {meta['zero_motor_deg']} degrees). "
                    f"Room depth spans {min_m} to {max_m} meters{obj_msg}.{person_note}"
                ),
            }
        finally:
            self._calibration_busy = False
            try:
                self.driver.set_led("blink_green" if self._tracking_enabled else "green")
            except Exception:
                pass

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
        model_path = models_dir / Path(self.model_name).name
        if not model_path.is_file() and Path(self.model_name).is_file():
            model_path = Path(self.model_name)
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
        self.webcam.open()
        self._stop_evt.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="kinect-yolo-loop")
        self._thread.start()

    def stop(self) -> None:
        self._stop_evt.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
        self.webcam.close()
        try:
            self.driver.set_led("off")
        except Exception:
            pass
        self.driver.stop()

    def _loop(self) -> None:
        min_dt = 1.0 / self.target_fps
        ema_fps = 0.0
        zero_depth_streak = 0
        fail_streak = 0
        while not self._stop_evt.is_set():
            t0 = time.perf_counter()
            try:
                rgb, depth_mm = self.driver.grab_rgbd()
                if rgb is None:
                    self._online = False
                    fail_streak += 1
                    # On Kinect for Windows (045e:02c2/02ad), firmware upload re-enumerates 045e:02ad on USB (~2s).
                    # Polling faster than 2.5s interrupts enumeration with 'Could not find device sibling'.
                    if fail_streak >= 2:
                        self.driver.recover_depth_stream()
                    time.sleep(2.5)
                    continue
                fail_streak = 0

                if depth_mm is not None:
                    valid_px = int(((depth_mm >= 350) & (depth_mm <= 6000)).sum())
                    if valid_px < 1000:
                        zero_depth_streak += 1
                        if zero_depth_streak >= 10 and not self._calibration_busy:
                            logger.info("Kinect IR depth stream idle after tilt; auto-recovering...")
                            self.driver.recover_depth_stream()
                            zero_depth_streak = 0
                    else:
                        zero_depth_streak = 0

                    with self._lock:
                        self._latest_depth_mm = depth_mm
                        if (
                            valid_px >= 2000
                            and self._calibrating_target > 0
                            and len(self._calibrating_frames) < self._calibrating_target
                        ):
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

                # Closed-loop Insta360-style vertical person auto-tracking
                self._update_auto_tracking(detected)

                dt = max(1e-3, time.perf_counter() - t0)
                inst_fps = 1.0 / dt
                ema_fps = inst_fps if ema_fps == 0.0 else (0.85 * ema_fps + 0.15 * inst_fps)

                # Only render HUD/depth in the hot loop if the V4L2 virtual webcam explicitly requests that mode;
                # HTTP JPEGs (/snapshot.jpg, /depth.jpg, /stream.mjpg) are lazy-encoded on demand in get_jpeg().
                cam_mode = self.webcam.mode
                annot_bgr = (
                    render_hud_annotated_bgr(
                        rgb,
                        detected,
                        ema_fps,
                        self.driver.tilt_deg,
                        room_calibrated=bool(base_depth is not None),
                        tracking_enabled=self._tracking_enabled,
                    )
                    if cam_mode == "hud"
                    else None
                )
                depth_bgr = render_depth_colormap_bgr(depth_mm) if cam_mode == "depth" else None

                # Push live frame to V4L2 virtual webcam (/dev/video0) for Discord/OBS/Browser
                self.webcam.write_frame(rgb, annot_bgr, depth_bgr)

                with self._lock:
                    self._online = True
                    self._fps = round(ema_fps, 1)
                    self._objects = detected
                    self._summary = self._build_summary(detected)
                    self._updated_at = round(time.time(), 2)
                    self._latest_rgb = rgb
                    self._frame_count += 1
                    frame_num = self._frame_count

                del results, annot_bgr, depth_bgr
                if frame_num % 300 == 0:
                    gc.collect()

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
                "zero_offset_deg": self.driver.zero_offset_deg,
                "tracking_enabled": self._tracking_enabled,
                "webcam_active": self.webcam.active,
                "webcam_device": self.webcam.device_path if self.webcam.active else None,
                "webcam_mode": self.webcam.mode,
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
            frame_id = self._frame_count
            if kind == "raw":
                if self._raw_jpg and self._raw_jpg_frame == frame_id:
                    return self._raw_jpg
                rgb = self._latest_rgb
                depth_mm = None
                detected = None
                fps = self._fps
                room_cal = False
                tracking = False
            elif kind == "depth":
                if self._depth_jpg and self._depth_jpg_frame == frame_id:
                    return self._depth_jpg
                rgb = None
                depth_mm = self._latest_depth_mm
                detected = None
                fps = self._fps
                room_cal = False
                tracking = False
            else:
                if self._annot_jpg and self._annot_jpg_frame == frame_id:
                    return self._annot_jpg
                rgb = self._latest_rgb
                depth_mm = None
                detected = list(self._objects)
                fps = self._fps
                room_cal = bool(self._baseline_depth_mm is not None)
                tracking = self._tracking_enabled
            tilt_deg = self.driver.tilt_deg

        if kind == "raw":
            if rgb is None:
                return self._raw_jpg
            raw_bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
            _, enc = cv2.imencode(".jpg", raw_bgr, [cv2.IMWRITE_JPEG_QUALITY, 82])
            jpg = enc.tobytes()
            with self._lock:
                self._raw_jpg = jpg
                self._raw_jpg_frame = frame_id
            return jpg

        if kind == "depth":
            if depth_mm is None:
                return self._depth_jpg
            depth_bgr = render_depth_colormap_bgr(depth_mm)
            _, enc = cv2.imencode(".jpg", depth_bgr, [cv2.IMWRITE_JPEG_QUALITY, 75])
            jpg = enc.tobytes()
            with self._lock:
                self._depth_jpg = jpg
                self._depth_jpg_frame = frame_id
            return jpg

        if rgb is None:
            return self._annot_jpg
        annot_bgr = render_hud_annotated_bgr(
            rgb,
            detected or [],
            fps,
            tilt_deg,
            room_calibrated=room_cal,
            tracking_enabled=tracking,
        )
        _, enc = cv2.imencode(".jpg", annot_bgr, [cv2.IMWRITE_JPEG_QUALITY, 78])
        jpg = enc.tobytes()
        with self._lock:
            self._annot_jpg = jpg
            self._annot_jpg_frame = frame_id
        return jpg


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
                n_frames = int(body.get("frames", 16))
                home_motor = bool(body.get("home_motor", True))
                find_person = bool(body.get("find_person", True))
                res = engine.calibrate_room(num_frames=n_frames, home_motor=home_motor, find_person=find_person)
                self._send_json(res, status=200 if res.get("success") else 503)
                return

            if parsed.path == "/reset_room":
                res = engine.reset_room_calibration()
                self._send_json(res)
                return

            if parsed.path == "/find_person":
                enable_trk = bool(body.get("enable_tracking", False))
                res = engine.find_person(enable_tracking=enable_trk)
                self._send_json(res)
                return

            if parsed.path == "/tracking":
                enabled = bool(body.get("enabled", True))
                res = engine.set_tracking(enabled=enabled)
                self._send_json(res)
                return

            if parsed.path == "/webcam":
                mode = engine.webcam.set_mode(str(body.get("mode", "raw")))
                self._send_json({
                    "success": True,
                    "webcam_active": engine.webcam.active,
                    "webcam_device": engine.webcam.device_path,
                    "webcam_mode": mode,
                    "message": f"Kinect virtual webcam ({engine.webcam.device_path}) switched to {mode.upper()} mode.",
                })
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
    parser.add_argument("--v4l2-device", default="/dev/video0")
    args = parser.parse_args()

    engine = KinectVisionEngine(
        model_name=args.model,
        conf_threshold=args.conf,
        target_fps=args.fps,
        v4l2_device=args.v4l2_device,
    )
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
