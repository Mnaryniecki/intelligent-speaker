"""
Unit tests for Kinect 3D Vision Projection, Room Calibration Baseline, VisionService,
and Tier 1 / LLM Vision Routing.
"""

import numpy as np
from src.router.classifier import DeterministicClassifier
from src.router.engine import HybridRouter
from src.services.vision_service import VisionService


def test_project_bbox_to_3d_and_room_baseline_foreground():
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
    from kinect_vision_bridge import project_bbox_to_3d, KINECT_H, KINECT_W

    # Room baseline wall at 2500 mm everywhere
    baseline = np.full((KINECT_H, KINECT_W), 2500, dtype=np.uint16)
    live = baseline.copy()
    # Place a new foreground object at 1100 mm right in the center
    live[180:300, 260:380] = 1100

    fg = project_bbox_to_3d((260, 180, 380, 300), live, tilt_deg=0.0, baseline_depth_mm=baseline)
    assert fg["sector"] == "center"
    assert abs(fg["z_cm"] - 110.0) < 1.0
    assert fg["is_new"] is True

    # Static background object sitting at the baseline depth (2480 mm -> diff 20 mm < 180 mm)
    live[100:200, 480:600] = 2480
    bg = project_bbox_to_3d((480, 100, 600, 200), live, tilt_deg=0.0, baseline_depth_mm=baseline)
    assert bg["sector"] == "right"
    assert bg["is_new"] is False


def test_vision_tier1_classifier_and_router_tools(monkeypatch):
    clf = DeterministicClassifier()

    m_cal = clf.classify("calibrate the room")
    assert m_cal is not None and m_cal.intent == "CALIBRATE_ROOM"

    m_reset = clf.classify("reset room calibration")
    assert m_reset is not None and m_reset.intent == "RESET_ROOM_CALIBRATION"

    m_up = clf.classify("tilt the camera up 10")
    assert m_up is not None and m_up.intent == "TILT_CAMERA" and m_up.params["delta"] == 10

    m_lvl = clf.classify("tilt camera level")
    assert m_lvl is not None and m_lvl.intent == "TILT_CAMERA" and m_lvl.params["degrees"] == 0

    m_fol = clf.classify("follow me")
    assert m_fol is not None and m_fol.intent == "CAMERA_TRACKING" and m_fol.params["enabled"] is True

    m_stop = clf.classify("stop following me")
    assert m_stop is not None and m_stop.intent == "CAMERA_TRACKING" and m_stop.params["enabled"] is False

    m_find = clf.classify("find me")
    assert m_find is not None and m_find.intent == "FIND_PERSON"

    router = HybridRouter()
    assert router._should_enable_tools("what do you see right now") is True
    assert router._should_enable_tools("what am I holding") is True
    assert router._should_enable_tools("describe the room") is True

    tool_names = {t["function"]["name"] for t in router._get_tools_spec()}
    assert {
        "get_detected_objects",
        "analyze_camera_view",
        "tilt_camera",
        "calibrate_room",
        "reset_room_calibration",
    }.issubset(tool_names)

    # Mock vision bridge and verify prompt context & Tier 1 dispatch
    monkeypatch.setattr(
        router.services.vision,
        "get_scene",
        lambda force=False: {
            "online": True,
            "tilt_deg": 5,
            "summary": "person (1.40m, center), cup (0.65m, right)",
            "objects": [{"label": "person", "distance_cm": 140.0, "sector": "center", "is_new": True}],
            "new_objects": [{"label": "person", "distance_cm": 140.0, "sector": "center", "is_new": True}],
            "room_calibration": {"calibrated": True, "median_depth_m": 2.4},
        },
    )
    prompt = router._get_system_prompt()
    assert "Live Kinect 3D Vision" in prompt
    assert "person (1.40m, center)" in prompt
    assert "Foreground/New" in prompt

    monkeypatch.setattr(router.services.vision, "calibrate_room", lambda: {"success": True, "message": "Room calibrated."})
    ctx = router.process_query("calibrate the room")
    assert ctx.selected_tier == "EDGE"
    assert ctx.action_dispatched == "CALIBRATE_ROOM"
    assert "calibrated" in ctx.response_text.lower()
