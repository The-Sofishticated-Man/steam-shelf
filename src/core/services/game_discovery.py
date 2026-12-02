from pathlib import Path
from typing import List, NamedTuple, Optional
from core.services.steam_db_utils import SteamDatabase, clean_game_name
from core.services.game_validator import GameValidator
from core.utils.shortcut_utils import generate_shortcut_appid


class GameCandidate(NamedTuple):
    steam_id: Optional[int]  # Steam app ID for artwork; None when the game isn't on the Steam store
    shortcut_id: int  # Generated shortcut app ID for file naming
    name: str
    exe_path: Path
    start_dir: Path
    confirmed: bool = False  # Whether this game is a confirmed match on the Steam store


def _norm_path(p) -> str:
    return str(p).strip().strip('"').replace("/", "\\").rstrip("\\").lower()


class GameDiscoveryService:
    def __init__(self, steam_db: SteamDatabase, validator: GameValidator, added_games: set = None,
                 require_steam_match: bool = False):
        self.steam_db = steam_db
        self.validator = validator
        # Names and executable paths already in Steam, so a game is never added twice (compared case-insensitively).
        self.games_already_added = added_games or set()
        self._added = {_norm_path(g) for g in self.games_already_added}
        # False: games that aren't on the Steam store are still found (they just get no artwork).
        self.require_steam_match = require_steam_match

    def discover_games_from_directory(self, path: Path, progress_callback=None) -> List[GameCandidate]:
        """Find games in a folder.

        The folder can be a single game's folder (it has an .exe near the top, or a Unity/Unreal layout),
        or a folder of game folders, each one a game.
        """
        path = Path(path)
        if self.is_single_game_dir(path):
            directories = [path]
        else:
            directories = [d for d in path.iterdir() if d.is_dir()]
        total_dirs = max(1, len(directories))
        candidates = []

        for i, directory in enumerate(directories):
            try:
                if progress_callback:
                    progress_callback(f"Scanning {directory.name}...", i / total_dirs)
                candidate = self._process_directory(directory)
                if candidate:
                    candidates.append(candidate)
            except Exception as e:
                print(f"Failed to process directory {directory.name}: {e}")
                continue

        if progress_callback:
            progress_callback("Game discovery complete", 1.0)
        return candidates

    def is_single_game_dir(self, path: Path) -> bool:
        """True when the chosen folder is itself one game rather than a folder of games."""
        try:
            entries = list(path.iterdir())
        except OSError:
            return False
        top_exes = [e for e in entries if e.is_file() and e.suffix.lower() == ".exe"]
        if self.validator.filter_executables(top_exes, path.name, path):
            return True
        names = {e.name.lower() for e in entries if e.is_dir()}
        unity = any(n.endswith("_data") for n in names)
        unreal = "engine" in names and any((path / d / "Binaries").is_dir() for d in names if d != "engine")
        return unity or unreal

    def _lookup(self, folder_name: str):
        """(steam_id, official name) for a folder, or None. Works with databases that only offer
        get_steam_id_from_name (the folder name is then kept as the name)."""
        match = getattr(self.steam_db, "get_steam_match", None)
        match = match(folder_name) if match else None
        if isinstance(match, tuple) and len(match) == 2:
            return match
        steam_id = self.steam_db.get_steam_id_from_name(folder_name)
        return (steam_id, folder_name) if isinstance(steam_id, int) and steam_id else None

    def _process_directory(self, directory: Path) -> Optional[GameCandidate]:
        """Turn one game folder into a candidate: its main executable and, if found, its Steam match."""
        folder_name = directory.name
        if not self.validator.is_valid_directory(directory):
            return None
        if _norm_path(folder_name) in self._added:
            return None

        exes = self.validator.find_executables(directory, folder_name)
        if not exes:
            print(f"No game executable found in {folder_name}")
            return None
        main_exe = self.validator.find_main_executable(exes, clean_game_name(folder_name) or folder_name, directory)
        if _norm_path(main_exe.resolve()) in self._added:
            return None

        match = self._lookup(folder_name)
        if not match and self.require_steam_match:
            print(f"{folder_name}: not found on the Steam store, skipped")
            return None
        steam_id, name = match if match else (None, clean_game_name(folder_name) or folder_name)
        if _norm_path(name) in self._added:
            return None
        print(f"{folder_name}: {name} (Steam {steam_id or 'no match'}), main exe {main_exe}")

        exe_path = main_exe.resolve()
        # Steam stores the path in quotes; the app ID must be computed from exactly what is stored.
        shortcut_id = generate_shortcut_appid(name, f'"{exe_path}"')
        return GameCandidate(
            steam_id=steam_id,
            shortcut_id=shortcut_id,
            name=name,
            exe_path=exe_path,
            start_dir=exe_path.parent,
            confirmed=bool(match),
        )
