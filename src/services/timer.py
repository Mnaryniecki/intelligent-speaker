"""
Clock, Timer & Alarm Service for Autonomous Intelligent Speaker.
Tracks countdown timers and provides real-time wall clock and date lookups.
"""

import time
from datetime import datetime
from typing import List, Dict, Any, Optional


class TimerService:
    """Manages countdown timers, alarms, and real-time clock queries for the speaker."""

    def __init__(self):
        self.timers: List[Dict[str, Any]] = []

    def set_timer(self, duration_seconds: int, label: str = "timer") -> Dict[str, Any]:
        """Create a new countdown timer."""
        dur = max(1, int(duration_seconds))
        timer_entry = {
            "id": len(self.timers) + 1,
            "label": label.strip() or "timer",
            "duration_seconds": dur,
            "created_at": time.time(),
            "target_time": time.time() + dur,
        }
        self.timers.append(timer_entry)

        # Format readable duration
        if dur >= 60:
            mins = dur // 60
            secs = dur % 60
            dur_text = f"{mins} minute{'s' if mins != 1 else ''}" + (f" {secs} seconds" if secs else "")
        else:
            dur_text = f"{dur} seconds"

        return {
            "success": True,
            "timer": timer_entry,
            "message": f"Set a {dur_text} timer for '{timer_entry['label']}'."
        }

    def get_active_timers(self) -> List[Dict[str, Any]]:
        """Return list of active non-expired timers with remaining seconds."""
        now = time.time()
        active = []
        for t in self.timers:
            remaining = int(round(t["target_time"] - now))
            if remaining > 0:
                active.append({
                    "id": t["id"],
                    "label": t["label"],
                    "remaining_seconds": remaining
                })
        return active

    def get_summary(self) -> str:
        """Formatted summary text for voice responses."""
        active = self.get_active_timers()
        if not active:
            return "There are no active timers."
        
        parts = []
        for t in active:
            rem = t["remaining_seconds"]
            mins = rem // 60
            secs = rem % 60
            time_part = f"{mins}m {secs}s" if mins > 0 else f"{secs}s"
            parts.append(f"'{t['label']}' with {time_part} remaining")
        return "Active timers: " + ", ".join(parts) + "."

    def cancel_timer(self, label: Optional[str] = None) -> Dict[str, Any]:
        """Cancel a timer by label, or cancel all active timers."""
        if not self.timers:
            return {"success": False, "message": "No timers to cancel."}

        if label:
            orig_len = len(self.timers)
            self.timers = [t for t in self.timers if t["label"].lower() != label.lower().strip()]
            canceled = orig_len - len(self.timers)
            return {
                "success": canceled > 0,
                "message": f"Canceled {canceled} timer(s) matching '{label}'." if canceled else f"No timer found matching '{label}'."
            }
        else:
            count = len(self.timers)
            self.timers = []
            return {
                "success": True,
                "message": f"Canceled all {count} active timers."
            }

    @staticmethod
    def get_current_time() -> str:
        """Get formatted wall clock time."""
        return datetime.now().strftime("%I:%M %p")

    @staticmethod
    def get_current_date() -> str:
        """Get formatted full date."""
        return datetime.now().strftime("%A, %B %d, %Y")
