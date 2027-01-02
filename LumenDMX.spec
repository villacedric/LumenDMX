# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for building a standalone, double-click LumenDMX desktop app.

Build commands:
  macOS:   pyinstaller --noconfirm --clean LumenDMX.spec
  Windows: pyinstaller --noconfirm --clean LumenDMX.spec
  Linux:   pyinstaller --noconfirm --clean LumenDMX.spec
"""

from pathlib import Path
import sys
from PyInstaller.utils.hooks import collect_all

block_cipher = None
root = Path(SPECPATH).resolve()

libusb_datas, libusb_binaries, libusb_hidden = collect_all("libusb_package")

datas = [
    (str(root / "assets" / "lumen_dmx_icon.png"), "assets"),
] + libusb_datas
demo_video = root / "test_visuals.mp4"
if demo_video.exists():
    datas.append((str(demo_video), "."))

hiddenimports = [
    "serial",
    "serial.tools.list_ports",
    "usb",
    "usb.core",
    "usb.util",
    "usb.backend.libusb1",
    "libusb_package",
    "websockets",
    "websockets.sync.client",
    "cv2",
    "numpy",
    "PySide6.QtCore",
    "PySide6.QtGui",
    "PySide6.QtWidgets",
    "PySide6.QtMultimedia",
] + libusb_hidden

icns_path = root / "assets" / "LumenDMX.icns"
icon_file = str(icns_path) if (sys.platform == "darwin" and icns_path.exists()) else None
ico_path = root / "assets" / "LumenDMX.ico"
if sys.platform == "win32" and ico_path.exists():
    icon_file = str(ico_path)

# Windows gets a single self-contained "Light Slide.exe"; macOS and Linux get a folder.
onefile = sys.platform == "win32"

a = Analysis(
    [str(root / "main.py")],
    pathex=[str(root)],
    binaries=libusb_binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "PySide6.QtWebEngine", "PySide6.QtWebEngineWidgets"],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    *((a.binaries, a.zipfiles, a.datas) if onefile else ()),
    [],
    exclude_binaries=not onefile,
    name="Light Slide",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=icon_file,
)

if not onefile:
    coll = COLLECT(
        exe,
        a.binaries,
        a.zipfiles,
        a.datas,
        strip=False,
        upx=False,
        upx_exclude=[],
        name="Light Slide",
    )

if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name="Light Slide.app",
        icon=icon_file,
        bundle_identifier="com.lumendmx.console",
        info_plist={
            "CFBundleName": "Light Slide",
            "CFBundleDisplayName": "Light Slide",
            "CFBundleShortVersionString": "0.5.0",
            "CFBundleVersion": "0.5.0",
            "NSHighResolutionCapable": True,
            "LSApplicationCategoryType": "public.app-category.video",
            "CFBundleDocumentTypes": [
                {
                    "CFBundleTypeName": "Video File",
                    "CFBundleTypeRole": "Viewer",
                    "LSItemContentTypes": ["public.movie"],
                }
            ],
        },
    )
