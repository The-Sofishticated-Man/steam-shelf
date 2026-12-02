"""Finding a game's Steam app ID from its folder name.

Valve removed the old full app list (ISteamApps/GetAppList, now "404 Not Found"), which this module used to
download into steam.db; with it gone the table stayed empty and no game was ever matched. Games are now
looked up one at a time on the public Steam store search (no API key), with fuzzy matching on a cleaned-up
folder name, and every answer (found or not) is cached in steam.db so a folder is only searched once.
"""
import difflib
import os
import re
import sqlite3
import threading
import time
from contextlib import contextmanager

import requests

STORE_SEARCH_URL = "https://store.steampowered.com/api/storesearch/"
HEADERS = {"User-Agent": "steam-shelf (non-Steam game artwork helper)"}

ILLEGAL_CHARS = r'[<>:"/\\|?*]'
def safe_name(name: str) -> str:
    return re.sub(ILLEGAL_CHARS, '', name).strip()


# Folder-name noise that never appears in a store title: versions, builds, platforms, packaging tags.
_NOISE = re.compile(
    r"\b(v(er(sion)?)?\s*\d+(\.\d+)*[a-z]?|\d+(\.\d+){2,}[a-z]?|build\s*\d+|update\s*\d+|patch\s*\d+|"
    r"x64|x86|win(32|64)|windows|pc|portable|multi\d*|goty|dlc|incl(uding)?|gog|epic)\b",
    re.IGNORECASE,
)

def clean_game_name(name: str) -> str:
    """Turn a folder name into something that looks like a store title.

    'Hades_II_v1.0.3 [Win64]' -> 'Hades II'; 'The.Witcher.3.Wild.Hunt' -> 'The Witcher 3 Wild Hunt'.
    """
    s = re.sub(r"[\[\(\{].*?[\]\)\}]", " ", name)          # anything in brackets
    if " " not in s.strip() and "_" not in s and "." not in s:
        s = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", s)          # "ShadowOfWar" -> "Shadow Of War"
    s = re.sub(r"_|(?<!\d)\.|\.(?!\d)", " ", s)              # underscores and dots used as spaces (keeps "1.5")
    s = _NOISE.sub(" ", s)
    s = re.sub(r"\s+-\s*$|^\s*-\s+", " ", s)
    return re.sub(r"\s+", " ", s).strip(" -")

def _norm(s: str) -> str:
    s = s.lower().replace("&", "and")
    s = re.sub(r"[™®©:'’!,.\-–]", " ", s)
    s = re.sub(r"\b(the|edition|remastered|definitive|complete|enhanced|directors?|cut|game of the year)\b", " ", s)
    return re.sub(r"[^a-z0-9]+", "", s)

_EXTRAS = re.compile(r"\b(soundtrack|ost|artbook|demo|dlc|season pass|expansion pass|bundle|upgrade|wallpaper|"
                     r"playtest|beta|server|sdk|redkit|modkit|mod kit|mod tools|editor)\b", re.I)

def _words(s: str):
    s = s.lower().replace("&", "and")
    s = re.sub(r"(\d),(\d{3})", r"\1\2", s)                  # 40,000 -> 40000
    s = re.sub(r"[^a-z0-9]+", " ", s)
    stop = {"the", "edition", "remastered", "definitive", "complete", "enhanced", "directors", "director", "cut"}
    return [w for w in s.split() if w not in stop]

def _contains_words(inner, outer) -> bool:
    n = len(inner)
    return n > 0 and any(outer[i:i + n] == inner for i in range(len(outer) - n + 1))


class SteamDatabase:
    def __init__(self, db_path="steam.db", session=None):
        self.db_path = db_path
        self._lock = threading.Lock()
        self._session = session or requests.Session()
        self._last_request = 0.0
        self._init_database()

    def _init_database(self):
        with sqlite3.connect(self.db_path) as conn:
            # Kept for old databases; no longer filled (Valve's full app list is gone).
            conn.execute("CREATE TABLE IF NOT EXISTS games (id INTEGER PRIMARY KEY, name TEXT, safe_name TEXT UNIQUE)")
            # One row per folder name looked up: the match (or NULL for "not on Steam").
            conn.execute("CREATE TABLE IF NOT EXISTS lookups (query TEXT PRIMARY KEY, appid INTEGER, name TEXT, checked INTEGER)")

    @contextmanager
    def _get_connection(self):
        conn = sqlite3.connect(self.db_path)
        try:
            yield conn
        finally:
            conn.close()

    def sync(self, progress_callback=None):
        """Kept for compatibility with the loading screen. Nothing is downloaded up front any more:
        games are looked up on the Steam store when a folder is scanned."""
        msg = "Ready: games are looked up on the Steam store as folders are scanned"
        if progress_callback:
            progress_callback(100, msg)
        else:
            print(msg)

    # --- lookups ---------------------------------------------------------------------------------
    def get_steam_match(self, name: str):
        """Best Steam store match for a folder name, as (appid, official_name), or None."""
        query = clean_game_name(name) or name.strip()
        key = query.lower()
        with self._lock:
            with self._get_connection() as conn:
                # Old databases may still hold the full list: an exact title match from it wins.
                for title in dict.fromkeys((name, query)):
                    row = conn.execute("SELECT id, name FROM games WHERE safe_name = ?", (safe_name(title),)).fetchone()
                    if row:
                        return (row[0], row[1])
                row = conn.execute("SELECT appid, name FROM lookups WHERE query = ?", (key,)).fetchone()
                if row is not None:
                    return (row[0], row[1]) if row[0] else None
            if os.environ.get("STEAM_SHELF_OFFLINE"):
                return None                        # tests: never touch the network
            match = self._search_store_with_retries(query)
            with self._get_connection() as conn:
                conn.execute("INSERT OR REPLACE INTO lookups (query, appid, name, checked) VALUES (?, ?, ?, ?)",
                             (key, match[0] if match else None, match[1] if match else None, int(time.time())))
                conn.commit()
            return match

    def get_steam_id_from_name(self, name: str) -> int:
        match = self.get_steam_match(name)
        return match[0] if match else None

    def _search_store(self, query: str, match_query: str = None):
        """Search the Steam store and pick the closest title, ignoring soundtracks, demos and DLC."""
        wait = 0.35 - (time.time() - self._last_request)        # be gentle with the store
        if wait > 0:
            time.sleep(wait)
        self._last_request = time.time()
        try:
            r = self._session.get(STORE_SEARCH_URL, params={"term": query, "cc": "US", "l": "english"},
                                  headers=HEADERS, timeout=15)
            r.raise_for_status()
            items = r.json().get("items", [])
        except Exception as e:
            print(f"Steam store search failed for {query!r}: {e}")
            return None
        # Results are scored against the full folder name, not a shortened retry.
        return pick_best_match(match_query or query, [(i["id"], i["name"]) for i in items])

    def _search_store_with_retries(self, query: str):
        """The store search is literal: retry with 40,000-style numbers, the part before ' - ' or ':', and the
        first three words, until something matches."""
        tries = [query, re.sub(r"\b(\d{1,3})(\d{3})\b", r"\1,\2", query),
                 re.split(r"\s+-\s+|:", query)[0], " ".join(query.split()[:3])]
        for q in dict.fromkeys(t.strip() for t in tries if t.strip()):
            match = self._search_store(q, query)
            if match:
                return match
        return None

    def close(self):
        """Close method for compatibility - connections are auto-closed by context manager."""
        pass


def pick_best_match(query: str, items, threshold: float = 0.78):
    """Choose the store item whose title is closest to the query, or None if nothing is close enough."""
    q = _norm(query)
    if not q:
        return None
    best, best_score = None, 0.0
    for rank, (appid, title) in enumerate(items):
        if _EXTRAS.search(title) and not _EXTRAS.search(query):
            continue
        t = _norm(title)
        if not t:
            continue
        score = 1.0 if t == q else difflib.SequenceMatcher(None, q, t).ratio()
        qw, tw = _words(query), _words(title)
        if score < 1.0 and len("".join(qw)) >= 5 and (_contains_words(qw, tw) or _contains_words(tw, qw)):
            # "The Witcher 3" in "The Witcher 3: Wild Hunt"; the closest length wins among several.
            # Several titles can contain it: the store's own order (main game first) decides.
            score = max(score, 0.86 - 0.01 * rank)
        if score > best_score:
            best, best_score = (appid, title), score
    return best if best_score >= threshold else None


if __name__ == "__main__":
    db = SteamDatabase()
    for n in ["Hades_II_v1.0.3 [Win64]", "The.Witcher.3.Wild.Hunt.GOTY", "Valheim"]:
        print(n, "->", db.get_steam_match(n))
