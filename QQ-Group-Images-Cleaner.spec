# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller build for QQ Group Images Cleaner (Reload).

Produces a single-file windowed executable with the ONNX models and the icon
bundled, so a release download runs without a Python install.
"""

a = Analysis(
    ["qq_group_images_cleaner.py"],
    pathex=[],
    binaries=[],
    datas=[
        ("assets/app.ico", "assets"),
        ("models", "models"),
    ],
    hiddenimports=[
        "send2trash",
        "send2trash.exceptions",
        "send2trash.win",
        "onnxruntime",
        "onnxruntime.capi",
        "onnxruntime.capi._pybind_state",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib"],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="QQ-Group-Images-Cleaner",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=["assets/app.ico"],
    version="version.txt",
)
