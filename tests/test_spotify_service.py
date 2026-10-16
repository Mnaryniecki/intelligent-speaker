"""
Unit Tests for Spotify Service, Phonetic Normalization & Radio Generation.
Validates:
- Phonetic translation of stylized leetspeak artist names ('6arelyhuman', 'd3r', 'kets4eki')
- Dynamic radio playlist intent detection
- Headless mock playback state transitions & volume controls
"""

import pytest
from src.services.spotify_service import (
    SpotifyService,
    normalize_artist_entity,
    parse_music_query
)
from src.services.media import MediaService
from src.router.engine import HybridRouter


def test_phonetic_normalization():
    # 6arelyhuman variants
    assert normalize_artist_entity("barely human") == "6arelyhuman"
    assert normalize_artist_entity("six barely human") == "6arelyhuman"
    assert normalize_artist_entity("play song by barely human") == "play song by 6arelyhuman"

    # d3r variants
    assert normalize_artist_entity("d three r") == "d3r"
    assert normalize_artist_entity("d 3 r") == "d3r"
    assert normalize_artist_entity("d-3-r") == "d3r"

    # kets4eki variants
    assert normalize_artist_entity("kets for eki") == "kets4eki"
    assert normalize_artist_entity("kets 4 eki") == "kets4eki"
    assert normalize_artist_entity("ketsaeki") == "kets4eki"


def test_parse_music_query():
    # Radio detection
    target1, is_radio1 = parse_music_query("play 6arelyhuman radio")
    assert target1 == "6arelyhuman"
    assert is_radio1 is True

    target2, is_radio2 = parse_music_query("start radio for barely human")
    assert target2 == "6arelyhuman"
    assert is_radio2 is True

    target3, is_radio3 = parse_music_query("radio of d three r")
    assert target3 == "d3r"
    assert is_radio3 is True

    # Direct artist / track (non-radio)
    target4, is_radio4 = parse_music_query("put on kets for eki")
    assert target4 == "kets4eki"
    assert is_radio4 is False


def test_spotify_service_mock_playback():
    sp_service = SpotifyService()
    assert sp_service.status == "STOPPED"

    # Test direct playback with phonetic normalization
    res_play = sp_service.play("play barely human")
    assert res_play["success"] is True
    assert sp_service.status == "PLAYING"
    assert sp_service.current_track == "6arelyhuman"
    assert sp_service.is_radio_mode is False

    # Test radio mode
    res_radio = sp_service.play("start radio for d three r")
    assert res_radio["success"] is True
    assert sp_service.is_radio_mode is True
    assert "d3r" in sp_service.current_track
    assert "radio" in res_radio["message"].lower()

    # Test pause, resume, volume, stop
    res_pause = sp_service.pause()
    assert res_pause["success"] is True
    assert sp_service.status == "PAUSED"

    res_resume = sp_service.resume()
    assert res_resume["success"] is True
    assert sp_service.status == "PLAYING"

    res_vol = sp_service.set_volume(85)
    assert res_vol["success"] is True
    assert sp_service.volume == 85

    res_stop = sp_service.stop()
    assert res_stop["success"] is True
    assert sp_service.status == "STOPPED"


def test_media_service_spotify_integration():
    media = MediaService(initial_volume=65)
    assert media.volume == 65

    # Play stylized artist radio through MediaService
    res = media.play("start kets for eki radio")
    assert res["success"] is True
    assert media.status == "PLAYING"
    assert "kets4eki" in media.current_track
    assert res["is_radio"] is True

    # Pause through MediaService
    media.pause()
    assert media.status == "PAUSED"
