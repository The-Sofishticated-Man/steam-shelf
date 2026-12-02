import difflib
import os
import re
from pathlib import Path
from typing import Iterable, List

# Executables that are never the game: installers, updaters, crash reporters, redistributables, anti-cheat setup.
DEFAULT_BLACKLISTED_EXES = {
    "uninstall", "unins0", "setup", "install", "update", "patch", "crash", "report", "redist", "vcredist", "vc_redist",
    "dxsetup", "dxwebsetup", "directx", "dotnet", "ndp4", "physx", "oalinst", "prereq", "easyanticheat",
    "eac_launcher", "battleye", "beservice", "cefprocess", "cefsharp", "quicksfv", "touchup", "unitycrashhandler",
    "ue4prereq", "ue5prereq", "dxdiag", "activation", "register", "vulkan", "openal", "7z", "unrar",
}
# Folders whose executables are never the game.
DEFAULT_BLACKLISTED_DIRS = {
    "steam", "_commonredist", "commonredist", "redist", "redistributables", "redistributable", "directx", "dotnet",
    "vcredist", "prerequisites", "prereqs", "installer", "installers", "__installer", "_installer", "support",
    "easyanticheat", "battleye", "crashreportclient", "thirdparty", "third_party", "tools", "mods", "_redist",
}
MAX_DEPTH = 5  # how deep inside a game folder to look for its executable


class GameValidator:
    def __init__(self, blacklisted_dirs: set = None, blacklisted_exes: set = None):
        self.blacklisted_dirs = {d.lower() for d in (blacklisted_dirs or set())} | DEFAULT_BLACKLISTED_DIRS
        self.blacklisted_exes = {e.lower() for e in (blacklisted_exes or set())} | DEFAULT_BLACKLISTED_EXES

    def is_valid_directory(self, directory: Path) -> bool:
        """Check if directory is valid for game discovery."""
        if not directory.is_dir():
            return False
        if directory.name.lower() in self.blacklisted_dirs:
            return False
        return True

    def filter_executables(self, exe_files: List[Path], game_name: str = "", game_dir: Path = None) -> List[Path]:
        """Drop executables whose name contains a blacklisted keyword, or that sit in a blacklisted folder
        inside the game folder. A keyword that is part of the game's own name is ignored, so
        'Crash Bandicoot' keeps CrashBandicoot.exe."""
        name = _simple(game_name)
        keywords = [k for k in self.blacklisted_exes if _simple(k) not in name] if name else self.blacklisted_exes
        def in_bad_dir(exe: Path) -> bool:
            # Only folders inside the game folder count: D:\SteamLibrary\... or a "Tools" parent must not
            # hide every game. Without a game folder there is nothing to check.
            if not game_dir:
                return False
            try:
                parts = exe.parent.relative_to(game_dir).parts
            except ValueError:
                return False
            return any(p.lower() in self.blacklisted_dirs for p in parts)
        return [exe for exe in exe_files
                if not any(k in exe.name.lower() for k in keywords) and not in_bad_dir(exe)]

    def find_executables(self, game_dir: Path, game_name: str = "") -> List[Path]:
        """Every .exe inside a game folder, skipping blacklisted folders and going at most MAX_DEPTH deep.
        (Path.rglob walks every folder, including huge data and redistributable trees.)"""
        found = []
        base = len(game_dir.parts)
        for root, dirs, files in os.walk(game_dir):
            depth = len(Path(root).parts) - base
            dirs[:] = [d for d in dirs if d.lower() not in self.blacklisted_dirs and depth < MAX_DEPTH]
            found += [Path(root) / f for f in files if f.lower().endswith(".exe")]
        return self.filter_executables(found, game_name or game_dir.name, game_dir)

    def find_main_executable(self, valid_exes: List[Path], game_name: str, game_dir: Path = None) -> Path:
        """Pick the most likely main executable.

        Each candidate gets a score: how close its name is to the game's name, how near the top of the game
        folder it is, and how big it is. Unreal Engine games ship a small launcher at the top
        (Game.exe) next to Game/Binaries/Win64/Game-Win64-Shipping.exe; the launcher is preferred, as
        Steam would launch it.
        """
        if not valid_exes:
            raise ValueError("No valid executables found")
        names = [_simple(game_name)]
        root = game_dir or _common_root(valid_exes)
        stems = {e.stem.lower() for e in valid_exes}

        def size_mb(p: Path) -> float:
            try:
                return p.stat().st_size / 1_048_576
            except (OSError, PermissionError):
                return 0.0

        def score(exe: Path):
            stem = exe.stem.lower()
            base = re.sub(r"-win(64|32)-shipping$|_x64$|_x86$|64$|_dx1[12]$|_vulkan$", "", stem)
            sim = max(difflib.SequenceMatcher(None, _simple(base), n).ratio() for n in names)
            s = 100 * sim if sim >= 0.6 else 0.0    # a name only counts when it really resembles the game
            if _simple(base) and any(_simple(base) in n or n in _simple(base) for n in names):
                s += 25
            if stem == game_name.lower():
                s += 5                             # exact name (with its spaces) beats a near one
            try:
                depth = len(exe.relative_to(root).parts) - 1
            except ValueError:
                depth = len(exe.parts)
            s -= 6 * depth
            s += min(size_mb(exe), 300) / 15           # big files are usually the game, up to +20
            if stem.endswith("-shipping") and base in stems:
                s -= 30                                # an Unreal launcher with the same name exists: use that
            if "launcher" in stem and len(valid_exes) > 1:
                s -= 8
            if any(k in stem for k in ("server", "editor", "benchmark", "config", "settings", "helper", "compositor",
                                       "monitor", "overlay", "service", "dashboard", "webhelper", "crashpad")):
                s -= 35
            if "start" in stem:
                s += 12                            # vrstartup.exe and similar start-up programs
            return (s, size_mb(exe))               # ties go to the bigger file

        return max(valid_exes, key=score)


def _simple(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", s.lower())

def _common_root(paths: Iterable[Path]) -> Path:
    try:
        return Path(os.path.commonpath([str(p.parent) for p in paths]))
    except ValueError:
        return next(iter(paths)).parent
