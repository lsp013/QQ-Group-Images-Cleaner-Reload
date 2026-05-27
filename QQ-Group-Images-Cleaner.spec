# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ["qq_group_images_cleaner.py"],
    pathex=[],
    binaries=[],
    datas=[("assets/app.ico", "assets")],
    hiddenimports=[
        "send2trash",
        "send2trash.exceptions",
        "send2trash.win",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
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
