"""
Unit tests for Multi-Language Pack Management (Piper ONNX + Whisper + Router + API)
and Raspberry Pi Shutdown -> HDMI-CEC TV Standby integration.
"""

import json
from pathlib import Path
from unittest.mock import MagicMock

import yaml
from fastapi.testclient import TestClient

from src.router.classifier import DeterministicClassifier
from src.router.engine import HybridRouter
from src.services.device_control import DeviceControlService
from src.services.language_manager import LanguageManager


def test_language_manager_install_activate_and_persist(tmp_path, monkeypatch):
    models_dir = tmp_path / "piper"
    settings_path = tmp_path / "settings.yaml"
    settings_path.write_text(
        yaml.safe_dump({"audio": {"whisper_language": "en", "piper_model": "models/piper/en/en_US/ryan/medium/en_US-ryan-medium.onnx"}}),
        encoding="utf-8",
    )

    mgr = LanguageManager(models_dir=models_dir, settings_path=settings_path)
    assert mgr.resolve_language("Polish") == "pl"
    assert mgr.resolve_language("po polsku") == "pl"
    assert mgr.resolve_language("Deutsch") == "de"
    assert mgr.get_active_language() == "en"
    assert mgr.is_installed("pl") is False

    # Simulate download without network
    def fake_download(url: str, dest: Path, timeout: float = 120.0):
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.name.endswith(".json"):
            dest.write_text(json.dumps({"audio": {"sample_rate": 22050}}), encoding="utf-8")
        else:
            dest.write_bytes(b"\x00" * 200_000)

    monkeypatch.setattr(mgr, "_download_file", fake_download)

    inst = mgr.install_language("Polish")
    assert inst["success"] is True
    assert inst["code"] == "pl"
    assert mgr.is_installed("pl") is True

    act = mgr.set_active_language("polski", auto_install=False, persist=True, hot_swap_engines=False)
    assert act["success"] is True
    assert mgr.get_active_language() == "pl"
    assert "Polish" in mgr.get_active_llm_instruction()
    assert "nie" in mgr.get_active_barge_in_keywords()

    saved = yaml.safe_load(settings_path.read_text(encoding="utf-8"))
    assert saved["audio"]["whisper_language"] == "pl"
    assert "pl_PL-jarvis_wg_glos-medium.onnx" in saved["audio"]["piper_model"]


def test_language_tier1_classifier_and_web_api(tmp_path, monkeypatch):
    clf = DeterministicClassifier()
    m_inst = clf.classify("install Polish language")
    assert m_inst is not None and m_inst.intent == "INSTALL_LANGUAGE" and m_inst.params["language"] == "polish"

    m_set = clf.classify("switch language to German")
    assert m_set is not None and m_set.intent == "SET_LANGUAGE" and m_set.params["language"] == "german"

    m_back = clf.classify("switch back to English")
    assert m_back is not None and m_back.intent == "SET_LANGUAGE" and m_back.params["language"] == "english"

    m_tts = clf.classify("Switch the text to speech model to English")
    assert m_tts is not None and m_tts.intent == "SET_LANGUAGE" and m_tts.params["language"] == "english"

    m_pl = clf.classify("mów po polsku")
    assert m_pl is not None and m_pl.intent == "SET_LANGUAGE" and m_pl.params["language"] == "polsku"

    m_list = clf.classify("what languages are installed")
    assert m_list is not None and m_list.intent == "LIST_LANGUAGES"

    from src.web.app import app
    client = TestClient(app)
    res = client.get("/api/languages")
    assert res.status_code == 200
    body = res.json()
    assert "active" in body and isinstance(body["languages"], list)
    codes = {item["code"] for item in body["languages"]}
    assert {"en", "pl", "de", "es", "fr"}.issubset(codes)


def test_shutdown_raspberry_pi_also_turns_off_tv_via_cec(monkeypatch):
    dev = DeviceControlService()
    monkeypatch.setattr(dev, "is_raspberry_pi", lambda: True)

    calls = []

    def fake_tv_power(on: bool, switch_audio_to_speaker: bool = True):
        calls.append(("tv_power", on, switch_audio_to_speaker))
        return {"success": True, "on": on}

    def fake_popen(cmd, *args, **kwargs):
        calls.append(("popen", list(cmd)))
        return MagicMock()

    monkeypatch.setattr(dev, "control_tv_power", fake_tv_power)
    monkeypatch.setattr("src.services.device_control.subprocess.Popen", fake_popen)
    monkeypatch.setattr("src.services.device_control.time.sleep", lambda s: None)

    res = dev.shutdown_raspberry_pi()
    assert res["success"] is True
    assert res["tv_standby"] is True
    # TV standby fires BEFORE systemctl poweroff and preserves persisted 'tv' audio output preference!
    assert calls == [
        ("tv_power", False, False),
        ("popen", ["sudo", "-n", "systemctl", "poweroff"]),
    ]

    # Verify router shutdown confirmation copy mentions turning off the TV
    router = HybridRouter()
    ctx1 = router.process_query("shut down the Raspberry Pi")
    assert "turn off the TV" in ctx1.response_text
    ctx2 = router.process_query("yes")
    assert ctx2.action_dispatched == "SHUTDOWN_PI_CONFIRMED"
    assert "turning off the TV" in ctx2.response_text


def test_non_english_bypasses_tier1_and_exposes_hardware_tools(monkeypatch):
    from src.services.language_manager import get_language_manager
    from src.schema import QueryContext

    mgr = get_language_manager()
    orig_code = mgr._active_code
    try:
        mgr._active_code = "pl"
        router = HybridRouter()

        # When Polish is active, an English Tier 1 phrase like "what time is it" must bypass Tier 1
        routed_tiers = []
        monkeypatch.setattr(router, "_execute_tier2_lan", lambda q, c: (routed_tiers.append("LAN"), setattr(c, "selected_tier", "LAN"), setattr(c, "response_text", "Jest 16:45."), True)[-1])
        monkeypatch.setattr(router, "_execute_tier3_cloud", lambda q, c: (routed_tiers.append("CLOUD"), setattr(c, "selected_tier", "CLOUD"), setattr(c, "response_text", "Jest 16:45."), True)[-1])

        ctx_time = router.process_query("what time is it")
        assert ctx_time.selected_tier in ("LAN", "CLOUD")
        assert len(routed_tiers) == 1

        # Language switch & E-stop still hit Tier 1 immediately even in non-English mode
        monkeypatch.setattr(mgr, "set_active_language", lambda lang, **kw: {"success": True, "message": f"Switched to {lang}."})
        ctx_sw = router.process_query("switch language to English")
        assert ctx_sw.selected_tier == "EDGE"
        assert ctx_sw.action_dispatched == "SET_LANGUAGE"

        # Multilingual confirmation ("tak" / "nie") works in Polish
        ctx_req = QueryContext.create("wyłącz raspberry pi")
        router._execute_tool("system_power_action", {"action": "shutdown_pi"}, ctx_req)
        assert router.has_pending_confirmation() is True
        ctx_yes = router.process_query("tak")
        assert ctx_yes.action_dispatched == "SHUTDOWN_PI_CONFIRMED"

        # Verify newly exposed hardware LLM tools are declared & executable
        tool_names = {t["function"]["name"] for t in router._get_tools_spec()}
        assert {"control_tv_power", "switch_tv_hdmi_input", "control_tv_volume", "set_audio_output", "get_current_time", "system_power_action"}.issubset(tool_names)
        assert "Current local time:" in router._execute_tool("get_current_time", {}, QueryContext.create("która godzina"))
    finally:
        mgr._active_code = orig_code


def test_persona_manager_and_router_self_editing_and_cloud_routing(tmp_path, monkeypatch):
    from src.services.persona_manager import PersonaManager
    from src.schema import QueryContext

    agent_p = tmp_path / "AGENT.md"
    soul_p = tmp_path / "SOUL.md"
    agent_p.write_text("# J.A.R.V.I.S. — Agent Profile\n\n## Learned Room & User Facts\n- Initial fact.\n", encoding="utf-8")
    soul_p.write_text("# J.A.R.V.I.S. — Soul\n\n## Evolved Soul Traits & Preferences\n- Initial trait.\n", encoding="utf-8")

    pm = PersonaManager(agent_path=agent_p, soul_path=soul_p)
    assert "Initial fact." in pm.read_file("agent")
    assert "Initial trait." in pm.read_file("soul")

    res_a = pm.update_file("agent", "The small white box next to the TV is J.A.R.V.I.S.'s own physical enclosure.", mode="append", section="Learned Room & User Facts")
    assert res_a["success"] is True
    assert "small white box" in pm.read_file("agent")

    res_s = pm.update_file("soul", "Speak with extra dry British wit when discussing hardware hacks.", mode="append", section="Evolved Soul Traits & Preferences")
    assert res_s["success"] is True
    assert "dry British wit" in pm.read_file("soul")

    monkeypatch.setattr("src.services.persona_manager._persona_manager_singleton", pm)

    router = HybridRouter()
    sys_prompt = router._get_system_prompt()
    assert "small white box" in sys_prompt
    assert "dry British wit" in sys_prompt

    tool_names = {t["function"]["name"] for t in router._get_tools_spec()}
    assert {"read_agent_file", "update_agent_file", "read_soul_file", "update_soul_file"}.issubset(tool_names)

    ctx = QueryContext.create("Remember that my vintage telephone plugs into my PC microphone jack.")
    out = router._execute_tool(
        "update_agent_file",
        {"content": "Mateusz's vintage telephone plugs into his PC 3.5mm microphone jack.", "mode": "append"},
        ctx,
    )
    assert "Updated AGENT.md" in out
    assert "vintage telephone" in pm.read_file("agent")

    # Verify conversational hardware explanations route to Cloud Gemini instead of being hijacked by 3B LAN tool cues
    assert router._prefers_cloud_tier(
        "This phone is not connected to the speaker, I modified it and connect it via mini jack to my PC as a microphone."
    ) is True
    assert router._prefers_cloud_tier(
        "You see this box, the white box I'm pointing at. This is you."
    ) is True
    assert router._prefers_cloud_tier("Update your soul file to be more witty.") is True


def test_sleep_mode_stops_all_services_and_hey_jarvis_wakes_everything(monkeypatch):
    router = HybridRouter()
    dev = router.services.device
    monkeypatch.setattr(dev, "is_raspberry_pi", lambda: True)

    events = []
    monkeypatch.setattr(
        dev,
        "control_host_reasoning",
        lambda enabled, stop_all=False: (events.append(("host", enabled, stop_all)), {"success": True})[-1],
    )
    monkeypatch.setattr(
        dev,
        "control_tv_power",
        lambda on, switch_audio_to_speaker=True: (events.append(("tv", on)), {"success": True})[-1],
    )
    monkeypatch.setattr(
        "src.services.device_control.subprocess.run",
        lambda cmd, *a, **kw: (events.append(("cmd", list(cmd))), MagicMock(returncode=0))[-1],
    )

    # 1. Enter Sleep Mode via voice command
    ctx_sleep = router.process_query("go to sleep")
    assert ctx_sleep.selected_tier == "EDGE"
    assert ctx_sleep.action_dispatched == "SLEEP_MODE"
    assert ctx_sleep.end_conversation is True
    assert "hey jarvis" not in ctx_sleep.response_text.lower()
    assert ctx_sleep.metadata.get("post_speech_action") == "enter_sleep_mode"

    router.run_post_speech_action(ctx_sleep, drain_delay_s=0.0)
    assert router.is_sleeping is True
    assert router.voice_state == "SLEEPING"
    assert ("host", False, True) in events
    assert ("tv", False) in events
    assert ("cmd", ["sudo", "-n", "systemctl", "stop", "jarvis-kiosk.service"]) in events
    assert ("cmd", ["systemctl", "--user", "stop", "jarvis-spotify.service"]) in events

    # 2. Saying 'Hey Jarvis' (or 'wake up') spins up all Host PC and Pi services
    events.clear()
    res_wake = router.wake_from_sleep_mode(async_services=False)
    assert res_wake["success"] is True
    assert router.is_sleeping is False
    assert router.voice_state == "IDLE"
    assert ("host", True, False) in events
    assert ("cmd", ["systemctl", "--user", "start", "jarvis-spotify.service"]) in events
    assert ("tv", True) in events


def test_self_healing_repair_service_and_tuning_config_awareness(tmp_path, monkeypatch):
    from src.services.tuning_config import TuningConfig

    tuning_p = tmp_path / "tuning.yaml"
    tuning_p.write_text("wake_word:\n  threshold: 0.28\n  sleep_wake_threshold: 0.60\n", encoding="utf-8")
    tc = TuningConfig(path=tuning_p)
    assert tc.get("wake_word", "threshold") == 0.28
    assert tc.get("wake_word", "sleep_wake_threshold") == 0.60
    assert tc.get("barge_in_and_aec", "aec_fine_lag_window_ms") == 45.0

    monkeypatch.setattr("src.services.tuning_config._tuning_singleton", tc)
    router = HybridRouter()
    sys_prompt = router._get_system_prompt()
    assert "config/config.yaml" in sys_prompt
    assert "threshold=0.28" in sys_prompt
    assert "sleep_wake_threshold=0.6" in sys_prompt

    # Verify read_config_file and diagnose_system_issues tools are declared and executable
    from src.schema import QueryContext
    tool_names = {t["function"]["name"] for t in router._get_tools_spec()}
    assert {"read_config_file", "diagnose_system_issues", "repair_system_service"}.issubset(tool_names)

    raw_ww = router._execute_tool("read_config_file", {"section": "wake_word"}, QueryContext.create("read wake_word config"))
    assert "0.28" in raw_ww and "sleep_wake_threshold" in raw_ww

    diag_out = router._execute_tool("diagnose_system_issues", {"focus": "all"}, QueryContext.create("diagnose issues"))
    diag_data = json.loads(diag_out)
    assert diag_data["success"] is True
    assert diag_data["config_thresholds"]["wake_word"]["threshold"] == 0.28
    assert "findings" in diag_data and isinstance(diag_data["findings"], list)

    # Verify Tier 1 classifier and repair_system_service execution for offline Kinect bridge
    clf = DeterministicClassifier()
    # "Can you tell me if your having any issues right now, just run the diagnostics on all systems" must NOT be hijacked by Tier 1 QUERY_HEALTH!
    assert clf.classify("Can you tell me if your having any issues right now, just run the diagnostics on all systems") is None
    assert clf.classify("check robot status") is not None and clf.classify("check robot status").intent == "QUERY_HEALTH"

    m_rep = clf.classify("fix the kinect vision bridge")
    assert m_rep is not None and m_rep.intent == "REPAIR_SERVICE" and m_rep.params["service"] == "kinect"

    executed_cmds = []
    monkeypatch.setattr(
        router.services.device,
        "_execute_cmd",
        lambda cmd, **kw: (executed_cmds.append(list(cmd)), MagicMock(returncode=0))[-1],
    )
    monkeypatch.setattr(router.services.device, "is_raspberry_pi", lambda: False)
    ctx_fix = router.process_query("fix the kinect vision bridge")
    assert ctx_fix.action_dispatched == "REPAIR_SERVICE"
    assert ["/home/melgvor/.local/bin/jarvis-host", "restart-kinect"] in executed_cmds




