#!/usr/bin/env python3
"""Steam Shelf GUI entry point."""

import sys
import subprocess
import os
from pathlib import Path

# Add src to path for imports
# Handle both development and PyInstaller environments
if not getattr(sys, 'frozen', False):
    # Running in development - add src to path
    src_path = Path(__file__).parent.parent / "src"
    sys.path.insert(0, str(src_path))

from gui.main_window import SteamShelfGUI

def _steam_running() -> bool:
    out = subprocess.run(["tasklist", "/fi", "imagename eq steam.exe", "/nh"], capture_output=True, text=True).stdout
    return "steam.exe" in out.lower()

def kill_steam_process():
    """Close Steam so it doesn't overwrite shortcuts.vdf when it exits.

    Steam is asked to shut down properly first (it saves its state); only if it is still running after
    20 seconds is it force-closed.
    """
    import time
    try:
        if not _steam_running():
            return
        try:
            from core.utils.steam_path import get_steam_path_or_fallback
            subprocess.Popen([str(Path(get_steam_path_or_fallback()) / "steam.exe"), "-shutdown"])
            print("Asked Steam to shut down...")
            for _ in range(40):
                time.sleep(0.5)
                if not _steam_running():
                    print("Steam closed")
                    return
        except Exception as e:
            print(f"Couldn't ask Steam to shut down: {e}")
        subprocess.run(["taskkill", "/f", "/im", "steam.exe"], capture_output=True, check=False)
        print("Steam force-closed")
    except Exception as killing_steam_error:
        print(f"Error closing Steam: {killing_steam_error}")

if __name__ == "__main__":
    kill_steam_process()
    app = SteamShelfGUI()
    app.run()
