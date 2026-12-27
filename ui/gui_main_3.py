#!/usr/bin/env python3
# gui_main.py - Refactored main window using helper modules

import os
import sys
import re
import time
import json
import hashlib
from pathlib import Path
from typing import List, Dict, Optional, Tuple
from PyQt5.QtGui import QIcon
from PyQt5.QtWidgets import QAbstractItemView
from PyQt5.QtWidgets import *
from PyQt5.QtGui import *
from PyQt5.QtCore import *
from PyQt5.QtMultimedia import QMediaPlayer, QMediaContent
from PyQt5.QtMultimediaWidgets import QVideoWidget
from PyQt5.QtCore import Qt
from tools.drive_scanner import _get_drive_selection
import base64
from ui.ui_sidebar import SidebarWidget
from ui.ui_header import HeaderWidget
from ui.ui_details_panel import ModernDetailsPanel

# Import helper modules
from core import config
from scrape.workers import ImageFetchWorker, ScrapeBatchWorker
from ui.dialogs import MultiEditDialog, EditDialog
from ui.widgets import HighlightDelegate, CheckableComboBox
from core.cache_utils import _to_relative, _game_cache_dir_for_game, _save_bytes_to_game_cache, scan_cache_directory_for_game
from scrape.download_helper import DownloadManager
from scrape.scrape_helper import ScrapeCoordinator
from scrape.metadata_helper import merge_and_apply_metadata
from tools.sanitize_helper import sanitize_selected_rows
from ui.image_display import ImageDisplayManager

# Existing modules
from scrape import scraping
from core import import_export
from core.import_export import (
    import_csv, import_excel, import_txt,
    database_exists, startup_database, save_to_json, load_from_json,
    save_to_sqlite, load_from_sqlite,
    merge_imported_rows,
    export_games_to_pdf, export_games_to_html
)
from ui.match_dialog import MatchDialog
from ui.gui_common import MainWindowCommon
from tools.utils_sanitize import sanitize_original_title

import configparser
from core.config import CONFIG_FILE


class GameManager(MainWindowCommon, QMainWindow):
    # Column constants
    COL_TITLE = 0
    COL_VERSION = 1
    COL_GAMEDRIVE = 2
    COL_STEAMID = 3
    COL_PLAYED = 4
    COL_FAV = 5
    COL_GENRES = 6
    COL_GAME_MODES = 7
    COL_RELEASE = 8
    COL_THEMES = 9
    COL_DEV = 10
    COL_PUB = 11
    COL_SCENE = 12
    COL_PERSPECTIVE = 13
    COL_ORIGINAL = 14
    COL_IGDB_ID = 15
    COL_SHORTCUTS = 16
    COL_TRAILER = 17
    COL_STEAMDB = 18
    COL_PCWIKI = 19
    COL_STEAM_LINK = 20
    COL_DESCRIPTION = 21
    COL_IGDB_TRAILERS = 22
    COL_COVER_URL = 23
    COL_MICROTRAILERS = 24
    COL_ORIGINAL_BASE = 25      # <-- ADD THIS
    COL_ORIGINAL_NOTES = 26     # <-- ADD THIS
    COL_IMAGE_CACHE_PATHS = 27
    COL_SAVE_LOCATION = 28
    COL_MICROTRAILER_CACHE_PATH = 29
    COL_USER_RATING = 30
    COL_IGDB_COVER_ART = 31

    COLUMN_KEYS = {
        0: "title",
        1: "patch_version",
        2: "game_drive",
        3: "app_id",
        4: "played",
        5: "fav",
        6: "genres",
        7: "game_modes",
        8: "release_date",
        9: "themes",
        10: "developer",
        11: "publisher",
        12: "scene_repack",
        13: "player_perspective",
        14: "original_title",
        15: "igdb_id",
        16: "screenshots",
        17: "trailer_webm",
        18: "steamdb_link",
        19: "pcgw_link",
        20: "steam_link",
        21: "description",
        22: "trailers",
        23: "cover_url",
        24: "microtrailers_extra",
        25: "original_title_base",
        26: "original_notes",
        27: "image_cache_paths",
        28: "savegame_location",
        29: "microtrailer_cache_path",
        30: "user_rating",
        31: "igdb_cover_art",
    }

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Game Manager (Refactored) By Rakab Aman")
        self.resize(1300, 900)
        self.setStyleSheet(config.APP_STYLESHEET)

        # Application state
        self.games: List[Dict] = []
        self._threads: List[QThread] = []
        self._suppress_model_change = False
        self._dup_title_set = set()
        self._dup_steamid_set = set()
        self._cancel_current_scrape = False
        self._cancel_batch = False

        # Auto‑save
        self._dirty = False
        self._auto_save_timer = QTimer(self)
        self._auto_save_timer.setSingleShot(True)
        self._auto_save_timer.timeout.connect(self._perform_auto_save)
        self._current_save_path = None

        # Ensure DB directory exists
        self._db_dir = config.BASE_DIR / "DB"
        self._db_dir.mkdir(exist_ok=True)

        # Step 1: Create data model and table (needed by helpers)
        self._setup_data_model()
        self._setup_table_view()
        self._apply_table_font()

        # Step 2: Create helpers that don't need UI widgets (only model/games)
        self.download_mgr = DownloadManager(self)
        self.scrape_coord = ScrapeCoordinator(self)

        # Step 3: Create the new unified details panel
        self.details_panel = ModernDetailsPanel(self)


        # Step 4: Create header and sidebar, and build new main layout
        self._setup_new_header_and_sidebar()
        self._setup_new_main_layout()

        if config.AUTO_COLLAPSE_SIDEBARS:
            self._install_global_collapse_filter()

        
        # Step 5: Status bar and menus
        self._setup_status_bar()
        self.build_menus()

        self._manual_match_queue = []
        self._manual_match_in_progress = False

        # Load default database if configured and exists
        if config.DEFAULT_DATABASE and database_exists(os.path.join(config.BASE_DIR, config.DEFAULT_DATABASE) if not os.path.isabs(config.DEFAULT_DATABASE) else config.DEFAULT_DATABASE):
            self._load_database_from_path(config.DEFAULT_DATABASE)
        elif config.AUTO_SAVE and config.AUTO_SAVE_PATH and database_exists(os.path.join(config.BASE_DIR, config.AUTO_SAVE_PATH) if not os.path.isabs(config.AUTO_SAVE_PATH) else config.AUTO_SAVE_PATH):
            self._load_database_from_path(config.AUTO_SAVE_PATH)

        QCoreApplication.instance().aboutToQuit.connect(self._shutdown_workers)
        self.center_window()
        self.table.setItemDelegate(HighlightDelegate(self))
        
        
        self._resize_timer = QTimer(self)
        self._resize_timer.setSingleShot(True)
        self._resize_timer.timeout.connect(self._on_resize_finished)

    @property
    def scrape_btn(self):
        return self.sidebar.btn_scrape

    @property
    def cancel_scrape_btn(self):
        # Shared helpers (scrape_helper, drive_scanner) expect this name.
        return self.sidebar.btn_cancel

    # ----------------------------------------------------------------------
    # UI Setup Methods
    # ----------------------------------------------------------------------
    def _setup_data_model(self):
        self.model = QStandardItemModel(0, 32)

        # ------------------------------------------------------------------
        # Helper: get icon from config with fallback
        # ------------------------------------------------------------------
        def _icon(key, fallback):
            return getattr(config, key, fallback)

        # ------------------------------------------------------------------
        # Load all icons – fallbacks are used if the config key doesn't exist yet
        # ------------------------------------------------------------------
        ICON_VERSION        = _icon("ICON_VERSION", "🔧")
        ICON_DRIVE          = _icon("ICON_DRIVE", "💾")
        ICON_STEAM          = _icon("ICON_STEAM", "🆔")
        ICON_IGDB           = _icon("ICON_IGDB", "🆔")
        ICON_GENRES         = _icon("ICON_GENRES", "🎭")
        ICON_MODES          = _icon("ICON_MODES", "🎮")
        ICON_RELEASE        = _icon("ICON_RELEASE", "📅")
        ICON_THEMES         = _icon("ICON_THEMES", "🎯")
        ICON_DEVELOPER      = _icon("ICON_DEVELOPER", "🏢")
        ICON_PUBLISHER      = _icon("ICON_PUBLISHER", "📢")
        ICON_SCENE          = _icon("ICON_SCENE", "🏷️")
        ICON_PERSPECTIVE    = _icon("ICON_PERSPECTIVE", "👁️")
        ICON_ORIGINAL       = _icon("ICON_ORIGINAL", "📝")
        ICON_USER_RATING    = _icon("ICON_USER_RATING", "⭐")

        # New icons (not yet in config – fallbacks will be used until you add them)
        ICON_PLAYED         = _icon("ICON_PLAYED", "▶")
        ICON_FAVOURITE      = _icon("ICON_FAVOURITE", "♥")
        ICON_SCREENSHOTS    = _icon("ICON_SCREENSHOTS", "🖼️")
        ICON_TRAILER        = _icon("ICON_TRAILER", "🎬")
        ICON_STEAMDB        = _icon("ICON_STEAMDB", "🔗")
        ICON_PCGWIKI        = _icon("ICON_PCGWIKI", "🔗")
        ICON_STEAM_LINK     = _icon("ICON_STEAM_LINK", "🔗")
        ICON_IGDB_TRAILERS  = _icon("ICON_IGDB_TRAILERS", "🎥")
        ICON_NOTES          = _icon("ICON_NOTES", "🏷️")

        # ------------------------------------------------------------------
        # Column header configuration: (base_text, icon_constant)
        # Columns that should have no icon get an empty string.
        # ------------------------------------------------------------------
        header_config = {
            self.COL_TITLE:          ("Title", ""),
            self.COL_VERSION:        ("Ver", ICON_VERSION),
            self.COL_GAMEDRIVE:      ("Drive", ICON_DRIVE),
            self.COL_STEAMID:        ("Steam", ICON_STEAM),
            self.COL_PLAYED:         ("", ICON_PLAYED),           # no base text, only icon
            self.COL_FAV:            ("", ICON_FAVOURITE),        # only icon
            self.COL_GENRES:         ("Genres", ICON_GENRES),
            self.COL_GAME_MODES:     ("Modes", ICON_MODES),
            self.COL_RELEASE:        ("Release", ICON_RELEASE),
            self.COL_THEMES:         ("Themes", ICON_THEMES),
            self.COL_DEV:            ("Dev", ICON_DEVELOPER),
            self.COL_PUB:            ("Pub", ICON_PUBLISHER),
            self.COL_SCENE:          ("Scene/Repack", ICON_SCENE),
            self.COL_PERSPECTIVE:    ("Perspective", ICON_PERSPECTIVE),
            self.COL_ORIGINAL:       ("Original Title", ICON_ORIGINAL),
            self.COL_IGDB_ID:        ("IGDB", ICON_IGDB),
            self.COL_SHORTCUTS:      ("Screenshots", ICON_SCREENSHOTS),
            self.COL_TRAILER:        ("Trailer (micro)", ICON_TRAILER),
            self.COL_STEAMDB:        ("SteamDB", ICON_STEAMDB),
            self.COL_PCWIKI:         ("PCGamingWiki", ICON_PCGWIKI),
            self.COL_STEAM_LINK:     ("Steam", ICON_STEAM_LINK),
            self.COL_DESCRIPTION:    ("Description", ""),
            self.COL_IGDB_TRAILERS:  ("IGDB Trailers", ICON_IGDB_TRAILERS),
            self.COL_COVER_URL:      ("Cover URL", ""),
            self.COL_MICROTRAILERS:  ("Extra microtrailers", ICON_TRAILER),   # reuse
            self.COL_ORIGINAL_BASE:  ("Original Title Base", ""),
            self.COL_ORIGINAL_NOTES: ("Original Notes", ICON_NOTES),
            self.COL_IMAGE_CACHE_PATHS: ("Image Cache Paths", ""),
            self.COL_SAVE_LOCATION:  ("Savegame Locations", ""),
            self.COL_MICROTRAILER_CACHE_PATH: ("Microtrailers Cache Paths", ""),
            self.COL_USER_RATING:    ("User Rating", ICON_USER_RATING),
            self.COL_IGDB_COVER_ART: ("IGDB CoverArt", ""),
        }

        # Build the header labels
        header_labels = []
        for col in range(self.model.columnCount()):
            base, icon = header_config.get(col, ("", ""))
            if base and icon:
                header_labels.append(f"{base}{icon}")
            elif base:
                header_labels.append(base)
            elif icon:
                header_labels.append(icon)        # e.g., "▶" for played column
            else:
                header_labels.append(f"Col{col}")

        self.model.setHorizontalHeaderLabels(header_labels)

        # ------------------------------------------------------------------
        # Tooltips (unchanged)
        # ------------------------------------------------------------------
        headers = self.model.horizontalHeaderItem
        headers(self.COL_TITLE).setToolTip("Game title – cleaned after scraping or sanitising.\nSource: IGDB / Steam, or manual entry.")
        headers(self.COL_VERSION).setToolTip("Patch or version number – extracted from the original title.\nExample pattern: v1.5.3, Update 2, Build 12345.")
        headers(self.COL_GAMEDRIVE).setToolTip("Drive or folder path where the game is installed.\nUseful for organising games by location (e.g., D:/Games).")
        headers(self.COL_STEAMID).setToolTip("Steam App ID – numeric identifier for the game on Steam.\nUsed to fetch metadata and generate store links.")
        headers(self.COL_PLAYED).setToolTip("Played status – click to toggle.\nMarking a game as played turns its table row green.")
        headers(self.COL_FAV).setToolTip("Favourite status – click to toggle.\nFavourites appear with a pink row background and a star in the details panel.")
        headers(self.COL_GENRES).setToolTip("Game genres – categories describing the core gameplay.\nExamples: Action, Adventure, RPG, Strategy.\nScraped from IGDB/Steam.")
        headers(self.COL_GAME_MODES).setToolTip("Game modes – how the game can be played.\nExamples: Single‑player, Multiplayer, Co‑op, Massively Multiplayer.\nScraped from IGDB/Steam.")
        headers(self.COL_RELEASE).setToolTip("Release date – when the game was first published.\nFormat: YYYY-MM-DD (ISO 8601).")
        headers(self.COL_THEMES).setToolTip("Themes – the setting, mood, or subject matter.\nExamples: Fantasy, Sci‑fi, Horror, Historical.\nScraped from IGDB.")
        headers(self.COL_DEV).setToolTip("Developer – the studio or individual that created the game.\nScraped from IGDB/Steam.")
        headers(self.COL_PUB).setToolTip("Publisher – the company that distributed the game.\nScraped from IGDB/Steam.")
        headers(self.COL_SCENE).setToolTip("Scene or repack name – extracted from the original title.\nExamples: FitGirl Repack, CODEX, GOG.")
        headers(self.COL_PERSPECTIVE).setToolTip("Player perspective – the point of view from which the game world is presented.\nAlso indicates camera position (first‑person, third‑person, top‑down, etc.).\nScraped from IGDB.")
        headers(self.COL_ORIGINAL).setToolTip("Original title – exactly as imported (folder name, file, or input).\nNever overwritten by sanitising – preserves the raw source.")
        headers(self.COL_IGDB_ID).setToolTip("IGDB game ID – numeric identifier for the game on IGDB.\nUsed to fetch rich metadata, cover art, screenshots, and trailers.")
        headers(self.COL_SHORTCUTS).setToolTip("Screenshot URLs – direct links to in‑game images.\nScraped from IGDB/Steam. Up to 5 are shown in the Media tab.")
        headers(self.COL_TRAILER).setToolTip("Microtrailer URL – direct link to a short video (webm/mp4/gif).\nAutomatically played when you select the game.\nScraped from IGDB/Steam if available.")
        headers(self.COL_STEAMDB).setToolTip("SteamDB page link – generated from the Steam ID.\nClick to view detailed game stats, price history, and ownership data.")
        headers(self.COL_PCWIKI).setToolTip("PCGamingWiki page link – generated from the game title.\nClick for fixes, save game locations, and performance tweaks.")
        headers(self.COL_STEAM_LINK).setToolTip("Steam store page link – generated from the Steam ID.\nClick to open the game’s official Steam store page.")
        headers(self.COL_DESCRIPTION).setToolTip("Game description – a summary outlining key features, gameplay mechanics, and unique aspects.\nServes as a crucial tool to attract and inform players.\nCombined from IGDB and Steam data.")
        headers(self.COL_IGDB_TRAILERS).setToolTip("Additional trailer URLs – direct links to video trailers.\nScraped from IGDB. Shown as external links in the details panel.")
        headers(self.COL_COVER_URL).setToolTip("Cover art URL – the main promotional image of the game.\nScraped from IGDB/Steam. Displayed as the first image in the Media tab.")
        headers(self.COL_MICROTRAILERS).setToolTip("Extra microtrailer URLs – manually entered, one per line in the edit dialog.\nUsed as fallback if the main microtrailer URL is missing.")
        headers(self.COL_USER_RATING).setToolTip("User rating – average score from players (0–100).\nScraped from IGDB/Steam. Displayed as star ratings in the details panel.")

        self.model.itemChanged.connect(self.on_model_item_changed)
        self.proxy = QSortFilterProxyModel(self)
        self.proxy.setSourceModel(self.model)
        self.proxy.setFilterCaseSensitivity(Qt.CaseInsensitive)
        self.proxy.setSortCaseSensitivity(Qt.CaseInsensitive)
        self.proxy.setFilterKeyColumn(-1)
        

    def _on_stat_card_clicked(self, card_id: str):
        self.search.clear()
        self._clear_all_filters()
        self.proxy.setFilterFixedString("")
        if card_id == "total":
            for row in range(self.proxy.rowCount()):
                self.table.setRowHidden(row, False)
            self.status.setText("Showing all games")
            return
        for proxy_row in range(self.proxy.rowCount()):
            idx = self.proxy.index(proxy_row, 0)
            src = self.proxy.mapToSource(idx)
            show = False
            if src.isValid():
                row = src.row()
                game = self.games[row]
                if card_id == "played":
                    show = game.get("played", False)
                elif card_id == "remaining":
                    show = not game.get("played", False)
                elif card_id == "cached":
                    paths = game.get("image_cache_paths") or []
                    show = any(p and (config.SCRIPT_DIR / p).exists() for p in paths)
                elif card_id == "duplicates":
                    title = (game.get("title") or "").strip().lower()
                    show = title and title in self._dup_title_set
                elif card_id == "unscraped":
                    show = not (game.get("app_id") or "").strip() and not (game.get("igdb_id") or "").strip()
                elif card_id == "favourites":
                    show = game.get("fav", False)
            self.table.setRowHidden(proxy_row, not show)
        self.status.setText(f"Showing: {card_id.capitalize()} games")

    def _refresh_stat_card_colors(self):
        color_map = {
            "played": config.PLAYED_COLOR,
            "favourites": config.FAVORITE_COLOR,
            "remaining": config.UNPLAYED_COLOR,
            "duplicates": config.DUPLICATE_COLOR,
            "total": config.STAT_CARD_TOTAL_COLOR,          # changed
            "cached": config.STAT_CARD_CACHED_COLOR,        # changed
            "unscraped": config.STAT_CARD_UNSCRAPED_COLOR,  # changed
        }
        active_id = getattr(self, "_active_stat_id", "total")
        for stat_id, card in self.stats_card_widgets.items():
            color = color_map.get(stat_id, config.STAT_CARD_TOTAL_COLOR)  # fallback
            is_active = (stat_id == active_id)
            bg = color if is_active else self._hex_to_rgba(color, 0.12)
            value_color = config.STAT_CARD_ACTIVE_TEXT_COLOR if is_active else color   # changed
            label_color = config.STAT_CARD_ACTIVE_TEXT_COLOR if is_active else config.STAT_CARD_INACTIVE_LABEL_COLOR   # changed
            card.setStyleSheet(f"""
                QWidget {{
                    background-color: {bg};
                    border-radius: 15px;
                    border: none;
                    padding: 0px;
                }}
            """)
            value_label = card.findChild(QLabel, "chip_value")
            label_label = card.findChild(QLabel, "chip_label")
            scaled_value = int(13 * config.GLOBAL_FONT_SCALE)
            scaled_label = int(11 * config.GLOBAL_FONT_SCALE)
            if value_label:
                value_label.setStyleSheet(f"font-size: {scaled_value}px; font-weight: 700; color: {value_color}; background: transparent; border: none; padding: 0px;")
            if label_label:
                label_label.setStyleSheet(f"font-size: {scaled_label}px; font-weight: 500; color: {label_color}; background: transparent; border: none; padding: 0px;")
    
    @staticmethod
    def _hex_to_rgba(hex_color: str, alpha: float) -> str:
        hex_color = (hex_color or config.PRIMARY_COLOR).lstrip('#')   # changed
        if len(hex_color) != 6:
            return f"rgba(52,152,219,{alpha})"   # keep this as fallback if invalid
        r, g, b = int(hex_color[0:2], 16), int(hex_color[2:4], 16), int(hex_color[4:6], 16)
        return f"rgba({r},{g},{b},{alpha})"

    def _set_search_toggle_label(self, arrow: str, dot: bool = None):
        if dot is None:
            dot = bool(self.search.text().strip()) or bool(self.genre_filter._current_terms()) or bool(self.game_drive_filter._current_terms())
        marker = "  ●" if (dot and not self._search_filters_expanded) else ""
        self.search_toggle_btn.setText(f"🔍  Search & filters  {arrow}{marker}")

    def _setup_new_header_and_sidebar(self):
        # Create header and sidebar
        self.header = HeaderWidget(self)
        self.sidebar = SidebarWidget(self)
        self.header.menu_btn.clicked.connect(self._toggle_sidebar)
        self.sidebar.set_expanded(False)

        # Connect sidebar buttons
        self.sidebar.btn_open.clicked.connect(self._load_database_combined_dialog)
        self.sidebar.btn_save.clicked.connect(self._save_database_combined_dialog)
        self.sidebar.btn_import.clicked.connect(self._show_import_dialog)
        self.sidebar.btn_export.clicked.connect(self.export_to_pdf_dialog)
        self.sidebar.btn_scrape.clicked.connect(lambda: self.scrape_all(config.AUTO_ACCEPT_SCORE))
        self.sidebar.btn_download.clicked.connect(self.download_all_screenshots)
        self.sidebar.btn_cancel.clicked.connect(self.force_cancel_operation)

        # Search box
        self.search = QLineEdit()
        self.search.setPlaceholderText("🔍 Quick search")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.on_search_changed)
        self.search.setFixedHeight(config.TEXT_BOX_HEIGHT)
        self.search.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.search.setStyleSheet(f"""
            QLineEdit {{
                border: 1px solid {config.BORDER_COLOR};
                border-radius: 8px;
                padding: 4px 12px;
                background: {config.INPUT_BACKGROUND};
            }}
            QLineEdit:focus {{
                border: 2px solid {config.SECONDARY_COLOR};
                padding: 3px 11px;
            }}
        """)

        # Toggle button
        self.search_toggle_btn = QToolButton()
        self.search_toggle_btn.setText("▾")
        self.search_toggle_btn.setCursor(Qt.PointingHandCursor)
        self.search_toggle_btn.setToolTip("Show/hide advanced filters")
        scaled_toggle = int(14 * config.GLOBAL_FONT_SCALE)

        self.search_toggle_btn.setStyleSheet(f"""
            QToolButton {{
                border: none;
                background: transparent;
                color: {config.TOGGLE_BUTTON_COLOR};
                font-size: {scaled_toggle}px;
                font-weight: 600;
                padding: 4px 8px;
                border-radius: 4px;
            }}
            QToolButton:hover {{ background-color: rgba(0,0,0,0.05); }}
        """)

        # Clear button
        self.clear_filters_btn = QToolButton()
        self.clear_filters_btn.setText("✕ Clear all")
        self.clear_filters_btn.setCursor(Qt.PointingHandCursor)
        self.clear_filters_btn.setVisible(False)
        scaled_clear = int(11 * config.GLOBAL_FONT_SCALE)

        self.clear_filters_btn.setStyleSheet(f"""
            QToolButton {{
                border: none;
                background-color: {self._hex_to_rgba(config.ACCENT_COLOR, 0.12)};
                color: {config.ACCENT_COLOR};
                font-size: {scaled_clear}px;
                font-weight: 600;
                padding: 4px 12px;
                border-radius: 6px;
            }}
            QToolButton:hover {{ background-color: {self._hex_to_rgba(config.ACCENT_COLOR, 0.20)}; }}
        """)
        self.clear_filters_btn.setFixedHeight(config.TEXT_BOX_HEIGHT)
        self.clear_filters_btn.clicked.connect(self._clear_all_filters)

        # Stats chips
        stats_container = self._create_stats_chips()

        # Assemble header center: search | toggle | clear button | stats
        center_widget = QWidget()
        center_layout = QHBoxLayout(center_widget)
        center_layout.setContentsMargins(0, 0, 0, 0)
        center_layout.setSpacing(8)
        center_layout.addWidget(self.search, 1)
        center_layout.addWidget(self.search_toggle_btn)
        center_layout.addWidget(self.clear_filters_btn)
        center_layout.addStretch()
        center_layout.addWidget(stats_container)

        self.header.set_center_widget(center_widget)

        # Floating overlay (advanced filters)
        self.search_filter_overlay = QWidget()
        self.search_filter_overlay.setObjectName("search_overlay")
        self.search_filter_overlay.setVisible(False)
        self.search_filter_overlay.setStyleSheet(f"""
            QWidget#search_overlay {{
                background-color: {config.LIGHT_BG};
                border: 1px solid {config.BORDER_COLOR};
                border-top: none;
                border-radius: 0 0 12px 12px;
                padding: 8px 0px;
            }}
        """)
        shadow = QGraphicsDropShadowEffect(self.search_filter_overlay)
        shadow.setBlurRadius(20)
        shadow.setOffset(0, 4)
        shadow.setColor(QColor(0, 0, 0, 40))
        self.search_filter_overlay.setGraphicsEffect(shadow)

        overlay_layout = QVBoxLayout(self.search_filter_overlay)
        overlay_layout.setContentsMargins(20, 8, 20, 16)
        overlay_layout.setSpacing(10)

        # Row 1: Genre, Themes, Perspective
        row1 = QHBoxLayout()
        row1.setSpacing(10)
        self.genre_filter = CheckableComboBox(placeholder="🎭 Genre")
        self.genre_filter.editTextChanged.connect(self.apply_filters)
        self.genre_filter.selectionChanged.connect(self.apply_filters)
        self.genre_filter.setFixedHeight(config.TEXT_BOX_HEIGHT)
        self.genre_filter.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        self.themes_filter = CheckableComboBox(placeholder="🎯 Themes")
        self.themes_filter.editTextChanged.connect(self.apply_filters)
        self.themes_filter.selectionChanged.connect(self.apply_filters)
        self.themes_filter.setFixedHeight(config.TEXT_BOX_HEIGHT)
        self.themes_filter.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        self.perspective_filter = CheckableComboBox(placeholder="👁 Perspective")
        self.perspective_filter.editTextChanged.connect(self.apply_filters)
        self.perspective_filter.selectionChanged.connect(self.apply_filters)
        self.perspective_filter.setFixedHeight(config.TEXT_BOX_HEIGHT)
        self.perspective_filter.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        row1.addWidget(self.genre_filter)
        row1.addWidget(self.themes_filter)
        row1.addWidget(self.perspective_filter)

        # Row 2: Drive, Modes, Developer, Publisher
        row2 = QHBoxLayout()
        row2.setSpacing(10)
        self.game_drive_filter = CheckableComboBox(placeholder="💾 Drive")
        self.game_drive_filter.editTextChanged.connect(self.apply_filters)
        self.game_drive_filter.selectionChanged.connect(self.apply_filters)
        self.game_drive_filter.setFixedHeight(config.TEXT_BOX_HEIGHT)
        self.game_drive_filter.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        self.modes_filter = CheckableComboBox(placeholder="🎮 Modes")
        self.modes_filter.editTextChanged.connect(self.apply_filters)
        self.modes_filter.selectionChanged.connect(self.apply_filters)
        self.modes_filter.setFixedHeight(config.TEXT_BOX_HEIGHT)
        self.modes_filter.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        self.developer_filter = CheckableComboBox(placeholder="🏢 Developer")
        self.developer_filter.editTextChanged.connect(self.apply_filters)
        self.developer_filter.selectionChanged.connect(self.apply_filters)
        self.developer_filter.setFixedHeight(config.TEXT_BOX_HEIGHT)
        self.developer_filter.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        self.publisher_filter = CheckableComboBox(placeholder="📢 Publisher")
        self.publisher_filter.editTextChanged.connect(self.apply_filters)
        self.publisher_filter.selectionChanged.connect(self.apply_filters)
        self.publisher_filter.setFixedHeight(config.TEXT_BOX_HEIGHT)
        self.publisher_filter.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        row2.addWidget(self.game_drive_filter)
        row2.addWidget(self.modes_filter)
        row2.addWidget(self.developer_filter)
        row2.addWidget(self.publisher_filter)

        overlay_layout.addLayout(row1)
        overlay_layout.addLayout(row2)

        # Toggle overlay visibility
        self._search_filters_expanded = False

        def toggle_overlay():
            self._search_filters_expanded = not self._search_filters_expanded
            self.search_filter_overlay.setVisible(self._search_filters_expanded)
            self.search_toggle_btn.setText("▴" if self._search_filters_expanded else "▾")

        self.search_toggle_btn.clicked.connect(toggle_overlay)

        def update_filter_indicator(*_args):
            active = any([
                bool(self.search.text().strip()),
                bool(self.genre_filter._current_terms()),
                bool(self.themes_filter._current_terms()),
                bool(self.perspective_filter._current_terms()),
                bool(self.game_drive_filter._current_terms()),
                bool(self.modes_filter._current_terms()),
                bool(self.developer_filter._current_terms()),
                bool(self.publisher_filter._current_terms()),
            ])
            self.clear_filters_btn.setVisible(active)

        self.genre_filter.selectionChanged.connect(update_filter_indicator)
        self.themes_filter.selectionChanged.connect(update_filter_indicator)
        self.perspective_filter.selectionChanged.connect(update_filter_indicator)
        self.game_drive_filter.selectionChanged.connect(update_filter_indicator)
        self.modes_filter.selectionChanged.connect(update_filter_indicator)
        self.developer_filter.selectionChanged.connect(update_filter_indicator)
        self.publisher_filter.selectionChanged.connect(update_filter_indicator)

        self._refresh_filter_options()

    def _create_stats_chips(self):
        stats_container = QWidget()
        stats_container.setMaximumHeight(40)
        stats_layout = QHBoxLayout(stats_container)
        stats_layout.setContentsMargins(0, 0, 0, 0)
        stats_layout.setSpacing(8)

        self.stats_cards = {}
        self.stats_card_widgets = {}

        stats_config = [
            {"id": "total", "title": "Total"},
            {"id": "played", "title": "Played"},
            {"id": "favourites", "title": "Fav"},
            {"id": "remaining", "title": "Remaining"},
            {"id": "cached", "title": "Cached"},
            {"id": "duplicates", "title": "Duplicates"},
            {"id": "unscraped", "title": "Unscraped"},
        ]

        card_tooltips = {
            "total": "Total number of games",
            "played": "Games marked as played",
            "favourites": "Favourite games",
            "remaining": "Games not yet played",
            "cached": "Games with cached screenshots",
            "duplicates": "Duplicate titles",
            "unscraped": "Games missing IDs",
        }

        for stat in stats_config:
            card = QWidget()
            card.setFixedHeight(28)
            card.setCursor(Qt.PointingHandCursor)
            card.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            card_layout = QHBoxLayout(card)
            card_layout.setContentsMargins(10, 0, 10, 0)
            card_layout.setSpacing(4)
            value_label = QLabel("0")
            value_label.setObjectName("chip_value")
            value_label.setToolTip(card_tooltips.get(stat["id"], ""))
            title_label = QLabel(stat["title"].lower())
            title_label.setObjectName("chip_label")
            title_label.setToolTip(card_tooltips.get(stat["id"], ""))
            card_layout.addWidget(value_label)
            card_layout.addWidget(title_label)
            stats_layout.addWidget(card)
            self.stats_cards[stat["id"]] = value_label
            self.stats_card_widgets[stat["id"]] = card
            card.mousePressEvent = lambda event, cid=stat["id"]: self._on_stat_card_clicked(cid)
        stats_layout.addStretch()

        self._active_stat_id = "total"
        self._refresh_stat_card_colors()
        return stats_container

    def _clear_all_filters(self):
        self.search.clear()
        self.genre_filter.clear_all()
        self.themes_filter.clear_all()
        self.perspective_filter.clear_all()
        self.game_drive_filter.clear_all()
        self.modes_filter.clear_all()
        self.developer_filter.clear_all()
        self.publisher_filter.clear_all()
        self.proxy.setFilterFixedString("")
        self.clear_filters_btn.setVisible(False)
        self._active_stat_id = "total"
        self._refresh_stat_card_colors()

    def _setup_new_main_layout(self):
        central = QWidget()
        self.setCentralWidget(central)

        main_layout = QVBoxLayout(central)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        # Header
        main_layout.addWidget(self.header)

        # Floating search/filter overlay
        main_layout.addWidget(self.search_filter_overlay)

        # ------------------------------------------------------------
        # Main splitter
        #
        # sidebar | right_container
        #
        # IMPORTANT:
        # Do not calculate child splitter sizes from self.width().
        # The nested splitter has a different available width.
        # ------------------------------------------------------------
        splitter = QSplitter(Qt.Horizontal)
        splitter.setHandleWidth(2)
        splitter.setChildrenCollapsible(False)
        splitter.setOpaqueResize(True)
        splitter.setStyleSheet(
            f"QSplitter::handle {{ background-color: {config.SPLITTER_HANDLE_COLOR}; width: 2px; }}"  # changed
        )

        splitter.addWidget(self.sidebar)

        # Sidebar is fixed-width when expanded and zero-width when collapsed.
        splitter.setStretchFactor(0, 0)

        # ------------------------------------------------------------
        # Right side
        # ------------------------------------------------------------
        right_container = QWidget()

        right_layout = QVBoxLayout(right_container)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(0)

        right_splitter = QSplitter(Qt.Horizontal)
        right_splitter.setHandleWidth(2)
        right_splitter.setChildrenCollapsible(False)
        right_splitter.setOpaqueResize(True)
        right_splitter.setStyleSheet(
            f"QSplitter::handle {{ background-color: {config.SPLITTER_HANDLE_COLOR}; width: 2px; }}"  # changed
        )

        # ------------------------------------------------------------
        # Table
        # ------------------------------------------------------------
        table_scroll = QScrollArea()
        table_scroll.setWidgetResizable(True)
        table_scroll.setFrameShape(QFrame.NoFrame)
        table_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        table_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)

        table_scroll.setWidget(self.table)

        # ------------------------------------------------------------
        # Details
        # ------------------------------------------------------------
        right_splitter.addWidget(table_scroll)
        right_splitter.addWidget(self.details_panel)

        # Prevent either side from being accidentally collapsed by Qt.
        right_splitter.setCollapsible(0, False)
        right_splitter.setCollapsible(1, False)

        # Use stretch factors instead of self.width().
        divider = max(1, min(99, int(config.DIVIDER_PERCENTAGE)))

        right_splitter.setStretchFactor(0, divider)
        right_splitter.setStretchFactor(1, 100 - divider)

        right_layout.addWidget(right_splitter)

        # ------------------------------------------------------------
        # Add right side to main splitter
        # ------------------------------------------------------------
        splitter.addWidget(right_container)

        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)

        # Sidebar starts collapsed.
        splitter.setSizes([0, 1])

        main_layout.addWidget(splitter, 1)

        # Keep references.
        self._main_splitter = splitter
        self._right_splitter = right_splitter
        self._right_container = right_container
        self._table_scroll = table_scroll

        # Do the first real sizing only after Qt has assigned geometry.
        QTimer.singleShot(0, self._repair_layout_geometry)
 

    def _repair_layout_geometry(self, force_divider=False):
        """
        Re-synchronise the nested splitter geometry after a resize.

        This repairs geometry rather than relying on repaint().
        """
        if not self.isVisible():
            return

        main_splitter = getattr(self, "_main_splitter", None)
        right_splitter = getattr(self, "_right_splitter", None)
        right_container = getattr(self, "_right_container", None)
        table_scroll = getattr(self, "_table_scroll", None)
        details_panel = getattr(self, "details_panel", None)

        if main_splitter is None or right_splitter is None:
            return

        # ------------------------------------------------------------
        # Let Qt finish pending geometry changes.
        # ------------------------------------------------------------
        QApplication.processEvents()

        # ------------------------------------------------------------
        # OUTER SPLITTER
        #
        # sidebar | right container
        # ------------------------------------------------------------
        available_width = max(
            0,
            main_splitter.width()
        )

        sidebar_width = max(
            0,
            self.sidebar.width()
        )

        # Don't allow a broken/oversized sidebar to consume everything.
        sidebar_width = min(
            sidebar_width,
            config.GUI3_SIDEBAR_MAX_WIDTH
        )

        right_width = max(
            1,
            available_width
            - sidebar_width
            - main_splitter.handleWidth()
        )

        main_splitter.setSizes([
            sidebar_width,
            right_width
        ])

        # ------------------------------------------------------------
        # ------------------------------------------------------------
        # INNER SPLITTER
        #
        # table | details
        # ------------------------------------------------------------
        QApplication.processEvents()

        inner_width = max(
            0,
            right_splitter.width()
        )

        handle_width = right_splitter.handleWidth()

        usable_width = max(
            1,
            inner_width - handle_width
        )

        # ------------------------------------------------------------
        # Determine desired divider.
        #
        # When force_divider=True, use the configured divider.
        # Otherwise preserve the current user-selected divider when
        # possible.
        # ------------------------------------------------------------
        current_sizes = right_splitter.sizes()

        if (
            not force_divider
            and len(current_sizes) == 2
            and sum(current_sizes) > 0
        ):
            current_table = current_sizes[0]
            current_details = current_sizes[1]

            current_total = (
                current_table +
                current_details
            )

            divider = (
                current_table / current_total
            )

            divider = max(
                0.05,
                min(0.95, divider)
            )
        else:
            divider = max(
                0.05,
                min(
                    0.95,
                    config.DIVIDER_PERCENTAGE / 100.0
                )
            )

        table_width = int(
            usable_width * divider
        )

        details_width = (
            usable_width - table_width
        )

        # Practical minimum widths.
        table_width = max(
            150,
            table_width
        )

        details_width = max(
            220,
            details_width
        )

        # ------------------------------------------------------------
        # If minimums exceed available width, reduce proportionally.
        # ------------------------------------------------------------
        total = (
            table_width +
            details_width
        )

        if total > usable_width:
            excess = total - usable_width

            reduce_table = min(
                excess,
                max(
                    0,
                    table_width - 150
                )
            )

            table_width -= reduce_table
            excess -= reduce_table

            if excess > 0:
                details_width = max(
                    220,
                    details_width - excess
                )

        right_splitter.setSizes([
            table_width,
            details_width
        ])

        # ------------------------------------------------------------
        # NORMAL QWidget layouts
        # ------------------------------------------------------------
        if right_container is not None:
            right_container.updateGeometry()

            layout = right_container.layout()

            if layout is not None:
                layout.invalidate()
                layout.activate()

        if table_scroll is not None:
            table_scroll.updateGeometry()

        if details_panel is not None:
            details_panel.updateGeometry()

            scroll_widget = getattr(
                details_panel,
                "scroll_widget",
                None
            )

            if scroll_widget is not None:
                scroll_widget.updateGeometry()

                scroll_layout = getattr(
                    details_panel,
                    "scroll_layout",
                    None
                )

                if scroll_layout is not None:
                    scroll_layout.invalidate()
                    scroll_layout.activate()

            gallery_widget = getattr(
                details_panel,
                "gallery_widget",
                None
            )

            if gallery_widget is not None:
                gallery_widget.updateGeometry()

                gallery_layout = getattr(
                    details_panel,
                    "gallery_layout",
                    None
                )

                if gallery_layout is not None:
                    gallery_layout.invalidate()
                    gallery_layout.activate()
        # ------------------------------------------------------------
        # Table viewport/layout refresh
        # ------------------------------------------------------------
        if hasattr(self, "table"):

            self.table.updateGeometry()

            header = self.table.horizontalHeader()
            header.updateGeometry()

            vertical_header = self.table.verticalHeader()
            vertical_header.updateGeometry()

            viewport = self.table.viewport()

            viewport.updateGeometry()
            viewport.update()

            # Recalculate scrollable content area.
            self.table.doItemsLayout()
        # ------------------------------------------------------------
        # Request final repaint AFTER geometry is correct.
        # ------------------------------------------------------------
        main_splitter.updateGeometry()
        right_splitter.updateGeometry()

        # inside _repair_layout_geometry, after setting sizes:
        if hasattr(self, "table"):
            self.table.updateGeometry()
            self.table.horizontalHeader().updateGeometry()
            self.table.verticalHeader().updateGeometry()
            self.table.viewport().updateGeometry()
            self.table.viewport().update()
            self.table.viewport().repaint()   # added
            self.table.doItemsLayout()

        self.update()

    def _schedule_layout_repair(self, include_delayed=True):
        """
        Schedule geometry repairs after a major UI/model operation.

        The first repair uses the configured table/details divider.
        Later repairs preserve the now-established geometry.
        """

        def first_repair():
            self._repair_layout_geometry(
                force_divider=True
            )

        # First pass: establish the correct divider.
        QTimer.singleShot(
            0,
            first_repair
        )

        # Second pass: allow Qt to propagate the outer splitter geometry.
        QTimer.singleShot(
            50,
            self._repair_layout_geometry
        )

        if include_delayed:

            # Sidebar animation completion.
            QTimer.singleShot(
                300,
                self._repair_layout_geometry
            )

            # Final stabilization.
            QTimer.singleShot(
                350,
                self._repair_layout_geometry
            )      
        
    def _toggle_sidebar(self):
        """
        Toggle the sidebar and schedule geometry repairs around the
        animation so nested splitters always settle correctly.
        """
        expanded = self.sidebar.expanded

        self.sidebar.set_expanded(not expanded)

        # Repair once immediately after the state change.
        QTimer.singleShot(
            0,
            self._repair_layout_geometry
        )

        # Repair after the animation has completed.
        QTimer.singleShot(
            280,
            self._on_sidebar_animation_finished
        )
    
    def _on_sidebar_animation_finished(self):
        self._repair_layout_geometry()
        # Force table to repaint and refresh proxy
        if hasattr(self, "table"):
            self.table.viewport().repaint()
            self.table.repaint()
            self.proxy.invalidate()
            self.table.doItemsLayout()
        if hasattr(self, "_table_scroll"):
            self._table_scroll.updateGeometry()
        if hasattr(self, "details_panel"):
            if hasattr(self.details_panel, "refresh_gallery_layout"):
                QTimer.singleShot(0, self.details_panel.refresh_gallery_layout)
                
    def resizeEvent(self, event):
        super().resizeEvent(event)

        # Do not repeatedly manipulate splitter sizes while Windows is
        # actively dragging the window. Just schedule one repair when
        # resizing settles.
        if hasattr(self, "_resize_timer"):
            self._resize_timer.start(80)

        # Request a layout pass immediately.
        if hasattr(self, "_main_splitter"):
            self._main_splitter.updateGeometry()

        if hasattr(self, "_right_splitter"):
            self._right_splitter.updateGeometry()

        if hasattr(self, "details_panel"):
            self.details_panel.updateGeometry()

    def _on_resize_finished(self):
        """
        Repair layout geometry after the user finishes resizing the window.

        The old implementation only called repaint(), which could not fix
        stale splitter/layout geometry.
        """
        self._repair_layout_geometry()

        # Recalculate gallery thumbnail geometry after the details panel
        # has received its new width.
        if hasattr(self, "details_panel"):
            if hasattr(self.details_panel, "refresh_gallery_layout"):
                QTimer.singleShot(
                    0,
                    self.details_panel.refresh_gallery_layout
                )

        # Let Qt perform the actual paint pass.
        QTimer.singleShot(0, self.update)

    def _install_global_collapse_filter(self):
        if not config.AUTO_COLLAPSE_SIDEBARS:
            return
        app = QApplication.instance()
        if app:
            app.installEventFilter(self)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.MouseButtonPress:
            # Only clicks on this window (not on dialogs or popup menus)
            if isinstance(obj, QWidget) and obj.window() is self:
                def inside(*widgets):
                    return any(obj is w or w.isAncestorOf(obj) for w in widgets)

                # The press repeats on parent widgets, so collapse, never toggle
                if self.sidebar.expanded and obj is not self and not inside(self.sidebar, self.header.menu_btn):
                    self._toggle_sidebar()
                if (self._search_filters_expanded and obj is not self
                        and not inside(self.search_filter_overlay, self.search_toggle_btn)):
                    self.search_toggle_btn.click()
            return False
        return super().eventFilter(obj, event)

    # ----------------------------------------------------------------------
    # Model and data methods
    # ----------------------------------------------------------------------
    def refresh_model(self):
        self._suppress_model_change = True
        try:
            self.model.blockSignals(True)
            self.model.setRowCount(0)
            self.recompute_duplicates()
            for game in self.games:
                row_items = []
                for col in range(len(self.COLUMN_KEYS)):
                    key = self.COLUMN_KEYS[col]
                    if col == 0:
                        title_text = game.get("title", "")
                        if game.get("played"):
                            title_text = f"{title_text} ✅"
                        if game.get("fav"):
                            title_text = f"{title_text} ♥"
                        value = title_text
                    elif key == "patch_version":
                        value = game.get("patch_version", "") or game.get("original_title_version", "")
                    elif key == "screenshots":
                        val = game.get("screenshots", [])
                        if isinstance(val, str):
                            val = [val] if val else []
                        value = ", ".join(str(x) for x in val if x)
                    elif key == "trailers":
                        val = game.get("trailers", [])
                        if isinstance(val, str):
                            val = [val] if val else []
                        value = ", ".join(str(x) for x in val if x)
                    elif key == "microtrailers_extra":
                        val = game.get("microtrailers_extra", [])
                        if isinstance(val, str):
                            val = [val] if val else []
                        value = ", ".join(str(x) for x in val if x)
                    elif key in ("played", "fav"):
                        value = ""
                    else:
                        value = game.get(key, "")
                    row_items.append(QStandardItem(str(value)))
                row_items[0].setData(game, Qt.UserRole)
                row_items[self.COL_PLAYED].setCheckable(True)
                row_items[self.COL_PLAYED].setCheckState(Qt.Checked if game.get("played", False) else Qt.Unchecked)
                row_items[self.COL_FAV].setCheckable(True)
                row_items[self.COL_FAV].setCheckState(Qt.Checked if game.get("fav", False) else Qt.Unchecked)
                for col_idx, it in enumerate(row_items):
                    it.setEditable(col_idx != self.COL_PLAYED and col_idx != self.COL_FAV and col_idx != self.COL_TITLE)
                self.model.appendRow(row_items)
            self.model.blockSignals(False)
        finally:
            self._suppress_model_change = False
        self.proxy.invalidate()
        self._refresh_filter_options()
        self.apply_filters()
        self.table.viewport().update()
        self.update_counters()

    def apply_theme(self):
        """Single entry point: re-apply every config-driven setting to this
        window, then hand off to config.refresh_all() to propagate the same
        change to the sidebar, header, details panel, and every other
        apply_theme()-aware child widget automatically. (Previously this had
        to manually remember to call self.sidebar.refresh_style() and
        self.details_panel.apply_config_changes() -- the header was missing
        from that list entirely, which is exactly the kind of gap
        config.refresh_all() removes.)
        """
        if config.AUTO_SAVE:
            self._auto_save_timer.setInterval(config.AUTO_SAVE_INTERVAL * 1000)
        else:
            self._auto_save_timer.stop()
        
        # Apply UI colors and styles
        self._apply_ui_colors()
        self.setStyleSheet(config.APP_STYLESHEET)
        self.table.setItemDelegate(HighlightDelegate(self))
        self.table.viewport().update()
        self.table.update()
        self._refresh_stat_card_colors()
        self._apply_table_font()

        # Propagate to every child widget that defines apply_theme():
        # sidebar, header, details panel, CheckableComboBox filters, image
        # viewers -- all picked up automatically via the QObject tree.
        config.refresh_all(self)

        # Refresh the currently selected game details (if any)
        selected_rows = self.table.selectionModel().selectedRows()
        if selected_rows:
            src = self.proxy.mapToSource(selected_rows[0])
            if src.isValid():
                self.show_details_for_source_row(src.row())
        
        self.status.setText("Settings applied.")

    # Back-compat alias for any external callers using the old name
    _apply_config_settings = apply_theme

# gui_main.py – inside GameManager class

    def _apply_ui_colors(self):
        palette = self.palette()
        palette.setColor(QPalette.Window, QColor(config.LIGHT_BG))
        palette.setColor(QPalette.WindowText, QColor(config.PRIMARY_COLOR))
        palette.setColor(QPalette.Base, QColor(config.TABLE_BACKGROUND))
        palette.setColor(QPalette.AlternateBase, QColor(config.TABLE_ALTERNATE_BACKGROUND))
        palette.setColor(QPalette.Text, QColor(config.TABLE_TEXT_COLOR))
        palette.setColor(QPalette.Button, QColor(config.SECONDARY_COLOR))
        palette.setColor(QPalette.ButtonText, QColor(config.BUTTON_TEXT_COLOR))   # changed from Qt.white
        palette.setColor(QPalette.Highlight, QColor(config.SELECTED_COLOR))
        palette.setColor(QPalette.HighlightedText, Qt.black)
        self.setPalette(palette)
        self.table.setPalette(palette)

    # ----------------------------------------------------------------------
    # Delegated operations
    # ----------------------------------------------------------------------
    def download_all_screenshots(self):
        self._cancel_current_scrape = False
        self.set_cancel_button_visible(True)
        self.download_mgr.download_all_screenshots()

    def scrape_all(self, auto_accept_score=None):
        self._cancel_current_scrape = False
        self.set_cancel_button_visible(True)
        if auto_accept_score is None:
            auto_accept_score = config.AUTO_ACCEPT_SCORE
        self.scrape_coord.scrape_all(auto_accept_score)

    def set_cancel_button_visible(self, visible: bool):
        self.sidebar.btn_cancel.setVisible(visible)

    # ----------------------------------------------------------------------
    # Selection and details
    # ----------------------------------------------------------------------
    def show_details_for_source_row(self, source_row: int):
        if source_row < 0 or source_row >= len(self.games):
            return
        game = self.games[source_row]
        self.details_panel.update_game(game)

    # ----------------------------------------------------------------------
    # Search and filter
    # ----------------------------------------------------------------------
    def _refresh_filter_options(self):
        self.genre_filter.set_options(self._collect_unique_filter_values("genres"))
        self.game_drive_filter.set_options(self._collect_unique_filter_values("game_drive"))
        self.themes_filter.set_options(self._collect_unique_filter_values("themes"))
        self.perspective_filter.set_options(self._collect_unique_filter_values("player_perspective"))
        self.modes_filter.set_options(self._collect_unique_filter_values("game_modes"))
        self.developer_filter.set_options(self._collect_unique_filter_values("developer"))
        self.publisher_filter.set_options(self._collect_unique_filter_values("publisher"))

    def apply_filters(self):
        filter_map = {
            self.genre_filter: "genres",
            self.themes_filter: "themes",
            self.perspective_filter: "player_perspective",
            self.game_drive_filter: "game_drive",
            self.modes_filter: "game_modes",
            self.developer_filter: "developer",
            self.publisher_filter: "publisher",
        }
        all_terms = []
        for combo, key in filter_map.items():
            terms = [t.strip().lower() for t in (combo.currentText() or "").split(",") if t.strip()]
            if terms:
                all_terms.append((key, terms))
        if not all_terms:
            for r in range(self.proxy.rowCount()):
                self.table.setRowHidden(r, False)
            return
        for r in range(self.proxy.rowCount()):
            idx = self.proxy.index(r, 0)
            src = self.proxy.mapToSource(idx)
            show = True
            if src.isValid():
                row = src.row()
                game = self.games[row]
                for key, terms in all_terms:
                    field_value = (game.get(key) or "").lower()
                    if not any(t in field_value for t in terms):
                        show = False
                        break
            else:
                show = False
            self.table.setRowHidden(r, not show)

    def clear_filters(self):
        self._clear_all_filters()

    def _collapse_all(self):
        if self.sidebar.expanded:
            self._toggle_sidebar()
        if self._search_filters_expanded:
            self.search_toggle_btn.click()

    # ----------------------------------------------------------------------
    # Context menu and batch operations
    # ----------------------------------------------------------------------
    # ----------------------------------------------------------------------
    # Import/Export
    # ----------------------------------------------------------------------
    def _load_database_combined_dialog(self):
        """
        Load a JSON/SQLite database and reliably restore the complete UI
        geometry after the model and sidebar state have changed.
        """
        start_dir = str(self._db_dir)

        path, _ = QFileDialog.getOpenFileName(
            self,
            "Load Database",
            start_dir,
            "SQLite (*.db *.sqlite);;JSON (*.json)"
        )

        if not path:
            return

        ext = os.path.splitext(path)[1].lower()

        # ------------------------------------------------------------
        # Load data first.
        # ------------------------------------------------------------
        if ext == ".json":
            loaded, err = load_from_json(path)
        else:
            loaded, err = load_from_sqlite(path)

        if err:
            QMessageBox.critical(
                self,
                "Load failed",
                err
            )
            return

        if not isinstance(loaded, list):
            QMessageBox.critical(
                self,
                "Invalid data",
                "Loaded data is not a list."
            )
            return

        # ------------------------------------------------------------
        # Update application data.
        # ------------------------------------------------------------
        self.games = loaded

        self.download_mgr = DownloadManager(self)
        self.scrape_coord = ScrapeCoordinator(self)

        # ------------------------------------------------------------
        # Reset filters.
        # ------------------------------------------------------------
        self.clear_filters()

        # ------------------------------------------------------------
        # Rebuild model.
        # ------------------------------------------------------------
        self.refresh_model()
        self._apply_ui_colors()
        self.setStyleSheet(config.APP_STYLESHEET)
        self.table.setItemDelegate(HighlightDelegate(self))   # (optional, to refresh delegate)
        self.table.viewport().update()
        # ------------------------------------------------------------
        # State.
        # ------------------------------------------------------------
        self._current_save_path = path
        self._dirty = False
        self._auto_save_timer.stop()

        self.status.setText(
            f"Loaded {len(self.games)} games from "
            f"{os.path.basename(path)}"
        )

        # ------------------------------------------------------------
        # IMPORTANT:
        #
        # The database was loaded while the sidebar may still be open.
        # The automatic-collapse system can then close it immediately
        # afterward.
        #
        # Therefore DO NOT perform only one geometry repair here.
        # Schedule repairs around the sidebar/layout transition.
        # ------------------------------------------------------------
        self._schedule_layout_repair(
            include_delayed=True
        )

    # ----------------------------------------------------------------------
    # Menus
    # ----------------------------------------------------------------------
    # ----------------------------------------------------------------------
    # Cleanup, cancel and auto‑save
    # ----------------------------------------------------------------------
    def clear_redundant_cache(self):
        from core.cache_utils import _game_cache_dir_for_game
        import shutil
        expected_folders = set()
        for game in self.games:
            cache_dir = _game_cache_dir_for_game(game)
            expected_folders.add(cache_dir.name)
        deleted_folders = []
        total_size = 0
        for item in config.CACHE_DIR.iterdir():
            if not item.is_dir():
                continue
            if item.name not in expected_folders:
                try:
                    size = sum(f.stat().st_size for f in item.rglob('*') if f.is_file())
                    total_size += size
                    shutil.rmtree(item)
                    deleted_folders.append(item.name)
                    print(f"[CACHE CLEAN] Deleted folder: {item.name} ({size/1024/1024:.2f} MB)")
                except Exception as e:
                    print(f"Error deleting {item.name}: {e}")
        for game in self.games:
            cache_dir = _game_cache_dir_for_game(game)
            if cache_dir.exists() and not any(cache_dir.iterdir()):
                cache_dir.rmdir()
                print(f"[CACHE CLEAN] Removed empty folder: {cache_dir.name}")
        for item in config.CACHE_DIR.iterdir():
            if item.is_dir() and not any(item.iterdir()):
                item.rmdir()
                print(f"[CACHE CLEAN] Removed empty root folder: {item.name}")
        size_mb = total_size / (1024 * 1024)
        QMessageBox.information(
            self,
            "Cache Cleaned",
            f"Deleted {len(deleted_folders)} orphaned game folders\nFreed space: {size_mb:.2f} MB"
        )
        self.status.setText(f"Cleaned {len(deleted_folders)} redundant cache folders ({size_mb:.2f} MB)")

    def force_cancel_operation(self):
        if self._cancel_current_scrape:
            return
        self._cancel_current_scrape = True
        self._cancel_batch = True
        if hasattr(self, 'scrape_coord'):
            self.scrape_coord.cancel()
        if hasattr(self, 'download_mgr'):
            self.download_mgr.cancel()
        self.sidebar.btn_scrape.setEnabled(True)
        self.sidebar.btn_cancel.setVisible(False)
        self.status.setText("Operation cancelled.")
        self.refresh_model()

    def _load_database_from_path(self, path: str) -> bool:
        """
        Load a database from a supplied path.

        Performs the same model/layout finalisation as the interactive
        database loader.
        """
        if not os.path.isabs(path):
            path = os.path.join(
                config.BASE_DIR,
                path
            )

        path, save_path = startup_database(path)
        if not database_exists(path):
            return False

        ext = os.path.splitext(path)[1].lower()

        if ext == ".json":
            loaded, err = load_from_json(path)
        else:
            loaded, err = load_from_sqlite(path)

        if err:
            print(
                f"Error loading default database: {err}"
            )
            return False

        if not isinstance(loaded, list):
            return False

        # ------------------------------------------------------------
        # Replace data.
        # ------------------------------------------------------------
        self.games = loaded

        self.download_mgr = DownloadManager(self)
        self.scrape_coord = ScrapeCoordinator(self)

        # ------------------------------------------------------------
        # Reset filters and rebuild model.
        # ------------------------------------------------------------
        self.clear_filters()
        self.refresh_model()
        self._apply_ui_colors()
        self.setStyleSheet(config.APP_STYLESHEET)
        self.table.setItemDelegate(HighlightDelegate(self))   # (optional, to refresh delegate)
        self.table.viewport().update()
        # ------------------------------------------------------------
        # State.
        # ------------------------------------------------------------
        self._current_save_path = save_path
        self._dirty = False
        self._auto_save_timer.stop()

        self.status.setText(
            f"Loaded {len(self.games)} games from "
            f"{os.path.basename(path)}"
        )

        # ------------------------------------------------------------
        # Startup layout may not yet have reached final geometry.
        # Schedule repairs rather than forcing geometry immediately.
        # ------------------------------------------------------------
        if hasattr(self, "_main_splitter"):
            self._schedule_layout_repair(
                include_delayed=True
            )
        else:
            # During very early construction the layout may not exist yet.
            QTimer.singleShot(
                0,
                lambda: self._schedule_layout_repair(
                    include_delayed=True
                )
            )

        return True

if __name__ == "__main__":
    # ----- REQUIRED for QtWebEngine (trailer player) -----
    from PyQt5.QtCore import QCoreApplication, Qt
    QCoreApplication.setAttribute(Qt.AA_ShareOpenGLContexts, True)
    # ------------------------------------------------------

    # DPI scaling (works well with modern Windows/macOS)
    #QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    #QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)

    app = QApplication(sys.argv)
    app.setApplicationName("Game Manager")
    app.setOrganizationName("GameScraper")
    app.setStyle('Fusion')

    # Optional: set default font
    base_font_size = 9   # or read from config? We'll use a fixed base.
    scaled_size = int(base_font_size * config.GLOBAL_FONT_SCALE)
    font = app.font()
    font.setFamily("Segoe UI")
    font.setPointSize(scaled_size)
    app.setFont(font)

    # Apply icon and palette from config
    config.apply_application_icon(app)
    config.apply_application_palette(app)

    window = GameManager()
    window.show()
    sys.exit(app.exec_())