#!/usr/bin/env python3
"""
CLI utility to list, install, and activate J.A.R.V.I.S. language packs (Piper ONNX TTS + Whisper STT).
Examples:
  python scripts/install_language.py --list
  python scripts/install_language.py pl
  python scripts/install_language.py pl --activate
  python scripts/install_language.py de es fr
"""

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from src.services.language_manager import get_language_manager


def main() -> int:
    parser = argparse.ArgumentParser(description="Install and manage J.A.R.V.I.S. language packs")
    parser.add_argument("languages", nargs="*", help="Language codes or names to install (e.g. pl, de, es, polish)")
    parser.add_argument("--list", action="store_true", help="List available and installed language packs")
    parser.add_argument("--activate", action="store_true", help="Activate the (last) specified language in settings.yaml")
    parser.add_argument("--force", action="store_true", help="Re-download even if already installed")
    args = parser.parse_args()

    mgr = get_language_manager()

    if args.list or not args.languages:
        print(f"{'CODE':<6} {'LANGUAGE':<14} {'NATIVE':<14} {'STATUS':<12} {'VOICE'}")
        print("-" * 74)
        for item in mgr.list_languages():
            status = "ACTIVE" if item["active"] else ("installed" if item["installed"] else "available")
            size_s = f" ({item['size_mb']} MB)" if item["size_mb"] else ""
            print(f"{item['code']:<6} {item['name']:<14} {item['native_name']:<14} {status:<12} {item['voice']}{size_s}")
        return 0

    last_code = None
    for lang in args.languages:
        res = mgr.install_language(lang, force=args.force)
        print(("✅ " if res.get("success") else "❌ ") + res.get("message", ""))
        if not res.get("success"):
            return 1
        last_code = res.get("code")

    if args.activate and last_code:
        act = mgr.set_active_language(last_code, auto_install=False, persist=True, hot_swap_engines=False)
        print(("🌐 " if act.get("success") else "❌ ") + act.get("message", ""))
        if not act.get("success"):
            return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
