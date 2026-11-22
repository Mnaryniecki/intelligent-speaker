"""
Self-Editable AGENT.md and SOUL.md Persona & Memory Manager for J.A.R.V.I.S.
Allows J.A.R.V.I.S. to read, append to, and rewrite its own operational memory (`config/AGENT.md`)
and personality matrix (`config/SOUL.md`), injecting both live into its system prompt.
"""

from __future__ import annotations

import logging
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional

logger = logging.getLogger("persona_manager")

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_AGENT_PATH = PROJECT_ROOT / "config" / "AGENT.md"
DEFAULT_SOUL_PATH = PROJECT_ROOT / "config" / "SOUL.md"


class PersonaManager:
    """Thread-safe reader/writer for J.A.R.V.I.S.'s persistent `AGENT.md` and `SOUL.md` files."""

    def __init__(
        self,
        agent_path: Optional[Path] = None,
        soul_path: Optional[Path] = None,
        max_chars: int = 8000,
    ):
        self.agent_path = Path(agent_path) if agent_path else DEFAULT_AGENT_PATH
        self.soul_path = Path(soul_path) if soul_path else DEFAULT_SOUL_PATH
        self.max_chars = int(max_chars)
        self._lock = threading.Lock()

    def _resolve_target(self, target: str) -> Path:
        norm = str(target or "").strip().lower()
        if norm in ("soul", "soul.md", "personality", "persona"):
            return self.soul_path
        return self.agent_path

    def read_file(self, target: str) -> str:
        path = self._resolve_target(target)
        with self._lock:
            if not path.is_file():
                return ""
            try:
                return path.read_text(encoding="utf-8", errors="ignore").strip()
            except Exception as exc:
                logger.warning(f"Failed to read {path}: {exc}")
                return ""

    def update_file(
        self,
        target: str,
        content: str,
        mode: str = "append",
        section: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Updates `AGENT.md` or `SOUL.md`.
        Modes:
          - 'append' (default): Appends a bullet point or paragraph (optionally under `section`).
          - 'replace' / 'overwrite': Replaces the entire markdown file with `content`.
        """
        path = self._resolve_target(target)
        label = "SOUL.md" if path == self.soul_path else "AGENT.md"
        clean_new = str(content or "").strip()
        if not clean_new:
            return {"success": False, "file": label, "message": f"Cannot write empty content to {label}."}

        norm_mode = str(mode or "append").strip().lower()
        with self._lock:
            path.parent.mkdir(parents=True, exist_ok=True)
            existing = path.read_text(encoding="utf-8", errors="ignore") if path.is_file() else f"# J.A.R.V.I.S. — {label}\n"

            if norm_mode in ("replace", "overwrite", "full"):
                updated = clean_new
                if not updated.startswith("#"):
                    updated = f"# J.A.R.V.I.S. — {label}\n\n{updated}"
            else:
                bullet = clean_new if clean_new.startswith(("-", "*", "#")) else f"- {clean_new}"
                if section:
                    sec_hdr = section.strip().lstrip("#").strip()
                    marker = f"## {sec_hdr}"
                    if marker.lower() in existing.lower():
                        lines = existing.splitlines()
                        out_lines = []
                        inserted = False
                        for i, ln in enumerate(lines):
                            out_lines.append(ln)
                            if not inserted and ln.strip().lower() == marker.lower():
                                out_lines.append(bullet)
                                inserted = True
                        updated = "\n".join(out_lines)
                    else:
                        updated = existing.rstrip() + f"\n\n{marker}\n{bullet}\n"
                else:
                    updated = existing.rstrip() + f"\n{bullet}\n"

            if len(updated) > self.max_chars:
                updated = updated[: self.max_chars].rstrip() + "\n"

            path.write_text(updated.rstrip() + "\n", encoding="utf-8")

        return {
            "success": True,
            "file": label,
            "mode": "replace" if norm_mode in ("replace", "overwrite", "full") else "append",
            "updated_at": round(time.time(), 1),
            "message": f"Updated {label} ({'rewritten' if norm_mode in ('replace', 'overwrite', 'full') else 'appended new entry'}).",
        }

    def get_prompt_context(self) -> str:
        """Formats AGENT.md and SOUL.md for injection into J.A.R.V.I.S.'s system prompt."""
        agent_txt = self.read_file("agent")
        soul_txt = self.read_file("soul")
        parts = []
        if soul_txt:
            parts.append(f"## Persistent Soul & Personality Matrix (`config/SOUL.md` — editable via `update_soul_file`):\n{soul_txt}")
        if agent_txt:
            parts.append(f"## Persistent Agent Directives & Memory (`config/AGENT.md` — editable via `update_agent_file`):\n{agent_txt}")
        return ("\n\n".join(parts) + "\n\n") if parts else ""


_persona_manager_singleton: Optional[PersonaManager] = None


def get_persona_manager() -> PersonaManager:
    global _persona_manager_singleton
    if _persona_manager_singleton is None:
        _persona_manager_singleton = PersonaManager()
    return _persona_manager_singleton
