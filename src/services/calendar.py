"""
Calendar and Reminder Service for Autonomous Intelligent Speaker.
Stores schedule entries, reminders, and daily appointments in local storage.
"""

import json
from pathlib import Path
from datetime import datetime
from typing import List, Dict, Any, Optional


class CalendarService:
    """Manages appointments, tasks, and daily schedule entries for the smart speaker."""

    def __init__(self, storage_path: Optional[Path] = None):
        if storage_path is None:
            storage_path = Path(__file__).resolve().parent.parent.parent / "config" / "calendar.json"
        self.storage_path = Path(storage_path)
        self.events: List[Dict[str, Any]] = []
        self._load()

    def _load(self):
        """Load stored calendar events from disk if available."""
        if self.storage_path.is_file():
            try:
                with open(self.storage_path, "r", encoding="utf-8") as f:
                    self.events = json.load(f)
            except Exception:
                self.events = []
        else:
            self.events = []

    def _save(self):
        """Persist calendar events to disk."""
        try:
            self.storage_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.storage_path, "w", encoding="utf-8") as f:
                json.dump(self.events, f, indent=2)
        except Exception:
            pass

    def add_event(self, title: str, time_str: str, date_str: Optional[str] = None) -> Dict[str, Any]:
        if not date_str or date_str.lower().strip() == "today":
            date_val = datetime.now().strftime("%Y-%m-%d")
        elif date_str.lower().strip() == "tomorrow":
            from datetime import timedelta
            date_val = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")
        else:
            date_val = date_str.strip()
        event = {
            "id": len(self.events) + 1,
            "title": title.strip(),
            "time": time_str.strip(),
            "date": date_val,
            "created_at": datetime.now().isoformat()
        }
        self.events.append(event)
        self._save()
        return {
            "success": True,
            "event": event,
            "message": f"Added event '{event['title']}' on {event['date']} at {event['time']}."
        }

    def list_events(self, date_filter: Optional[str] = None) -> List[Dict[str, Any]]:
        """Retrieve list of scheduled events, optionally filtered by date or 'today'/'tomorrow'."""
        if not date_filter or date_filter.lower() in ("all", "*"):
            return list(self.events)

        filter_lower = date_filter.lower().strip()
        today_str = datetime.now().strftime("%Y-%m-%d")

        if filter_lower == "today":
            target_date = today_str
        elif filter_lower == "tomorrow":
            from datetime import timedelta
            target_date = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")
        else:
            target_date = date_filter.strip()

        return [e for e in self.events if target_date in e.get("date", "")]

    def get_summary(self, date_filter: str = "today") -> str:
        """Formatted summary text for voice responses."""
        events = self.list_events(date_filter)
        if not events:
            return f"You have no events scheduled for {date_filter}."
        
        items = [f"'{e['title']}' at {e['time']}" for e in events]
        return f"For {date_filter}, you have: " + ", ".join(items) + "."

    def clear(self):
        """Clear all events (for test setups)."""
        self.events = []
        self._save()
