"""
Smart Speaker Native Services Package.
Provides non-IoT base speaker capabilities:
- Media playback control & volume
- Calendar appointments & reminders
- Timers, alarms & wall clock queries
"""

from typing import Optional
from .media import MediaService
from .spotify_service import SpotifyService, normalize_artist_entity, parse_music_query
from .calendar import CalendarService
from .timer import TimerService
from .device_control import DeviceControlService
from .vision_service import VisionService


class SpeakerServices:
    """Unified container for native smart home speaker services."""

    def __init__(
        self,
        media: Optional[MediaService] = None,
        calendar: Optional[CalendarService] = None,
        timer: Optional[TimerService] = None,
        device: Optional[DeviceControlService] = None,
        vision: Optional[VisionService] = None,
    ):
        self.device = device or DeviceControlService()
        self.media = media or MediaService(device=self.device)
        self.calendar = calendar or CalendarService()
        self.timer = timer or TimerService()
        self.vision = vision or VisionService()


# Singleton instance for easy shared access
_default_services: Optional[SpeakerServices] = None


def get_speaker_services() -> SpeakerServices:
    """Returns the shared SpeakerServices singleton."""
    global _default_services
    if _default_services is None:
        _default_services = SpeakerServices()
    return _default_services
