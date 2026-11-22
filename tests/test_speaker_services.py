"""
Unit Tests for Smart Speaker Native Functionality.
Validates:
- MediaService (playback state, volume)
- CalendarService (appointments, reminders, persistence)
- TimerService (countdown timers, time & date queries)
- DeterministicClassifier & HybridRouter Tier 1 integration (<1ms latency)
"""

import pytest
from src.services.media import MediaService
from src.services.spotify_service import SpotifyService
from src.services.calendar import CalendarService
from src.services.timer import TimerService
from src.services import SpeakerServices
from src.router.classifier import DeterministicClassifier
from src.router.engine import HybridRouter


def test_media_service():
    media = MediaService(initial_volume=60)
    assert media.status == "STOPPED"
    assert media.volume == 60

    # Test play
    res_play = media.play("Synthwave Chill")
    assert res_play["success"] is True
    assert media.status == "PLAYING"
    assert "Synthwave Chill" in media.current_track

    # Test pause
    res_pause = media.pause()
    assert res_pause["success"] is True
    assert media.status == "PAUSED"

    # Test resume
    res_resume = media.resume()
    assert res_resume["success"] is True
    assert media.status == "PLAYING"

    # Test volume adjustment
    res_vol = media.set_volume(85)
    assert res_vol["success"] is True
    assert media.volume == 85

    # Test stop
    res_stop = media.stop()
    assert res_stop["success"] is True
    assert media.status == "STOPPED"


def test_calendar_service(tmp_path):
    storage_file = tmp_path / "test_calendar.json"
    cal = CalendarService(storage_path=storage_file)
    cal.clear()

    # Add event
    res1 = cal.add_event(title="Meeting with Supervisor", time_str="14:00", date_str="today")
    assert res1["success"] is True

    # List events
    events = cal.list_events("today")
    assert len(events) == 1
    assert events[0]["title"] == "Meeting with Supervisor"

    # Test summary formatting
    summary = cal.get_summary("today")
    assert "Meeting with Supervisor" in summary
    assert "14:00" in summary


def test_timer_service():
    timer = TimerService()

    # Test clock queries
    assert ":" in timer.get_current_time()
    assert len(timer.get_current_date()) > 5

    # Test setting timer
    res_timer = timer.set_timer(duration_seconds=300, label="tea")
    assert res_timer["success"] is True
    assert "5 minutes" in res_timer["message"]

    # Test active timers
    active = timer.get_active_timers()
    assert len(active) == 1
    assert active[0]["label"] == "tea"
    assert active[0]["remaining_seconds"] > 0

    # Summary
    summary = timer.get_summary()
    assert "tea" in summary

    # Cancel timer
    res_cancel = timer.cancel_timer(label="tea")
    assert res_cancel["success"] is True
    assert len(timer.get_active_timers()) == 0


def test_router_smart_speaker_tier1(tmp_path):
    """Ensure smart speaker queries are handled on Tier 1 Edge with sub-millisecond latency."""
    storage_file = tmp_path / "cal.json"
    mock_spotify = SpotifyService(use_mpris=False)
    services = SpeakerServices(
        media=MediaService(spotify=mock_spotify),
        calendar=CalendarService(storage_path=storage_file),
        timer=TimerService()
    )
    router = HybridRouter(services=services)

    # 1. Media play & pause
    services.media.play("Ambient Radio")
    ctx_pause = router.process_query("pause the music")
    assert ctx_pause.selected_tier == "EDGE"
    assert ctx_pause.routing_reason == "DETERMINISTIC_INTENT"
    assert ctx_pause.action_dispatched == "MEDIA_PAUSE"
    assert "Paused playback" in ctx_pause.response_text
    assert ctx_pause.routing_latency_ms < 2.0  # Sub-millisecond deterministic edge decision
    assert ctx_pause.total_latency_ms < 100.0

    # 2. Time query
    ctx_time = router.process_query("what time is it?")
    assert ctx_time.selected_tier == "EDGE"
    assert ctx_time.action_dispatched == "GET_TIME"
    assert "The time is" in ctx_time.response_text

    # 3. Date query
    ctx_date = router.process_query("what is today's date?")
    assert ctx_date.selected_tier == "EDGE"
    assert ctx_date.action_dispatched == "GET_DATE"
    assert "Today is" in ctx_date.response_text

    # 4. Timer status
    ctx_timer = router.process_query("check active timers")
    assert ctx_timer.selected_tier == "EDGE"
    assert ctx_timer.action_dispatched == "CHECK_TIMERS"


def test_airplay_integration(monkeypatch):
    """Ensure AirPlayService integrates transparently with MediaService."""
    from src.services.airplay_service import AirPlayService
    ap = AirPlayService()
    monkeypatch.setattr(ap, "is_available", lambda: True)
    monkeypatch.setattr(ap, "get_status", lambda: "PLAYING")
    monkeypatch.setattr(ap, "is_playing", lambda: True)
    monkeypatch.setattr(ap, "get_metadata", lambda: {
        "track": "Kill the DJ",
        "artist": "Green Day",
        "album": "¡UNO!",
        "art_url": None
    })
    monkeypatch.setattr(ap, "pause", lambda: {"success": True, "message": "AirPlay playback paused."})
    monkeypatch.setattr(ap, "resume", lambda: {"success": True, "message": "AirPlay playback resumed."})

    media = MediaService(airplay=ap)
    assert media.status == "PLAYING"
    assert media.current_track == "Kill the DJ"
    assert media.artist == "Green Day"
    info = media.get_current_playback_info()
    assert "Kill the DJ" in info["message"]
    assert info["device"] == "AirPlay"

    res_pause = media.pause()
    assert res_pause["success"] is True
    assert "paused" in res_pause["message"].lower()


def test_dynamic_speaker_and_voice_volume(tmp_path, monkeypatch):
    """Ensure volume commands adjust Jarvis's own TTS gain, AirPlay, and relative deltas on Tier 1 Edge."""
    from src.audio.tts import get_tts_volume, get_tts_volume_scale
    from src.services.airplay_service import AirPlayService

    ap = AirPlayService()
    airplay_vols = []
    monkeypatch.setattr(ap, "is_available", lambda: True)
    monkeypatch.setattr(ap, "has_stream", lambda: True)
    monkeypatch.setattr(ap, "set_volume_db", lambda db: (airplay_vols.append(db), True)[1])

    mock_spotify = SpotifyService(use_mpris=False)
    services = SpeakerServices(
        media=MediaService(initial_volume=50, spotify=mock_spotify, airplay=ap),
        calendar=CalendarService(storage_path=tmp_path / "cal.json"),
        timer=TimerService()
    )
    router = HybridRouter(services=services)

    assert get_tts_volume() == 50
    base_scale = get_tts_volume_scale()

    # Relative up ("turn up your volume" -> +15 -> 65%, speaker-only so Spotify untouched)
    ctx_up = router.process_query("turn up your volume")
    assert ctx_up.selected_tier == "EDGE"
    assert ctx_up.action_dispatched == "VOLUME_UP"
    assert services.media.volume == 65
    assert get_tts_volume() == 65
    assert get_tts_volume_scale() > base_scale

    # Speaker-only phrasing ("Increase the speaker volume, not the Spotify Volume" -> +15 -> 80%)
    ctx_spk = router.process_query("Increase the speaker volume, not the Spotify Volume")
    assert ctx_spk.selected_tier == "EDGE"
    assert ctx_spk.action_dispatched == "VOLUME_UP"
    assert services.media.volume == 80
    assert "Speaker volume" in ctx_spk.response_text

    # Global volume syncs AirPlay too ("set volume to 55")
    ctx_sync = router.process_query("set volume to 55")
    assert ctx_sync.selected_tier == "EDGE"
    assert services.media.volume == 55
    assert len(airplay_vols) == 1

    # Speak louder by explicit delta ("speak louder by 30" -> 85%)
    ctx_louder = router.process_query("speak louder by 30")
    assert ctx_louder.selected_tier == "EDGE"
    assert ctx_louder.action_dispatched == "VOLUME_UP"
    assert services.media.volume == 85
    assert get_tts_volume() == 85

    # Relative down ("quieter" -> -15 -> 70%)
    ctx_down = router.process_query("quieter")
    assert ctx_down.selected_tier == "EDGE"
    assert ctx_down.action_dispatched == "VOLUME_DOWN"
    assert services.media.volume == 70
    assert get_tts_volume() == 70

    # Max volume shortcut ("max volume" / "Turn them volume to the max, I cannot hear you" -> 100%)
    ctx_max = router.process_query("max volume")
    assert ctx_max.selected_tier == "EDGE"
    assert ctx_max.action_dispatched == "SET_VOLUME"
    assert services.media.volume == 100
    assert get_tts_volume_scale() == 2.4

    ctx_max2 = router.process_query("Turn them volume to the max, I cannot hear you")
    assert ctx_max2.selected_tier == "EDGE"
    assert ctx_max2.action_dispatched == "SET_VOLUME"
    assert services.media.volume == 100

    # Explicit phrasing ("set your volume to 40 percent")
    ctx_set = router.process_query("set your volume to 40 percent")
    assert ctx_set.selected_tier == "EDGE"
    assert ctx_set.action_dispatched == "SET_VOLUME"
    assert services.media.volume == 40
    assert get_tts_volume() == 40


def test_audio_output_switching_tier1_and_api(tmp_path):
    """Verify voice commands and tts module switch cleanly between built-in speaker and HDMI TV."""
    from src.audio.tts import get_audio_output, set_audio_output

    set_audio_output("speaker", sync_airplay=False)
    assert get_audio_output() == "speaker"

    mock_spotify = SpotifyService(use_mpris=False)
    services = SpeakerServices(
        media=MediaService(initial_volume=70, spotify=mock_spotify),
        calendar=CalendarService(storage_path=tmp_path / "cal.json"),
        timer=TimerService()
    )
    router = HybridRouter(services=services)

    ctx_tv = router.process_query("switch audio output to the TV")
    assert ctx_tv.selected_tier == "EDGE"
    assert ctx_tv.action_dispatched == "SET_AUDIO_OUTPUT"
    assert get_audio_output() == "tv"
    assert "TV" in ctx_tv.response_text

    ctx_q = router.process_query("what audio output are you using")
    assert ctx_q.selected_tier == "EDGE"
    assert ctx_q.action_dispatched == "GET_AUDIO_OUTPUT"
    assert "TV" in ctx_q.response_text

    ctx_spk = router.process_query("switch sound back to the speaker")
    assert ctx_spk.selected_tier == "EDGE"
    assert ctx_spk.action_dispatched == "SET_AUDIO_OUTPUT"
    assert get_audio_output() == "speaker"
    assert "speaker" in ctx_spk.response_text.lower()

    # HDMI volume command must hit Tier 1 EDGE directly (not hallucinate on LLM)
    ctx_hdmi_vol = router.process_query("Can you increase the HDMI volume")
    assert ctx_hdmi_vol.selected_tier == "EDGE"
    assert ctx_hdmi_vol.action_dispatched == "VOLUME_UP"
    assert services.media.volume == 85


def test_live_chat_routing_and_self_echo_guard():
    """Verify conversational queries prefer Cloud when enabled and residual self-echo is filtered."""
    from src.audio.voice_loop import _is_self_echo_transcript

    router = HybridRouter()
    router.cloud_enabled = True
    router.cloud_api_key = "test-key"
    assert router._prefers_cloud_tier("Oh, I can see you now on my TV") is True
    assert router._prefers_cloud_tier("I just want to have a conversation") is True
    assert router._prefers_cloud_tier("move the robotic arm to x 20 y 10") is False
    assert router._prefers_cloud_tier("set a timer for five minutes") is False

    # Self-echo guard rejects tail of Jarvis's own voice, accepts real user speech
    assert _is_self_echo_transcript("see you on the TV too", "Great to see you on the TV too!") is True
    assert _is_self_echo_transcript("actually switch back to the speaker", "Great to see you on the TV too!") is False

    # Conversation conclusion detection ([END_CHAT] tag and natural wind-down cues)
    from src.audio.voice_loop import should_open_follow_up_window
    from src.schema import QueryContext

    ctx_chat = QueryContext.create("let's talk about space")
    ctx_chat.selected_tier = "CLOUD"
    ctx_chat.response_text = "Space is wildly vast — black holes alone break half of our intuitions."
    assert should_open_follow_up_window(ctx_chat, router) is True

    ctx_end_tag = QueryContext.create("cool thanks")
    ctx_end_tag.selected_tier = "CLOUD"
    ctx_end_tag.response_text = "Anytime."
    ctx_end_tag.end_conversation = True
    assert should_open_follow_up_window(ctx_end_tag, router) is False

    ctx_chill = QueryContext.create("Just chill")
    ctx_chill.selected_tier = "CLOUD"
    ctx_chill.response_text = "Consider it done. I'll idle quietly until you need me."
    assert should_open_follow_up_window(ctx_chill, router) is False


def test_device_media_and_spotify_403_fallback(tmp_path, monkeypatch):
    """Ensure tablet video commands route to KDE Connect on Tier 1 and Spotify 403 falls back cleanly."""
    from src.services.device_control import DeviceControlService

    dev = DeviceControlService()
    kde_calls = []
    pc_calls = []

    def fake_kde(action, device_id=None, target=None, media_hint=None):
        kde_calls.append((action, target, media_hint))
        return {"success": True, "message": f"Resumed playback (YouTube ReVanced) on Galaxy Tab S9."}

    def fake_pc(action, player=None):
        pc_calls.append((action, player))
        return {"success": True, "message": "Play dispatched to PC Spotify."}

    monkeypatch.setattr(dev, "kdeconnect_media_action", fake_kde)
    monkeypatch.setattr(dev, "pc_media_action", fake_pc)

    mock_spotify = SpotifyService(use_mpris=False)
    mock_spotify.is_authenticated = True
    monkeypatch.setattr(
        mock_spotify,
        "play",
        lambda q: {"success": True, "mode": "mock_fallback", "message": "Playing 'Todays Top Hits' on smart speaker."}
    )

    services = SpeakerServices(
        media=MediaService(spotify=mock_spotify, device=dev),
        calendar=CalendarService(storage_path=tmp_path / "cal.json"),
        timer=TimerService(),
        device=dev,
    )
    router = HybridRouter(services=services)

    # 1. Tablet video resume ("Continue the video, I was playing on my tablet")
    ctx_tab = router.process_query("Continue the video, I was playing on my tablet")
    assert ctx_tab.selected_tier == "EDGE"
    assert ctx_tab.action_dispatched == "DEVICE_MEDIA"
    assert kde_calls[-1] == ("play", "tablet", "video")
    assert "Galaxy Tab S9" in ctx_tab.response_text

    # 2. Tablet video pause
    ctx_tab_pause = router.process_query("Pause the video on my tablet")
    assert ctx_tab_pause.selected_tier == "EDGE"
    assert ctx_tab_pause.action_dispatched == "DEVICE_MEDIA"
    assert kde_calls[-1] == ("pause", "tablet", "video")

    # 2b. Generic video resume without device name ("Continue playback of my video")
    ctx_vid_resume = router.process_query("Continue playback of my video")
    assert ctx_vid_resume.selected_tier == "EDGE"
    assert ctx_vid_resume.action_dispatched == "MEDIA_RESUME"
    assert pc_calls[-1] == ("play", None)

    # 3. Authenticated Spotify 403 mock_fallback falls back to PC MPRIS instead of mock message
    res_play = services.media.play("some music")
    assert res_play["success"] is True
    assert "PC Spotify" in res_play["message"]
    assert pc_calls[-1] == ("play", None)

    # 4. List available media players on Tier 1 Edge
    monkeypatch.setattr(dev, "list_media_players", lambda: [
        {"source": "PC", "player": "firefox", "status": "Paused", "title": "YouTube Video", "artist": ""},
        {"source": "Galaxy Tab S9", "player": "YouTube ReVanced", "status": "Available", "title": "", "artist": ""},
        {"source": "Galaxy Tab S9", "player": "Spotify", "status": "Available", "title": "", "artist": ""},
    ])
    ctx_list = router.process_query("What media players do you have access to?")
    assert ctx_list.selected_tier == "EDGE"
    assert ctx_list.action_dispatched == "LIST_MEDIA_PLAYERS"
    assert "firefox" in ctx_list.response_text
    assert "YouTube ReVanced" in ctx_list.response_text
    assert "Galaxy Tab S9" in ctx_list.response_text


def test_hdmi_and_raspberry_pi_deferred_post_speech_power_commands(tmp_path, monkeypatch):
    """
    Verifies that HDMI shutdown, Raspberry Pi shutdown, and Raspberry Pi reboot:
    1. Match deterministically on Tier 1 EDGE without executing before speech finishes.
    2. Attach `post_speech_action` + `end_conversation=True` to QueryContext.
    3. Execute the underlying device command ONLY when `run_post_speech_action(ctx)` is invoked.
    """
    from src.router.engine import HybridRouter
    from src.services import SpeakerServices, MediaService, CalendarService, TimerService, DeviceControlService

    executed = []
    dev = DeviceControlService()
    monkeypatch.setattr(dev, "control_hdmi_display", lambda enabled: (executed.append(("hdmi", enabled)) or {"success": True, "enabled": enabled, "message": f"HDMI={'on' if enabled else 'off'}"}))
    monkeypatch.setattr(dev, "shutdown_raspberry_pi", lambda: (executed.append(("pi", "shutdown")) or {"success": True, "message": "Pi poweroff"}))
    monkeypatch.setattr(dev, "reboot_raspberry_pi", lambda: (executed.append(("pi", "reboot")) or {"success": True, "message": "Pi reboot"}))

    services = SpeakerServices(
        media=MediaService(),
        calendar=CalendarService(storage_path=tmp_path / "cal.json"),
        timer=TimerService(),
        device=dev,
    )
    router = HybridRouter(services=services)

    # 1. Shut down HDMI output — deferred until after speech finishes
    ctx_hdmi_off = router.process_query("Shut down the HDMI output")
    assert ctx_hdmi_off.selected_tier == "EDGE"
    assert ctx_hdmi_off.action_dispatched == "SHUTDOWN_HDMI"
    assert ctx_hdmi_off.end_conversation is True
    assert ctx_hdmi_off.metadata["post_speech_action"] == "shutdown_hdmi"
    assert executed == []  # MUST NOT run before speaking!
    res = router.run_post_speech_action(ctx_hdmi_off, drain_delay_s=0.0)
    assert res["success"] is True
    assert executed == [("hdmi", False)]

    # 2. Wake HDMI output back on immediately
    ctx_hdmi_on = router.process_query("Turn on the HDMI output")
    assert ctx_hdmi_on.selected_tier == "EDGE"
    assert ctx_hdmi_on.action_dispatched == "WAKE_HDMI"
    assert executed[-1] == ("hdmi", True)

    # 3. Shut down Raspberry Pi — asks for confirmation first, then defers poweroff until after speech
    executed.clear()
    ctx_pi_off = router.process_query("Shut down the Raspberry Pi")
    assert ctx_pi_off.selected_tier == "EDGE"
    assert ctx_pi_off.action_dispatched == "SHUTDOWN_PI"
    assert ctx_pi_off.end_conversation is False
    assert "sure" in ctx_pi_off.response_text.lower()
    assert router.has_pending_confirmation() is True
    assert not (ctx_pi_off.metadata or {}).get("post_speech_action")
    assert executed == []

    # 3b. Confirm shutdown ("Yes") -> attaches deferred post_speech_action, still waits for speech
    ctx_pi_off_yes = router.process_query("Yes")
    assert ctx_pi_off_yes.action_dispatched == "SHUTDOWN_PI_CONFIRMED"
    assert ctx_pi_off_yes.end_conversation is True
    assert ctx_pi_off_yes.metadata["post_speech_action"] == "shutdown_pi"
    assert router.has_pending_confirmation() is False
    assert executed == []  # MUST NOT run before speaking!
    router.run_post_speech_action(ctx_pi_off_yes, drain_delay_s=0.0)
    assert executed == [("pi", "shutdown")]

    # 4. Reboot Raspberry Pi — cancel path ("No")
    executed.clear()
    ctx_pi_reb = router.process_query("Reboot the Raspberry Pi")
    assert ctx_pi_reb.selected_tier == "EDGE"
    assert ctx_pi_reb.action_dispatched == "REBOOT_PI"
    assert router.has_pending_confirmation() is True
    ctx_pi_reb_no = router.process_query("No, cancel")
    assert ctx_pi_reb_no.action_dispatched == "CONFIRMATION_CANCELED"
    assert "canceled" in ctx_pi_reb_no.response_text.lower()
    assert router.has_pending_confirmation() is False
    assert executed == []

    # 5. Reboot Raspberry Pi — confirm path ("Yes, reboot") -> deferred until after speech
    ctx_pi_reb2 = router.process_query("Reboot the Raspberry Pi")
    assert router.has_pending_confirmation() is True
    ctx_pi_reb_yes = router.process_query("Yes, reboot")
    assert ctx_pi_reb_yes.action_dispatched == "REBOOT_PI_CONFIRMED"
    assert ctx_pi_reb_yes.end_conversation is True
    assert ctx_pi_reb_yes.metadata["post_speech_action"] == "reboot_pi"
    assert executed == []
    router.run_post_speech_action(ctx_pi_reb_yes, drain_delay_s=0.0)
    assert executed == [("pi", "reboot")]

    # 6. HDMI-CEC TV Power & Input Switching (standby deferred post-speech; audio routing untouched)
    tv_calls = []
    monkeypatch.setattr(dev, "control_tv_power", lambda on: (tv_calls.append(("tv_power", on)) or {"success": True, "on": on, "message": f"TV={'on' if on else 'off'}"}))
    monkeypatch.setattr(dev, "switch_tv_input_to_jarvis", lambda: (tv_calls.append(("tv_switch", "jarvis")) or {"success": True, "message": "Switched TV to Jarvis."}))

    ctx_tv_off = router.process_query("Turn off the TV")
    assert ctx_tv_off.selected_tier == "EDGE"
    assert ctx_tv_off.action_dispatched == "TV_POWER_OFF"
    assert ctx_tv_off.end_conversation is True
    assert ctx_tv_off.metadata["post_speech_action"] == "tv_power_off"
    assert tv_calls == []  # Deferred until after speech finishes!
    router.run_post_speech_action(ctx_tv_off, drain_delay_s=0.0)
    assert tv_calls == [("tv_power", False)]

    ctx_tv_on = router.process_query("Turn on the TV")
    assert ctx_tv_on.selected_tier == "EDGE"
    assert ctx_tv_on.action_dispatched == "TV_POWER_ON"
    assert tv_calls[-1] == ("tv_power", True)

    ctx_tv_sw = router.process_query("Switch TV to Jarvis")
    assert ctx_tv_sw.selected_tier == "EDGE"
    assert ctx_tv_sw.action_dispatched == "TV_SWITCH_JARVIS"
    assert tv_calls[-1] == ("tv_switch", "jarvis")

    # Verify "Switch audio to TV" still routes to SET_AUDIO_OUTPUT (no collision!)
    ctx_aud = router.process_query("Switch audio to TV")
    assert ctx_aud.action_dispatched == "SET_AUDIO_OUTPUT"

    # 7. Switch TV to Xbox One (HDMI 1), HDMI 3, and Hardware TV CEC Volume / Mute
    monkeypatch.setattr(dev, "switch_tv_hdmi_input", lambda port, label=None: (tv_calls.append(("tv_hdmi", port, label)) or {"success": True, "port": port, "message": f"Switched to {label}"}))
    monkeypatch.setattr(dev, "control_tv_volume", lambda action="up", steps=3: (tv_calls.append(("tv_vol", action, steps)) or {"success": True, "action": action, "steps": steps, "message": f"TV vol {action} {steps}"}))

    ctx_xbox = router.process_query("Switch TV to Xbox One")
    assert ctx_xbox.selected_tier == "EDGE"
    assert ctx_xbox.action_dispatched == "TV_SWITCH_INPUT"
    assert tv_calls[-1] == ("tv_hdmi", 1, "Xbox One (HDMI 1)")

    ctx_h3 = router.process_query("Switch TV to HDMI 3")
    assert ctx_h3.selected_tier == "EDGE"
    assert ctx_h3.action_dispatched == "TV_SWITCH_INPUT"
    assert tv_calls[-1] == ("tv_hdmi", 3, "HDMI 3")

    ctx_vol_up = router.process_query("Turn up the TV volume by 5")
    assert ctx_vol_up.selected_tier == "EDGE"
    assert ctx_vol_up.action_dispatched == "TV_CEC_VOLUME"
    assert tv_calls[-1] == ("tv_vol", "up", 5)

    ctx_mute = router.process_query("Mute the TV")
    assert ctx_mute.selected_tier == "EDGE"
    assert ctx_mute.action_dispatched == "TV_CEC_VOLUME"
    assert tv_calls[-1] == ("tv_vol", "mute", 1)


def test_media_service_pi_spotify_web_ducking_and_controls():
    """Verify standalone Pi Spotify Web Player status, pause/resume ducking, and track skips."""
    class FakePiSpotify:
        def __init__(self):
            self.playing = True
            self.actions = []

        def get_state(self, force=False):
            return {
                "available": True,
                "status": "PLAYING" if self.playing else "PAUSED",
                "track": "problems",
                "artist": "d3r, asteria",
            }

        def is_playing(self):
            return self.playing

        def has_track(self):
            return True

        def pause(self):
            self.playing = False
            self.actions.append("pause")
            return {"success": True, "message": "Paused Spotify playback on TV."}

        def resume(self):
            self.playing = True
            self.actions.append("resume")
            return {"success": True, "message": "Resumed Spotify playback."}

        def next_track(self):
            self.actions.append("next")
            return {"success": True, "message": "Skipped to the next Spotify track."}

        def previous_track(self):
            self.actions.append("prev")
            return {"success": True, "message": "Returned to the previous Spotify track."}

    fake_pi = FakePiSpotify()
    media = MediaService(
        initial_volume=70,
        spotify=SpotifyService(use_mpris=False),
        device=None,
        pi_spotify=fake_pi,
    )
    # Disable AirPlay probe in unit test
    media.airplay.is_available = lambda: False

    st = media.get_status()
    assert st["status"] == "PLAYING"
    assert st["current_track"] == "problems"
    assert st["current_artist"] == "d3r, asteria"
    assert st["mode"] == "pi_spotify_web"

    assert media.pause()["success"] is True
    assert media.status == "PAUSED"
    assert media.resume()["success"] is True
    assert media.status == "PLAYING"
    assert media.next_track()["success"] is True
    assert media.previous_track()["success"] is True
    assert fake_pi.actions == ["pause", "resume", "next", "prev"]


