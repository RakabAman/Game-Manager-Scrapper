#!/usr/bin/env python3
# trailer_player.py – Reliable video playback using QWebEngineView (HTML5 video)

from core import config
from PyQt5.QtCore import QUrl
from PyQt5.QtWidgets import QVBoxLayout
from PyQt5.QtWebEngineWidgets import QWebEngineView, QWebEngineSettings


# ---------------------------------------------------------------- shared trailer rules
def trailer_url(game):
    url = game.get("trailer_webm") or ""
    if not url:
        micros = game.get("microtrailers") or []
        if isinstance(micros, list) and micros:
            url = micros[0]
    return url


# ---------------------------------------------------------------- video
def trailer_source(game, url):
    """(source, base_url): the cached file if present, else the given URL."""
    rel_path = (game or {}).get("microtrailer_cache_path")
    if rel_path:
        path = config.SCRIPT_DIR / rel_path
        if path.exists():
            return (QUrl.fromLocalFile(str(path)).toString(),
                    QUrl.fromLocalFile(str(path.parent) + "/"))
    return url, QUrl("about:blank")


def video_html(src):
    safe_src = src.replace('"', "%22")
    return f"""<!DOCTYPE html><html><head><meta charset="utf-8"><style>
html, body {{ margin:0; padding:0; width:100%; height:100%; background:#111; overflow:hidden; }}
video {{ display:block; width:100%; height:100%; object-fit:contain; }}
p {{ position:absolute; top:40%; width:100%; text-align:center; color:#ccc; font-family:sans-serif; }}
</style></head><body>
<video src="{safe_src}" autoplay loop muted playsinline
 onerror="document.body.insertAdjacentHTML('beforeend','<p>Video failed to load</p>')"></video>
</body></html>"""


class TrailerPlayerManager:
    def __init__(self, parent_window):
        self.parent = parent_window

        # --- Prepare the container ---
        container = parent_window.trailer_container
        if container.layout():
            old = container.layout()
            while old.count():
                item = old.takeAt(0)
                if item.widget():
                    item.widget().deleteLater()
            del old

        self.layout = QVBoxLayout(container)
        self.layout.setContentsMargins(0, 0, 0, 0)
        self.layout.setSpacing(0)

        # --- Web view ---
        self.web_view = QWebEngineView()
        settings = self.web_view.settings()
        settings.setAttribute(QWebEngineSettings.LocalContentCanAccessFileUrls, True)
        settings.setAttribute(QWebEngineSettings.LocalContentCanAccessRemoteUrls, True)
        settings.setAttribute(QWebEngineSettings.ErrorPageEnabled, False)

        self.web_view.setStyleSheet("background-color: #111; border: none; margin: 0; padding: 0;")
        self.layout.addWidget(self.web_view)

        self.status_label = getattr(parent_window, 'status', None)

    def _set_status(self, msg):
        if self.status_label:
            self.status_label.setText(msg)
        else:
            print(f"[TRAILER] {msg}")

    def play_trailer_media(self, url: str, game: dict = None):
        source, base_url = trailer_source(game, url)
        if not source:
            self._show_unavailable("No trailer URL available.")
            return
        self._set_status("🎬 Playing from cache" if source != url else "🌐 Streaming from network")
        self.web_view.setHtml(video_html(source), base_url)



    def _show_unavailable(self, message: str):
        html = f"""
        <html><head><style>
            body {{ background: #111; color: #ccc; font-family: sans-serif; display: flex; justify-content: center; align-items: center; height: 100vh; margin: 0; text-align: center; }}
        </style></head>
        <body><div>{message}</div></body></html>
        """
        self.web_view.setHtml(html)
        self._set_status(message)