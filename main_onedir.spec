# main_onedir.spec
# -*- mode: python ; coding: utf-8 -*-
#
# PyInstaller spec for GameManager — ONEDIR build
#
# Build command:
#     pyinstaller main_onedir.spec --clean --noconfirm
#
# Output:
#     dist/GameManager/               <-- distribute this whole folder
#     └── GameManager.exe             <-- launch this
#     └── _internal/                  <-- all deps (PyInstaller 6+)
#         └── PyQt5/, reportlab/, PIL/, pandas/, ...
#
# Notes on onedir vs onefile:
#   - onedir  => fast startup, no temp unpack of QtWebEngine (~100MB),
#                easier debugging, fewer AV false positives.
#   - onefile => single EXE but slow start + bigger temp footprint.
# This spec is intentionally onedir because the app bundles QtWebEngine.

import os
import sys
from PyInstaller.utils.hooks import collect_submodules, collect_data_files

block_cipher = None

# ---------------------------------------------------------------------------
# ReportLab data + hidden imports
# ---------------------------------------------------------------------------
reportlab_hidden = [
    'reportlab',
    'reportlab.pdfgen',
    'reportlab.platypus',
    'reportlab.lib',
    'reportlab.lib.pagesizes',
    'reportlab.lib.styles',
    'reportlab.lib.utils',
    'reportlab.lib.colors',
    'reportlab.pdfbase',
    'reportlab.pdfbase.pdfmetrics',
    'reportlab.graphics',
    'reportlab.graphics.shapes',
    'reportlab.graphics.renderPDF',
]
try:
    reportlab_hidden += collect_submodules('reportlab')
except Exception:
    pass
reportlab_datas = collect_data_files('reportlab')

# ---------------------------------------------------------------------------
# Pillow (required by reportlab, also used for icons)
# ---------------------------------------------------------------------------
pillow_hidden = ['PIL', 'PIL.Image', 'PIL.ImageDraw', 'PIL.ImageFont']
try:
    pillow_hidden += collect_submodules('PIL')
except Exception:
    pass
pillow_datas = collect_data_files('PIL')

# ---------------------------------------------------------------------------
# Excluded modules (large/unused)
# IMPORTANT: Do NOT exclude QtWebEngine or QtWebEngineWidgets –
#            they are needed for the trailer player.
# ---------------------------------------------------------------------------
excluded_modules = [
    'tkinter',
    'matplotlib',
    'scipy',
    'pandas.tests',
    'openpyxl.tests',
    # QtWebEngine is required – keep it
    # 'PyQt5.QtWebEngine',
    # 'PyQt5.QtWebEngineWidgets',
    'PyQt5.QtQuick',
    'PyQt5.QtQml',
    'PyQt5.QtPositioning',
    'PyQt5.QtSensors',
    'PyQt5.QtSerialPort',
    'PyQt5.QtSql',
    'PyQt5.QtXml',
    'PyQt5.QtXmlPatterns',
    'PyQt5.QtBluetooth',
    'PyQt5.QtNfc',
    'PyQt5.QtDBus',
]

# ---------------------------------------------------------------------------
# Analysis
# ---------------------------------------------------------------------------
a = Analysis(
    ['main.py'],                       # entry point
    pathex=[],
    binaries=[],
    datas=[('icon.ico', '.')] + reportlab_datas + pillow_datas,
    hiddenimports=[
        # Core PyQt5
        'PyQt5.sip',
        'PyQt5.QtCore',
        'PyQt5.QtGui',
        'PyQt5.QtWidgets',
        'PyQt5.QtMultimedia',
        'PyQt5.QtMultimediaWidgets',
        'PyQt5.QtWebEngineWidgets',    # required for trailer player
        # Third-party / stdlib
        'requests',
        'configparser',
        'hashlib',
        'json',
        'csv',
        'sqlite3',
        'webbrowser',
        'tempfile',
        'html',
        're',
        'time',
        'os',
        'sys',
        'pathlib',
        'typing',
        'urllib',
        'base64',
        'colorsys',
        'pandas',
        'openpyxl',
        'fpdf',
        # Custom UI modules (all three versions + helpers)
        'ui.gui_common',
        'ui.gui_main_1',
        'ui.gui_main_2',
        'ui.gui_main_3',
        'ui.ui_header',
        'ui.ui_sidebar',
        'ui.ui_details_panel',
        'ui.widgets',
        'ui.image_display',
        'ui.trailer_player',
        'ui.settings_dialog',
        'core.config',
        'core.html_export_modern',
    ] + reportlab_hidden + pillow_hidden,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excluded_modules,
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

# ---------------------------------------------------------------------------
# PYZ (pure-python bytecode archive)
# ---------------------------------------------------------------------------
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

# ---------------------------------------------------------------------------
# EXE — bootloader stub ONLY.
# ---------------------------------------------------------------------------
# In onedir mode the EXE receives NO binaries/datas.
# exclude_binaries=True tells PyInstaller the runtime files will be
# collected separately by COLLECT below.
exe = EXE(
    pyz,
    a.scripts,
    [],                                # <-- intentionally empty
    exclude_binaries=True,             # <-- REQUIRED for onedir
    name='GameManager',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,                       # keep False on Windows (strip.exe missing)
    upx=False,
    upx_exclude=['vcruntime140.dll'],
    runtime_tmpdir=None,
    console=os.environ.get('GM_CONSOLE') == '1',   # build.bat ... debug
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon='icon.ico',
    # NOTE: 'onefile' arg is NOT used here. onedir is decided by the
    # presence of COLLECT below + exclude_binaries=True above.
)

# ---------------------------------------------------------------------------
# COLLECT — output directory with all runtime files.
# ---------------------------------------------------------------------------
# This is what makes the build onedir. Everything PyInstaller found
# (DLLs, Qt plugins, Python runtime, data files) is placed into
# dist/GameManager/  (PyInstaller 6+ puts most of it under _internal/).
coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=['vcruntime140.dll'],
    name='GameManager',                # folder name: dist/GameManager/
)