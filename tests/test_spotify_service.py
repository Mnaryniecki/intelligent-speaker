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


from unittest.mock import patch, MagicMock
import subprocess

def test_spotify_service_mock_playback():
    sp_service = SpotifyService(use_mpris=False)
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
    mock_spotify = SpotifyService(use_mpris=False)
    media = MediaService(initial_volume=65, spotify=mock_spotify)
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


def test_spotify_service_mpris_dispatch():
    """Validates MPRIS playerctl command generation and metadata synchronization."""
    with patch("shutil.which", return_value="/usr/bin/playerctl"), \
         patch("subprocess.run") as mock_subproc:

        # Configure mock responses for status, metadata, and volume
        def mock_run(cmd, **kwargs):
            res = MagicMock()
            res.returncode = 0
            if "status" in cmd:
                res.stdout = "Playing\n"
            elif "metadata" in cmd:
                res.stdout = "Daft Punk;;Get Lucky\n"
            elif "volume" in cmd and len(cmd) == 4:
                res.stdout = "0.75\n"
            else:
                res.stdout = ""
            return res

        mock_subproc.side_effect = mock_run

        sp = SpotifyService(use_mpris=True)
        assert sp._is_mpris_available() is True

        # Test play via MPRIS
        res_play = sp.play("play 6arelyhuman radio")
        assert res_play["success"] is True
        assert res_play["mode"] == "mpris"
        assert res_play["is_radio"] is True
        assert res_play["artist"] == "Daft Punk"
        assert res_play["track"] == "Get Lucky"

        # Test pause
        res_pause = sp.pause()
        assert res_pause["success"] is True
        assert res_pause["mode"] == "mpris"
        assert res_pause["status"] == "PAUSED"

        # Test resume
        res_resume = sp.resume()
        assert res_resume["success"] is True
        assert res_resume["mode"] == "mpris"
        assert res_resume["status"] == "PLAYING"

        # Test volume
        res_vol = sp.set_volume(80)
        assert res_vol["success"] is True
        assert res_vol["mode"] == "mpris"
        assert res_vol["volume"] == 80

        # Test stop
        res_stop = sp.stop()
        assert res_stop["success"] is True
        assert res_stop["mode"] == "mpris"
        assert res_stop["status"] == "STOPPED"

