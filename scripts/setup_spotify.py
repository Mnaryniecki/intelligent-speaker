#!/usr/bin/env python3
"""
Interactive Spotify Connect Setup & Authentication Helper for J.A.R.V.I.S.
Supports both desktop PC (with auto-browser launch) and headless Raspberry Pi (copy-paste URL flow).
Saves credentials to config/secrets.yaml and syncs between PC and Pi automatically.
"""

import os
import sys
import socket
import subprocess
from pathlib import Path

# Add project root to sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

try:
    import yaml
except ImportError:
    subprocess.run([sys.executable, "-m", "pip", "install", "pyyaml"])
    import yaml

try:
    import spotipy
    from spotipy.oauth2 import SpotifyOAuth
except ImportError:
    subprocess.run([sys.executable, "-m", "pip", "install", "spotipy"])
    import spotipy
    from spotipy.oauth2 import SpotifyOAuth


SECRETS_FILE = PROJECT_ROOT / "config" / "secrets.yaml"
CACHE_FILE = PROJECT_ROOT / ".cache_spotify"


def is_headless() -> bool:
    """Detects if we are running in a headless shell or over SSH without GUI."""
    hostname = socket.gethostname().lower()
    if "pi" in hostname:
        return True
    if not (os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY")):
        return True
    return False


def main():
    print("""
======================================================================
         🎵  J.A.R.V.I.S. SPOTIFY CONNECT SETUP WIZARD
======================================================================
To connect your Spotify account and enable multi-device playback:
1. Open the Spotify Developer Dashboard in your browser:
   👉 https://developer.spotify.com/dashboard
2. Click 'Create app' (or edit your existing app):
   • App name    : JARVIS Assistant
   • Redirect URI: http://127.0.0.1:8888/callback (use 127.0.0.1, not localhost!)
   • APIs used   : Web API
3. Click 'Settings' in your app and copy 'Client ID' & 'Client Secret'.
----------------------------------------------------------------------
""")

    existing_id = ""
    existing_secret = ""
    existing_redirect = "http://127.0.0.1:8888/callback"

    if SECRETS_FILE.is_file():
        try:
            with open(SECRETS_FILE, "r", encoding="utf-8") as f:
                data = yaml.safe_load(f) or {}
                sp = data.get("spotify", {})
                existing_id = sp.get("client_id", "")
                existing_secret = sp.get("client_secret", "")
                existing_redirect = sp.get("redirect_uri", existing_redirect)
        except Exception:
            pass

    client_id = input(f"Enter Spotify Client ID [{existing_id[:8]}...]: ").strip() or existing_id
    client_secret = input(f"Enter Spotify Client Secret [{existing_secret[:4]}...]: ").strip() or existing_secret
    raw_redirect = input(f"Enter Redirect URI [{existing_redirect}]: ").strip()

    import re
    if raw_redirect:
        url_match = re.search(r"https?://[^\s]+", raw_redirect)
        redirect_uri = url_match.group(0) if url_match else raw_redirect.split()[0]
    else:
        redirect_uri = existing_redirect

    if not client_id or not client_secret:
        print("\n❌ Error: Both Client ID and Client Secret are required.")
        sys.exit(1)

    scope = (
        "user-modify-playback-state "
        "user-read-playback-state "
        "user-read-currently-playing "
        "user-read-playback-position "
        "user-read-recently-played "
        "user-top-read "
        "user-library-read "
        "playlist-read-private"
    )

    headless = is_headless()

    auth_manager = SpotifyOAuth(
        client_id=client_id,
        client_secret=client_secret,
        redirect_uri=redirect_uri,
        scope=scope,
        cache_path=str(CACHE_FILE),
        open_browser=not headless,
    )

    # Check if existing token in cache is already valid and includes all requested scopes
    cached_token = auth_manager.cache_handler.get_cached_token()
    token_info = auth_manager.validate_token(cached_token)
    if token_info:
        req_scopes = set(scope.split())
        cached_scopes = set(token_info.get("scope", "").split())
        if not req_scopes.issubset(cached_scopes):
            missing = req_scopes - cached_scopes
            print(f"\n⚠️ Existing Spotify authorization lacks newly requested scopes: {', '.join(missing)}")
            print("👉 Re-authorizing to grant listening history and top tracks permissions...")
            token_info = None

    if not token_info:
        auth_url = auth_manager.get_authorize_url()

        if headless:
            print("\n🌐 OPEN THIS AUTHORIZATION LINK IN YOUR PC BROWSER:")
            print("-" * 70)
            print(f"\n{auth_url}\n")
            print("-" * 70)
            print("👉 Log in and click 'Agree'.")
            print(f"👉 Spotify will redirect you to: {redirect_uri}?code=...")
            print("   (Note: It is completely normal if the page says 'Unable to connect'!)")
            print("👉 Copy the ENTIRE redirected URL from your browser's address bar.\n")

            raw_paste = input("📋 Paste the redirected URL here: ").strip()
            url_match = re.search(r"https?://[^\s\"']+", raw_paste)
            redirected_url = url_match.group(0) if url_match else raw_paste
            if not redirected_url:
                print("❌ No URL entered. Aborted.")
                sys.exit(1)

            try:
                code = auth_manager.parse_response_code(redirected_url)
                token_info = auth_manager.get_access_token(code, as_dict=False)
            except Exception as e:
                print(f"❌ Failed to parse authorization response: {e}")
                sys.exit(1)
        else:
            print("\n🌐 Opening browser to authorize Spotify account...")
            try:
                token_info = auth_manager.get_access_token(as_dict=False)
            except Exception as e:
                print(f"❌ Authorization error: {e}")
                sys.exit(1)

    # Verify connection by fetching current user
    try:
        sp = spotipy.Spotify(auth_manager=auth_manager)
        user_info = sp.current_user()
        user_name = user_info.get("display_name") or user_info.get("id")
        print(f"\n✅ Successfully connected to Spotify as: {user_name}!")

        # Save credentials to config/secrets.yaml
        secrets_data = {}
        if SECRETS_FILE.is_file():
            try:
                with open(SECRETS_FILE, "r", encoding="utf-8") as f:
                    secrets_data = yaml.safe_load(f) or {}
            except Exception:
                secrets_data = {}

        secrets_data["spotify"] = {
            "client_id": client_id,
            "client_secret": client_secret,
            "redirect_uri": redirect_uri,
        }

        SECRETS_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(SECRETS_FILE, "w", encoding="utf-8") as f:
            yaml.safe_dump(secrets_data, f)
        print(f"💾 Saved Spotify credentials to {SECRETS_FILE}")

        # If run on PC, automatically sync secrets and cache to Raspberry Pi
        if not headless and "pi" not in socket.gethostname().lower():
            try:
                print("🔄 Syncing credentials to Raspberry Pi 5 (jarvis-pi5)...")
                subprocess.run(
                    ["scp", str(SECRETS_FILE), str(CACHE_FILE), "melgvor@jarvis-pi5.local:~/engineering_project/config/"],
                    capture_output=True, timeout=5.0
                )
                subprocess.run(
                    ["scp", str(CACHE_FILE), "melgvor@jarvis-pi5.local:~/engineering_project/.cache_spotify"],
                    capture_output=True, timeout=5.0
                )
                print("✅ Credentials synced to Raspberry Pi 5.")
            except Exception as sync_err:
                print(f"⚠️ Notice: Could not auto-sync to Pi (run setup on Pi or scp manually): {sync_err}")

        # Discover connected Spotify Connect devices
        print("\n🔍 Scanning for Spotify Connect devices on your account...")
        devices = sp.devices().get("devices", [])
        if devices:
            print(f"📱 Discovered {len(devices)} device(s):")
            for idx, d in enumerate(devices, 1):
                active = "🟢 [Active]" if d.get("is_active") else "⚪"
                print(f"   {idx}. {d.get('name')} ({d.get('type')}) - ID: {d.get('id')} {active}")
        else:
            print("⚠️ No active Spotify devices currently detected.")
            print("   👉 Open Spotify on your PC, Phone, or Tablet so J.A.R.V.I.S. can discover them.")

        print("\n🎉 Spotify Connect setup complete! J.A.R.V.I.S. is ready to stream music.")

    except Exception as e:
        print(f"\n❌ Verification failed: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
