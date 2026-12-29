# gui_common.py
"""Window behaviour shared by the GUIs. Layout and styling stay in gui_main_*.py.
A GUI that needs different behaviour defines the same method itself."""
import os
import time
import base64
import threading
import hashlib
import configparser
from typing import List, Dict, Optional, Tuple

from PyQt5.QtWidgets import *
from PyQt5.QtGui import *
from PyQt5.QtCore import *

from core import config
from scrape import scraping
from core.config import CONFIG_FILE
from tools.drive_scanner import _get_drive_selection
from ui.dialogs import MultiEditDialog
from ui.dialogs import EditDialog
from core.cache_utils import _game_cache_dir_for_game
from scrape.download_helper import DownloadManager
from scrape.scrape_helper import ScrapeCoordinator
from scrape.metadata_helper import merge_and_apply_metadata
from tools.sanitize_helper import sanitize_selected_rows
from core.import_export import database_exists
from core.import_export import startup_database
from core.import_export import save_to_json
from core.import_export import load_from_json
from core.import_export import save_to_sqlite
from core.import_export import load_from_sqlite
from core.import_export import export_games_to_html
from core.import_export import export_games_to_pdf
from ui.match_dialog import MatchDialog
from ui.widgets import CoverGridView
from tools.utils_sanitize import sanitize_original_title


class MainWindowCommon:
    def _title_marks(self):
        return "✅", "♥"

    def _row_values(self, game):
        """The text shown in each table column for one game."""
        played_mark, fav_mark = self._title_marks()
        values = []
        # COLUMN_KEYS is {column number: field name}
        for col, key in sorted(self.COLUMN_KEYS.items()):
            if col == 0:
                value = game.get("title", "")
                if game.get("played"):
                    value = f"{value} {played_mark}"
                if game.get("fav"):
                    value = f"{value} {fav_mark}"
            elif key == "patch_version":
                value = game.get("patch_version", "") or game.get("original_title_version", "")
            elif key in ("screenshots", "trailers", "microtrailers_extra"):
                many = game.get(key, [])
                if isinstance(many, str):
                    many = [many] if many else []
                value = ", ".join(str(x) for x in many if x)
            elif key in ("played", "fav"):
                value = ""
            else:
                value = game.get(key, "")
            values.append(str(value))
        return values

    def _new_row(self, game):
        items = [QStandardItem(value) for value in self._row_values(game)]
        items[0].setData(game, Qt.UserRole)
        for col, key in ((self.COL_PLAYED, "played"), (self.COL_FAV, "fav")):
            items[col].setCheckable(True)
            items[col].setCheckState(Qt.Checked if game.get(key, False) else Qt.Unchecked)
        for col, item in enumerate(items):
            item.setEditable(col not in (self.COL_PLAYED, self.COL_FAV, self.COL_TITLE))
        return items

    def _update_row(self, row, game):
        """Change only the cells that differ."""
        for col, value in enumerate(self._row_values(game)):
            item = self.model.item(row, col)
            if item.text() != value:
                item.setText(value)
        first = self.model.item(row, 0)
        if first.data(Qt.UserRole) != game:
            first.setData(game, Qt.UserRole)
        for col, key in ((self.COL_PLAYED, "played"), (self.COL_FAV, "fav")):
            state = Qt.Checked if game.get(key, False) else Qt.Unchecked
            if self.model.item(row, col).checkState() != state:
                self.model.item(row, col).setCheckState(state)

    def refresh_model(self):
        shown = getattr(self, "_shown_games", None)
        same = (shown is not None and len(shown) == len(self.games) == self.model.rowCount()
                and all(a is b for a, b in zip(shown, self.games)))
        self._suppress_model_change = True
        try:
            self.recompute_duplicates()
            if same:   # same games in the same order: keep the rows
                for row, game in enumerate(self.games):
                    self._update_row(row, game)
            else:
                self.model.blockSignals(True)
                self.model.setRowCount(0)
                for game in self.games:
                    self.model.appendRow(self._new_row(game))
                self.model.blockSignals(False)
            self._shown_games = list(self.games)
        finally:
            self._suppress_model_change = False
        self.proxy.invalidate()
        self._refresh_filter_options()
        self.apply_filters()
        self.table.viewport().update()
        self.update_counters()

    def _in_background(self, label, work):
        """Run work() without freezing the window.
        Returns (True, result), or (False, None) if the user pressed Cancel."""
        box = {}

        def run():
            try:
                box["value"] = work()
            except Exception as e:
                print(f"[BACKGROUND] {label}: {e}")

        thread = threading.Thread(target=run, daemon=True)
        dialog = QProgressDialog(label, "Cancel", 0, 0, self)
        dialog.setWindowModality(Qt.WindowModal)
        dialog.setMinimumDuration(0)
        loop = QEventLoop()
        timer = QTimer()
        timer.timeout.connect(
            lambda: loop.quit() if dialog.wasCanceled() or not thread.is_alive() else None)
        thread.start()
        dialog.show()
        timer.start(50)
        loop.exec_()
        timer.stop()
        cancelled = dialog.wasCanceled()
        dialog.close()
        dialog.deleteLater()
        return (False, None) if cancelled else (True, box.get("value"))

    def apply_divider(self):
        """Split table and details as set in Settings > Divider Percentage."""
        splitter = getattr(self, "main_splitter", None)
        if splitter is None:   # called before the layout is built
            return
        total = sum(splitter.sizes()) or splitter.width()
        first = round(total * config.DIVIDER_PERCENTAGE / 100)
        splitter.setSizes([first, total - first])

    def set_cover_grid(self, on):
        """Switch between the table and the cover grid."""
        if not hasattr(self, "_view_stack"):
            if not on:
                return
            shown = self.table   # what the stack takes the place of
            outer = self.table.parentWidget().parentWidget()
            if isinstance(outer, QScrollArea) and outer.widget() is self.table:
                shown = outer
            parent = shown.parentWidget()
            stack = QStackedWidget()
            stack.setSizePolicy(shown.sizePolicy())
            if isinstance(parent, QSplitter):
                index, sizes = parent.indexOf(shown), parent.sizes()
                parent.insertWidget(index, stack)
                stack.addWidget(shown)
                parent.setSizes(sizes)
            else:
                parent.layout().replaceWidget(shown, stack)
                stack.addWidget(shown)
            self._table_page = shown
            self.cover_grid = CoverGridView(self)
            stack.addWidget(self.cover_grid)
            self._view_stack = stack
        if on:
            self.cover_grid.apply_preference()
        self._view_stack.setCurrentWidget(self.cover_grid if on else self._table_page)

    def _add_new_menu_items(self, view_menu=None, tools_menu=None):
        if view_menu is not None:
            grid = QAction("🖼️ Cover Grid", self)
            grid.setCheckable(True)
            grid.setShortcut("Ctrl+G")
            grid.toggled.connect(self.set_cover_grid)
            view_menu.addAction(grid)
        if tools_menu is not None:
            missing = QAction("♻️ Refresh Missing Data", self)
            missing.triggered.connect(self.refresh_missing_data)
            tools_menu.addAction(missing)
            compare = QAction("⚖️ Compare Library with Folder...", self)
            compare.triggered.connect(self.compare_library_with_folder)
            tools_menu.addAction(compare)

    def compare_library_with_folder(self):
        from tools.drive_scanner import compare_library_with_folder
        compare_library_with_folder(self)

    def refresh_missing_data(self):
        self.scrape_coord.refresh_missing()

    def set_cancel_button_visible(self, visible: bool):
        """Show/hide the cancel button (used by DownloadManager)."""
        if hasattr(self, 'cancel_scrape_btn'):
            self.cancel_scrape_btn.setVisible(visible)

    def _setup_table_view(self):
        self.table = QTableView()
        # Double-click opens the editor instead of editing inside the cell
        self.table.doubleClicked.connect(lambda _index: self.edit_selected_game())
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setModel(self.proxy)
        self.table.setSortingEnabled(True)
        self.table.setAlternatingRowColors(False)
        self.table.setSelectionBehavior(QTableView.SelectRows)
        self.table.setSelectionMode(QTableView.ExtendedSelection)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.open_context_menu)
        self.table.selectionModel().selectionChanged.connect(
            lambda s, d: self._handle_selection_changed(s, d)
        )
        self.table.setColumnWidth(self.COL_TITLE, 200)
        self.table.setColumnWidth(self.COL_USER_RATING, 80)
        self.table.setColumnWidth(self.COL_VERSION, 80)
        self.table.setColumnWidth(self.COL_PLAYED, 60)
        
            # Restore saved column order and widths
        self._restore_column_state()
        
        # Connect signals to save when user changes
        header = self.table.horizontalHeader()
        header.sectionMoved.connect(self._save_column_state)
        header.sectionResized.connect(self._save_column_state)

    def _save_column_state(self):
        header = self.table.horizontalHeader()
        visual_order = [header.logicalIndex(i) for i in range(header.count())]
        order_str = ','.join(str(idx) for idx in visual_order)
        widths = [header.sectionSize(logical) for logical in visual_order]
        widths_str = ','.join(str(w) for w in widths)
        # Save hidden columns
        hidden = [col for col in range(self.model.columnCount()) if self.table.isColumnHidden(col)]
        hidden_str = ','.join(str(col) for col in hidden)

        config = configparser.ConfigParser()
        config.read(CONFIG_FILE, encoding='utf-8')
        if not config.has_section('Table'):
            config.add_section('Table')
        config.set('Table', 'column_order', order_str)
        config.set('Table', 'column_widths', widths_str)
        config.set('Table', 'hidden_columns', hidden_str)
        with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
            config.write(f)

    def _restore_column_state(self):
        """Restore column order, widths, and hidden state from config."""
        config = configparser.ConfigParser()
        config.read(CONFIG_FILE, encoding='utf-8')
        if not config.has_section('Table'):
            return
        order_str = config.get('Table', 'column_order', fallback='')
        widths_str = config.get('Table', 'column_widths', fallback='')
        hidden_str = config.get('Table', 'hidden_columns', fallback='')
        
        if not order_str or not widths_str:
            return
        try:
            order = [int(x) for x in order_str.split(',') if x.strip()]
            widths = [int(x) for x in widths_str.split(',') if x.strip()]
            hidden = [int(x) for x in hidden_str.split(',') if x.strip()] if hidden_str else []
            
            header = self.table.horizontalHeader()
            
            # Apply order first
            for visual_index, logical in enumerate(order):
                current_visual = header.visualIndex(logical)
                if current_visual != visual_index:
                    header.moveSection(current_visual, visual_index)
            
            # Apply widths
            for visual_index, logical in enumerate(order):
                if visual_index < len(widths):
                    header.resizeSection(logical, widths[visual_index])
            
            # Apply hidden columns (restore saved visibility)
            for col in range(self.model.columnCount()):
                self.table.setColumnHidden(col, col in hidden)
                
        except Exception as e:
            print(f"Error restoring column state: {e}")

    def _apply_table_font(self):
        font = self.table.font()
        font.setPointSize(config.TABLE_DATA_FONT_SIZE)
        self.table.setFont(font)
        # Optionally also set the header font (same size or different)
        header_font = self.table.horizontalHeader().font()
        header_font.setPointSize(config.TABLE_DATA_FONT_SIZE)
        self.table.horizontalHeader().setFont(header_font)

    def _setup_status_bar(self):
        self.status = QLabel("Ready")
        self.progress_bar = QProgressBar()
        self.progress_bar.setVisible(False)
        self.progress_bar.setMaximumWidth(200)
        self.total_label = QLabel("Total: 0")
        self.played_label = QLabel("Played: 0")
        self.remaining_label = QLabel("Remaining: 0")
        self.statusBar().addWidget(self.status, 1)
        self.statusBar().addWidget(self.progress_bar)
        self.statusBar().addPermanentWidget(self.total_label)
        self.statusBar().addPermanentWidget(self.played_label)
        self.statusBar().addPermanentWidget(self.remaining_label)

    def center_window(self):
        qr = self.frameGeometry()
        cp = QDesktopWidget().availableGeometry().center()
        qr.moveCenter(cp)
        self.move(qr.topLeft())

    def recompute_duplicates(self):
        title_counts = {}
        steam_counts = {}
        igdb_counts = {}
        for game in self.games:
            # Sanitized title duplicates
            title = (game.get("title") or "").strip()
            if title:
                norm = title.lower()
                title_counts[norm] = title_counts.get(norm, 0) + 1
            # Steam ID duplicates
            sid = str(game.get("app_id") or "").strip()
            if sid:
                steam_counts[sid.lower()] = steam_counts.get(sid.lower(), 0) + 1
            # IGDB ID duplicates
            iid = str(game.get("igdb_id") or "").strip()
            if iid:
                igdb_counts[iid.lower()] = igdb_counts.get(iid.lower(), 0) + 1

        self._dup_title_set = {k for k, v in title_counts.items() if v > 1}
        self._dup_steamid_set = {k for k, v in steam_counts.items() if v > 1}
        self._dup_igdbid_set = {k for k, v in igdb_counts.items() if v > 1}

    def update_counters(self):
        total = len(self.games)
        played = sum(1 for g in self.games if g.get("played", False))
        remaining = total - played
        cached = 0
        for g in self.games:
            paths = g.get("image_cache_paths") or []
            for p in paths:
                if p and (config.SCRIPT_DIR / p).exists():
                    cached += 1
                    break
        title_counts = {}
        for g in self.games:
            t = (g.get("title") or "").strip().lower()
            if t:
                title_counts[t] = title_counts.get(t, 0) + 1
        duplicate_games = sum(c for c in title_counts.values() if c > 1)
        unscraped = sum(1 for g in self.games if not (g.get("app_id") or "").strip() and not (g.get("igdb_id") or "").strip())
        self.stats_cards["total"].setText(str(total))
        self.stats_cards["played"].setText(str(played))
        self.stats_cards["remaining"].setText(str(remaining))
        self.stats_cards["cached"].setText(str(cached))
        self.stats_cards["duplicates"].setText(str(duplicate_games))
        self.stats_cards["unscraped"].setText(str(unscraped))
        favourites = sum(1 for g in self.games if g.get("fav", False))
        self.stats_cards["favourites"].setText(str(favourites))
        self.total_label.setText(f"Total: {total}")
        self.played_label.setText(f"Played: {played}")
        self.remaining_label.setText(f"Remaining: {remaining}")

    def download_all_screenshots(self):
        self._cancel_current_scrape = False
        self.download_mgr.download_all_screenshots()

    def sanitize_selected_rows(self):
        rows = self._selected_source_rows()
        if not rows:
            self.status.setText("No rows selected.")
            return
        updated = sanitize_selected_rows(self.games, self.model, rows)
        if updated:
            self.refresh_model()
            self._mark_dirty()
            self.status.setText(f"Sanitized {updated} rows")
            QMessageBox.information(self, "Sanitize Complete", f"Sanitized {updated} rows.")
        else:
            self.status.setText("No changes made")

    def _sanitize_single_row(self, row: int):
        if row is not None and 0 <= row < len(self.games):
            sanitize_selected_rows(self.games, self.model, [row])
            self._mark_dirty()

    def recache_selected_rows(self):
        rows = self._selected_source_rows()
        if not rows:
            self.status.setText("No rows selected.")
            return
        reply = QMessageBox.question(self, "Recache Selected Rows",
            f"Clear cached assets for {len(rows)} rows? They will redownload on view.",
            QMessageBox.Yes | QMessageBox.No)
        if reply != QMessageBox.Yes:
            return
        cleared = 0
        for row in rows:
            if row < len(self.games):
                game = self.games[row]
                if "image_cache_paths" in game:
                    del game["image_cache_paths"]
                if "microtrailer_cache_path" in game:
                    del game["microtrailer_cache_path"]
                if "igdb_cover_art_cache_path" in game:
                    del game["igdb_cover_art_cache_path"]
                self.model.setItem(row, self.COL_IMAGE_CACHE_PATHS, QStandardItem(""))
                self.model.setItem(row, self.COL_MICROTRAILER_CACHE_PATH, QStandardItem(""))
                cleared += 1
        self.refresh_model()
        self._mark_dirty()
        self.status.setText(f"Cache cleared for {cleared} rows")

    def _selected_source_rows(self) -> List[int]:
        selected = self.table.selectionModel().selectedRows()
        rows = set()
        for idx in selected:
            src = self.proxy.mapToSource(idx)
            if src.isValid():
                rows.add(src.row())
        return sorted(rows)

    def _handle_selection_changed(self, selected, deselected):
        rows = self.table.selectionModel().selectedRows()
        if rows:
            src = self.proxy.mapToSource(rows[0])
            if src.isValid():
                self.show_details_for_source_row(src.row())

    def on_model_item_changed(self, item: QStandardItem):
        if self._suppress_model_change:
            return
        row = item.row()
        col = item.column()
        if row < 0 or row >= len(self.games):
            return
        game = self.games[row]

        if col == self.COL_PLAYED:
            game["played"] = (item.checkState() == Qt.Checked)
            self._mark_dirty()
            self.model.blockSignals(True)
            title_item = self.model.item(row, self.COL_TITLE)
            if title_item:
                base = self.games[row].get("title", "")
                sym = []
                if self.games[row].get("played"):
                    sym.append("✅")
                if self.games[row].get("fav"):
                    sym.append("♥")
                new_text = base + (" " + " ".join(sym) if sym else "")
                title_item.setText(new_text)
            self.model.blockSignals(False)
            selected_rows = self._selected_source_rows()
            if row in selected_rows:
                self.show_details_for_source_row(row)
            return

        if col == self.COL_FAV:
            game["fav"] = (item.checkState() == Qt.Checked)
            self._mark_dirty()
            self.model.blockSignals(True)
            title_item = self.model.item(row, self.COL_TITLE)
            if title_item:
                base = self.games[row].get("title", "")
                sym = []
                if self.games[row].get("played"):
                    sym.append("✅")
                if self.games[row].get("fav"):
                    sym.append("♥")
                new_text = base + (" " + " ".join(sym) if sym else "")
                title_item.setText(new_text)
            self.model.blockSignals(False)
            selected_rows = self._selected_source_rows()
            if row in selected_rows:
                self.show_details_for_source_row(row)
            return

        text = item.text().strip()
        if not text:
            return
        mapping = {
            self.COL_TITLE: "title",
            self.COL_VERSION: "patch_version",
            self.COL_GAMEDRIVE: "game_drive",
            self.COL_STEAMID: "app_id",
            self.COL_GENRES: "genres",
            self.COL_GAME_MODES: "game_modes",
            self.COL_RELEASE: "release_date",
            self.COL_THEMES: "themes",
            self.COL_DEV: "developer",
            self.COL_PUB: "publisher",
            self.COL_SCENE: "scene_repack",
            self.COL_PERSPECTIVE: "player_perspective",
            self.COL_ORIGINAL: "original_title",
            self.COL_IGDB_ID: "igdb_id",
            self.COL_SHORTCUTS: "screenshots",
            self.COL_TRAILER: "microtrailers",      # this is index 17, used for trailer_webm
            self.COL_STEAMDB: "steamdb_link",
            self.COL_PCWIKI: "pcgw_link",
            self.COL_STEAM_LINK: "steam_link",
            self.COL_COVER_URL: "cover_url",
            self.COL_DESCRIPTION: "description",
            self.COL_IGDB_TRAILERS: "trailers",
            self.COL_MICROTRAILERS: "microtrailers_extra",   # index 24 → microtrailers_extra
            self.COL_USER_RATING: "user_rating",
            self.COL_IGDB_COVER_ART: "igdb_cover_art"
        }
        key = mapping.get(col)
        if key:
            game[key] = text
            self._mark_dirty()

    def on_search_changed(self, text):
        self.proxy.setFilterFixedString(text or "")
        self.apply_filters()

    def _collect_unique_filter_values(self, game_key: str) -> list:
        """Gather every distinct value currently present in self.games for
        a given field, for populating a CheckableComboBox's checklist.
        Splits comma-joined multi-value fields (genres, themes, etc.) into
        individual tokens so e.g. "Action, Adventure" contributes two
        separate checkable entries rather than one combined string;
        harmless no-op for single-value fields like game_drive."""
        values = set()
        for g in self.games:
            raw = g.get(game_key, "")
            parts = raw if isinstance(raw, list) else str(raw).split(",")
            for p in parts:
                p = (p or "").strip()
                if p:
                    values.add(p)
        return sorted(values, key=str.lower)

    def scrape_selected_games(self):
        rows = self._selected_source_rows()
        for row in rows:
            if self.run_match_dialog_for_row(row) is False:
                break   # Cancel stops the remaining games too
        self.refresh_model()

    def edit_selected_game(self):
        rows = self._selected_source_rows()
        if not rows:
            QMessageBox.information(self, "Edit", "Select a game first.")
            return
        dlg = EditDialog(self.games[rows[0]], self)
        if dlg.exec_() == QDialog.Accepted:
            self.games[rows[0]].update(dlg.result())
            self.refresh_model()
            self._mark_dirty()
            self.status.setText("Game updated.")

    def multi_edit_selected(self):
        rows = self._selected_source_rows()
        if not rows:
            return
        dlg = MultiEditDialog(self)
        if dlg.exec_() != QDialog.Accepted:
            return
        changes = dlg.result()
        applied = 0
        for row in rows:
            game = self.games[row]
            changed = False
            for k, v in changes.items():
                if v is None:
                    continue
                if k == "played":
                    if game.get("played") != v:
                        game["played"] = v
                        changed = True
                else:
                    if game.get(k, "") != v:
                        game[k] = v
                        changed = True
            if changed:
                applied += 1
        if applied:
            self.refresh_model()
            self._mark_dirty()
            self.status.setText(f"Multi-edited {applied} rows.")

    def mark_played_selected(self, played: bool):
        rows = self._selected_source_rows()
        for row in rows:
            self.games[row]["played"] = played
            self.model.setData(self.model.index(row, self.COL_PLAYED), Qt.Checked if played else Qt.Unchecked, Qt.CheckStateRole)
        self.update_table_highlights()
        self.update_counters()
        self._mark_dirty()
        self.status.setText(f"Marked {len(rows)} rows as {'Played' if played else 'Unplayed'}.")

    def set_game_drive_selected(self):
        rows = self._selected_source_rows()
        if not rows:
            return
        drive = _get_drive_selection(self)
        if drive:
            for row in rows:
                self.games[row]["game_drive"] = drive
                index = self.model.index(row, self.COL_GAMEDRIVE)
                self.model.setData(index, drive)
            self._mark_dirty()
            self.status.setText(f"Set drive to '{drive}' for {len(rows)} rows.")

    def clear_save_location_selected(self):
        rows = self._selected_source_rows()
        for row in rows:
            self.games[row]["savegame_location"] = ""
            index = self.model.index(row, self.COL_SAVE_LOCATION)
            self.model.setData(index, "")
        self._mark_dirty()
        self.status.setText(f"Cleared save location for {len(rows)} rows.")

    def delete_selected(self):
        rows = self._selected_source_rows()
        if not rows:
            return
        if QMessageBox.question(self, "Delete", f"Delete {len(rows)} rows? Cannot undo.", QMessageBox.Yes|QMessageBox.No) != QMessageBox.Yes:
            return
        for row in sorted(rows, reverse=True):
            del self.games[row]
        self.refresh_model()
        self._mark_dirty()
        self.status.setText(f"Deleted {len(rows)} rows.")

    def update_table_highlights(self):
        self.recompute_duplicates()
        self.table.viewport().update()

    def _save_database_combined_dialog(self):
        """Save over the open database. Asks for a file only when none is open."""
        if self._current_save_path:
            self._write_database(str(self._current_save_path))
        else:
            self._save_database_as()

    def _save_database_as(self):
        start = str(self._current_save_path or os.path.join(str(self._db_dir), "games.db"))
        path, filt = QFileDialog.getSaveFileName(self, "Save Database As", start,
                                                 "SQLite (*.db *.sqlite);;JSON (*.json)")
        if not path:
            return
        if "." not in os.path.basename(path):
            path += ".json" if "JSON" in filt else ".db"
        self._write_database(path)

    def _write_database(self, path):
        try:
            if os.path.exists(path):
                self._backup_file(path)
            if os.path.splitext(path)[1].lower() == ".json":
                err = save_to_json(path, self.games)
            else:
                err = save_to_sqlite(path, self.games)
            if err:
                QMessageBox.critical(self, "Error", f"Save failed: {err}")
            else:
                self._current_save_path = path
                self._dirty = False
                self._auto_save_timer.stop()
                self.status.setText(f"Saved {len(self.games)} games to {os.path.basename(path)}")
        except Exception as e:
            QMessageBox.critical(self, "Error", str(e))

    def _load_database_combined_dialog(self):
        start_dir = str(self._db_dir)
        path, _ = QFileDialog.getOpenFileName(self, "Load Database", start_dir,
                                              "SQLite (*.db *.sqlite);;JSON (*.json)")
        if not path:
            return
        ext = os.path.splitext(path)[1].lower()
        if ext == ".json":
            loaded, err = load_from_json(path)
        else:
            loaded, err = load_from_sqlite(path)
        if err:
            QMessageBox.critical(self, "Load failed", err)
            return
        if isinstance(loaded, list):
            self.games = loaded
            self.download_mgr = DownloadManager(self)
            self.scrape_coord = ScrapeCoordinator(self)
            self.clear_filters()                     # <-- ADD THIS
            self.refresh_model()
            self._current_save_path = path
            self._dirty = False
            self._auto_save_timer.stop()
            self.status.setText(f"Loaded {len(self.games)} games from {os.path.basename(path)}")
        else:
            QMessageBox.critical(self, "Invalid data", "Loaded data is not a list.")

    def _show_import_dialog(self):
        from ui.import_dialog import ImportDialog
        dlg = ImportDialog(self)
        if dlg.exec_() != QDialog.Accepted:
            return

        # 1) Full games from CSV/Excel (if any)
        full_games = dlg.get_imported_games_from_file()
        if full_games:
            before = len(self.games)
            self.games.extend(full_games)
            after = len(self.games)
            self.refresh_model()
            self._mark_dirty()
            self.status.setText(f"Imported {len(full_games)} full games from file; total: {before} → {after}")
            # If there were also manual titles, process them separately below
            # But note: the dialog currently clears the text edit after loading a file,
            # so manual titles would be overwritten. That's acceptable.

        # 2) Manual titles from text edit (if any and not already processed via file)
        titles = dlg.get_imported_titles()
        if titles and not full_games:   # Only if no file was loaded, or you want to combine?
            auto_sanitize = dlg.auto_sanitize_enabled()
            imported_games = []
            for raw_title in titles:
                game = {"original_title": raw_title}
                if auto_sanitize:
                    san = sanitize_original_title(raw_title)
                    game["original_title_base"] = san.get("base_title", "")
                    game["original_title_version"] = san.get("version", "")
                    game["scene_repack"] = san.get("repack", "")
                    game["original_notes"] = san.get("notes", "")
                    game["game_modes"] = ", ".join(san.get("modes", []))
                    game["title"] = san.get("base_title") or raw_title
                else:
                    game["title"] = raw_title
                    game["original_title"] = raw_title
                imported_games.append(game)

            before = len(self.games)
            self.games.extend(imported_games)
            after = len(self.games)
            self.refresh_model()
            self._mark_dirty()
            self.status.setText(f"Imported {len(imported_games)} titles; total: {before} → {after}")

    def export_to_pdf_dialog(self):
        from datetime import datetime
        start_dir = str(self._db_dir)
        default_name = f"games_export_{datetime.now().strftime('%Y%m%d_%H%M%S')}.pdf"
        path, _ = QFileDialog.getSaveFileName(self, "Export", os.path.join(start_dir, default_name),
                                              "PDF (*.pdf);;HTML (*.html)")
        if not path:
            return

        # Get games in current display order (respects sorting/filtering)
        ordered_games = self._get_current_display_order()
        if not ordered_games:
            QMessageBox.information(self, "Export", "No games to export.")
            return

        # Get dynamic column definitions from settings
        columns = self._get_export_columns()
        description_lines = config.EXPORT_DESC_LINES

        if path.lower().endswith(".html"):
            err = export_games_to_html(path, ordered_games, title="Game Manager Export",
                                       open_after=True, description_lines=description_lines,
                                       columns=columns)
            if err:
                QMessageBox.critical(self, "Export error", err)
            else:
                QMessageBox.information(self, "Export", f"Exported HTML to {path}")
        else:
            if not path.lower().endswith(".pdf"):
                path += ".pdf"
            err = export_games_to_pdf(path, ordered_games, title="Game Manager Export",
                                      description_lines=description_lines, columns=columns)
            if err:
                QMessageBox.critical(self, "Export error", err)
            else:
                QMessageBox.information(self, "Export", f"Exported PDF to {path}")

    def _get_current_display_order(self) -> List[Dict]:
        """Return games in the order they appear in the table (after sorting/filtering)."""
        ordered_games = []
        for proxy_row in range(self.proxy.rowCount()):
            # Skip rows that are hidden by genre/drive filters
            if self.table.isRowHidden(proxy_row):
                continue
            src_index = self.proxy.mapToSource(self.proxy.index(proxy_row, 0))
            if src_index.isValid():
                row = src_index.row()
                if 0 <= row < len(self.games):
                    ordered_games.append(self.games[row])
        return ordered_games

    def _get_thumbnail_data_uri(self, game: dict) -> str:
        """Return a data URI for any suitable image in the game cache, or empty string."""
        try:
            if not config.SHOW_THUMBNAILS_IN_DETAILS:
                return ""

            cache_dir = _game_cache_dir_for_game(game)
            if not cache_dir or not cache_dir.exists():
                return ""

            cover_url = game.get("cover_url", "") or game.get("igdb_cover_art", "")
            if cover_url:
                norm_url = cover_url.split('?')[0]
                if norm_url.startswith('http://'):
                    norm_url = 'https://' + norm_url[7:]
                url_hash = hashlib.sha256(norm_url.encode("utf-8")).hexdigest()
                for ext in ['.jpg', '.jpeg', '.png', '.webp']:
                    candidate = cache_dir / f"{url_hash}{ext}"
                    if candidate.exists() and candidate.stat().st_size > 0:
                        with open(candidate, "rb") as f:
                            img_data = base64.b64encode(f.read()).decode('utf-8')
                        mime = "image/jpeg" if ext in ('.jpg','.jpeg') else "image/png"
                        return f"data:{mime};base64,{img_data}"

            images = [f for f in cache_dir.iterdir()
                      if f.is_file() and f.suffix.lower() in ('.jpg','.jpeg','.png')
                      and f.stat().st_size > 20*1024]
            if images:
                best = max(images, key=lambda f: f.stat().st_size)
                with open(best, "rb") as f:
                    img_data = base64.b64encode(f.read()).decode('utf-8')
                ext = best.suffix.lower()
                mime = "image/jpeg" if ext in ('.jpg','.jpeg') else "image/png"
                return f"data:{mime};base64,{img_data}"
        except Exception as e:
            print(f"Thumbnail error: {e}")
        return ""

    def _get_export_columns(self):
        """Return a list of columns selected by the user, in canonical order, using saved headers/widths."""
        import configparser
        cfg = configparser.ConfigParser()
        cfg.read(config.CONFIG_FILE, encoding='utf-8')

        # Canonical order of columns (do not change)
        canonical_keys = [
            "title", "app_id", "igdb_id", "patch_version", "release_date",
            "description", "game_modes", "genres", "themes", "user_rating",
            "player_perspective", "developer", "publisher", "game_drive",
            "scene_repack", "original_title", "resources", "links", "savegame_location"
        ]

        default_headers = {
            "title": "Title", "app_id": "Steam ID", "igdb_id": "IGDB ID",
            "patch_version": "Ver", "release_date": "Rel Date",
            "description": "Description", "game_modes": "Modes",
            "genres": "Genres", "themes": "Themes", "user_rating": "Rating",
            "player_perspective": "Perspective", "developer": "Developer",
            "publisher": "Publisher", "game_drive": "Drive",
            "scene_repack": "Scene/Repack", "original_title": "Original Title",
            "resources": "Resources", "links": "External Links",
            "savegame_location": "Savegame Locations"
        }
        default_widths = {
            "title": 10, "app_id": 5, "igdb_id": 5, "patch_version": 4,
            "release_date": 4, "description": 25, "game_modes": 6,
            "genres": 8, "themes": 5, "user_rating": 3, "player_perspective": 5,
            "developer": 5, "publisher": 5, "game_drive": 5, "scene_repack": 5,
            "original_title": 10, "resources": 10, "links": 5, "savegame_location": 5
        }

        # Get selected keys from config
        if cfg.has_section("ExportColumns"):
            selected_str = cfg.get("ExportColumns", "selected", fallback="")
            selected_keys = [k.strip() for k in selected_str.split(",") if k.strip()]
        else:
            selected_keys = canonical_keys  # fallback to all

        columns = []
        for key in canonical_keys:
            if key == "title" or key in selected_keys:  # Title is always exported
                header = cfg.get("ExportColumns", f"header_{key}", fallback=default_headers.get(key, key.replace("_", " ").title()))
                width = cfg.getint("ExportColumns", f"width_{key}", fallback=default_widths.get(key, 5))
                columns.append({"key": key, "header": header, "width": width})

        # If no columns selected (or empty), fall back to all
        if not columns:
            columns = [{"key": k, "header": default_headers[k], "width": default_widths[k]} for k in canonical_keys]
        return columns

    def scan_drive_for_games(self):
        from tools.drive_scanner import scan_drive
        scan_drive(self)

    def export_assets_to_folders(self):
        from tools.drive_scanner import copy_assets_to_drive
        copy_assets_to_drive(self)

    def _set_all_columns_visible(self, visible):
        for col in range(self.model.columnCount()):
            if col != self.COL_TITLE:
                self.table.setColumnHidden(col, not visible)

    def _show_about_dialog(self):
        from ui.about_dialog import show_about_dialog
        show_about_dialog(self)

    def _open_documentation(self):
        QDesktopServices.openUrl(QUrl("https://github.com/RakabAman/Game-Manager-Scrapper"))

    def test_scrape_single(self):
        rows = self._selected_source_rows()
        if not rows:
            QMessageBox.information(self, "Test", "Select a game first")
            return
        row = rows[0]
        game = self.games[row]
        title = game.get("title") or game.get("original_title") or ""
        try:
            meta = scraping.scrape_igdb_then_steam(None, title, auto_accept_score=config.AUTO_ACCEPT_SCORE, fetch_pcgw_save=False) or {}
            if meta:
                merge_and_apply_metadata(self.games, self.model, row, meta, self)
                self._mark_dirty()
                self.status.setText(f"Test scrape applied to '{title}'")
            else:
                self.status.setText("No metadata found")
        except Exception as e:
            self.status.setText(f"Error: {e}")

    def _open_settings(self):
        from ui.settings_dialog import SettingsDialog
        dlg = SettingsDialog(self)
        if dlg.exec_():
            # reload_config() is already called inside the dialog
            # Now apply the new settings to this instance
            self.apply_theme()

    def clear_redundant_cache(self):
        """Delete cache folders for games no longer in the list, and any empty folders."""
        from core.cache_utils import _game_cache_dir_for_game
        from core import config
        import shutil

        # Build set of expected cache folder names for current games
        expected_folders = set()
        for game in self.games:
            cache_dir = _game_cache_dir_for_game(game)
            expected_folders.add(cache_dir.name)  # e.g., "game_12345"

        deleted_folders = []
        total_size = 0

        # Scan cache directory for subfolders
        for item in config.CACHE_DIR.iterdir():
            if not item.is_dir():
                continue
            if item.name not in expected_folders:
                # Folder belongs to a game no longer in the list – delete it
                try:
                    # Calculate folder size
                    size = sum(f.stat().st_size for f in item.rglob('*') if f.is_file())
                    total_size += size
                    shutil.rmtree(item)
                    deleted_folders.append(item.name)
                    print(f"[CACHE CLEAN] Deleted folder: {item.name} ({size/1024/1024:.2f} MB)")
                except Exception as e:
                    print(f"Error deleting {item.name}: {e}")

        # Remove any empty folders inside expected game folders
        for game in self.games:
            cache_dir = _game_cache_dir_for_game(game)
            if cache_dir.exists() and not any(cache_dir.iterdir()):
                cache_dir.rmdir()
                print(f"[CACHE CLEAN] Removed empty folder: {cache_dir.name}")

        # Also clean empty root‑level folders (if any)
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
        self.scrape_btn.setEnabled(True)
        self.cancel_scrape_btn.setVisible(False)
        self.status.setText("Operation cancelled.")
        self.refresh_model()

    def _shutdown_workers(self):
        self._cancel_current_scrape = True
        self._cancel_batch = True
        QCoreApplication.processEvents()
        time.sleep(0.1)

    def closeEvent(self, event):
        if self._dirty and config.AUTO_SAVE:
            reply = QMessageBox.question(
                self, "Unsaved Changes",
                "You have unsaved changes. Save before exiting?",
                QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel
            )
            if reply == QMessageBox.Yes:
                self._perform_auto_save()
                event.accept()
            elif reply == QMessageBox.No:
                event.accept()
            else:  # Cancel
                event.ignore()
                return
        self._shutdown_workers()
        event.accept()

    def open_context_menu(self, pos):
        menu = QMenu(self)
        rows = self._selected_source_rows()
        if rows:
            fav_action = QAction("⭐ Add to Favourite", self)
            fav_action.triggered.connect(self.toggle_favourite_selected)
            menu.addAction(fav_action)
            played_action = QAction("✓ Toggle Played Status", self)
            played_action.triggered.connect(self.toggle_played_selected)
            menu.addAction(played_action)
            menu.addSeparator()
            scrape_action = QAction("🔄 Scrape selected game(s)...", self)
            scrape_action.triggered.connect(self.scrape_selected_games)
            menu.addAction(scrape_action)
            recache_action = QAction("💾 Recache selected row(s)...", self)
            recache_action.triggered.connect(self.recache_selected_rows)
            menu.addAction(recache_action)
            sanitize_action = QAction("🧹 Sanitize selected row(s)...", self)
            sanitize_action.triggered.connect(self.sanitize_selected_rows)
            menu.addAction(sanitize_action)
            edit_action = QAction("✏️ Edit selected game...", self)
            edit_action.triggered.connect(self.edit_selected_game)
            menu.addAction(edit_action)
            multi_edit_action = QAction("📝 Multi-edit selected...", self)
            multi_edit_action.triggered.connect(self.multi_edit_selected)
            menu.addAction(multi_edit_action)
            menu.addSeparator()
            drive_action = QAction("💽 Set Game Drive for selected...", self)
            drive_action.triggered.connect(self.set_game_drive_selected)
            menu.addAction(drive_action)
            save_action = QAction("🗑️ Clear Save Location for selected", self)
            save_action.triggered.connect(self.clear_save_location_selected)
            menu.addAction(save_action)
            menu.addSeparator()
            delete_action = QAction("❌ Delete selected", self)
            delete_action.triggered.connect(self.delete_selected)
            menu.addAction(delete_action)
        else:
            menu.addAction("No selection", lambda: None)
        menu.exec_(self.table.viewport().mapToGlobal(pos))

    def _mark_dirty(self):
        if not config.AUTO_SAVE:
            return
        self._dirty = True
        self._auto_save_timer.start(config.AUTO_SAVE_INTERVAL * 1000)

    def _perform_auto_save(self):
        if not config.AUTO_SAVE or not self._dirty:
            return
        # ... rest unchanged
        save_path = self._current_save_path
        if not save_path:
            if config.DEFAULT_DATABASE:
                save_path = startup_database(os.path.join(config.BASE_DIR, config.DEFAULT_DATABASE))[1]
            else:
                save_path = str(self._db_dir / "games.db")
        if not save_path:
            return
        try:
            # Create backup before overwriting
            if os.path.exists(save_path):
                self._backup_file(save_path)
            ext = os.path.splitext(save_path)[1].lower()
            if ext == ".json":
                err = save_to_json(save_path, self.games)
            elif ext in (".db", ".sqlite"):
                err = save_to_sqlite(save_path, self.games)
            else:
                err = save_to_sqlite(save_path + ".db", self.games)
                save_path = save_path + ".db"
            if err:
                print(f"Auto‑save error: {err}")
            else:
                self._dirty = False
                self._current_save_path = save_path
                self.status.setText(f"Auto‑saved to {os.path.basename(save_path)}")
        except Exception as e:
            print(f"Auto‑save exception: {e}")

    def run_match_dialog_for_row(self, row: int):
        if row < 0 or row >= len(self.games):
            return
        game = self.games[row]
        original_item = {
            "title": game.get("title", ""),
            "original_title": game.get("original_title", ""),
            "description": game.get("description", "")
        }
        title = original_item["title"] or original_item["original_title"]
        go_on, candidates = self._in_background(
            f"Searching for {title}...",
            lambda: scraping.find_candidates_for_title_igdb(title, max_candidates=12))
        if not go_on:
            return False
        candidates = candidates or []
        dlg = MatchDialog(original_item, candidates, parent=self)
        if dlg.exec_() == QDialog.Accepted:
            result_data = dlg.result_dict or {}

            manual_title = result_data.get('title')
            if manual_title:
                game['title'] = manual_title

            if 'igdb_title' in result_data:
                game['igdb_title'] = result_data['igdb_title']
            if 'steam_title' in result_data:
                game['steam_title'] = result_data['steam_title']

            selected_igdb_id = result_data.get('igdb_id')
            selected_app_id = result_data.get('app_id')
            overwrite = result_data.get('overwrite', False)

            wanted = manual_title or game.get('title', '')
            go_on, meta = self._in_background(
                f"Getting details for {wanted}...",
                lambda: scraping.scrape_igdb_then_steam(
                    igdb_id=selected_igdb_id,
                    title=wanted,
                    auto_accept_score=config.AUTO_ACCEPT_SCORE,
                    steam_app_id=selected_app_id))
            if not go_on:
                return False

            if meta and "__candidates__" not in meta:
                merge_and_apply_metadata(
                    self.games, self.model, row, meta, self,
                    preserve_title=True
                )
                if game.get('title') != manual_title:
                    game['title'] = manual_title
                    self.model.blockSignals(True)
                    title_item = self.model.item(row, self.COL_TITLE)
                    if title_item:
                        title_text = manual_title
                        if game.get('played'):
                            title_text += " ✅"
                        if game.get('fav'):
                            title_text += " ♥"
                        title_item.setText(title_text)
                    self.model.blockSignals(False)
            else:
                self.refresh_model()

            self._mark_dirty()
            self.show_details_for_source_row(row)

    def _load_database_from_path(self, path: str) -> bool:
        """Load database from given path (absolute or relative to BASE_DIR)."""
        if not os.path.isabs(path):
            path = os.path.join(config.BASE_DIR, path)
        path, save_path = startup_database(path)
        if not database_exists(path):
            return False
        ext = os.path.splitext(path)[1].lower()
        if ext == ".json":
            loaded, err = load_from_json(path)
        else:
            loaded, err = load_from_sqlite(path)
        if err:
            print(f"Error loading default database: {err}")
            return False
        if isinstance(loaded, list):
            self.games = loaded
            self.download_mgr = DownloadManager(self)
            self.scrape_coord = ScrapeCoordinator(self)
            self.clear_filters()                     # <-- ADD THIS
            self.refresh_model()
            self._current_save_path = save_path
            self._dirty = False
            self._auto_save_timer.stop()
            self.status.setText(f"Loaded {len(self.games)} games from {os.path.basename(path)}")
            return True
        return False

    def mark_dirty(self):
        """Public method for helpers to mark unsaved changes."""
        self._mark_dirty()

    def _backup_file(self, file_path: str) -> None:
        """Create a backup of the file if it exists."""
        if not os.path.exists(file_path):
            return
        backup_path = file_path + ".backup"
        try:
            import shutil
            shutil.copy2(file_path, backup_path)
            print(f"Backup created: {backup_path}")
        except Exception as e:
            print(f"Failed to create backup: {e}")

    def toggle_favourite_selected(self):
        rows = self._selected_source_rows()
        if not rows:
            return
        for row in rows:
            game = self.games[row]
            current = game.get("fav", False)
            game["fav"] = not current
            check_state = Qt.Checked if not current else Qt.Unchecked
            self.model.setData(self.model.index(row, self.COL_FAV), check_state, Qt.CheckStateRole)
            self.model.blockSignals(True)
            title_item = self.model.item(row, self.COL_TITLE)
            if title_item:
                base = self.games[row].get("title", "")
                sym = []
                if self.games[row].get("played"):
                    sym.append("✅")
                if self.games[row].get("fav"):
                    sym.append("♥")
                new_text = base + (" " + " ".join(sym) if sym else "")
                title_item.setText(new_text)
            self.model.blockSignals(False)
        self.update_table_highlights()
        self.table.viewport().repaint()
        self._mark_dirty()
        self.status.setText(f"Toggled favourite for {len(rows)} rows.")
        if rows:
            self.show_details_for_source_row(rows[0])

    def toggle_played_selected(self):
        rows = self._selected_source_rows()
        if not rows:
            return
        for row in rows:
            game = self.games[row]
            current = game.get("played", False)
            game["played"] = not current
            check_state = Qt.Checked if not current else Qt.Unchecked
            self.model.setData(self.model.index(row, self.COL_PLAYED), check_state, Qt.CheckStateRole)
            self.model.blockSignals(True)
            title_item = self.model.item(row, self.COL_TITLE)
            if title_item:
                base = self.games[row].get("title", "")
                sym = []
                if self.games[row].get("played"):
                    sym.append("✅")
                if self.games[row].get("fav"):
                    sym.append("♥")
                new_text = base + (" " + " ".join(sym) if sym else "")
                title_item.setText(new_text)
            self.model.blockSignals(False)
        self.update_table_highlights()
        self.update_counters()
        self._mark_dirty()
        self.status.setText(f"Toggled played status for {len(rows)} rows.")
        if rows:
            self.show_details_for_source_row(rows[0])

    def build_menus(self):
        menubar = self.menuBar()
        menubar.clear()

        file_menu = menubar.addMenu("📁 File")
        add_game_action = QAction("➕ Add New Game", self)
        add_game_action.setShortcut("Ctrl+N")
        add_game_action.triggered.connect(self._show_import_dialog)
        file_menu.addAction(add_game_action)
        file_menu.addSeparator()
        open_db_action = QAction("📂 Open Database", self)
        open_db_action.setShortcut("Ctrl+O")
        open_db_action.triggered.connect(self._load_database_combined_dialog)
        file_menu.addAction(open_db_action)
        save_db_action = QAction("💾 Save Database", self)
        save_db_action.setShortcut("Ctrl+S")
        save_db_action.triggered.connect(self._save_database_combined_dialog)
        file_menu.addAction(save_db_action)

        save_as_action = QAction("💾 Save Database As...", self)
        save_as_action.setShortcut("Ctrl+Alt+S")
        save_as_action.triggered.connect(self._save_database_as)
        file_menu.addAction(save_as_action)
        file_menu.addSeparator()
        export_action = QAction("📄 Export to PDF/HTML...", self)
        export_action.setShortcut("Ctrl+E")
        export_action.triggered.connect(self.export_to_pdf_dialog)
        file_menu.addAction(export_action)
        file_menu.addSeparator()
        exit_action = QAction("🚪 Exit", self)
        exit_action.setShortcut("Ctrl+Q")
        exit_action.triggered.connect(self.close)
        file_menu.addAction(exit_action)

        edit_menu = menubar.addMenu("✏️ Edit")
        sanitize_action = QAction("🧹 Sanitize Selected Rows", self)
        sanitize_action.setShortcut("Ctrl+Shift+S")
        sanitize_action.triggered.connect(self.sanitize_selected_rows)
        edit_menu.addAction(sanitize_action)
        recache_action = QAction("💾 Recache Selected Rows", self)
        recache_action.setShortcut("F7")
        recache_action.triggered.connect(self.recache_selected_rows)
        edit_menu.addAction(recache_action)
        scrape_action = QAction("🔄 Scrape Selected Game(s)", self)
        scrape_action.triggered.connect(self.scrape_selected_games)
        edit_menu.addAction(scrape_action)
        edit_game = QAction("✏️ Edit Selected Game", self)
        edit_game.setShortcut("Ctrl+Shift+E")
        edit_game.triggered.connect(self.edit_selected_game)
        edit_menu.addAction(edit_game)
        edit_menu.addSeparator()
        multi_edit = QAction("📝 Multi-Edit Selected", self)
        multi_edit.setShortcut("Ctrl+Shift+M")
        multi_edit.triggered.connect(self.multi_edit_selected)
        edit_menu.addAction(multi_edit)
        edit_menu.addSeparator()
        toggle_played = QAction("✓ Toggle Played Status", self)
        toggle_played.setShortcut("Ctrl+P")
        toggle_played.triggered.connect(self.toggle_played_selected)
        edit_menu.addAction(toggle_played)
        toggle_fav = QAction("⭐ Toggle Favourite", self)
        toggle_fav.setShortcut("Ctrl+F")
        toggle_fav.triggered.connect(self.toggle_favourite_selected)
        edit_menu.addAction(toggle_fav)
        edit_menu.addSeparator()
        set_drive = QAction("💽 Set Game Drive for Selected", self)
        set_drive.triggered.connect(self.set_game_drive_selected)
        edit_menu.addAction(set_drive)
        clear_save = QAction("🗑️ Clear Save Location for Selected", self)
        clear_save.triggered.connect(self.clear_save_location_selected)
        edit_menu.addAction(clear_save)
        edit_menu.addSeparator()
        delete_action = QAction("🗑 Delete Selected", self)
        delete_action.setShortcut("Del")
        delete_action.triggered.connect(self.delete_selected)
        edit_menu.addAction(delete_action)

        tools_menu = menubar.addMenu("🛠 Tools")

        scan_drive_action = QAction("🗂️ Scan Drive for New Games", self)
        scan_drive_action.triggered.connect(self.scan_drive_for_games)
        tools_menu.addAction(scan_drive_action)
        export_assets_action = QAction("📁 Export Assets to Game Folders", self)
        export_assets_action.triggered.connect(self.export_assets_to_folders)
        tools_menu.addAction(export_assets_action)

        tools_menu.addSeparator()
        scrape_action = QAction("🔄 Scrape Metadata", self)
        scrape_action.setShortcut("F5")
        scrape_action.triggered.connect(lambda: self.scrape_all(config.AUTO_ACCEPT_SCORE))
        tools_menu.addAction(scrape_action)
        download_action = QAction("⬇ Download Resources", self)
        download_action.setShortcut("F6")
        download_action.triggered.connect(self.download_all_screenshots)
        tools_menu.addAction(download_action)
        self._add_new_menu_items(tools_menu=tools_menu)

        tools_menu.addSeparator()
        sanitize_tool = QAction("🧹 Sanitize Titles", self)
        sanitize_tool.triggered.connect(self.sanitize_selected_rows)
        tools_menu.addAction(sanitize_tool)
        tools_menu.addSeparator()
        clean_cache_action = QAction("🧹 Clear Redundant Cache", self)
        clean_cache_action.triggered.connect(self.clear_redundant_cache)
        tools_menu.addAction(clean_cache_action)
        test_scrape = QAction("🔍 Test Scrape Selected", self)
        test_scrape.triggered.connect(self.test_scrape_single)
        tools_menu.addAction(test_scrape)
        tools_menu.addSeparator()
        settings_action = QAction("⚙️ Settings", self)
        settings_action.triggered.connect(self._open_settings)
        tools_menu.addAction(settings_action)

        view_menu = menubar.addMenu("👁 View")
        refresh_action = QAction("⟳ Refresh View", self)
        refresh_action.setShortcut("F5")
        refresh_action.triggered.connect(self.refresh_model)
        view_menu.addAction(refresh_action)
        self._add_new_menu_items(view_menu=view_menu)
        view_menu.addSeparator()
        show_columns = view_menu.addMenu("📋 Show Columns")
        for col in range(self.model.columnCount()):
            name = self.model.headerData(col, Qt.Horizontal)
            if name:
                action = QAction(name, self)
                action.setCheckable(True)
                action.setChecked(not self.table.isColumnHidden(col))
                action.toggled.connect(lambda checked, c=col: self.table.setColumnHidden(c, not checked))
                show_columns.addAction(action)
        view_menu.addSeparator()
        show_all = QAction("👁 Show All Columns", self)
        show_all.triggered.connect(lambda: self._set_all_columns_visible(True))
        view_menu.addAction(show_all)
        hide_all = QAction("🙈 Hide All Columns (Except Title)", self)
        hide_all.triggered.connect(lambda: self._set_all_columns_visible(False))
        view_menu.addAction(hide_all)

        help_menu = menubar.addMenu("❓ Help")
        about_action = QAction("ℹ️ About Game Manager", self)
        about_action.triggered.connect(self._show_about_dialog)
        help_menu.addAction(about_action)
        docs_action = QAction("📚 Documentation", self)
        docs_action.triggered.connect(self._open_documentation)
        help_menu.addAction(docs_action)
