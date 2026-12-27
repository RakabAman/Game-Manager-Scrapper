# import_export.py
"""
Import / Export helpers for Game Manager GUI
Handles CSV, Excel, JSON, SQLite, TXT files with URL normalization
Automatically fixes IGDB image URLs (\\images.igdb.com → https://images.igdb.com)
"""

from __future__ import annotations
import os
import json
import csv
import sqlite3
import shutil
import hashlib
import html
import webbrowser
from datetime import datetime
from pathlib import Path
from typing import Tuple, List, Dict, Optional, Any
import tempfile
import warnings
import re
import sys
import subprocess
import requests
from core import config
import base64
from core.cache_utils import _game_cache_dir_for_game, resolve_cover_art_cache_path as _cache_resolve_cover_art_cache_path

# Suppress warnings
warnings.filterwarnings('ignore')


def _open_file_with_default_app(path: str) -> None:
    """Open a file with the OS's default handler for its type (e.g. the
    user's actual PDF reader), as opposed to webbrowser.open() which always
    targets a web browser. Mirrors what double-clicking the file would do."""
    try:
        if sys.platform.startswith("win"):
            os.startfile(path)  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.run(["open", path], check=False)
        else:
            subprocess.run(["xdg-open", path], check=False)
    except Exception:
        # Fall back to the browser opener rather than silently failing.
        webbrowser.open(Path(path).as_uri())


# Optional libraries - import if available
pd = None
load_workbook = None
REPORTLAB_AVAILABLE = False
FPDF_AVAILABLE = False

# Try pandas for Excel import
try:
    import pandas as pd
except ImportError:
    pd = None

# Try openpyxl for Excel import
try:
    from openpyxl import load_workbook
except ImportError:
    load_workbook = None

# Try reportlab for PDF export
try:
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib import colors
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
    from reportlab.lib.units import mm
    REPORTLAB_AVAILABLE = True
except ImportError:
    REPORTLAB_AVAILABLE = False

# Try fpdf for PDF export (fallback)
try:
    from fpdf import FPDF
    FPDF_AVAILABLE = True
except ImportError:
    FPDF_AVAILABLE = False

# Import sanitize helper from your project
try:
    from tools.utils_sanitize import sanitize_original_title
except ImportError:
    def sanitize_original_title(s: str) -> dict:
        return {"base_title": s, "version": "", "repack": "", "notes": "", "modes": []}

# Default cache directory for storing images
DEFAULT_CACHE_BASE = os.path.join(tempfile.gettempdir(), "game_manager_cache")
os.makedirs(DEFAULT_CACHE_BASE, exist_ok=True)

# Color theme for exports
COLOR_THEME = {
    "primary": "#2c3e50",
    "secondary": "#3498db",
    "success": "#27ae60",
    "warning": "#f39c12",
    "danger": "#e74c3c",
    "light": "#ecf0f1",
    "dark": "#34495e",
    "info": "#3498db",
    "background": "#f8f9fa",
    "border": "#dee2e6"
}

# ----------------------------------------------------------------------
# Helper: empty game template
# ----------------------------------------------------------------------
def empty_game(title: str = "") -> Dict[str, Any]:
    return {
        "title": title,
        "app_id": "",
        "igdb_id": "",
        "release_date": "",
        "developer": "",
        "publisher": "",
        "genres": "",
        "description": "",
        "cover_url": "",
        "trailer_webm": "",
        "screenshots": [],
        "image_cache_paths": [],
        "microtrailer_cache_path": [],
        "shortcut_links": "",
        "steam_link": "",
        "steamdb_link": "",
        "pcgw_link": "",
        "igdb_link": "",
        "save_location": "",
        "savegame_location": [],
        "game_drive": "",
        "scene_repack": "",
        "game_modes": "",
        "original_title": "",
        "original_title_base": "",
        "original_title_version": "",
        "original_notes": "",
        "patch_version": "",
        "player_perspective": "",
        "themes": "",
        "played": False,
        "trailers": [],
    }

# Header mapping for CSV/Excel import
_HEADER_MAP = {
    "title": "title", "steam id": "app_id", "appid": "app_id",
    "release": "release_date", "release date": "release_date",
    "developer": "developer", "publisher": "publisher", "genres": "genres",
    "trailer": "trailer_webm", "screenshots": "screenshots",
    "steam": "steam_link", "steamdb": "steamdb_link", 
    "pcgamingwiki": "pcgw_link", "pcgw": "pcgw_link",
    "igdb": "igdb_link", "igdb id": "igdb_id", "igdb_id": "igdb_id",
    "game drive": "game_drive", "scene/repack": "scene_repack", "scene": "scene_repack",
    "game modes": "game_modes", "modes": "game_modes",
    "original title": "original_title", "original": "original_title",
    "patch/version": "patch_version", "patch": "patch_version", "version": "patch_version",
    "played": "played", "save location": "save_location", "savegame": "save_location",
    "player perspective": "player_perspective", "player_perspective": "player_perspective",
    "themes": "themes", "shortcut_links": "shortcut_links", "shortcut link": "shortcut_links",
    "image_cache_paths": "image_cache_paths", "image_cache_path": "image_cache_paths",
    "savegame_location": "savegame_location", "savegame_locations": "savegame_location",
    "trailers": "trailers", "microtrailers_extra": "microtrailers_extra",
    "microtrailer_cache_path": "microtrailer_cache_path",
}

def normalize_headers(headers: List[str]) -> List[str]:
    return [_HEADER_MAP.get(h.strip().lower(), h.strip().lower()) for h in headers]

def _normalize_url(url: str) -> str:
    if not url or not isinstance(url, str):
        return ""
    url = url.strip().replace("\\", "/")
    if url.startswith("//"):
        url = "https:" + url
    if "images.igdb.com" in url and not url.startswith("http"):
        url = "https://" + url.lstrip("/")
    return url.rstrip("/")

def _enhance_igdb_images(game: Dict) -> Dict:
    cover = game.get("cover_url", "")
    if cover:
        cover = _normalize_url(cover)
        if "images.igdb.com" in cover:
            for size in ["t_thumb", "t_cover_small", "t_cover_big", "t_logo_med", "t_screenshot_med", "t_screenshot_big"]:
                if f"/{size}/" in cover:
                    cover = cover.replace(f"/{size}/", "/t_720p/")
                    break
        game["cover_url"] = cover
    shots = game.get("screenshots", [])
    if shots:
        fixed = []
        for s in shots:
            if s:
                s = _normalize_url(s)
                if "images.igdb.com" in s:
                    for size in ["t_thumb", "t_cover_small", "t_cover_big", "t_logo_med", "t_screenshot_med", "t_screenshot_big"]:
                        if f"/{size}/" in s:
                            s = s.replace(f"/{size}/", "/t_720p/")
                            break
                fixed.append(s)
        game["screenshots"] = fixed
    return game

def _resolve_cover_art_cache_path(game: Dict) -> Optional[str]:
    """Thin wrapper around cache_utils.resolve_cover_art_cache_path (the
    single shared implementation also used by image_display.py), kept here
    so existing callers in this file don't need to change. Never creates a
    directory, never touches the network."""
    try:
        p = _cache_resolve_cover_art_cache_path(game)
        return str(p) if p else None
    except Exception as e:
        print(f"Thumbnail: could not resolve cover art for '{game.get('title','?')}': {e}")
        return None

def _get_thumbnail_data_uri(game: Dict) -> str:
    """Return a data URI for the cover thumbnail, or empty string if not available."""
    # 1. Check the actual local cache (handles coverart.<ext> AND the
    #    hash-named case, unlike the old hardcoded "coverart.jpg" check).
    cover_path = _resolve_cover_art_cache_path(game)
    if cover_path:
        try:
            suffix = Path(cover_path).suffix.lower().lstrip(".")
            mime = "jpeg" if suffix in ("jpg", "jpeg") else suffix
            with open(cover_path, "rb") as f:
                img_data = base64.b64encode(f.read()).decode('utf-8')
            return f"data:image/{mime};base64,{img_data}"
        except Exception:
            pass

    # 2. Try remote cover_url (only reached if truly not cached locally)
    cover_url = game.get("cover_url", "")
    if cover_url:
        return cover_url  # external URL – will need internet

    # 3. Placeholder (empty grey square)
    return "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='32' height='32' viewBox='0 0 32 32'%3E%3Crect width='32' height='32' fill='%23cccccc'/%3E%3C/svg%3E"

def _pdf_thumbnail_path(game: Dict) -> Optional[str]:
    """Return a local image file path usable by reportlab's Image flowable,
    or None if no cached cover art exists. Deliberately does not fetch
    remote cover_url (downloading synchronously during PDF export blocks
    the app) — this only ever reads what's already on disk, but now checks
    every way that file might actually have been named/saved (see
    _resolve_cover_art_cache_path)."""
    return _resolve_cover_art_cache_path(game)


# ----------------------------------------------------------------------
# Import functions (unchanged except for IGDB ID handling)
# ----------------------------------------------------------------------
def import_excel(path: str) -> Tuple[List[Dict], Optional[str]]:
    try:
        if pd is not None:
            df = pd.read_excel(path, dtype=str).fillna("")
            raw_headers = list(df.columns)
            headers = normalize_headers(raw_headers)
            new_rows = []
            for _, row in df.iterrows():
                game = empty_game()
                for h_raw, h in zip(raw_headers, headers):
                    val = row[h_raw]
                    if pd.isna(val) or val is None or str(val).strip() == "":
                        continue
                    val_str = str(val).strip()
                    if h == "screenshots":
                        game[h] = [s.strip() for s in val_str.split("|") if s.strip()]
                    elif h == "savegame_location":
                        game["savegame_location"] = [s.strip() for s in val_str.split("|") if s.strip()]
                    elif h == "played":
                        game[h] = val_str.lower() in ("yes", "y", "true", "1", "checked")
                    elif h == "image_cache_paths":
                        game[h] = [s.strip() for s in val_str.split("|") if s.strip()]
                    else:
                        game[h] = val_str
                if not game.get("title") and game.get("original_title"):
                    san = sanitize_original_title(game["original_title"])
                    game["title"] = san.get("base_title") or game["original_title"]
                game = _enhance_igdb_images(game)
                new_rows.append(game)
            return new_rows, None
        elif load_workbook is not None:
            wb = load_workbook(path, read_only=True, data_only=True)
            ws = wb.active
            rows = list(ws.rows)
            if not rows:
                return [], "Excel file empty"
            raw_headers = [str(c.value).strip() if c.value is not None else "" for c in rows[0]]
            headers = normalize_headers(raw_headers)
            new_rows = []
            for r in rows[1:]:
                game = empty_game()
                for i, cell in enumerate(r):
                    if i >= len(headers):
                        break
                    h = headers[i]
                    val = "" if cell.value is None else str(cell.value).strip()
                    if not val:
                        continue
                    if h == "screenshots":
                        game[h] = [s.strip() for s in val.split("|") if s.strip()]
                    elif h == "savegame_location":
                        game["savegame_location"] = [s.strip() for s in val.split("|") if s.strip()]
                    elif h == "played":
                        game[h] = val.lower() in ("yes", "y", "true", "1", "checked")
                    elif h == "image_cache_paths":
                        game[h] = [s.strip() for s in val.split("|") if s.strip()]
                    else:
                        game[h] = val
                if not game.get("title") and game.get("original_title"):
                    san = sanitize_original_title(game["original_title"])
                    game["title"] = san.get("base_title") or game["original_title"]
                game = _enhance_igdb_images(game)
                new_rows.append(game)
            return new_rows, None
        else:
            return [], "No Excel reader available (install pandas or openpyxl)"
    except Exception as e:
        return [], str(e)

def import_csv(path: str) -> Tuple[List[Dict], Optional[str]]:
    try:
        with open(path, 'r', encoding='utf-8-sig') as f:
            reader = csv.reader(f)
            raw_headers = next(reader, [])
            headers = normalize_headers(raw_headers)
            new_rows = []
            for row in reader:
                if not row:
                    continue
                game = empty_game()
                for h, val in zip(headers, row):
                    if not val:
                        continue
                    val_str = val.strip()
                    if h == "screenshots":
                        game[h] = [s.strip() for s in val_str.split("|") if s.strip()]
                    elif h == "savegame_location":
                        game["savegame_location"] = [s.strip() for s in val_str.split("|") if s.strip()]
                    elif h == "played":
                        game[h] = val_str.lower() in ("yes", "y", "true", "1", "checked")
                    elif h == "image_cache_paths":
                        game[h] = [s.strip() for s in val_str.split("|") if s.strip()]
                    else:
                        game[h] = val_str
                if not game.get("title") and game.get("original_title"):
                    san = sanitize_original_title(game["original_title"])
                    game["title"] = san.get("base_title") or game["original_title"]
                game = _enhance_igdb_images(game)
                new_rows.append(game)
        return new_rows, None
    except Exception as e:
        return [], str(e)

def import_txt(path: str) -> Tuple[List[Dict], Optional[str]]:
    try:
        new_rows = []
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                original = line.strip()
                if not original:
                    continue
                game = empty_game()
                game["original_title"] = original
                san = sanitize_original_title(original)
                game["original_title_base"] = san.get("base_title", "")
                game["original_title_version"] = san.get("version", "")
                game["scene_repack"] = san.get("repack", "")
                game["original_notes"] = san.get("notes", "")
                game["game_modes"] = ", ".join(san.get("modes", []))
                game["title"] = san.get("base_title") or original
                game = _enhance_igdb_images(game)
                new_rows.append(game)
        return new_rows, None
    except Exception as e:
        return [], str(e)

# ----------------------------------------------------------------------
# JSON functions
# ----------------------------------------------------------------------
def _write_json(path: str, games: List[Dict]) -> Optional[str]:
    tmp = path + ".tmp"
    try:
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        out = []
        for g in games:
            gg = dict(g)
            gg = _enhance_igdb_images(gg)
            gg["screenshots"] = list(gg.get("screenshots") or [])
            gg["image_cache_paths"] = list(gg.get("image_cache_paths") or [])
            gg["savegame_location"] = list(gg.get("savegame_location") or [])
            out.append(gg)
        # Write to a temp file, then swap, so a crash cannot leave half a file
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(out, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        return None
    except Exception as e:
        return str(e)

def _read_json(path: str) -> Tuple[List[Dict], Optional[str]]:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, list):
            return [], "Invalid JSON DB format (expected list)"
        out = []
        for r in data:
            if not isinstance(r, dict):
                continue
            g = empty_game()
            g.update(r)
            g["screenshots"] = list(g.get("screenshots") or [])
            g["image_cache_paths"] = list(g.get("image_cache_paths") or [])
            if isinstance(g.get("savegame_location"), str):
                g["savegame_location"] = [s.strip() for s in g["savegame_location"].split("|") if s.strip()]
            else:
                g["savegame_location"] = list(g.get("savegame_location") or [])
            g = _enhance_igdb_images(g)
            out.append(g)
        return out, None
    except Exception as e:
        return [], str(e)

# ----------------------------------------------------------------------
# SQLite functions
# SQLite is the main database. JSON is written only when the user picks it.
# Each game is stored whole (as JSON text) so that no field is lost.
# ----------------------------------------------------------------------
# One column per field. Text and numbers are stored as they are; lists, flags
# and other types are stored as JSON in a BLOB so they load back unchanged.

def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'

def _encode(value):
    if type(value) in (str, int, float):
        return value
    return json.dumps(value, ensure_ascii=False, default=str).encode("utf-8")

def _decode(value):
    return json.loads(value.decode("utf-8")) if isinstance(value, bytes) else value

def _read_games(db_path: str) -> Optional[List[Dict]]:
    """Games from a healthy database, or None if missing, old-format or damaged."""
    if not os.path.exists(db_path):
        return None
    try:
        conn = sqlite3.connect(db_path)
        try:
            if conn.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                return None
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            games = []
            if "library" in tables:
                cur = conn.execute("SELECT * FROM library ORDER BY pos")
                names = [d[0] for d in cur.description]
                for row in cur:
                    g = empty_game()
                    for name, value in zip(names, row):
                        if name == "extra":
                            g.update(json.loads(value or "{}"))
                        elif name != "pos" and value is not None:
                            g[name] = _decode(value)
                    games.append(g)
            elif "games_v2" in tables:   # format of the previous update
                for (data,) in conn.execute("SELECT data FROM games_v2 ORDER BY pos"):
                    g = empty_game()
                    g.update(json.loads(data))
                    games.append(g)
            else:
                return None
            return games
        finally:
            conn.close()
    except Exception as e:
        print(f"[DB] Could not read {db_path}: {e}")
        return None

def _snapshots(db_path: str) -> List[Path]:
    """Backup copies of this database, newest first."""
    p = Path(db_path)
    pattern = re.compile(re.escape(p.stem) + r"-\d{8}-\d{6}-\d{6}\.db$")
    return sorted((f for f in (p.parent / "backups").glob("*.db") if pattern.match(f.name)),
                  key=lambda f: f.name, reverse=True)

def _snapshot(db_path: str, new_count: int) -> None:
    """Keep a dated copy of the database before it is overwritten."""
    old = _read_games(db_path)
    if not old:
        return
    existing = _snapshots(db_path)
    recent = existing and datetime.now().timestamp() - existing[0].stat().st_mtime < config.SNAPSHOT_MINUTES * 60
    if recent and new_count >= len(old):
        return  # games being removed always gets a fresh copy
    p = Path(db_path)
    folder = p.parent / "backups"
    folder.mkdir(exist_ok=True)
    source = sqlite3.connect(db_path)
    target = sqlite3.connect(str(folder / f"{p.stem}-{datetime.now():%Y%m%d-%H%M%S-%f}.db"))
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()
    for extra in _snapshots(db_path)[max(1, config.SNAPSHOTS_TO_KEEP):]:
        extra.unlink()

def _set_aside_if_damaged(db_path: str) -> None:
    """A damaged file cannot be written to, so rename it and start a new one."""
    if not os.path.exists(db_path):
        return
    try:
        conn = sqlite3.connect(db_path)
        try:
            healthy = conn.execute("PRAGMA quick_check").fetchone()[0] == "ok"
        finally:
            conn.close()
    except sqlite3.OperationalError:
        return  # locked or busy, not damaged
    except sqlite3.DatabaseError:
        healthy = False
    if not healthy:
        os.replace(db_path, f"{db_path}.corrupt-{datetime.now():%Y%m%d-%H%M%S}")

def _write_sqlite(db_path: str, games: List[Dict]) -> Optional[str]:
    try:
        parent = os.path.dirname(db_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        _set_aside_if_damaged(db_path)
        try:
            _snapshot(db_path, len(games))
        except Exception as e:
            print(f"[DB] Snapshot failed: {e}")
        fields = [k for k in empty_game() if k not in ("pos", "extra")]
        columns = ", ".join(_q(f) for f in fields)
        marks = ", ".join("?" * (len(fields) + 2))
        rows = [[i] + [_encode(g[f]) if f in g else None for f in fields]
                + [json.dumps({k: v for k, v in g.items() if k not in fields},
                              ensure_ascii=False, default=str)]
                for i, g in enumerate(games)]
        conn = sqlite3.connect(db_path)
        try:
            with conn:  # one transaction: all or nothing
                conn.execute("BEGIN")
                conn.execute("DROP TABLE IF EXISTS library")
                conn.execute(f"CREATE TABLE library (pos INTEGER PRIMARY KEY, {columns}, extra TEXT)")
                conn.executemany(f"INSERT INTO library VALUES ({marks})", rows)
                conn.execute("DROP TABLE IF EXISTS games_v2")
        finally:
            conn.close()
        return None
    except Exception as e:
        return str(e)

def _tell_user(message: str) -> None:
    print(f"[DB] {message}")
    from PyQt5.QtWidgets import QApplication, QMessageBox
    if QApplication.instance():
        QMessageBox.warning(None, "Database recovered", message)

def _recover(db_path: str) -> Optional[List[Dict]]:
    """Games from the newest healthy snapshot."""
    for snap in _snapshots(db_path):
        games = _read_games(str(snap))
        if games is not None:
            _tell_user(f"The database could not be read. Loaded the backup {snap.name} instead. "
                       "Recent changes may be missing.")
            return games
    return None

def _read_sqlite_legacy(db_path: str) -> Tuple[List[Dict], Optional[str]]:
    conn = None
    try:
        conn = sqlite3.connect(db_path)
        c = conn.cursor()
        c.execute("""
            SELECT title, app_id, igdb_id, release_date, developer, publisher, genres, description,
                   cover_url, trailer_webm, screenshots, image_cache_paths, shortcut_links,
                   steam_link, steamdb_link, pcgw_link, igdb_link, save_location, savegame_location,
                   game_drive, scene_repack, game_modes, original_title, original_title_base,
                   original_title_version, original_notes, patch_version, player_perspective, themes,
                   played
            FROM games
        """)
        rows = c.fetchall()
        games = []
        for r in rows:
            try:
                shots = json.loads(r[10] or "[]")
            except:
                shots = []
            try:
                cache = json.loads(r[11] or "[]")
            except:
                cache = []
            try:
                save = json.loads(r[18] or "[]")
            except:
                save = []
            game = {
                "title": r[0] or "", "app_id": r[1] or "", "igdb_id": r[2] or "",
                "release_date": r[3] or "", "developer": r[4] or "", "publisher": r[5] or "",
                "genres": r[6] or "", "description": r[7] or "", "cover_url": r[8] or "",
                "trailer_webm": r[9] or "", "screenshots": shots, "image_cache_paths": cache,
                "shortcut_links": r[12] or "", "steam_link": r[13] or "", "steamdb_link": r[14] or "",
                "pcgw_link": r[15] or "", "igdb_link": r[16] or "", "save_location": r[17] or "",
                "savegame_location": save, "game_drive": r[19] or "", "scene_repack": r[20] or "",
                "game_modes": r[21] or "", "original_title": r[22] or "",
                "original_title_base": r[23] or "", "original_title_version": r[24] or "",
                "original_notes": r[25] or "", "patch_version": r[26] or "",
                "player_perspective": r[27] or "", "themes": r[28] or "", "played": bool(r[29])
            }
            game = _enhance_igdb_images(game)
            games.append(game)
        return games, None
    except Exception as e:
        return [], str(e)
    finally:
        # Also on a damaged file: Windows cannot rename it while it is open
        if conn is not None:
            conn.close()

# ----------------------------------------------------------------------
# Public save / load (used by all GUIs)
# ----------------------------------------------------------------------
def _pair(path: str) -> Tuple[str, str]:
    """(sqlite_path, json_path) for a database path of either type."""
    stem, ext = os.path.splitext(path)
    db = path if ext.lower() in (".db", ".sqlite") else stem + ".db"
    js = path if ext.lower() == ".json" else stem + ".json"
    return db, js

def database_exists(path: str) -> bool:
    """True if a SQLite file, JSON file or snapshot is there."""
    db, js = _pair(str(path))
    return os.path.exists(db) or os.path.exists(js) or bool(_snapshots(db))

def startup_database(path: str) -> Tuple[str, str]:
    """(file to load, file to save to) for a configured database path.
    A configured JSON path moves to SQLite; the JSON is only read if it is
    newer than the .db or there is no .db."""
    if os.path.splitext(path)[1].lower() in (".db", ".sqlite"):
        return path, path
    db, js = _pair(path)
    use_json = os.path.exists(js) and (
        not os.path.exists(db) or os.path.getmtime(js) > os.path.getmtime(db) + 2)
    return (js if use_json else db), db

def save_to_json(path: str, games: List[Dict]) -> Optional[str]:
    return _write_json(path, games)

def save_to_sqlite(db_path: str, games: List[Dict]) -> Optional[str]:
    return _write_sqlite(db_path, games)

def load_from_sqlite(db_path: str) -> Tuple[List[Dict], Optional[str]]:
    games = _read_games(db_path)
    if games is not None:
        return games, None
    old, old_err = (_read_sqlite_legacy(db_path) if os.path.exists(db_path)
                    else ([], "Database file is missing"))
    if not old_err:
        return old, None
    games = _recover(db_path)
    if games is not None:
        return games, None
    js = _pair(db_path)[1]
    if os.path.exists(js):
        _tell_user(f"The database could not be read. Loaded {os.path.basename(js)} instead.")
        return _read_json(js)
    return [], old_err

def load_from_json(path: str) -> Tuple[List[Dict], Optional[str]]:
    games, err = (_read_json(path) if os.path.exists(path)
                  else ([], "JSON file is missing"))
    if not err:
        return games, None
    db = _pair(path)[0]
    backup = _read_games(db)
    if backup is None:
        backup = _recover(db)
    if backup is None:
        return games, err
    _tell_user(f"{os.path.basename(path)} could not be read. Loaded the SQLite database instead.")
    return backup, None

# ----------------------------------------------------------------------
# Cache functions
# ----------------------------------------------------------------------
def game_cache_dir(game: Dict, cache_base: Optional[str] = None) -> str:
    base = cache_base or DEFAULT_CACHE_BASE
    basep = Path(base)
    appid = str(game.get("app_id") or "").strip()
    if appid:
        sub = f"game_{appid}"
    else:
        key = (game.get("title") or "") + "|" + (game.get("original_title") or "")
        h = hashlib.sha256(key.encode("utf-8")).hexdigest()[:12]
        sub = f"game_{h}"
    d = basep / sub
    d.mkdir(parents=True, exist_ok=True)
    return str(d)

def prune_game_cache_dir(game: Dict, keep: int = 8, cache_base: Optional[str] = None) -> None:
    d = game_cache_dir(game, cache_base=cache_base)
    p = Path(d)
    if not p.exists():
        return
    files = sorted([f for f in p.iterdir() if f.is_file()], key=lambda f: f.stat().st_mtime, reverse=True)
    for old in files[keep:]:
        try:
            old.unlink()
        except:
            pass

def save_image_bytes(game: Dict, url: str, data: bytes, cache_base: Optional[str] = None) -> Optional[str]:
    try:
        d = game_cache_dir(game, cache_base=cache_base)
        h = hashlib.sha256(url.encode("utf-8")).hexdigest()
        fname = f"{h}.bin"
        path = Path(d) / fname
        with open(path, "wb") as fh:
            fh.write(data)
        prune_game_cache_dir(game, keep=8, cache_base=cache_base)
        return str(path)
    except:
        return None

# ----------------------------------------------------------------------
# Merge function
# ----------------------------------------------------------------------
def merge_imported_rows(existing_games: List[Dict], imported_rows: List[Dict], prefer_imported: bool = True) -> List[Dict]:
    by_app = {}
    by_title = {}
    for g in existing_games:
        aid = str(g.get("app_id") or "").strip()
        if aid:
            by_app[aid] = g
        t = g.get("title")
        if t:
            by_title[t] = g
    for imp in imported_rows:
        imp = _enhance_igdb_images(imp)
        aid = str(imp.get("app_id") or "").strip()
        matched = None
        if aid and aid in by_app:
            matched = by_app[aid]
        else:
            t = imp.get("title")
            if t and t in by_title:
                matched = by_title[t]
        if matched:
            for k, v in imp.items():
                if v is None or v == "":
                    continue
                if prefer_imported:
                    matched[k] = v
                else:
                    if not matched.get(k):
                        matched[k] = v
        else:
            existing_games.append(imp)
    return existing_games


# ----------------------------------------------------------------------
# Export functions (PDF and HTML) with dynamic columns
# ----------------------------------------------------------------------
# ----------------------------------------------------------------------
# Export functions (PDF and HTML) with dynamic columns
# ----------------------------------------------------------------------
def _get_pdf_page_size():
    import configparser
    from core.config import CONFIG_FILE
    from reportlab.lib.pagesizes import A3, A4, letter, landscape
    cfg = configparser.ConfigParser()
    cfg.read(CONFIG_FILE, encoding='utf-8')
    size_str = cfg.get("Export", "pdf_page_size", fallback="A3 Landscape")
    if size_str == "A3 Landscape":
        return landscape(A3)
    elif size_str == "A4 Landscape":
        return landscape(A4)
    else:
        return landscape(letter)

def export_games_to_pdf(path: str, games: List[Dict], title: Optional[str] = None,
                        description_lines: int = 4,
                        columns: Optional[List[Dict]] = None,
                        open_after: bool = False) -> Optional[str]:
    if not REPORTLAB_AVAILABLE:
        return "ReportLab is not installed. Install with: pip install reportlab"
    return _export_games_to_pdf_reportlab(path, games, title, description_lines, columns, open_after)



def _export_games_to_pdf_reportlab(path: str, games: List[Dict], title: Optional[str],
                                   description_lines: int, columns: Optional[List[Dict]],
                                   open_after: bool = False) -> Optional[str]:
    try:
        from reportlab.lib import colors
        from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
        from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, KeepInFrame, Image as RLImage
        from reportlab.lib.units import mm
        import time
        import html

        if not columns:
            columns = [
                {"key": "title", "header": "Title", "width": 20},
                {"key": "app_id", "header": "Steam ID", "width": 8},
                {"key": "description", "header": "Description", "width": 40},
            ]

        total_pct = sum(col["width"] for col in columns)
        page_size = _get_pdf_page_size()
        doc = SimpleDocTemplate(path, pagesize=page_size, leftMargin=8*mm, rightMargin=8*mm,
                                topMargin=12*mm, bottomMargin=12*mm, title=title or "Game Collection Report")
        usable_width = page_size[0] - 16*mm
        col_widths_pts = [usable_width * (col["width"] / total_pct) for col in columns]

        styles = getSampleStyleSheet()
        title_style = ParagraphStyle('TitleStyle', parent=styles['Title'], fontSize=12,
                                     textColor=colors.HexColor(COLOR_THEME["primary"]), alignment=1, spaceAfter=3)
        subtitle_style = ParagraphStyle('SubtitleStyle', parent=styles['Normal'], fontSize=8,
                                        textColor=colors.HexColor("#666666"), alignment=1, spaceAfter=8)
        header_style = ParagraphStyle('HeaderStyle', parent=styles['Normal'], fontSize=7,
                                      textColor=colors.black, fontName='Helvetica-Bold', alignment=1, leading=8)
        cell_style = ParagraphStyle('CellStyle', parent=styles['Normal'], fontSize=6, leading=7, wordWrap='CJK')
        small_cell_style = ParagraphStyle('SmallCellStyle', parent=styles['Normal'], fontSize=5, leading=6, wordWrap='CJK')

        total = len(games)
        played = sum(1 for g in games if g.get("played"))
        remaining = total - played
        success_rate = (played / total * 100) if total > 0 else 0

        story = []
        timestamp = time.strftime("%Y-%m-%d at %H:%M:%S")
        story.append(Paragraph("Game Collection Report", title_style))
        story.append(Paragraph(f"Generated on {timestamp}", subtitle_style))

        stats_data = [
            [Paragraph("Total Games", header_style), Paragraph("Played Games", header_style), Paragraph("Remaining Games", header_style)],
            [Paragraph(str(total), cell_style), Paragraph(str(played), cell_style), Paragraph(str(remaining), cell_style)],
            [Paragraph("In collection", cell_style), Paragraph(f"{success_rate:.1f}% completion", cell_style), Paragraph("Games to play", cell_style)]
        ]
        stats_table = Table(stats_data, colWidths=[usable_width/3]*3)
        stats_table.setStyle(TableStyle([
            ('BACKGROUND', (0,0), (-1,0), colors.HexColor(COLOR_THEME["primary"])),
            ('TEXTCOLOR', (0,0), (-1,0), colors.white), ('ALIGN', (0,0), (-1,-1), 'CENTER'),
            ('FONTSIZE', (0,0), (-1,0), 8), ('FONTSIZE', (0,1), (-1,1), 10), ('FONTSIZE', (0,2), (-1,2), 6),
            ('GRID', (0,0), (-1,-1), 0.5, colors.HexColor("#dee2e6")),
        ]))
        story.append(stats_table)
        story.append(Spacer(1, 8))

        headers = [Paragraph(col["header"], header_style) for col in columns]
        headers.insert(0, Paragraph("SN", header_style))
        table_data = [headers]

        link_opts = _get_link_options()

        title_counts = {}
        for g in games:
            t = (g.get("title") or "").strip().lower()
            if t:
                title_counts[t] = title_counts.get(t, 0) + 1
        dup_titles = {t for t, cnt in title_counts.items() if cnt > 1}

        row_colors = []
        for game in games:
            if game.get("fav", False):
                raw_color = config.FAVORITE_COLOR
            elif (game.get("title") or "").strip().lower() in dup_titles:
                raw_color = config.DUPLICATE_COLOR
            elif game.get("played", False):
                raw_color = config.PLAYED_COLOR
            else:
                raw_color = config.UNPLAYED_COLOR
            desat = config.desaturate_color(raw_color, config.HIGHLIGHT_DESATURATE_PERCENT)
            row_colors.append(colors.HexColor(desat))

        # Accurate line height: 7pt = 2.47 mm
        line_height_mm = 7.0 / 72.0 * 25.4   # ~2.47 mm
        row_height_pts = (line_height_mm * description_lines) * mm

        sn_width = usable_width * 0.03

        def _clipped(flowable_or_list, max_width_pt):
            """Hard-clip a flowable (or list of stacked flowables, e.g. a
            thumbnail Image above a title Paragraph) to the row height, same
            role as CSS overflow:hidden in the HTML export. Even if the
            character-count truncation above slightly misjudges and the
            content would still need more vertical space than
            row_height_pts allows, KeepInFrame cuts it off cleanly instead
            of overlapping the next row or raising a LayoutError.
            mode='truncate' clips; it does not shrink or error."""
            content = flowable_or_list if isinstance(flowable_or_list, list) else [flowable_or_list]
            return KeepInFrame(
                maxWidth=max_width_pt,
                maxHeight=row_height_pts,
                content=content,
                mode='truncate',
                hAlign='LEFT',
                vAlign='TOP',
            )

        for idx, game in enumerate(games, 1):
            row = []
            for col_idx, col in enumerate(columns):
                key = col["key"]

                # --- RESOURCES ---
                if key == "resources":
                    screenshots = list(game.get("screenshots", []) or []) + list(game.get("image_cache_paths", []) or [])
                    resources_parts = []
                    if screenshots:
                        ss_links = [f'<a href="{html.escape(u)}">[{i}]</a>' for i, u in enumerate(screenshots[:5], 1) if u]
                        if ss_links:
                            resources_parts.append(f'<b>SS:</b> {" ".join(ss_links)}')
                    trailers_raw = game.get("trailers") or game.get("igdb_trailers") or ""
                    tt_links = []
                    if isinstance(trailers_raw, str):
                        trailer_list = [u.strip() for u in re.split(r"[,\|;\n]+", trailers_raw) if u.strip()]
                    elif isinstance(trailers_raw, list):
                        trailer_list = trailers_raw
                    else:
                        trailer_list = []
                    for i, u in enumerate(trailer_list, 1):
                        if u:
                            tt_links.append(f'<a href="{html.escape(u)}">[{i}]</a>')
                    if tt_links:
                        resources_parts.append(f'<b>TT:</b> {" ".join(tt_links)}')
                    microtrailer_url = game.get("trailer_webm")
                    if microtrailer_url:
                        resources_parts.append(f'<b>MT:</b> <a href="{html.escape(microtrailer_url)}">[1]</a>')
                    resources_text = "<br/>".join(resources_parts) if resources_parts else "None"
                    row.append(_clipped(Paragraph(resources_text, small_cell_style), col_widths_pts[col_idx]))
                    continue

                # --- LINKS ---
                if key == "links":
                    links_html = []
                    if link_opts["steam"]:
                        steam_link = game.get("steam_link", "")
                        if not steam_link and game.get("app_id"):
                            steam_link = f"https://store.steampowered.com/app/{game['app_id']}"
                        if steam_link:
                            links_html.append(f'<a href="{steam_link}">Steam</a>')
                    if link_opts["igdb"]:
                        igdb_link = game.get("igdb_link", "")
                        if not igdb_link and game.get("igdb_id"):
                            igdb_link = f"https://www.igdb.com/games/{game['igdb_id']}"
                        if igdb_link:
                            links_html.append(f'<a href="{igdb_link}">IGDB</a>')
                    if link_opts["pcgw"] and game.get("pcgw_link"):
                        links_html.append(f'<a href="{game["pcgw_link"]}">PCGW</a>')
                    if link_opts["steamdb"] and game.get("steamdb_link"):
                        links_html.append(f'<a href="{game["steamdb_link"]}">SteamDB</a>')
                    links_text = " | ".join(links_html) if links_html else "None"
                    row.append(_clipped(Paragraph(links_text, cell_style), col_widths_pts[col_idx]))
                    continue

                # --- Other columns ---
                value = None
                skip_escape = False
                title_thumb_flowable = None
                title_thumb_width = 0.0

                if key == "patch_version":
                    value = game.get("patch_version", "") or game.get("original_title_version", "")
                elif key == "title":
                    title_text = game.get("title", "")
                    version = game.get("patch_version", "") or game.get("original_title_version", "")
                    if version:
                        title_text = f"{title_text} ({version})"
                    if game.get("played"):
                        title_text = f"{title_text} ✅"
                    if game.get("fav"):
                        title_text = f"{title_text} ♥"
                    rating = game.get("user_rating")
                    if rating is not None and rating != "":
                        try:
                            rating_num = float(rating)
                            title_text = f"{title_text} ★{rating_num:.1f}"
                        except:
                            pass
                    escaped_title = html.escape(title_text)
                    cover_url = game.get("cover_url", "")
                    if cover_url:
                        value = f'<a href="{cover_url}">{escaped_title}</a>'
                    else:
                        value = escaped_title
                    skip_escape = True

                    # --- Thumbnail (mirrors the HTML export's img_tag) ---
                    if getattr(config, "EXPORT_THUMBNAILS", True):
                        thumb_path = _pdf_thumbnail_path(game)
                        if thumb_path:
                            try:
                                # Config values may come through as strings from
                                # config.ini if reload_config() didn't cast them -
                                # coerce explicitly instead of assuming int/float.
                                cfg_w = float(getattr(config, "EXPORT_THUMBNAIL_WIDTH", 32))
                                cfg_h = float(getattr(config, "EXPORT_THUMBNAIL_HEIGHT", 32))
                            except (TypeError, ValueError) as e:
                                print(f"PDF thumbnail: bad EXPORT_THUMBNAIL_WIDTH/HEIGHT config ({e}), using 32x32 fallback")
                                cfg_w, cfg_h = 32.0, 32.0

                            # px -> pt at 96dpi; cap to a fraction of the
                            # column so there's still room for the title text
                            # beside it (side-by-side, like the HTML export).
                            col_width_pt = col_widths_pts[col_idx]
                            thumb_w = min(cfg_w * 0.75, col_width_pt * 0.35)
                            thumb_h = cfg_h * 0.75
                            try:
                                title_thumb_flowable = RLImage(thumb_path, width=thumb_w, height=thumb_h)
                                title_thumb_width = thumb_w
                            except Exception as e:
                                # Don't swallow this silently - print so it's
                                # actually diagnosable (corrupt file, missing
                                # PIL/Pillow for non-JPEG formats, etc.)
                                print(f"PDF thumbnail failed for '{game.get('title','?')}' ({thumb_path}): {e}")
                                title_thumb_flowable = None
                else:
                    value = game.get(key, "")

                # --- Truncate to fill exactly 'description_lines' lines ---
                # --- Truncate to fill exactly 'description_lines' lines ---
                textual_keys = {"title","description","genres","themes","developer","publisher",
                                "game_modes","original_title","original_title_base","original_notes",
                                "scene_repack","player_perspective","release_date","game_drive"}
                if not skip_escape and key in textual_keys and value:
                    avg_char_width = 3.6          # Helvetica 6pt average
                    safety_margin = 1.0
                    fill_factor = 0.90            # reduce to avoid overlap in PDF
                    col_width_pt = col_widths_pts[col_idx]
                    chars_per_line = int((col_width_pt / avg_char_width) * safety_margin)
                    max_chars = int(chars_per_line * description_lines * fill_factor)
                    if isinstance(value, str) and len(value) > max_chars:
                        value = value[:max_chars] + "…"

                # Convert types
                if not skip_escape:
                    if key == "user_rating" and value:
                        try:
                            value = f"{float(value):.1f}"
                        except:
                            pass
                    elif isinstance(value, list):
                        value = ", ".join(str(v) for v in value if v)
                    elif isinstance(value, bool):
                        value = "Yes" if value else "No"
                    value = html.escape(str(value))

                # Hyperlink IDs
                if not skip_escape and key == "app_id" and value.isdigit():
                    steam_link = game.get("steam_link", "")
                    if not steam_link:
                        steam_link = f"https://store.steampowered.com/app/{value}"
                    value = f'<a href="{steam_link}">{value}</a>'
                elif not skip_escape and key == "igdb_id" and value:
                    igdb_link = game.get("igdb_link", "")
                    if not igdb_link:
                        igdb_link = f"https://www.igdb.com/games/{value}"
                    value = f'<a href="{igdb_link}">{value}</a>'

                if title_thumb_flowable is not None:
                    col_width_pt = col_widths_pts[col_idx]
                    text_col_width = max(20, col_width_pt - title_thumb_width - 6)
                    # Side-by-side layout (image left, text right) via a tiny
                    # nested borderless table, matching the HTML export's
                    # <img style="vertical-align:middle; margin-right:6px">
                    # + title text sitting on the same line.
                    inner = Table(
                        [[title_thumb_flowable, Paragraph(value, cell_style)]],
                        colWidths=[title_thumb_width + 6, text_col_width],
                    )
                    inner.setStyle(TableStyle([
                        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                        ('ALIGN', (0, 0), (0, 0), 'LEFT'),
                        ('LEFTPADDING', (0, 0), (-1, -1), 0),
                        ('RIGHTPADDING', (0, 0), (0, 0), 6),
                        ('RIGHTPADDING', (1, 0), (1, 0), 0),
                        ('TOPPADDING', (0, 0), (-1, -1), 0),
                        ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
                    ]))
                    row.append(_clipped(inner, col_width_pt))
                else:
                    row.append(_clipped(Paragraph(value, cell_style), col_widths_pts[col_idx]))
            row.insert(0, _clipped(Paragraph(str(idx), cell_style), sn_width))
            table_data.append(row)

        final_widths = [sn_width] + col_widths_pts
        row_heights = [None] + [row_height_pts] * len(games)
        table = Table(table_data, colWidths=final_widths, repeatRows=1, rowHeights=row_heights)

        style_cmds = [
            ('BACKGROUND', (0,0), (-1,0), colors.HexColor("#f2f2f2")),
            ('TEXTCOLOR', (0,0), (-1,0), colors.black),
            ('FONTNAME', (0,0), (-1,0), 'Helvetica-Bold'),
            ('FONTSIZE', (0,0), (-1,0), 7),
            ('GRID', (0,0), (-1,-1), 0.5, colors.HexColor("#dee2e6")),
            ('ALIGN', (0,0), (0,-1), 'CENTER'),
            ('VALIGN', (0,0), (-1,-1), 'TOP'),
            ('LEFTPADDING', (0,0), (-1,-1), 2),
            ('RIGHTPADDING', (0,0), (-1,-1), 2),
        ]
        for i, color in enumerate(row_colors):
            style_cmds.append(('BACKGROUND', (0, i+1), (-1, i+1), color))
        table.setStyle(TableStyle(style_cmds))

        story.append(table)
        story.append(Spacer(1, 6))
        footer = Paragraph(f'<font size="7" color="#666666">Report generated by Game Manager • {timestamp} • Total: {total} games • Played: {played} • Remaining: {remaining}</font>', subtitle_style)
        story.append(footer)
        doc.build(story)
        if open_after:
            _open_file_with_default_app(path)
        return None
    except Exception as e:
        print(f"PDF export error: {e}")
        import traceback
        traceback.print_exc()
        return f"ReportLab PDF export error: {str(e)}"

  
def export_games_to_html(path: str, games: List[Dict], title: Optional[str] = None,
                         open_after: bool = False, description_lines: int = 4,
                         columns: Optional[List[Dict]] = None) -> Optional[str]:
    try:
        total = len(games)
        played = sum(1 for g in games if g.get("played"))
        remaining = total - played
        success_rate = (played / total * 100) if total > 0 else 0
        timestamp = datetime.now().strftime("%Y-%m-%d at %H:%M:%S")
        link_opts = _get_link_options()

        if not columns:
            columns = [
                {"key": "title", "header": "Title", "width": 10},
                {"key": "app_id", "header": "Steam ID", "width": 5},
                {"key": "igdb_id", "header": "IGDB ID", "width": 5},
                {"key": "patch_version", "header": "Ver", "width": 4},
                {"key": "release_date", "header": "Rel Date", "width": 4},
                {"key": "description", "header": "Description", "width": 25},
                {"key": "game_modes", "header": "Modes", "width": 6},
                {"key": "genres", "header": "Genres", "width": 8},
                {"key": "themes", "header": "Themes", "width": 5},
                {"key": "user_rating", "header": "Rating", "width": 3},
                {"key": "player_perspective", "header": "Perspective", "width": 5},
                {"key": "developer", "header": "Developer", "width": 5},
                {"key": "publisher", "header": "Publisher", "width": 5},
                {"key": "game_drive", "header": "Drive", "width": 5},
                {"key": "scene_repack", "header": "Scene/Repack", "width": 5},
                {"key": "original_title", "header": "Original Title", "width": 10},
                {"key": "resources", "header": "Resources", "width": 10},
                {"key": "links", "header": "External Links", "width": 5},
                {"key": "savegame_location", "header": "Savegame Locations", "width": 5},
            ]

        total_user_pct = sum(col["width"] for col in columns)
        norm_factors = [(col["width"] / total_user_pct) * 0.97 for col in columns]

        line_height_px = 16
        row_height_px = line_height_px * description_lines

        title_counts = {}
        for g in games:
            t = (g.get("title") or "").strip().lower()
            if t:
                title_counts[t] = title_counts.get(t, 0) + 1
        dup_titles = {t for t, cnt in title_counts.items() if cnt > 1}

        rows = []
        for idx, game in enumerate(games, 1):
            if game.get("fav", False):
                raw_color = config.FAVORITE_COLOR
            elif (game.get("title") or "").strip().lower() in dup_titles:
                raw_color = config.DUPLICATE_COLOR
            elif game.get("played", False):
                raw_color = config.PLAYED_COLOR
            else:
                raw_color = config.UNPLAYED_COLOR
            bg_color = config.desaturate_color(raw_color, config.HIGHLIGHT_DESATURATE_PERCENT)

            row_cells = []
            for col_idx, col in enumerate(columns):
                key = col["key"]
                cell_content = ""
                tooltip = ""

                # --- RESOURCES ---
                if key == "resources":
                    screenshots = list(game.get("screenshots", []) or []) + list(game.get("image_cache_paths", []) or [])
                    html_parts = []
                    if screenshots:
                        ss_links = [f'<a href="{html.escape(u)}" target="_blank">[{i}]</a>' for i, u in enumerate(screenshots[:5], 1) if u]
                        if ss_links:
                            html_parts.append(f'<div><strong>SS:</strong> {" ".join(ss_links)}</div>')
                    trailers_raw = game.get("trailers") or game.get("igdb_trailers") or ""
                    tt_links = []
                    if isinstance(trailers_raw, str):
                        trailer_list = [u.strip() for u in re.split(r"[,\|;\n]+", trailers_raw) if u.strip()]
                    elif isinstance(trailers_raw, list):
                        trailer_list = trailers_raw
                    else:
                        trailer_list = []
                    for i, u in enumerate(trailer_list, 1):
                        if u:
                            tt_links.append(f'<a href="{html.escape(u)}" target="_blank">[{i}]</a>')
                    if tt_links:
                        html_parts.append(f'<div><strong>TT:</strong> {" ".join(tt_links)}</div>')
                    microtrailer_url = game.get("trailer_webm")
                    if microtrailer_url:
                        html_parts.append(f'<div><strong>MT:</strong> <a href="{html.escape(microtrailer_url)}" target="_blank">[1]</a></div>')
                    cell_content = "".join(html_parts) if html_parts else '<span style="color:#f39c12;font-style:italic;">None</span>'

                # --- LINKS ---
                elif key == "links":
                    links_html = []
                    if link_opts["steam"]:
                        steam_link = game.get("steam_link", "")
                        if not steam_link and game.get("app_id"):
                            steam_link = f"https://store.steampowered.com/app/{game['app_id']}"
                        if steam_link:
                            links_html.append(f'<a href="{html.escape(steam_link)}" target="_blank">Steam</a>')
                    if link_opts["igdb"]:
                        igdb_link = game.get("igdb_link", "")
                        if not igdb_link and game.get("igdb_id"):
                            igdb_link = f"https://www.igdb.com/games/{game['igdb_id']}"
                        if igdb_link:
                            links_html.append(f'<a href="{html.escape(igdb_link)}" target="_blank">IGDB</a>')
                    if link_opts["pcgw"] and game.get("pcgw_link"):
                        links_html.append(f'<a href="{html.escape(game["pcgw_link"])}" target="_blank">PCGW</a>')
                    if link_opts["steamdb"] and game.get("steamdb_link"):
                        links_html.append(f'<a href="{html.escape(game["steamdb_link"])}" target="_blank">SteamDB</a>')
                    cell_content = " | ".join(links_html) if links_html else "None"

                # --- TITLE ---
                elif key == "title":
                    title_text = game.get("title", "")
                    version = game.get("patch_version", "") or game.get("original_title_version", "")
                    if version:
                        title_text = f"{title_text} ({version})"
                    if game.get("played"):
                        title_text = f"{title_text} ✅"
                    if game.get("fav"):
                        title_text = f"{title_text} ♥"
                    rating = game.get("user_rating")
                    if rating is not None and rating != "":
                        try:
                            rating_num = float(rating)
                            title_text = f"{title_text} ★{rating_num:.1f}"
                        except:
                            pass
                    img_tag = ""
                    if config.EXPORT_THUMBNAILS:
                        thumb_uri = _get_thumbnail_data_uri(game)
                        w = config.EXPORT_THUMBNAIL_WIDTH
                        h = config.EXPORT_THUMBNAIL_HEIGHT
                        img_tag = f'<img src="{thumb_uri}" width="{w}" height="{h}" style="vertical-align: middle; margin-right: 6px;" loading="lazy">'
                    cover_url = game.get("cover_url", "")
                    if cover_url:
                        cell_content = f'<a href="{html.escape(cover_url)}" target="_blank">{img_tag}{html.escape(title_text)}</a>'
                    else:
                        cell_content = f'{img_tag}{html.escape(title_text)}'

                # --- PATCH_VERSION ---
                elif key == "patch_version":
                    value = game.get("patch_version", "") or game.get("original_title_version", "")
                    cell_content = html.escape(str(value))

                # --- Other columns (all text columns) ---
                else:
                    # Get raw value (for tooltip)
                    raw_val = game.get(key, "")
                    # Convert lists to comma‑separated string
                    if isinstance(raw_val, list):
                        raw_str = ", ".join(str(v) for v in raw_val if v)
                    else:
                        raw_str = str(raw_val)

                    value = raw_val  # start with raw for processing

                    # Track if we truncate
                    truncated = False

                    # Truncate textual columns to fill description_lines
                    textual_keys = {"title","description","genres","themes","developer","publisher",
                                    "game_modes","original_title","original_title_base","original_notes",
                                    "scene_repack","player_perspective","release_date","game_drive"}
                    if key in textual_keys and value:
                        table_width_px = 1200
                        avg_char_width = 7.8
                        safety_margin = 1.0
                        fill_factor = 1.80
                        width_pct = norm_factors[col_idx] * 100
                        col_width_px = (width_pct / 100) * table_width_px
                        chars_per_line = int((col_width_px / avg_char_width) * safety_margin)
                        max_chars = int(chars_per_line * description_lines * fill_factor)
                        if isinstance(value, str) and len(value) > max_chars:
                            value = value[:max_chars] + "…"
                            truncated = True

                    # Format special values
                    if key == "user_rating" and value:
                        try:
                            value = f"{float(value):.1f}"
                        except:
                            pass
                    if isinstance(value, list):
                        value = ", ".join(str(v) for v in value if v)
                    # Escape for HTML
                    value = html.escape(str(value))

                    # Create hyperlinks for IDs
                    if key == "app_id" and value.isdigit():
                        steam_link = game.get("steam_link", "")
                        if not steam_link:
                            steam_link = f"https://store.steampowered.com/app/{value}"
                        cell_content = f'<a href="{html.escape(steam_link)}" target="_blank">{value}</a>'
                    elif key == "igdb_id" and value:
                        igdb_link = game.get("igdb_link", "")
                        if not igdb_link:
                            igdb_link = f"https://www.igdb.com/games/{value}"
                        cell_content = f'<a href="{html.escape(igdb_link)}" target="_blank">{value}</a>'
                    else:
                        cell_content = value

                    # If truncated, set tooltip to the raw (un‑truncated) string
                    if truncated:
                        tooltip = html.escape(raw_str)

                # Build the <td> with optional tooltip
                td_style = f"height:{row_height_px}px; overflow:hidden; padding:6px; border-bottom:1px solid #dee2e6; vertical-align:top; word-wrap:break-word;"
                if tooltip:
                    row_cells.append(f'<td style="{td_style}" title="{tooltip}">{cell_content}</td>')
                else:
                    row_cells.append(f'<td style="{td_style}">{cell_content}</td>')

            rows.append(f'<tr style="background-color: {bg_color};"><td>{idx}</td>{''.join(row_cells)}</tr>')

        # Build header and footer
        header_cells = ['<th style="width: 3%;">SN</th>']
        for idx, col in enumerate(columns):
            pct = norm_factors[idx] * 100
            header_cells.append(f'<th style="width: {pct:.2f}%;">{html.escape(col["header"])}</th>')
        header_row = ''.join(header_cells)

        html_content = f"""<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>{html.escape(title or "Game Manager Export")}</title>
    <style>
        * {{ box-sizing: border-box; }}
        body {{
            margin: 0;
            padding: 20px;
            background: #f0f2f5;
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
        }}
        .export-container {{
            max-width: 100%;
            background: white;
            border-radius: 12px;
            box-shadow: 0 2px 8px rgba(0,0,0,0.1);
            overflow-x: auto;
        }}
        table {{
            width: 100%;
            table-layout: fixed;
            border-collapse: collapse;
            font-size: 13px;
            min-width: 1200px;
        }}
        th, td {{
            padding: 10px 8px;
            border-bottom: 1px solid #e9ecef;
            vertical-align: top;
            word-break: break-word;
        }}
        th {{
            background-color: #f2f4f8;
            font-weight: 600;
            border-bottom: 2px solid #dee2e6;
            text-align: left;
        }}
        a {{
            color: #3498db;
            text-decoration: none;
        }}
        a:hover {{
            text-decoration: underline;
        }}
        .header {{
            background: linear-gradient(to right, #2c3e50, #4a6491);
            color: white;
            padding: 20px;
            border-radius: 12px 12px 0 0;
        }}
        .stats-grid {{
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
            gap: 16px;
            margin: 20px;
        }}
        .stat-card {{
            background: #f8f9fa;
            padding: 16px;
            border-radius: 8px;
            border-left: 4px solid #3498db;
        }}
        .stat-card.success {{ border-left-color: #27ae60; }}
        .stat-card.warning {{ border-left-color: #f39c12; }}
        .stat-value {{
            font-size: 28px;
            font-weight: bold;
            margin: 8px 0 4px;
        }}
        .footer {{
            margin: 20px;
            padding: 12px;
            background: #f8f9fa;
            border-radius: 8px;
            text-align: center;
            font-size: 12px;
            color: #6c757d;
        }}
        @media (max-width: 768px) {{
            body {{ padding: 10px; }}
            th, td {{ font-size: 11px; padding: 6px; }}
        }}
        @media print {{
            .export-container {{ overflow: visible; }}
            table {{ min-width: auto; }}
        }}
    </style>
</head>
<body>
<div class="export-container">
    <div class="header">
        <h1 style="margin:0; font-size:22px;">Game Collection Report</h1>
        <p style="margin:5px 0 0; opacity:0.9;">Generated on {timestamp}</p>
    </div>
    <div class="stats-grid">
        <div class="stat-card success"><div class="stat-value">{total}</div><p>Total Games</p></div>
        <div class="stat-card"><div class="stat-value">{played}</div><p>Played Games<br>({success_rate:.1f}% completion)</p></div>
        <div class="stat-card warning"><div class="stat-value">{remaining}</div><p>Remaining Games</p></div>
    </div>
    <div style="margin:20px; overflow-x:auto;">
        <table>
            <thead>
                <tr>
                    {header_row}
                </tr>
            </thead>
            <tbody>
                {''.join(rows)}
            </tbody>
        </table>
    </div>
    <div class="footer">
        Report generated by Game Manager • {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} •
        Total: {total} • Played: {played} • Remaining: {remaining}
    </div>
</div>
<script>
    (function() {{
        var btn = document.createElement('button');
        btn.textContent = '🖨️ Print';
        btn.style.cssText = 'position:fixed;bottom:20px;right:20px;padding:10px 16px;background:#2c3e50;color:white;border:none;border-radius:40px;cursor:pointer;font-size:14px;z-index:1000;';
        btn.onclick = () => window.print();
        document.body.appendChild(btn);
    }})();
</script>
</body>
</html>"""
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(html_content, encoding='utf-8')
        if open_after:
            webbrowser.open(p.as_uri())
        return None
    except Exception as e:
        return f"Error exporting to HTML: {str(e)}"


def export_file_by_extension(path: str, games: List[Dict], **kwargs) -> Optional[str]:
    ext = Path(path).suffix.lower()
    if ext == ".csv":
        return export_games_to_csv(path, games)
    elif ext in (".xlsx", ".xls"):
        return export_games_to_excel(path, games)
    elif ext == ".pdf":
        return export_games_to_pdf(path, games, kwargs.get('title'), kwargs.get('description_lines', 4),
                                   kwargs.get('columns'), kwargs.get('open_after', False))
    elif ext in (".html", ".htm"):
        return export_games_to_html(path, games, kwargs.get('title'), kwargs.get('open_after', False),
                                    kwargs.get('description_lines', 4), kwargs.get('columns'))
    elif ext == ".json":
        return save_to_json(path, games)
    elif ext in (".db", ".sqlite"):
        return save_to_sqlite(path, games)
    else:
        return f"Unsupported file extension: {ext}"

def _get_link_options():
    import configparser
    from core.config import CONFIG_FILE
    cfg = configparser.ConfigParser()
    cfg.read(CONFIG_FILE, encoding='utf-8')
    return {
        "steam": cfg.getboolean("ExportColumns", "links_steam", fallback=True),
        "igdb": cfg.getboolean("ExportColumns", "links_igdb", fallback=True),
        "pcgw": cfg.getboolean("ExportColumns", "links_pcgw", fallback=True),
        "steamdb": cfg.getboolean("ExportColumns", "links_steamdb", fallback=True),
    }


# ----------------------------------------------------------------------
# Convenience function
# ----------------------------------------------------------------------
def import_file_by_extension(path: str) -> Tuple[List[Dict], Optional[str]]:
    ext = Path(path).suffix.lower()
    if ext == ".csv":
        return import_csv(path)
    elif ext in (".xlsx", ".xls"):
        return import_excel(path)
    elif ext in (".txt", ".list"):
        return import_txt(path)
    elif ext == ".json":
        return load_from_json(path)
    elif ext in (".db", ".sqlite"):
        return load_from_sqlite(path)
    else:
        return [], f"Unsupported extension: {ext}"

     
# CSV and Excel export (unchanged but added igdb_id)
def export_games_to_csv(path: str, games: List[Dict]) -> Optional[str]:
    try:
        fields = ["title", "app_id", "igdb_id", "release_date", "developer", "publisher", "genres", "description",
                  "cover_url", "trailer_webm", "steam_link", "steamdb_link", "pcgw_link", "igdb_link",
                  "game_drive", "scene_repack", "game_modes", "original_title", "original_title_base",
                  "original_title_version", "original_notes", "patch_version", "player_perspective",
                  "themes", "played", "save_location", "shortcut_links"]
        with open(path, 'w', newline='', encoding='utf-8-sig') as f:
            writer = csv.DictWriter(f, fieldnames=fields)
            writer.writeheader()
            for game in games:
                row = {}
                for field in fields:
                    value = game.get(field)
                    if isinstance(value, list):
                        row[field] = "|".join(str(item) for item in value if item)
                    elif isinstance(value, bool):
                        row[field] = "Yes" if value else "No"
                    else:
                        row[field] = str(value or "")
                writer.writerow(row)
        return None
    except Exception as e:
        return f"Error exporting to CSV: {str(e)}"

def export_games_to_excel(path: str, games: List[Dict]) -> Optional[str]:
    if pd is None:
        return "pandas not available"
    try:
        fields = ["title", "app_id", "igdb_id", "release_date", "developer", "publisher", "genres", "description",
                  "cover_url", "trailer_webm", "steam_link", "steamdb_link", "pcgw_link", "igdb_link",
                  "game_drive", "scene_repack", "game_modes", "original_title", "original_title_base",
                  "original_title_version", "original_notes", "patch_version", "player_perspective",
                  "themes", "played", "save_location", "shortcut_links", "screenshots", "image_cache_paths", "savegame_location"]
        data = []
        for game in games:
            row = {}
            for field in fields:
                value = game.get(field)
                if isinstance(value, list):
                    row[field] = "|".join(str(item) for item in value if item)
                elif isinstance(value, bool):
                    row[field] = "Yes" if value else "No"
                else:
                    row[field] = str(value or "")
            data.append(row)
        df = pd.DataFrame(data, columns=fields)
        with pd.ExcelWriter(path, engine='openpyxl') as writer:
            df.to_excel(writer, sheet_name='Games', index=False)
            worksheet = writer.sheets['Games']
            for column in worksheet.columns:
                max_len = 0
                col_letter = column[0].column_letter
                for cell in column:
                    try:
                        if len(str(cell.value)) > max_len:
                            max_len = len(str(cell.value))
                    except:
                        pass
                adjusted = min(max_len + 2, 50)
                worksheet.column_dimensions[col_letter].width = adjusted
        return None
    except Exception as e:
        return f"Error exporting to Excel: {str(e)}"

# ----------------------------------------------------------------------
# CLI test (unchanged)
# ----------------------------------------------------------------------
def test_cli():
    import sys
    if len(sys.argv) < 2:
        print("Usage: python import_export.py <command> [options]")
        return
    command = sys.argv[1].lower()
    if command == "import" and len(sys.argv) >= 3:
        path = sys.argv[2]
        games, err = import_file_by_extension(path)
        if err:
            print(f"Error: {err}")
        else:
            print(f"Imported {len(games)} games")
    # other commands similar...
if __name__ == "__main__":
    test_cli()