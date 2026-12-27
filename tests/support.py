"""Shared test setup. Import this before any project module.

The project's .py files are copied to a temporary folder and imported from
there, so the tests never touch your config.ini, DB or cache. The network,
message boxes, web view and video widgets are faked.
"""
import atexit
import glob
import importlib
import os
import shutil
import sys
import tempfile
import time
import types
from unittest import mock

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORK = tempfile.mkdtemp(prefix="gm_tests_")
atexit.register(shutil.rmtree, WORK, True)
for _f in glob.glob(os.path.join(PROJECT, "*.py")):
    shutil.copy(_f, WORK)
for _d in ("core", "ui", "scrape", "tools"):
    shutil.copytree(os.path.join(PROJECT, _d), os.path.join(WORK, _d),
                    ignore=shutil.ignore_patterns("__pycache__"))
sys.path.insert(0, WORK)
if sys.platform != "win32":
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5 import QtWidgets


class _FakeView(QtWidgets.QWidget):
    def __init__(self, *args, **kwargs):
        super().__init__()

    def __getattr__(self, name):
        return mock.MagicMock()


for _n in ("QtWebEngineWidgets", "QtWebEngineCore", "QtMultimedia", "QtMultimediaWidgets"):
    _m = types.ModuleType("PyQt5." + _n)
    _m.__getattr__ = lambda name: mock.MagicMock()
    _m.QWebEngineView = _m.QVideoWidget = _FakeView
    sys.modules["PyQt5." + _n] = _m

import requests


def _no_network(*args, **kwargs):
    raise requests.RequestException("network is off in tests")


requests.get = requests.post = _no_network

app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(["tests"])
popups = []
QtWidgets.QMessageBox.exec_ = lambda self: popups.append(self.windowTitle())
for _n in ("information", "warning", "critical", "question"):
    setattr(QtWidgets.QMessageBox, _n, staticmethod(lambda *a, **k: 0))


def pump(seconds):
    """Let Qt deliver events for a while."""
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


def wait_until(condition, timeout=15):
    end = time.time() + timeout
    while not condition():
        if time.time() > end:
            raise AssertionError("timed out")
        pump(0.02)


def gui_module(version):
    return importlib.import_module(f"ui.gui_main_{version}")
