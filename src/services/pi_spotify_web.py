"""
Local Raspberry Pi Spotify Web Player Controller (Chromium Widevine via Chrome DevTools Protocol).
Provides zero-API-restriction, sub-20ms playback status, track metadata, pause/resume (for acoustic
wake-word ducking), and track skip controls for the standalone `jarvis-spotify.service` Chromium tab.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import socket
import struct
import time
import urllib.request
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)


class PiSpotifyWebService:
    """Controls the local Chromium Widevine Spotify Web Player tab over 127.0.0.1 CDP."""

    def __init__(self, cdp_host: str = "127.0.0.1", cdp_port: int = 9222, timeout: float = 0.5):
        self.cdp_host = cdp_host
        self.cdp_port = int(cdp_port)
        self.timeout = float(timeout)
        self._last_state: Dict[str, Any] = {
            "available": False,
            "status": "STOPPED",
            "track": None,
            "artist": None,
        }
        self._last_probe_ts: float = 0.0
        self._last_unavailable_ts: float = 0.0

    def _find_spotify_page(self) -> Optional[Dict[str, Any]]:
        """Locates the open.spotify.com page target from Chromium's local CDP endpoint."""
        now = time.monotonic()
        # Avoid hammering localhost on workstation/tests where port 9222 is closed
        if (now - self._last_unavailable_ts) < 3.0 and not self._last_state.get("available"):
            return None
        url = f"http://{self.cdp_host}:{self.cdp_port}/json"
        try:
            with urllib.request.urlopen(url, timeout=min(0.25, self.timeout)) as resp:
                targets = json.loads(resp.read().decode("utf-8", errors="ignore"))
        except Exception:
            self._last_unavailable_ts = now
            self._last_state["available"] = False
            return None

        for target in targets:
            if target.get("type") == "page" and "spotify.com" in str(target.get("url", "")):
                return target
        self._last_state["available"] = False
        return None

    def _eval_js(self, expression: str) -> Optional[Any]:
        """Evaluates a JS expression inside the Spotify Web Player tab via RFC6455 CDP WebSocket."""
        page = self._find_spotify_page()
        if not page:
            return None
        ws_url = str(page.get("webSocketDebuggerUrl") or "")
        prefix = f"ws://{self.cdp_host}:{self.cdp_port}"
        if not ws_url.startswith(prefix):
            return None
        path = ws_url[len(prefix):]

        sock = None
        try:
            sock = socket.create_connection((self.cdp_host, self.cdp_port), timeout=self.timeout)
            sock.settimeout(self.timeout)
            ws_key = base64.b64encode(os.urandom(16)).decode("ascii")
            handshake = (
                f"GET {path} HTTP/1.1\r\n"
                f"Host: {self.cdp_host}:{self.cdp_port}\r\n"
                f"Upgrade: websocket\r\n"
                f"Connection: Upgrade\r\n"
                f"Sec-WebSocket-Key: {ws_key}\r\n"
                f"Sec-WebSocket-Version: 13\r\n\r\n"
            )
            sock.sendall(handshake.encode("ascii"))

            resp = b""
            while b"\r\n\r\n" not in resp:
                chunk = sock.recv(4096)
                if not chunk:
                    return None
                resp += chunk

            payload = json.dumps(
                {
                    "id": 1,
                    "method": "Runtime.evaluate",
                    "params": {"expression": expression, "returnByValue": True},
                }
            ).encode("utf-8")
            mask = os.urandom(4)
            hdr = bytearray([0x81])
            n = len(payload)
            if n < 126:
                hdr.append(0x80 | n)
            elif n < 65536:
                hdr.append(0x80 | 126)
                hdr.extend(struct.pack("!H", n))
            else:
                hdr.append(0x80 | 127)
                hdr.extend(struct.pack("!Q", n))
            masked = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
            sock.sendall(bytes(hdr) + mask + masked)

            # Read WebSocket frames until matching response id=1 arrives
            for _ in range(12):
                frame = self._recv_ws_frame(sock)
                if frame is None:
                    break
                try:
                    msg = json.loads(frame.decode("utf-8", errors="ignore"))
                except Exception:
                    continue
                if msg.get("id") == 1:
                    return msg.get("result", {}).get("result", {}).get("value")
        except Exception as exc:
            logger.debug(f"PiSpotifyWeb CDP eval failed: {exc}")
            return None
        finally:
            if sock is not None:
                try:
                    sock.close()
                except Exception:
                    pass
        return None

    @staticmethod
    def _recv_exact(sock: socket.socket, n: int) -> Optional[bytes]:
        buf = bytearray()
        while len(buf) < n:
            chunk = sock.recv(n - len(buf))
            if not chunk:
                return None
            buf.extend(chunk)
        return bytes(buf)

    @classmethod
    def _recv_ws_frame(cls, sock: socket.socket) -> Optional[bytes]:
        hdr = cls._recv_exact(sock, 2)
        if not hdr:
            return None
        opcode = hdr[0] & 0x0F
        masked = bool(hdr[1] & 0x80)
        length = hdr[1] & 0x7F
        if length == 126:
            ext = cls._recv_exact(sock, 2)
            if not ext:
                return None
            length = struct.unpack("!H", ext)[0]
        elif length == 127:
            ext = cls._recv_exact(sock, 8)
            if not ext:
                return None
            length = struct.unpack("!Q", ext)[0]
        mask_key = cls._recv_exact(sock, 4) if masked else None
        data = cls._recv_exact(sock, length) if length > 0 else b""
        if data is None:
            return None
        if mask_key:
            data = bytes(b ^ mask_key[i & 3] for i, b in enumerate(data))
        if opcode == 0x8:  # close frame
            return None
        return data

    def get_state(self, force: bool = False) -> Dict[str, Any]:
        """Reads current playback state and track/artist metadata from the Spotify Web Player DOM."""
        now = time.monotonic()
        if not force and (now - self._last_probe_ts) < 0.35:
            cached = dict(self._last_state)
            if (
                cached.get("available")
                and cached.get("status") == "PLAYING"
                and isinstance(cached.get("position_ms"), (int, float))
            ):
                elapsed_ms = int(round((now - self._last_probe_ts) * 1000.0))
                pos = int(cached["position_ms"]) + max(0, elapsed_ms)
                dur = cached.get("duration_ms")
                if isinstance(dur, (int, float)) and dur > 0:
                    pos = min(int(dur), pos)
                cached["position_ms"] = pos
            return cached

        expr = """(() => {
          const pp = document.querySelector('[data-testid="control-button-playpause"]');
          const trackEl = document.querySelector('[data-testid="context-item-link"]');
          const widget = document.querySelector('[data-testid="now-playing-widget"]');
          let artistEls = [...document.querySelectorAll('[data-testid="context-item-info-artist"], [data-testid="context-item-info-subtitles"] a')];
          if (!artistEls.length && widget) {
            artistEls = [...widget.querySelectorAll('a[href*="/artist/"]')];
          }
          const pb = document.querySelector('[data-testid="playback-progressbar"] input[type="range"]');
          const pbBar = document.querySelector('[data-testid="progress-bar"]');
          const posTextEl = document.querySelector('[data-testid="playback-position"]');
          const durTextEl = document.querySelector('[data-testid="playback-duration"]');
          const artEl = document.querySelector('[data-testid="cover-art-image"]');
          const msMeta = (navigator.mediaSession && navigator.mediaSession.metadata) ? navigator.mediaSession.metadata : null;
          const label = pp ? (pp.getAttribute('aria-label') || '') : '';
          const title = document.title || '';
          let track = (msMeta && msMeta.title) ? String(msMeta.title).trim() : (trackEl ? trackEl.textContent.trim() : null);
          let artist = (msMeta && msMeta.artist)
            ? String(msMeta.artist).trim()
            : (artistEls.length ? [...new Set(artistEls.map(e => e.textContent.trim()).filter(Boolean))].join(', ') : null);
          if (title.includes(' \\u2022 ')) {
            const parts = title.split(' \\u2022 ');
            if (!track && parts[0]) track = parts[0].trim();
            if (!artist && parts[1]) artist = parts[1].trim();
          }
          let status = 'STOPPED';
          if (pp && !pp.disabled) {
            const low = label.toLowerCase();
            if (low.includes('pause')) status = 'PLAYING';
            else if (low.includes('play') && track) status = 'PAUSED';
          }
          const parseClockMs = (txt) => {
            if (!txt) return null;
            const p = String(txt).trim().split(':').map(Number);
            if (p.some(Number.isNaN)) return null;
            if (p.length === 2) return (p[0] * 60 + p[1]) * 1000;
            if (p.length === 3) return (p[0] * 3600 + p[1] * 60 + p[2]) * 1000;
            return null;
          };
          const rawMaxAttr = pb ? pb.getAttribute('max') : null;
          let duration_ms = (rawMaxAttr !== null && rawMaxAttr !== '') ? Math.round(Number(rawMaxAttr)) : null;
          if (!duration_ms && durTextEl) duration_ms = parseClockMs(durTextEl.textContent);

          // IMPORTANT: Use pb.getAttribute('value') instead of pb.value because <input type="range" step="5000">
          // snaps the DOM .value property to 5000ms (5-second) multiples, whereas the HTML attribute holds the exact ms!
          const rawValAttr = pb ? pb.getAttribute('value') : null;
          let raw_pos_ms = (rawValAttr !== null && rawValAttr !== '') ? Math.round(Number(rawValAttr)) : null;
          if (raw_pos_ms === null && pbBar && duration_ms) {
            const st = pbBar.getAttribute('style') || '';
            const m = st.match(/--progress-bar-transform:\\s*([0-9.]+)%/);
            if (m) raw_pos_ms = Math.round(( parseFloat(m[1]) / 100.0 ) * duration_ms);
          }
          if (raw_pos_ms === null && posTextEl) {
            raw_pos_ms = parseClockMs(posTextEl.textContent);
          }

          // Install in-page MutationObserver on pb's value attribute for sub-second interpolation between 1s React ticks
          if (pb && raw_pos_ms !== null) {
            if (!window.__jarvisPb || window.__jarvisPb.el !== pb) {
              if (window.__jarvisPb && window.__jarvisPb.obs) {
                try { window.__jarvisPb.obs.disconnect(); } catch (e) {}
              }
              window.__jarvisPb = { el: pb, val: raw_pos_ms, ts: performance.now(), obs: null };
              const obs = new MutationObserver(() => {
                const v = pb.getAttribute('value');
                if (v !== null && v !== '') {
                  const num = Math.round(Number(v));
                  if (!Number.isNaN(num) && num !== window.__jarvisPb.val) {
                    window.__jarvisPb.val = num;
                    window.__jarvisPb.ts = performance.now();
                  }
                }
              });
              obs.observe(pb, { attributes: true, attributeFilter: ['value'] });
              window.__jarvisPb.obs = obs;
            } else if (window.__jarvisPb.val !== raw_pos_ms) {
              window.__jarvisPb.val = raw_pos_ms;
              window.__jarvisPb.ts = performance.now();
            }
          }

          let position_ms = raw_pos_ms;
          if (position_ms !== null && status === 'PLAYING' && window.__jarvisPb && window.__jarvisPb.val === raw_pos_ms) {
            const subElapsed = Math.max(0, Math.min(1250, performance.now() - window.__jarvisPb.ts));
            position_ms = Math.round(raw_pos_ms + subElapsed);
            if (duration_ms && duration_ms > 0) position_ms = Math.min(duration_ms, position_ms);
          }

          let art_url = artEl ? artEl.src : null;
          if (!art_url && msMeta && Array.isArray(msMeta.artwork) && msMeta.artwork.length) {
            art_url = msMeta.artwork[msMeta.artwork.length - 1].src || null;
          }
          return { available: true, status, track, artist, title, position_ms, duration_ms, art_url };
        })()"""
        val = self._eval_js(expr)
        self._last_probe_ts = now
        if isinstance(val, dict) and val.get("available"):
            self._last_state = {
                "available": True,
                "status": val.get("status", "STOPPED"),
                "track": val.get("track"),
                "artist": val.get("artist"),
                "position_ms": val.get("position_ms"),
                "duration_ms": val.get("duration_ms"),
                "art_url": val.get("art_url"),
                "position_updated_at": round(time.time(), 3),
            }
        else:
            self._last_state = {
                "available": False,
                "status": "STOPPED",
                "track": None,
                "artist": None,
                "position_ms": None,
                "duration_ms": None,
                "art_url": None,
                "position_updated_at": round(time.time(), 3),
            }
        return dict(self._last_state)

    def is_available(self) -> bool:
        return bool(self.get_state().get("available"))

    def is_playing(self) -> bool:
        return self.get_state().get("status") == "PLAYING"

    def has_track(self) -> bool:
        st = self.get_state()
        return bool(st.get("available") and st.get("track"))

    def pause(self) -> Dict[str, Any]:
        expr = """(() => {
          const pp = document.querySelector('[data-testid="control-button-playpause"]');
          if (!pp) return { clicked: false, reason: 'no_button' };
          const label = (pp.getAttribute('aria-label') || '').toLowerCase();
          if (label.includes('pause')) {
            pp.click();
            return { clicked: true, state: 'PAUSED' };
          }
          return { clicked: false, state: 'ALREADY_PAUSED' };
        })()"""
        res = self._eval_js(expr)
        self._last_probe_ts = 0.0
        if isinstance(res, dict) and res.get("clicked"):
            self._last_state["status"] = "PAUSED"
            return {"success": True, "message": "Paused Spotify playback on TV."}
        return {"success": False, "message": "Spotify Web Player is not currently playing."}

    def resume(self) -> Dict[str, Any]:
        expr = """(() => {
          const pp = document.querySelector('[data-testid="control-button-playpause"]');
          if (!pp || pp.disabled) return { clicked: false, reason: 'no_button' };
          const label = (pp.getAttribute('aria-label') || '').toLowerCase();
          if (label.includes('play') && !label.includes('pause')) {
            pp.click();
            return { clicked: true, state: 'PLAYING' };
          }
          return { clicked: false, state: 'ALREADY_PLAYING' };
        })()"""
        res = self._eval_js(expr)
        self._last_probe_ts = 0.0
        if isinstance(res, dict) and res.get("clicked"):
            self._last_state["status"] = "PLAYING"
            return {"success": True, "message": "Resumed Spotify playback."}
        return {"success": False, "message": "Spotify Web Player could not be resumed."}

    def next_track(self) -> Dict[str, Any]:
        expr = """(() => {
          const btn = document.querySelector('[data-testid="control-button-skip-forward"]');
          if (!btn || btn.disabled) return false;
          btn.click();
          return true;
        })()"""
        if self._eval_js(expr):
            self._last_probe_ts = 0.0
            return {"success": True, "message": "Skipped to the next Spotify track."}
        return {"success": False, "message": "Could not skip Spotify track."}

    def previous_track(self) -> Dict[str, Any]:
        expr = """(() => {
          const btn = document.querySelector('[data-testid="control-button-skip-back"]');
          if (!btn || btn.disabled) return false;
          btn.click();
          return true;
        })()"""
        if self._eval_js(expr):
            self._last_probe_ts = 0.0
            return {"success": True, "message": "Returned to the previous Spotify track."}
        return {"success": False, "message": "Could not return to previous Spotify track."}
