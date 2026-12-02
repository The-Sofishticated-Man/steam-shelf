import os

# Unit tests never search the Steam store over the network (see SteamDatabase.get_steam_match).
# Integration tests that do want the network can remove this variable themselves.
os.environ.setdefault("STEAM_SHELF_OFFLINE", "1")
