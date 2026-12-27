import os
import sys
import ctypes
from datetime import datetime
import threading
import traceback
import faulthandler
from PyQt5.QtWidgets import QApplication, QMessageBox
from PyQt5.QtGui import QIcon
from PyQt5.QtCore import Qt, QCoreApplication, QThread, qInstallMessageHandler
from core import config

def load_gui():
    """Import the GUI chosen in config (1=original, 2=claude, 3=deep).
    Done after logging has started, so that a failure here is recorded."""
    if config.UI_VERSION == 2:
        from ui.gui_main_2 import GameManager
    elif config.UI_VERSION == 3:
        from ui.gui_main_3 import GameManager
    else:
        from ui.gui_main_1 import GameManager
    return GameManager

# Import config reader (avoid name conflict)
from core.config import CONFIG_FILE, _load_config

import ctypes

def set_app_user_model_id():
    if os.name == "nt":
        try:
            myappid = "yourcompany.gamemanager.gui.1.0"
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(myappid)
        except Exception as e:
            print(f"[DEBUG] Could not set AppUserModelID: {e}")
            
def get_base_dir():
    """Return the base directory for cache depending on run mode."""
    if getattr(sys, 'frozen', False):
        return os.path.dirname(sys.executable)
    else:
        return os.path.dirname(os.path.abspath(__file__))

def setup_cache():
    """Ensure a cache folder exists next to the exe/script."""
    base_dir = get_base_dir()
    cache_dir = os.path.join(base_dir, "cache")
    os.makedirs(cache_dir, exist_ok=True)
    return cache_dir

_dialog_open = False


def install_crash_handler(log_file):
    faulthandler.enable(log_file)  # also records hard (native) crashes

    def handle(exc_type, exc, tb):
        global _dialog_open
        details = "".join(traceback.format_exception(exc_type, exc, tb))
        log_file.write(f"\n[CRASH {datetime.now():%Y-%m-%d %H:%M:%S}]\n{details}")
        log_file.flush()
        app = QApplication.instance()
        # Dialogs are only safe on the GUI thread, and only one at a time
        if app is None or QThread.currentThread() != app.thread() or _dialog_open:
            return
        _dialog_open = True
        try:
            box = QMessageBox(QMessageBox.Critical, "Unexpected error",
                              f"{exc_type.__name__}: {exc}\n\nDetails were saved to:\n{log_file.name}")
            box.setDetailedText(details)
            box.exec_()
        finally:
            _dialog_open = False

    sys.excepthook = handle
    threading.excepthook = lambda a: handle(a.exc_type, a.exc_value, a.exc_traceback)

def setup_logging_and_console():
    base_dir = get_base_dir()
    log_dir = os.path.join(base_dir, "logs")
    os.makedirs(log_dir, exist_ok=True)
    log_path = os.path.join(log_dir, "game_manager.log")

    cfg = _load_config()
    show_console = cfg.getboolean("General", "show_console", fallback=False)

    class Tee:
        def __init__(self, *files):
            self.files = files
        def write(self, obj):
            for f in self.files:
                f.write(obj)
                f.flush()
        def flush(self):
            for f in self.files:
                f.flush()

    # Keep earlier sessions; start a new file once it passes 2 MB
    if os.path.exists(log_path) and os.path.getsize(log_path) > 2 * 1024 * 1024:
        try:
            os.replace(log_path, log_path + ".old")
        except OSError:
            pass
    log_file = open(log_path, "a", encoding="utf-8")
    log_file.write(f"\n===== Started {datetime.now():%Y-%m-%d %H:%M:%S} =====\n")
    install_crash_handler(log_file)

    if show_console and getattr(sys, 'frozen', False):
        # No console exists yet in a console=False build — create one on demand
        ctypes.windll.kernel32.AllocConsole()
        sys.stdout = Tee(open("CONOUT$", "w"), log_file)
        sys.stderr = Tee(open("CONOUT$", "w"), log_file)
    else:
        sys.stdout = Tee(log_file)
        sys.stderr = Tee(log_file)

    print(f"Log file: {log_path}")
    return log_path

def get_icon_path():
    """Return the full path to the icon file, handling frozen mode."""
    if getattr(sys, 'frozen', False):
        base = sys._MEIPASS
        print(f"[DEBUG] Frozen mode – sys._MEIPASS = {base}")
    else:
        base = os.path.dirname(os.path.abspath(__file__))
        print(f"[DEBUG] Not frozen – base = {base}")
    
    # List contents of the base directory (only if frozen)
    if getattr(sys, 'frozen', False):
        try:
            files = os.listdir(base)
            print(f"[DEBUG] Files in _MEIPASS: {files}")
        except Exception as e:
            print(f"[DEBUG] Could not list _MEIPASS: {e}")
    
    path = os.path.join(base, 'icon.ico')
    exists = os.path.exists(path)
    print(f"[DEBUG] Icon path = {path}")
    print(f"[DEBUG] Icon exists? {exists}")
    if exists:
        size = os.path.getsize(path)
        print(f"[DEBUG] Icon file size = {size} bytes")
        # Optionally try to load it as QIcon to see if it's valid
        try:
            test_icon = QIcon(path)
            if not test_icon.isNull():
                print("[DEBUG] QIcon loaded successfully.")
                # Check available sizes
                available = test_icon.availableSizes()
                print(f"[DEBUG] Available icon sizes: {[s.width() for s in available]}")
            else:
                print("[DEBUG] QIcon is null – the file may be invalid.")
        except Exception as e:
            print(f"[DEBUG] QIcon loading failed: {e}")
    else:
        print("[DEBUG] Icon file not found!")
    return path

def run():
    set_app_user_model_id()   # before QApplication()

    QCoreApplication.setAttribute(Qt.AA_ShareOpenGLContexts, True)

    log_path = setup_logging_and_console()
    # Qt's own messages (missing plugin and the like) would otherwise be lost
    qInstallMessageHandler(lambda kind, context, message: print(f"[QT] {message}"))
    cache_dir = setup_cache()
    print(f"Cache folder ready at: {cache_dir}")

    print(f"[START] Loading GUI {config.UI_VERSION}")
    GameManager = load_gui()     # must come before QApplication (web view)
    print("[START] Creating application")
    app = QApplication(sys.argv)   # <-- only this one

    icon_path = get_icon_path()
    if os.path.exists(icon_path):
        try:
            app.setWindowIcon(QIcon(icon_path))
            print("[DEBUG] setWindowIcon called successfully.")
        except Exception as e:
            print(f"[DEBUG] setWindowIcon failed: {e}")
    else:
        print(f"Warning: icon not found at {icon_path}")

    config.apply_application_palette(app)

    print("[START] Creating main window")
    window = GameManager()
    window.setWindowIcon(app.windowIcon())
    window.show()
    print("[START] Window shown")

    sys.exit(app.exec_())

def main():
    try:
        run()
    except Exception:
        details = traceback.format_exc()
        print(details)
        if os.name == "nt":
            ctypes.windll.user32.MessageBoxW(
                None, details[-1500:], "Game Manager could not start", 0x10)
        sys.exit(1)

if __name__ == "__main__":
    main()