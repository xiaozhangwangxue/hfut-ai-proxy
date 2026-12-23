# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_all

datas = [("tutorial.html", "."), ("assets", "assets")]
binaries = []
hiddenimports = ["PIL._tkinter_finder", "plistlib"]

for pkg in ("ddddocr", "onnxruntime", "playwright", "cv2"):
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    hiddenimports += h

a = Analysis(
    ["app.py"],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="HFUT-AI-Proxy",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="HFUT-AI-Proxy",
)

app = BUNDLE(
    coll,
    name="HFUT-AI-Proxy.app",
    icon="assets/app.icns",
    bundle_identifier="com.hfut.aiproxy",
    info_plist={
        "CFBundleDisplayName": "合工大 AI 代理助手",
        "CFBundleName": "HFUT-AI-Proxy",
        "CFBundleShortVersionString": "1.1.0",
        "CFBundleVersion": "1.1.0",
        "NSHighResolutionCapable": True,
    },
)
