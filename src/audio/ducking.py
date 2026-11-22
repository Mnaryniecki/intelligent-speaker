"""
Smooth Sidechain Music Ducking Controller for Raspberry Pi ALSA (`MusicDuck` softvol).
Fades background music (Spotify Web Player, Bluetooth A2DP, AirPlay on `music_tv`) smoothly
from 100% down to ~5% perceived bed while J.A.R.V.I.S. listens and speaks at full volume
on the independent `hdmi_tv` voice bus, then glides music smoothly back to 100%.
"""

from __future__ import annotations

import logging
import math
import os
import shutil
import subprocess
import threading
import time
from typing import Optional

logger = logging.getLogger("music_ducking")


class MusicDuckController:
    """Thread-safe, interruptible smooth ALSA `MusicDuck` softvol fader."""

    def __init__(
        self,
        card: str = "HdmiMix",
        control: str = "MusicDuck",
        duck_level_pct: int = 16,
        full_level_pct: int = 100,
    ):
        self.card = card
        self.control = control
        # With min_dB=-32.0, max_dB=0.0 on ALSA softvol: 16% ~= -26.9 dB (~4.5-5% linear amplitude)
        self.duck_level_pct = max(0, min(100, int(duck_level_pct)))
        self.full_level_pct = max(0, min(100, int(full_level_pct)))
        self._lock = threading.Lock()
        self._current_pct: int = self.full_level_pct
        self._fade_gen: int = 0
        self._is_ducked: bool = False
        self._amixer_bin: Optional[str] = shutil.which("amixer")

    def is_available(self) -> bool:
        """Returns True when Raspberry Pi `HdmiMix` ALSA card and `amixer` are present."""
        return bool(self._amixer_bin and os.path.exists(f"/proc/asound/{self.card}"))

    @property
    def is_ducked(self) -> bool:
        return self._is_ducked

    @property
    def current_pct(self) -> int:
        return self._current_pct

    def _apply_pct(self, pct: int) -> bool:
        val = max(0, min(100, int(pct)))
        if not self.is_available():
            self._current_pct = val
            return False
        try:
            res = subprocess.run(
                [self._amixer_bin, "-c", self.card, "-q", "sset", self.control, f"{val}%"],
                capture_output=True,
                timeout=0.4,
                check=False,
            )
            if res.returncode == 0:
                self._current_pct = val
                return True
        except Exception as exc:
            logger.debug(f"MusicDuck amixer error: {exc}")
        return False

    def fade_to(self, target_pct: int, duration_s: float = 0.5, blocking: bool = False) -> bool:
        """
        Smoothly fades `MusicDuck` from its current level to `target_pct` using a cosine
        ease-in-out curve. Any overlapping fade cancels the previous one cleanly with zero jumps.
        """
        target = max(0, min(100, int(target_pct)))
        if not self.is_available():
            return False

        with self._lock:
            self._fade_gen += 1
            my_gen = self._fade_gen
            start = self._current_pct

        if start == target or duration_s <= 0.02:
            return self._apply_pct(target)

        steps = max(4, int(round(duration_s / 0.03)))
        step_dt = duration_s / float(steps)

        def _run_fade() -> None:
            last_sent = start
            for i in range(1, steps + 1):
                with self._lock:
                    if self._fade_gen != my_gen:
                        return
                # Smooth cosine S-curve: natural slow start and slow settle
                t = i / float(steps)
                eased = 0.5 * (1.0 - math.cos(math.pi * t))
                val = int(round(start + (target - start) * eased))
                if val != last_sent or i == steps:
                    self._apply_pct(val)
                    last_sent = val
                if i < steps:
                    time.sleep(step_dt)

        if blocking:
            _run_fade()
        else:
            threading.Thread(target=_run_fade, daemon=True, name="music-duck-fader").start()
        return True

    def duck(self, duration_s: float = 0.42, blocking: bool = False) -> bool:
        """Smoothly fades background music down from 100% to ~5% bed."""
        self._is_ducked = True
        return self.fade_to(self.duck_level_pct, duration_s=duration_s, blocking=blocking)

    def restore(self, duration_s: float = 1.05, blocking: bool = False) -> bool:
        """Smoothly glides background music from ~5% bed back up to 100%."""
        self._is_ducked = False
        return self.fade_to(self.full_level_pct, duration_s=duration_s, blocking=blocking)
