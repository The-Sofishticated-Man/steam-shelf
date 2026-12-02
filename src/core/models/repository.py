from pathlib import Path

from core.services.image_client import SteamImageClient
from core.utils.vdf_utils import write_binary_vdf, parse_vdf
from core.models.non_steam_game import NonSteamGame
from core.services.game_discovery import GameDiscoveryService
from core.services.game_validator import GameValidator
from core.utils.steam_path import get_steam_path_or_fallback
from core.utils.vdf_serializer import VDFSerializer
from core.services.steam_db_utils import SteamDatabase

# Extra names on top of GameValidator's built-in lists (installers, redistributables, crash reporters...).
BLACKLISTED_DIRECTORIES = {"steam"}
BLACKLISTED_EXECUTABLES = {"uninstall", "setup", "update"}


def already_added(games) -> set:
    """Names and executable paths of games already in Steam, for the duplicate check."""
    return {g.AppName for g in games} | {str(g.Exe) for g in games if g.Exe}

class NonSteamGameRepository:
    """Repository for managing non-Steam games.
        
    Args:
        user_id (int): Steam user ID for saving images
        steam_path (Path): Steam installation path
        discovery_service (GameDiscoveryService, optional): Game discovery service
        serializer (VDFSerializer, optional): VDF serialization service
        validator (GameValidator, optional): Game validation service
        steam_image_client (SteamImageClient, optional): Image downloading service
    """
    def __init__(self, 
                 user_id: int,
                 steam_path : Path | None = None,
                 discovery_service: GameDiscoveryService = None,
                 serializer: VDFSerializer = None ,
                 validator: GameValidator = None,
                 steam_image_client:SteamImageClient = None):
        self.user_id = user_id
        self.games: list[NonSteamGame] = []
        self.game_candidates: list = []  # Store original candidates for image downloading
        
        # Use dependency injection or create default services
        self.validator = validator or GameValidator(
            BLACKLISTED_DIRECTORIES, 
            BLACKLISTED_EXECUTABLES
        )
        self.serializer = serializer or VDFSerializer()
        steam_path = steam_path or get_steam_path_or_fallback()
        self.steam_path = steam_path
        self.shortcuts_vdf_path = steam_path /"userdata"/str(user_id)/"config"/"shortcuts.vdf"
        self.image_client = steam_image_client or SteamImageClient(
            save_path= steam_path/"userdata"/str(user_id)/"config"/"grid"
        )
        if self.shortcuts_vdf_path.exists():
            self.load_games_from_vdf(self.shortcuts_vdf_path)
        else:
            print("No shortcuts.vdf file found, defaulting to empty repo")
        games_already_added = already_added(self.games)
        self.discovery_service = discovery_service or GameDiscoveryService(
            SteamDatabase(), 
            self.validator,
            added_games=games_already_added
        )
        
    
    def add_game(self, game: NonSteamGame):
        """Add a game to the repository.
        
        Args:
            game (NonSteamGame): Game to add
        """
        self.games.append(game)
    
    def load_games_from_directory(self, path: Path, progress_callback=None):
        """Load games by discovering them from a directory structure.
        
        Args:
            path (Path): Directory to scan for games
            progress_callback: Optional callback for progress updates (message, progress)
            
        Raises:
            FileNotFoundError: If directory doesn't exist
        """
        candidates = self.discovery_service.discover_games_from_directory(path, progress_callback)
        self.game_candidates.extend(candidates)  # Store candidates for image downloading
        for candidate in candidates:
            game = NonSteamGame.from_candidate(candidate)
            self.add_game(game)
                
        
    def load_games_from_vdf(self, path: Path):
        """Load games from an existing VDF file.
        
        Args:
            path (Path): Path to VDF file
            
        Raises:
            FileNotFoundError: If VDF file doesn't exist
        """
        vdf_data = parse_vdf(path)
        games = self.serializer.games_from_vdf_dict(vdf_data)
        for game in games:
            self.add_game(game)
            
    def save_games_as_vdf(self, path: Path = None):
        """Save games to a VDF file.
        
        Args:
            path (Path, optional): Output VDF file path
        """
        save_path = path if path else self.shortcuts_vdf_path
        if save_path.exists():
            # delete current shortcuts.vdf file
            save_path.unlink()

        vdf_data = self.serializer.games_to_vdf_dict(self.games)
        write_binary_vdf(vdf_data, save_path)

    def save_game_images(self, progress_callback=None):
        """Download and save Steam artwork for all games.
        
        Args:
            progress_callback: Optional callback for progress updates (message, progress)
        
        Raises:
            Exception: If game ID not found on Steam
        """
        # Use candidates to get Steam IDs for image downloading
        total_games = len(self.game_candidates)
        for i, candidate in enumerate(self.game_candidates):
            if not candidate.steam_id:
                print(f"No Steam match for {candidate.name}: no artwork downloaded")
                continue
            print(f"Downloading images for {candidate.name} (Steam ID: {candidate.steam_id}, Shortcut ID: {candidate.shortcut_id})")
            
            # Create per-game progress callback if main callback exists
            def game_progress_callback(message, sub_progress):
                if progress_callback:
                    # Calculate overall progress
                    overall_progress = (i + sub_progress) / total_games
                    progress_callback(f"{candidate.name}: {message}", overall_progress)
            
            self.image_client.save_images_from_id(
                candidate.steam_id, 
                candidate.shortcut_id, 
                progress_callback=game_progress_callback if progress_callback else None
            )
        
        if progress_callback:
            progress_callback("All images downloaded", 1.0)
            
    def __iter__(self):
        """Iterate over games in the repository."""
        for game in self.games:
            yield game
if __name__ == "__main__":
    stuff = NonSteamGameRepository(user_id=0)
    stuff.load_games_from_directory(Path(r"H:\Games"))
    for game in stuff:
        print(game)
        